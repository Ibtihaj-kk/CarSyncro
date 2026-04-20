"""Shared vendor analytics, finance, and pricing helpers used across runtime views."""

from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.db.models import F, Sum

from admin_panel.payment_models import VendorBalance
from finance.models import Transaction
from parts.models import OrderItem


def calculate_legacy_vendor_balance_amounts(vendor_partner, wallet):
    """Calculate legacy delivered and in-flight earnings not yet settled in unified finance."""
    order_item_ct = ContentType.objects.get_for_model(OrderItem)
    settled_reference_ids = Transaction.objects.filter(
        reference_content_type=order_item_ct,
        destination_wallet=wallet,
    ).values_list('reference_id', flat=True)

    legacy_total_earned = (
        OrderItem.objects.filter(
            part__vendor=vendor_partner,
            order__status='delivered',
        )
        .exclude(id__in=settled_reference_ids)
        .aggregate(total=Sum(F('price') * F('quantity')))['total']
        or Decimal('0.00')
    )

    pending_clearance_amount = (
        OrderItem.objects.filter(
            part__vendor=vendor_partner,
            order__status__in=['confirmed', 'processing', 'shipped'],
        )
        .exclude(id__in=settled_reference_ids)
        .aggregate(total=Sum(F('price') * F('quantity')))['total']
        or Decimal('0.00')
    )

    return legacy_total_earned, pending_clearance_amount


def sync_legacy_vendor_balance(vendor_partner, wallet):
    """Sync the persisted legacy balance snapshot used by vendor finance screens."""
    vendor_balance, _ = VendorBalance.objects.get_or_create(
        vendor=vendor_partner,
        defaults={
            'current_balance': Decimal('0.00'),
            'pending_balance': Decimal('0.00'),
            'total_earned': Decimal('0.00'),
            'total_paid': Decimal('0.00'),
        },
    )

    legacy_total_earned, pending_clearance_amount = calculate_legacy_vendor_balance_amounts(
        vendor_partner,
        wallet,
    )
    vendor_balance.total_earned = legacy_total_earned
    vendor_balance.pending_balance = pending_clearance_amount
    vendor_balance.update_balance()

    return vendor_balance, legacy_total_earned, pending_clearance_amount


def allocate_vendor_ratio_amounts(*, order_total, vendor_total, tax_amount=Decimal('0.00'), shipping_amount=Decimal('0.00')):
    """Allocate tax and shipping proportionally to the vendor's share of an order."""
    order_total = order_total or Decimal('0.00')
    vendor_total = vendor_total or Decimal('0.00')
    tax_amount = tax_amount or Decimal('0.00')
    shipping_amount = shipping_amount or Decimal('0.00')

    if order_total <= 0 or vendor_total <= 0:
        return Decimal('0.00'), Decimal('0.00')

    ratio = vendor_total / order_total
    return tax_amount * ratio, shipping_amount * ratio


def build_vendor_tax_detail_row_usd(
    *,
    order,
    order_total_usd,
    order_tax_usd,
    vendor_total_usd,
    full_tax_for_single_vendor=False,
):
    """Build a normalized USD tax-detail row for tax summary views."""
    vendor_total_usd = vendor_total_usd or Decimal('0.00')
    order_total_usd = order_total_usd or Decimal('0.00')
    order_tax_usd = order_tax_usd or Decimal('0.00')

    if vendor_total_usd <= 0:
        return None, Decimal('0.00')

    if full_tax_for_single_vendor:
        vendor_share_tax_usd = order_tax_usd
    else:
        vendor_share_tax_usd, _ = allocate_vendor_ratio_amounts(
            order_total=order_total_usd,
            vendor_total=vendor_total_usd,
            tax_amount=order_tax_usd,
        )

    row = {
        'id': order.id,
        'order_number': order.order_number,
        'created_at': order.created_at,
        'total_price': order_total_usd,
        'tax_amount': order_tax_usd,
        'vendor_items_total': vendor_total_usd,
        'vendor_share_tax': vendor_share_tax_usd,
    }
    return row, vendor_share_tax_usd


def get_vendor_pending_processing_count(user, vendor_partner):
    """Count vendor-visible orders still in confirmed/processing states."""
    from .selectors import vendor_order_queryset_for_runtime_user

    return vendor_order_queryset_for_runtime_user(user, vendor_partner).filter(
        status__in=['confirmed', 'processing']
    ).count()


