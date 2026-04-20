from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from .models import Wallet, Transaction, EscrowEntry, CODSettlementRequest
from .services import FinanceService
from django.contrib import messages
from django.db.models import Q
from business_partners.models import BusinessPartner, VendorProfile
from business_partners.partner_services import upsert_vendor_profile
from decimal import Decimal
from business_partners.utils import get_user_currency
from parts.models import Order, OrderItem
from vendor_employees.utils import get_vendor_context
from vendor_employees.permissions import vendor_permission_required
from business_partners.decorators import vendor_required

@login_required
def user_wallet_view(request):
    """View for user's personal wallet and transactions."""
    user_ct = ContentType.objects.get_for_model(request.user)
    wallet, created = Wallet.objects.get_or_create(
        owner_content_type=user_ct,
        owner_id=request.user.id,
        defaults={'currency': 'USD'}
    )
    
    # Get transactions where this wallet is either source or destination
    transactions = Transaction.objects.filter(
        Q(source_wallet=wallet) | Q(destination_wallet=wallet)
    ).order_by('-created_at')
    
    context = {
        'wallet': wallet,
        'transactions': transactions,
    }
    return render(request, 'user/finance/wallet.html', context)

@login_required
def transaction_detail_view(request, transaction_id):
    """View for transaction details."""
    user_ct = ContentType.objects.get_for_model(request.user)
    wallet = get_object_or_404(Wallet, owner_content_type=user_ct, owner_id=request.user.id)
    
    transaction = get_object_or_404(
        Transaction, 
        Q(id=transaction_id) & (Q(source_wallet=wallet) | Q(destination_wallet=wallet))
    )
    
    context = {
        'transaction': transaction,
        'wallet': wallet,
    }
    return render(request, 'user/finance/transaction_detail.html', context)