def build_vendor_ledger_rows(*, business_partner, wallet, vendor_balance, legacy_payouts, transactions_qs):
    """Normalize legacy and unified balance activity into ledger rows."""
    running_balance = Decimal('0.00')
    ledger_rows = []

    if vendor_balance.total_earned > 0:
        running_balance += vendor_balance.total_earned
        ledger_rows.append({
            'date': vendor_balance.created_at or business_partner.created_at,
            'type': 'legacy_earnings',
            'label': 'Legacy Earnings',
            'description': 'Historical earnings from legacy system',
            'debit': None,
            'credit': vendor_balance.total_earned,
            'balance': running_balance,
            'reference': 'LEGACY-EARN',
        })

    for legacy_payout in legacy_payouts:
        debit = legacy_payout.net_amount
        running_balance -= debit
        ledger_rows.append({
            'date': legacy_payout.payment_date or legacy_payout.processed_at or legacy_payout.created_at,
            'type': 'payout',
            'label': 'Legacy Payout',
            'description': legacy_payout.notes or f"Payout ({legacy_payout.get_payment_method_display()})",
            'debit': debit,
            'credit': None,
            'balance': running_balance,
            'reference': legacy_payout.payment_reference,
        })

    for transaction in transactions_qs:
        metadata = transaction.metadata or {}
        is_credit = transaction.destination_wallet == wallet
        credit = transaction.amount_base if is_credit else Decimal('0.00')
        debit = transaction.amount_base if not is_credit else Decimal('0.00')

        running_balance += credit
        running_balance -= debit

        ledger_rows.append({
            'date': transaction.created_at,
            'type': transaction.transaction_type.lower(),
            'label': transaction.get_transaction_type_display(),
            'description': metadata.get('reason') or transaction.get_transaction_type_display(),
            'debit': debit if debit > 0 else None,
            'credit': credit if credit > 0 else None,
            'balance': running_balance,
            'reference': f"TRX-{transaction.id}",
            'tax': metadata.get('tax', '0.00'),
            'discount': metadata.get('discount', '0.00'),
        })

    return ledger_rows


def build_merged_vendor_payouts(*, legacy_payouts_qs, unified_payouts_qs):
    """Merge legacy payouts and unified payout transactions into one sorted list."""
    merged_payouts = []

    for legacy_payout in legacy_payouts_qs:
        merged_payouts.append({
            'id': legacy_payout.id,
            'date': legacy_payout.payment_date or legacy_payout.processed_at or legacy_payout.created_at,
            'reference': legacy_payout.payment_reference,
            'amount': legacy_payout.net_amount,
            'method': legacy_payout.get_payment_method_display(),
            'status': legacy_payout.status,
            'status_display': legacy_payout.get_status_display(),
            'is_unified': False,
            'notes': legacy_payout.notes,
        })

    for unified_payout in unified_payouts_qs:
        metadata = unified_payout.metadata or {}
        merged_payouts.append({
            'id': unified_payout.id,
            'date': unified_payout.created_at,
            'reference': f"TRX-{unified_payout.id}",
            'amount': unified_payout.amount_base,
            'method': metadata.get('payment_method', 'Wallet Transfer'),
            'status': 'completed',
            'status_display': 'Completed',
            'is_unified': True,
            'notes': metadata.get('reason', 'Payout'),
        })

    merged_payouts.sort(key=lambda item: item['date'], reverse=True)
    return merged_payouts


def get_vendor_last_payout_snapshot(*, legacy_completed_payout, latest_unified_payout):
    """Return the latest payout amount/date across legacy and unified sources."""
    if latest_unified_payout and (
        not legacy_completed_payout
        or latest_unified_payout.created_at > (
            legacy_completed_payout.payment_date
            or legacy_completed_payout.processed_at
            or legacy_completed_payout.created_at
        )
    ):
        return latest_unified_payout.amount_base, latest_unified_payout.created_at

    if legacy_completed_payout:
        return (
            legacy_completed_payout.net_amount,
            legacy_completed_payout.payment_date
            or legacy_completed_payout.processed_at
            or legacy_completed_payout.created_at,
        )

    return Decimal('0.00'), None