@login_required
@vendor_required
@vendor_permission_required('finance.ledger', action='view')
def vendor_wallet_view(request):
    """View for vendor's business wallet and transactions."""
    # Find the BusinessPartner for this user (master or employee)
    vendor = get_vendor_context(request.user)
    
    if not vendor:
        return redirect('users:user-dashboard')
        
    vendor_ct = ContentType.objects.get_for_model(vendor)
    
    # Use get_or_create_wallet to ensure we respect vendor preferred currency
    # Instead of manual get_or_create which defaults to USD
    wallet = FinanceService.get_or_create_wallet(vendor)
    
    # Get transactions where this wallet is either source or destination
    transactions = Transaction.objects.filter(
        Q(source_wallet=wallet) | Q(destination_wallet=wallet)
    ).order_by('-created_at')
    
    # Get escrow entries
    escrow_entries = EscrowEntry.objects.filter(wallet=wallet, is_released=False).order_by('release_date')

    payment_transactions = transactions.filter(destination_wallet=wallet, transaction_type='PAYMENT')
    order_ids = set()
    for txn in payment_transactions:
        order_id = (txn.metadata or {}).get('order_id')
        if order_id:
            order_ids.add(order_id)

    cod_order_ids = set()
    if order_ids:
        cod_order_ids = set(
            Order.objects.filter(id__in=order_ids, payment_method='cash_on_delivery').values_list('id', flat=True)
        )

    cod_cash_received = Decimal('0.00')
    procurement_cash_received = Decimal('0.00')
    procurement_tax_received = Decimal('0.00')

    if cod_order_ids:
        for txn in payment_transactions:
            order_id = (txn.metadata or {}).get('order_id')
            if order_id in cod_order_ids:
                cod_cash_received += (txn.amount_base or Decimal('0.00'))

    # Calculate Procurement totals
    # We iterate all transactions to find procurement ones
    for txn in transactions:
        if (txn.metadata or {}).get('is_procurement'):
            # Only count credits (money in)
            if txn.destination_wallet == wallet:
                 # Ensure we use the display amount (wallet currency)
                 amount = txn.amount_display or Decimal('0.00')
                 procurement_cash_received += amount
                 
                 # Tax
                 tax_val = (txn.metadata or {}).get('tax')
                 if tax_val:
                     try:
                         # Assume native/wallet currency if is_native_price is set, which it is for procurement
                         procurement_tax_received += Decimal(str(tax_val))
                     except:
                         pass

    total_earnings = (wallet.available_balance or Decimal('0.00')) + (wallet.escrow_balance or Decimal('0.00')) + cod_cash_received
    
    # Prepare enhanced transaction list for template
    enhanced_transactions = []
    for txn in transactions:
        order_amount = 'N/A'
        tax = 'N/A'
        commission = 'N/A'
        amount_settled = txn.amount_display # Already in Wallet Currency
        
        # If this is a payment/commission transaction, try to get details from metadata
        if txn.transaction_type in ['PAYMENT', 'COMMISSION']:
            meta = txn.metadata or {}
            is_procurement = meta.get('is_procurement', False)
            
            # If native price was used, these metadata values are NATIVE
            # If not, they are USD and need conversion
            is_native = meta.get('is_native_price', False)
            
            # Helper to convert if needed
            def to_wallet_currency(val_usd, key=None):
                # If we explicitly marked this key as native in metadata
                if meta.get(f'{key}_is_native', False):
                    return Decimal(str(val_usd))
                
                if is_native: return Decimal(str(val_usd))
                if not val_usd: return Decimal('0.00')
                if wallet.currency == 'USD': return Decimal(str(val_usd))
                # Use txn.exchange_rate if available and > 0, else try to fetch
                rate = txn.exchange_rate
                if rate and rate > 0:
                    return (Decimal(str(val_usd)) * rate).quantize(Decimal('0.01'))
                return Decimal(str(val_usd)) # Fallback

            if 'tax' in meta:
                tax = to_wallet_currency(meta['tax'], key='tax')
            
            if 'discount' in meta:
                discount_val = to_wallet_currency(meta['discount'], key='discount') 

            if 'commission' in meta:
                commission = to_wallet_currency(meta['commission'], key='commission')
                
            # Reconstruct Order Amount (Payout + Tax + Commission)
            # This is an approximation for display
            if isinstance(amount_settled, Decimal):
                if is_procurement:
                    # For procurement, amount_settled is the total invoice amount (Gross)
                    # Commission is usually 0
                    order_amount = amount_settled
                elif isinstance(commission, Decimal):
                    order_amount = amount_settled + commission
                    # If tax was NOT included in payout (not vat registered), it was sent to platform
                    # If it WAS included, it's already in amount_settled.
                    # Logic: Payout = (Price - Comm) [+ Tax if VAT Reg]
                    # Order Amount = Price [+ Tax]
                    # So Order Amount = Payout + Comm [+ Tax if NOT VAT Reg]
                    # Let's check VAT status
                    is_vat_reg = meta.get('is_vat_registered', False)
                    if not is_vat_reg and isinstance(tax, Decimal):
                        order_amount += tax
        
        enhanced_transactions.append({
            'id': txn.id,
            'order_number': txn.order_number or f"TXN-{txn.id}",
            'type_display': txn.get_transaction_type_display(),
            'date': txn.created_at,
            'order_amount': order_amount,
            'tax': tax,
            'discount': meta.get('discount', 'N/A') if txn.transaction_type in ['PAYMENT', 'COMMISSION'] else 'N/A',
            'commission': commission,
            'amount_settled': amount_settled,
            'status': txn.status,
            'is_settlement': txn.transaction_type == 'COD_SETTLEMENT',
            'currency': txn.currency,
            'is_credit': txn.destination_wallet == wallet,
            'is_procurement': is_procurement if txn.transaction_type in ['PAYMENT', 'COMMISSION'] else False,
        })

    context = {
        'vendor': vendor,
        'wallet': wallet,
        'recent_transactions': enhanced_transactions, # Use enhanced list
        'escrow_entries': escrow_entries,
        'cod_cash_received': cod_cash_received,
        'procurement_cash_received': procurement_cash_received,
        'procurement_tax_received': procurement_tax_received,
        'total_earnings': total_earnings,
    }
    return render(request, 'user/finance/vendor/wallet.html', context)

@login_required
@vendor_required
@vendor_permission_required('finance.ledger', action='view')
def vendor_transaction_detail_view(request, transaction_id):
    """View for vendor's business transaction details."""
    # Find the BusinessPartner for this user (master or employee)
    vendor = get_vendor_context(request.user)
    
    if not vendor:
        return redirect('users:user-dashboard')
        
    vendor_ct = ContentType.objects.get_for_model(vendor)
    wallet = get_object_or_404(Wallet, owner_content_type=vendor_ct, owner_id=vendor.id)
    
    transaction = get_object_or_404(
        Transaction, 
        Q(id=transaction_id) & (Q(source_wallet=wallet) | Q(destination_wallet=wallet))
    )
    
    # Calculate consolidated details if order-related
    item_ct = ContentType.objects.get_for_model(OrderItem)
    consolidated_data = None
    linked_order_id = None
    
    if transaction.transaction_type in ['PAYMENT', 'COMMISSION'] and transaction.reference_id and transaction.reference_content_type == item_ct:
        item_id = transaction.reference_id
        
        # We need to get all transactions for this entire order to show the total order amount,
        # rather than just the single item's amount.
        order_id = None
        if transaction.reference and hasattr(transaction.reference, 'order_id'):
            order_id = transaction.reference.order_id
        elif transaction.metadata.get('order_id'):
            order_id = transaction.metadata.get('order_id')
            
        if order_id:
            # Find all transactions for items in this order
            order_items_ids = OrderItem.objects.filter(order_id=order_id, part__vendor=vendor).values_list('id', flat=True)
            
            order_txs = Transaction.objects.filter(
                reference_content_type=item_ct,
                reference_id__in=order_items_ids
            )
            
            payment_txs = order_txs.filter(transaction_type='PAYMENT')
            commission_txs = order_txs.filter(transaction_type='COMMISSION')
            
            # Settlement Amount
            amount_settled = sum(tx.amount_base for tx in payment_txs) if payment_txs else Decimal('0.00')
            
            # Commission and Tax
            commission_val = Decimal('0.00')
            tax_val = Decimal('0.00')
            
            for ctx in commission_txs:
                try:
                    commission_val += Decimal(str(ctx.metadata.get('commission', '0.00')))
                    tax_val += Decimal(str(ctx.metadata.get('tax', '0.00')))
                except (ValueError, TypeError):
                    pass
            
            # Order Amount
            order_amount = Decimal('0.00')
            try:
                order_amount = Order.objects.get(id=order_id).total_price
            except Order.DoesNotExist:
                order_amount = amount_settled + commission_val + tax_val

            consolidated_data = {
                'order_number': transaction.order_number or "N/A",
                'order_amount': order_amount,
                'tax': tax_val,
                'commission': -commission_val,
                'amount_settled': amount_settled,
                'is_settlement': True
            }
            
            linked_order_id = order_id
        else:
            # Fallback if no order_id found
            item_txs = Transaction.objects.filter(
                reference_content_type=item_ct,
                reference_id=item_id
            )
            
            payment_tx = item_txs.filter(transaction_type='PAYMENT').first()
            commission_tx = item_txs.filter(transaction_type='COMMISSION').first()
            
            # Settlement Amount
            amount_settled = payment_tx.amount_base if payment_tx else Decimal('0.00')
            
            # Commission and Tax
            commission_val = Decimal('0.00')
            tax_val = Decimal('0.00')
            
            if commission_tx:
                try:
                    commission_val = Decimal(str(commission_tx.metadata.get('commission', '0.00')))
                    tax_val = Decimal(str(commission_tx.metadata.get('tax', '0.00')))
                except (ValueError, TypeError):
                    pass
            
            # Order Amount
            order_amount = Decimal('0.00')
            if payment_tx and payment_tx.reference:
                try:
                    order_amount = payment_tx.reference.total_price
                except:
                    order_amount = amount_settled + commission_val + tax_val
            else:
                order_amount = amount_settled + commission_val + tax_val
    
            consolidated_data = {
                'order_number': transaction.order_number or "N/A",
                'order_amount': order_amount,
                'tax': tax_val,
                'commission': -commission_val,
                'amount_settled': amount_settled,
                'is_settlement': True
            }
    
            if payment_tx and payment_tx.reference and getattr(payment_tx.reference, 'order_id', None):
                linked_order_id = payment_tx.reference.order_id
            elif transaction.reference and getattr(transaction.reference, 'order_id', None):
                linked_order_id = transaction.reference.order_id
            elif transaction.metadata.get('order_id'):
                linked_order_id = transaction.metadata.get('order_id')
    elif transaction.reference_content_type and transaction.reference_content_type.model == 'order':
        linked_order_id = transaction.reference_id
    
    context = {
        'transaction': transaction,
        'wallet': wallet,
        'vendor': vendor,
        'consolidated_data': consolidated_data,
        'linked_order_id': linked_order_id,
    }
    return render(request, 'user/finance/vendor/transaction_detail.html', context)