def build_vendor_dashboard_recent_transactions(*, wallet, raw_transactions):
    """Collapse raw finance transactions into dashboard-ready settlement/reporting rows."""
    def to_wallet_currency(value_usd, *, wallet_currency, is_native=False, exchange_rate=None):
        if is_native:
            return Decimal(str(value_usd))
        if not value_usd:
            return Decimal('0.00')
        if wallet_currency == 'USD':
            return Decimal(str(value_usd))
        if exchange_rate and exchange_rate > 0:
            return (Decimal(str(value_usd)) * exchange_rate).quantize(Decimal('0.01'))
        return Decimal(str(value_usd))

    consolidated_transactions = []
    processed_items = set()
    settlement_groups = {}
    item_ct = ContentType.objects.get_for_model(OrderItem)

    for transaction in raw_transactions:
        if (
            transaction.transaction_type in ['PAYMENT', 'COMMISSION']
            and transaction.reference_id
            and transaction.reference_content_type == item_ct
        ):
            item_id = transaction.reference_id
            if item_id in processed_items:
                continue

            item_transactions = Transaction.objects.filter(
                reference_content_type=item_ct,
                reference_id=item_id,
            )
            payment_tx = item_transactions.filter(transaction_type='PAYMENT').first()
            commission_tx = item_transactions.filter(transaction_type='COMMISSION').first()

            order_number = transaction.order_number or 'N/A'
            date = transaction.created_at
            amount_settled = payment_tx.amount_display if payment_tx else Decimal('0.00')
            commission_val = Decimal('0.00')
            tax_val = Decimal('0.00')
            discount_val = Decimal('0.00')

            if commission_tx:
                metadata = commission_tx.metadata or {}
                try:
                    commission_val = to_wallet_currency(
                        metadata.get('commission', '0.00'),
                        wallet_currency=wallet.currency,
                        is_native=metadata.get('is_native_price', False),
                        exchange_rate=commission_tx.exchange_rate,
                    )
                    tax_val = to_wallet_currency(
                        metadata.get('tax', '0.00'),
                        wallet_currency=wallet.currency,
                        is_native=metadata.get('is_native_price', False),
                        exchange_rate=commission_tx.exchange_rate,
                    )
                    discount_val = to_wallet_currency(
                        metadata.get('discount', '0.00'),
                        wallet_currency=wallet.currency,
                        is_native=metadata.get('is_native_price', False),
                        exchange_rate=commission_tx.exchange_rate,
                    )
                except (ValueError, TypeError):
                    pass

            if tax_val == 0 and payment_tx:
                metadata = payment_tx.metadata or {}
                if 'tax' in metadata:
                    try:
                        tax_val = to_wallet_currency(
                            metadata.get('tax', '0.00'),
                            wallet_currency=wallet.currency,
                            is_native=metadata.get('is_native_price', False),
                            exchange_rate=payment_tx.exchange_rate,
                        )
                    except (ValueError, TypeError):
                        pass
                if discount_val == 0 and 'discount' in metadata:
                    try:
                        discount_val = to_wallet_currency(
                            metadata.get('discount', '0.00'),
                            wallet_currency=wallet.currency,
                            is_native=metadata.get('is_native_price', False),
                            exchange_rate=payment_tx.exchange_rate,
                        )
                    except (ValueError, TypeError):
                        pass

            if tax_val == 0 and transaction.reference_content_type == item_ct and transaction.reference_id:
                item = OrderItem.objects.filter(id=transaction.reference_id).first()
                if item:
                    is_native_item = bool(
                        hasattr(item, 'original_currency_code')
                        and item.original_currency_code == wallet.currency
                    )
                    try:
                        tax_val = to_wallet_currency(
                            item.tax_amount,
                            wallet_currency=wallet.currency,
                            is_native=is_native_item,
                            exchange_rate=transaction.exchange_rate,
                        )
                    except (ValueError, TypeError):
                        pass

            order_amount = 'N/A'
            if isinstance(amount_settled, Decimal) and isinstance(commission_val, Decimal):
                order_amount = amount_settled + commission_val
                metadata = (payment_tx.metadata if payment_tx else {}) or {}
                if not metadata.get('is_vat_registered', False) and isinstance(tax_val, Decimal):
                    order_amount += tax_val

            order_group_key = (
                (payment_tx.metadata if payment_tx else {}).get('order_id')
                or (commission_tx.metadata if commission_tx else {}).get('order_id')
                or (transaction.metadata or {}).get('order_id')
                or order_number
            )
            group = settlement_groups.setdefault(
                str(order_group_key),
                {
                    'id': payment_tx.id if payment_tx else transaction.id,
                    'order_number': order_number,
                    'date': date,
                    'order_amount': Decimal('0.00'),
                    'tax': Decimal('0.00'),
                    'discount': Decimal('0.00'),
                    'commission': Decimal('0.00'),
                    'amount_settled': Decimal('0.00'),
                    'status': transaction.status,
                    'is_settlement': True,
                },
            )
            if date > group['date']:
                group['date'] = date
            group['order_amount'] += order_amount if isinstance(order_amount, Decimal) else Decimal('0.00')
            group['tax'] += tax_val
            group['discount'] += discount_val
            group['commission'] += -commission_val
            group['amount_settled'] += amount_settled
            processed_items.add(item_id)
            continue

        consolidated_transactions.append({
            'id': transaction.id,
            'order_number': transaction.order_number or 'N/A',
            'date': transaction.created_at,
            'order_amount': transaction.amount_display if transaction.transaction_type == 'REFUND' else Decimal('0.00'),
            'tax': Decimal('0.00'),
            'discount': Decimal('0.00'),
            'commission': Decimal('0.00'),
            'amount_settled': transaction.amount_display if transaction.destination_wallet == wallet else -transaction.amount_display,
            'status': transaction.status,
            'is_settlement': False,
            'type_display': transaction.get_transaction_type_display(),
        })

    consolidated_transactions.extend(settlement_groups.values())
    consolidated_transactions.sort(key=lambda item: item['date'], reverse=True)
    return consolidated_transactions