@login_required
@vendor_required
@vendor_permission_required('finance.ledger', action='create')
def submit_cod_settlement(request):
    """View for vendors to submit COD settlement proof."""
    vendor = get_vendor_context(request.user)
    
    if not vendor:
        return redirect('users:user-dashboard')
        
    vendor_ct = ContentType.objects.get_for_model(vendor)
    wallet = get_object_or_404(Wallet, owner_content_type=vendor_ct, owner_id=vendor.id)
    
    if request.method == 'POST':
        amount_raw = request.POST.get('amount')
        reference = request.POST.get('reference_number')
        evidence = request.FILES.get('evidence_image')
        
        if not amount_raw or not reference:
            messages.error(request, "Amount and reference number are required.")
        else:
            try:
                submitted_amount = Decimal(str(amount_raw))
            except Exception:
                submitted_amount = Decimal('0.00')

            if submitted_amount <= 0:
                messages.error(request, "Amount must be greater than zero.")
                return render(request, 'user/finance/vendor/submit_settlement.html', {'wallet': wallet})

            currency_code = get_user_currency(request.user, request)
            currency_code = (currency_code or 'SAR').upper()

            amount_usd = submitted_amount
            if currency_code != 'USD':
                try:
                    from core.models import ExchangeRate
                    rate_to_usd = Decimal(str(ExchangeRate.get_current_rate(currency_code, 'USD')))
                    amount_usd = (submitted_amount * rate_to_usd).quantize(Decimal('0.01'))
                except Exception:
                    messages.error(request, "Unable to convert currency. Please try again.")
                    return render(request, 'user/finance/vendor/submit_settlement.html', {'wallet': wallet})

            if amount_usd > wallet.liability_balance:
                messages.error(request, "Settlement amount exceeds your outstanding liability.")
                return render(request, 'user/finance/vendor/submit_settlement.html', {'wallet': wallet})

            CODSettlementRequest.objects.create(
                vendor=vendor,
                wallet=wallet,
                amount=amount_usd,
                reference_number=reference,
                evidence_image=evidence
            )
            messages.success(request, "Settlement request submitted successfully and is pending review.")
            return redirect('business_partners:vendor_finance_dashboard')
            
    return render(request, 'user/finance/vendor/submit_settlement.html', {'wallet': wallet})

@login_required
def admin_cod_settlements(request):
    """View for admins to review and process COD settlements."""
    if not request.user.is_staff:
        return redirect('dashboard')
        
    status_filter = request.GET.get('status', 'pending')
    requests = CODSettlementRequest.objects.filter(status=status_filter).order_by('-created_at')
    
    if request.method == 'POST':
        request_id = request.POST.get('request_id')
        action = request.POST.get('action') # 'approved' or 'rejected'
        notes = request.POST.get('notes', '')
        
        settlement_req = get_object_or_404(CODSettlementRequest, id=request_id)
        
        try:
            FinanceService.process_cod_settlement(
                settlement_req, 
                action, 
                request.user, 
                notes
            )
            messages.success(request, f"Settlement request {action} successfully.")
        except Exception as e:
            messages.error(request, f"Error processing settlement: {str(e)}")
            
        return redirect('finance:admin_cod_settlements')
        
    return render(request, 'admin_panel/finance/cod_settlements.html', {'settlement_requests': requests, 'status_filter': status_filter})

@login_required
@vendor_required
@vendor_permission_required('finance.payouts', action='create')
def request_payout(request):
    """View for vendors to request a payout of their available balance."""
    vendor = get_vendor_context(request.user)
    if not vendor:
        return JsonResponse({'success': False, 'message': 'Only vendors can request payouts.'}, status=403)
        
    vendor_ct = ContentType.objects.get_for_model(vendor)
    wallet = get_object_or_404(Wallet, owner_content_type=vendor_ct, owner_id=vendor.id)
    
    if request.method == 'POST':
        try:
            import json
            data = json.loads(request.body)
            amount = Decimal(str(data.get('amount', 0)))
            
            if amount <= 0:
                return JsonResponse({'success': False, 'message': 'Amount must be greater than zero.'})
                
            if amount > wallet.available_balance:
                return JsonResponse({'success': False, 'message': 'Insufficient available balance.'})
                
            # Check if bank details are set
            try:
                profile = vendor.vendor_profile
            except VendorProfile.DoesNotExist:
                profile = upsert_vendor_profile(vendor, {'user': request.user})
            if not profile.bank_name or not profile.bank_account_number:
                return JsonResponse({'success': False, 'message': 'Please update your bank details in profile settings before requesting a payout.'})
            
            # Record the payout using FinanceService
            # Note: This will deduct from available balance and create a PENDING transaction
            FinanceService.record_payout(vendor, amount, processed_by=request.user)
            
            return JsonResponse({
                'success': True, 
                'message': 'Payout request submitted successfully. It will be processed according to the schedule.'
            })
            
        except Exception as e:
            return JsonResponse({'success': False, 'message': f'Error: {str(e)}'})
            
    return JsonResponse({'success': False, 'message': 'Invalid request method.'}, status=405)