def get_order_item_unit_price_usd(order_item):
    """Resolve the vendor-facing order-item unit price in USD."""
    from core.models import ExchangeRate

    original_currency_code = (
        getattr(order_item, 'original_currency_code', None)
        or getattr(order_item.part, 'original_currency', None)
        or 'USD'
    ).upper()

    if getattr(order_item, 'vendor_currency_amount', None):
        vendor_amount = order_item.vendor_currency_amount
        if getattr(order_item, 'locked_exchange_rate', None):
            if original_currency_code == 'USD':
                return vendor_amount
            return vendor_amount * order_item.locked_exchange_rate
        if original_currency_code == 'USD':
            return vendor_amount
        return vendor_amount * Decimal(str(ExchangeRate.get_current_rate(original_currency_code, 'USD')))

    if original_currency_code == 'USD':
        return order_item.part.standard_price
    return order_item.part.standard_price * Decimal(str(ExchangeRate.get_current_rate(original_currency_code, 'USD')))


def get_order_item_tax_rate(order_item):
    """Resolve the country-aware tax rate for an order item."""
    from parts.views import _get_country_standard_tax_rate, _get_item_tax_rate

    country_code = None
    shipping_info = getattr(order_item.order, 'shipping_info', None)
    if shipping_info and getattr(shipping_info, 'city', None):
        try:
            country_code = shipping_info.city.country.code
        except Exception:
            country_code = None

    country_standard_rate = _get_country_standard_tax_rate(country_code)
    return _get_item_tax_rate(order_item.part, country_standard_rate, dest_country_code=country_code)


def get_order_item_material_tax_rate(order_item):
    """Resolve the fallback material-classification tax rate for an order item."""
    tax_classification = getattr(order_item.part, 'tax_classification_material', None)
    if tax_classification == 'VAT_5':
        return Decimal('0.05')
    if tax_classification in ('ZERO', 'EXEMPT'):
        return Decimal('0.00')
    return Decimal('0.15')


def get_order_item_total_usd(order_item, tax_rate_resolver=None):
    """Return the USD line total for an item, including tax."""
    line_subtotal = (get_order_item_unit_price_usd(order_item) or Decimal('0.00')) * order_item.quantity
    item_tax = getattr(order_item, 'tax_amount', None)
    if item_tax is None:
        resolver = tax_rate_resolver or get_order_item_tax_rate
        item_tax = line_subtotal * resolver(order_item)
    return line_subtotal + item_tax


def sum_order_items_total_usd(items_qs, tax_rate_resolver=None):
    """Sum USD item totals for a queryset or iterable of order items."""
    total = Decimal('0.00')
    for item in items_qs:
        total += get_order_item_total_usd(item, tax_rate_resolver=tax_rate_resolver)
    return total
