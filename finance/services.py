from decimal import Decimal
from django.db import transaction, models
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from .models import Wallet, Transaction, EscrowEntry, FinancialAuditLog, CODSettlementRequest
from admin_panel.payment_models import CommissionRule
from business_partners.models import BusinessPartner
from django.contrib.auth import get_user_model
from core.models import ExchangeRate
import logging

User = get_user_model()
logger = logging.getLogger(__name__)

class FinanceService:
    @staticmethod
    def _reference_kwargs(reference_obj):
        if not reference_obj:
            return {}
        content_type = ContentType.objects.get_for_model(reference_obj)
        return {
            'reference_content_type': content_type,
            'reference_id': reference_obj.id,
        }

    @staticmethod
    def _normalize_payment_method(payment_method):
        if not payment_method:
            return 'online'
        normalized = str(payment_method).strip().lower()
        if normalized in {'cod', 'cash_on_delivery', 'cash-on-delivery'}:
            return 'cod'
        return normalized

    @staticmethod
    def get_or_create_wallet(owner):
        """
        Gets or creates a wallet for a BusinessPartner or User.
        """
        content_type = ContentType.objects.get_for_model(owner)
        
        # Determine preferred currency if it's a vendor
        currency = 'USD'
        if hasattr(owner, 'vendor_profile') and owner.vendor_profile.preferred_currency:
             currency = owner.vendor_profile.preferred_currency
             
        wallet, created = Wallet.objects.get_or_create(
            owner_content_type=content_type,
            owner_id=owner.id,
            defaults={'currency': currency} 
        )
        return wallet

    @staticmethod
    def get_platform_wallet():
        """
        Returns the MasterAdmin/Platform wallet.
        """
        # Assuming the first superuser is the MasterAdmin platform owner
        admin_user = User.objects.filter(is_superuser=True).first()
        if not admin_user:
            raise ValueError("No MasterAdmin user found to own the platform wallet.")
        return FinanceService.get_or_create_wallet(admin_user)

    @staticmethod
    def log_action(action_type, user, wallet=None, amount=None, details=None):
        """Logs a high-level financial action for auditing"""
        FinancialAuditLog.objects.create(
            action_type=action_type,
            user=user,
            wallet=wallet,
            amount=amount,
            details=details or {}
        )

    @classmethod
    @transaction.atomic
    def record_payout(cls, vendor, amount, reference=None, processed_by=None):
        """
        Records a payout to a vendor, deducting from available balance.
        """
        wallet = cls.get_or_create_wallet(vendor)
        
        if wallet.available_balance < amount:
            raise ValueError(f"Insufficient funds for payout. Available: {wallet.available_balance}, Requested: {amount}")
            
        wallet.available_balance -= amount
        wallet.save()
        
        # Create Transaction
        metadata = {'vendor_id': vendor.id}
        if isinstance(reference, str):
            metadata['description'] = reference
            reference_obj = None
        else:
            reference_obj = reference

        transaction_obj = Transaction.objects.create(
            source_wallet=wallet,
            destination_wallet=None, # External payout
            amount_base=amount,
            amount_display=amount,
            exchange_rate=Decimal('1.000000'),
            currency='USD',
            transaction_type='PAYOUT',
            status='pending',
            metadata=metadata,
            **cls._reference_kwargs(reference_obj)
        )
        
        # Log high-level audit action
        cls.log_action(
            action_type='PAYOUT_PROCESSED',
            user=processed_by,
            wallet=wallet,
            amount=amount,
            details={
                'transaction_id': transaction_obj.id,
                'vendor_name': vendor.business_name,
                'reference': reference
            }
        )
        return True

    @classmethod
    @transaction.atomic
    def sync_legacy_vendor_payments(cls, vendor=None, limit=5000):
        from admin_panel.payment_models import PaymentStatus, VendorPayment

        payments_qs = VendorPayment.objects.filter(status=PaymentStatus.COMPLETED).select_related('vendor').order_by('id')
        if vendor is not None:
            payments_qs = payments_qs.filter(vendor=vendor)

        if limit is not None:
            payments = list(payments_qs[: int(limit)])
        else:
            payments = list(payments_qs)

        if not payments:
            return 0

        payment_ct = ContentType.objects.get_for_model(VendorPayment)
        payment_ids = [p.id for p in payments]
        existing_ids = set(
            Transaction.objects.filter(
                reference_content_type=payment_ct,
                reference_id__in=payment_ids,
                transaction_type='PAYOUT',
            ).values_list('reference_id', flat=True)
        )

        to_create = []
        for payment in payments:
            if payment.id in existing_ids:
                continue
            wallet = cls.get_or_create_wallet(payment.vendor)
            created_at = payment.payment_date or payment.processed_at or payment.created_at
            to_create.append(
                Transaction(
                    source_wallet=wallet,
                    destination_wallet=None,
                    amount_base=payment.net_amount,
                    amount_display=payment.net_amount,
                    exchange_rate=Decimal('1.000000'),
                    currency=wallet.currency,
                    transaction_type='PAYOUT',
                    status='completed',
                    reference_content_type=payment_ct,
                    reference_id=payment.id,
                    metadata={
                        'legacy': True,
                        'payment_reference': payment.payment_reference,
                        'payment_method': payment.payment_method,
                        'gross_amount': str(payment.amount),
                        'commission_amount': str(payment.commission_amount),
                        'net_amount': str(payment.net_amount),
                    },
                    created_at=created_at,
                )
            )

        if not to_create:
            return 0

    @classmethod
    @transaction.atomic
    def process_refund(cls, return_request):
        """
        Process a refund for a completed Return Request.
        Debits the Vendor's wallet (or Escrow) and credits the Customer (or marks as refunded).
        """
        # 1. Identify the Vendor and Customer
        vendor = return_request.vendor
        
        # Determine the refund recipient (Customer or B2B Buyer)
        recipient = return_request.requested_by
        
        # Check if it's a B2B order with a specific Buyer BusinessPartner
        if hasattr(return_request.order, 'buyer') and return_request.order.buyer:
            recipient = return_request.order.buyer
        
        # Fallback for Platform Orders: Check if the User is actually a Vendor (BusinessPartner)
        # If so, credit their Business Wallet instead of Personal User Wallet
        elif recipient and hasattr(recipient, 'business_partners'):
             # We assume the first business partner is the primary one for this user
             # This aligns with how we handled inventory deduction in ReturnsService
             user_bp = recipient.business_partners.first()
             if user_bp:
                 recipient = user_bp

        amount = return_request.total_refund_amount
        
        if amount <= 0:
            return # Nothing to refund

        vendor_wallet = cls.get_or_create_wallet(vendor)
        
        # 2. Check where the money is.
        # Ideally, we should check if the original transaction is still in Escrow.
        # For simplicity in this module, we deduct from Vendor's Available Balance 
        # (assuming they have been paid or it's a net settlement).
        # If funds are insufficient, we might allow negative balance or fail.
        # We'll allow negative for now to ensure refund proceeds (Business Decision).
        
        # Calculate amounts in correct currencies
        # amount is in return_request.currency
        return_currency = getattr(return_request, 'currency', 'USD')
        
        # Base Amount (USD)
        amount_base = amount
        if return_currency != 'USD':
            try:
                rate_to_usd = ExchangeRate.get_current_rate(return_currency, 'USD')
                amount_base = amount * Decimal(str(rate_to_usd))
            except Exception:
                # Fallback if rate not found
                pass
                
        # Vendor Amount (Vendor Wallet Currency)
        vendor_amount = amount_base
        if vendor_wallet.currency != 'USD':
            try:
                rate_from_usd = ExchangeRate.get_current_rate('USD', vendor_wallet.currency)
                vendor_amount = amount_base * Decimal(str(rate_from_usd))
            except Exception:
                pass
        
        vendor_wallet.available_balance -= vendor_amount
        vendor_wallet.save()
        
        # 3. Create Refund Transaction (Debit Vendor)
        Transaction.objects.create(
            source_wallet=vendor_wallet,
            destination_wallet=None, # To Customer (External/Gateway) or Customer Wallet
            amount_base=amount_base,
            amount_display=vendor_amount,
            exchange_rate=Decimal('1.000000'), # Rate relative to wallet currency? No, usually rate used for conversion.
            # If transaction is in Wallet Currency, rate is 1.0. 
            # If we want to store the rate used for USD->Wallet, we can.
            # Let's keep it simple: Transaction currency matches wallet currency.
            currency=vendor_wallet.currency,
            transaction_type='REFUND',
            status='completed',
            reference=return_request,
            metadata={
                'rma_number': return_request.rma_number,
                'reason': return_request.reason,
                'original_amount': str(amount),
                'original_currency': return_currency
            }
        )
        
        # 4. If Recipient has a wallet (e.g. Store Credit or B2B Wallet), credit it.
        # Otherwise, this transaction implies a gateway refund was triggered externally.
        if recipient:
            recipient_wallet = cls.get_or_create_wallet(recipient)
            
            # Recipient Amount (Recipient Wallet Currency)
            recipient_amount = amount_base
            if recipient_wallet.currency != 'USD':
                try:
                    rate_from_usd = ExchangeRate.get_current_rate('USD', recipient_wallet.currency)
                    recipient_amount = amount_base * Decimal(str(rate_from_usd))
                except Exception:
                    pass
            
            recipient_wallet.available_balance += recipient_amount
            recipient_wallet.save()
            
            Transaction.objects.create(
                source_wallet=None, # From System/Vendor
                destination_wallet=recipient_wallet,
                amount_base=amount_base,
                amount_display=recipient_amount,
                exchange_rate=Decimal('1.000000'),
                currency=recipient_wallet.currency,
                transaction_type='REFUND',
                status='completed',
                reference=return_request,
                metadata={
                    'rma_number': return_request.rma_number,
                    'note': 'Store Credit Refund',
                    'original_amount': str(amount),
                    'original_currency': return_currency
                }
            )

        return True

    @classmethod
    @transaction.atomic
    def record_order_payment(cls, order, payment_method='online'):
        """
        Records an order payment, handles commissions, taxes, and escrow.
        """
        payment_method = cls._normalize_payment_method(payment_method or getattr(order, 'payment_method', None))
        # 1. Get Wallets
        platform_wallet = None
        try:
            platform_wallet = cls.get_platform_wallet()
        except ValueError:
            platform_wallet = None
        
        # We process each item in the order because they might belong to different vendors
        from .models import Transaction
        from django.contrib.contenttypes.models import ContentType
        
        from decimal import Decimal as D

        for item in order.items.all():
            if item.total_price <= 0:
                continue # Skip zero price items or errors
                
            # Check if this item has already been processed to avoid double-entry
            item_ct = ContentType.objects.get_for_model(item)
            if Transaction.objects.filter(
                reference_content_type=item_ct, 
                reference_id=item.id,
                transaction_type__in=['PAYMENT', 'COMMISSION']
            ).exists():
                continue

            vendor = item.part.vendor
            if not vendor:
                dealer_user = getattr(item.part, 'dealer', None)
                if dealer_user:
                    vendor = (
                        BusinessPartner.objects.filter(user=dealer_user, roles__role_type='vendor')
                        .distinct()
                        .first()
                    ) or BusinessPartner.objects.filter(user=dealer_user).first()
            if not vendor:
                continue

            vendor_wallet = cls.get_or_create_wallet(vendor)
            
            # 1. Get amounts in USD (Base Currency)
            item_price_usd = item.price
            item_tax_usd = getattr(item, 'tax_amount', D('0.00'))
            
            # CRITICAL FIX: Handle case where 'item.price' is ALREADY in the vendor's local currency.
            # This happens for Manual Sales or specific flows where the price was entered as e.g. "18.00 PKR".
            # The system stores "18.00" in the 'price' column (nominally USD) but tags it with 'original_currency_code=PKR'.
            # If we don't handle this, we treat 18.00 PKR as 18.00 USD, inflating the value massively when converting back.
            
            # Logic:
            # If item has an original_currency_code AND it matches the vendor's wallet currency (target),
            # AND the order is a Manual Sale (likely culprit for this data pattern),
            # Then we assume item.price is ALREADY in the target currency.
            
            is_native_currency_price = False
            
            # Check if this is a "Native Price" scenario
            # Condition 1: Item has an original currency code
            if hasattr(item, 'original_currency_code') and item.original_currency_code:
                 # Condition 2: That code matches the Vendor Wallet Currency we are about to pay out to
                 if item.original_currency_code == vendor_wallet.currency:
                      # Condition 3: The order is a Manual Sale (Retail) where user inputs local price directly
                      # OR explicit flag logic if available. For now, rely on Manual Sale + Currency Match.
                      if order.is_manual_sale:
                           is_native_currency_price = True
            
            total_item_price_usd = item_price_usd * item.quantity
            net_amount_usd = total_item_price_usd
            
            # 2. Calculate Commission on NET amount (excluding tax)
            # If native, we must convert to USD for commission rules (which usually expect USD thresholds)
            # OR we handle commission in native currency.
            # Let's convert to USD for consistent rule application.
            
            amount_for_commission_calc = net_amount_usd
            if is_native_currency_price and vendor_wallet.currency != 'USD':
                 # Convert Native -> USD for calculation only
                 from core.models import ExchangeRate, Currency
                 try:
                     target_curr = Currency.objects.get(code=vendor_wallet.currency)
                     # We need Rate: USD -> Native. So Native -> USD is 1/Rate.
                     rate_obj = ExchangeRate.objects.filter(target_currency=target_curr).order_by('-valid_from').first()
                     if rate_obj and rate_obj.rate > 0:
                         amount_for_commission_calc = (net_amount_usd / D(rate_obj.rate)).quantize(D('0.01'))
                 except:
                     pass # Fallback to using raw amount (safer than crashing)
            
            commission_rule = cls._get_active_commission_rule(vendor, amount_for_commission_calc)
            # Calculate commission percentage/fixed on the USD amount
            commission_amount_usd = cls._calculate_commission(amount_for_commission_calc, commission_rule)
            
            # Security: Commission should never exceed 50% of net amount
            max_commission = amount_for_commission_calc * D('0.50')
            if commission_amount_usd > max_commission:
                commission_amount_usd = max_commission.quantize(D('0.01'))
            
            # 3. Calculate Vendor Payout (net + vendor tax if applicable)
            # All these are currently virtual USD amounts (converted from native if needed)
            
            # If vendor is NOT VAT registered, platform keeps the tax
            is_vat_registered = False
            try:
                if hasattr(vendor, 'vendor_profile') and vendor.vendor_profile.tax_id:
                    is_vat_registered = True
            except:
                pass
            
            # 4. Prepare Final Display Amounts (Target Wallet Currency)
            
            wallet_currency = vendor_wallet.currency
            conversion_rate = D('1.0')
            
            # If native, our "item_price_usd" is actually already "item_price_native"
            # So Payout Base = item_price_native * quantity
            
            if is_native_currency_price:
                 # Case A: Price is ALREADY in Wallet Currency. No conversion needed for Payout.
                 payout_base_native = total_item_price_usd # 18.00
                 tax_native = item_tax_usd * item.quantity # 0.00
                 
                 # Commission was calculated in USD. Convert it to Native to subtract.
                 # We need USD -> Native rate.
                 commission_native = commission_amount_usd # Default if 1:1
                 if wallet_currency != 'USD':
                     from core.models import ExchangeRate, Currency
                     try:
                         target_curr = Currency.objects.get(code=wallet_currency)
                         rate_obj = ExchangeRate.objects.filter(target_currency=target_curr).order_by('-valid_from').first()
                         if rate_obj:
                             conversion_rate = D(rate_obj.rate)
                             commission_native = (commission_amount_usd * conversion_rate).quantize(D('0.01'))
                     except:
                         pass
                 
                 # Calculate Payout: Native Base - Native Commission
                 vendor_payout_amount = payout_base_native - commission_native
                 if is_vat_registered:
                     vendor_payout_amount += tax_native
                     
                 # Set final display values
                 payout_display = vendor_payout_amount
                 
                 # Platform Revenue (Commission + Tax if applicable)
                 # We store this in USD in the Platform Wallet usually?
                 # Wait, Platform Wallet is USD. Vendor Wallet is PKR.
                 # We need TWO transactions with different currencies?
                 # Yes. Services.py creates txn_vendor (Destination=VendorWallet) and txn_platform (Destination=PlatformWallet).
                 
                 # For Vendor Transaction (PKR):
                 # Amount = payout_display (PKR)
                 
                 # For Platform Transaction (USD):
                 # Amount = commission_amount_usd + (tax_converted_to_usd if !vat_registered)
                 
                 platform_revenue_usd = commission_amount_usd
                 if not is_vat_registered:
                     # We have tax_native. Convert to USD.
                     # tax_native / rate
                     if conversion_rate > 0:
                         platform_revenue_usd += (tax_native / conversion_rate).quantize(D('0.01'))
                     else:
                         platform_revenue_usd += tax_native
            
            else:
                # Case B: Price is USD (Standard). Convert TO Wallet Currency.
                # (Existing Logic)
                vendor_payout_amount_usd = net_amount_usd - commission_amount_usd
                if is_vat_registered:
                    vendor_payout_amount_usd += item_tax_usd
                
                # Define this variable for audit logging scope
                vendor_payout_amount = vendor_payout_amount_usd

                payout_display = vendor_payout_amount_usd
                platform_revenue_usd = commission_amount_usd
                if not is_vat_registered:
                     platform_revenue_usd += item_tax_usd

                if wallet_currency != 'USD':
                    from core.models import ExchangeRate, Currency
                    try:
                        target_curr = Currency.objects.get(code=wallet_currency)
                        rate_obj = ExchangeRate.objects.filter(target_currency=target_curr).order_by('-valid_from').first()
                        if rate_obj:
                            conversion_rate = D(rate_obj.rate)
                            payout_display = (vendor_payout_amount_usd * conversion_rate).quantize(D('0.01'))
                            # For audit log, we might want to show the final payout amount
                            vendor_payout_amount = payout_display
                        else:
                            pass
                    except Exception as e:
                        print(f"Currency conversion error: {e}")

            # Calculate Tax in Wallet Currency (for Metadata/Display)
            tax_display = item_tax_usd
            if not is_native_currency_price and wallet_currency != 'USD':
                 tax_display = (item_tax_usd * conversion_rate).quantize(D('0.01'))

            # 3. Create Transactions (Double-Entry)
            # Store in Wallet Currency
            txn_vendor = Transaction.objects.create(
                destination_wallet=vendor_wallet,
                amount_base=payout_display, # Stored in Wallet Currency
                amount_display=payout_display,
                exchange_rate=conversion_rate,
                currency=wallet_currency,
                transaction_type='PAYMENT',
                metadata={
                    'order_id': order.id, 
                    'order_number': order.order_number,
                    'tax_included': item_tax_usd > 0,
                    'tax': str(tax_display), # Explicitly store the converted tax amount
                    'tax_is_native': True,   # Flag to tell views not to convert again
                    'is_vat_registered': is_vat_registered,
                    'original_usd_amount': str(item_price_usd) if not is_native_currency_price else "NATIVE",
                    'is_native_price': is_native_currency_price
                },
                **cls._reference_kwargs(item)
            )
            
            if payment_method == 'cod':
                # Liability is tracked in Wallet Currency
                # We need to know the Total Amount Collected by Vendor in Wallet Currency
                # If native, it's (item.price + item.tax) * qty
                # If USD, it's (item.price_usd + tax_usd) * rate
                
                if is_native_currency_price:
                     total_collected_native = (item.price + getattr(item, 'tax_amount', D('0.00'))) * item.quantity
                else:
                     total_collected_usd = (item.price + getattr(item, 'tax_amount', D('0.00'))) * item.quantity
                     total_collected_native = (total_collected_usd * conversion_rate).quantize(D('0.01'))
                
                # Liability = Total Collected - Vendor Payout
                # i.e. The Commission + Tax (that belongs to platform)
                liability_amount = total_collected_native - payout_display
                
                vendor_wallet.liability_balance += liability_amount
            else:
                # Escrow is tracked in Wallet Currency
                vendor_wallet.escrow_balance += payout_display
                cls._create_escrow_entry(vendor_wallet, txn_vendor, payout_display, vendor)
            
            vendor_wallet.save()

            # Commission & Tax to Platform (Platform Wallet is usually USD)
            if platform_wallet:
                # Platform Wallet is USD, so we use USD amounts
                Transaction.objects.create(
                    source_wallet=vendor_wallet, 
                    destination_wallet=platform_wallet,
                    amount_base=platform_revenue_usd, # USD
                    amount_display=platform_revenue_usd, # USD
                    exchange_rate=Decimal('1.000000'),
                    currency='USD',
                    transaction_type='COMMISSION',
                    metadata={
                        'order_id': order.id, 
                        'order_number': order.order_number,
                        'vendor_id': vendor.id, 
                        'commission': str(commission_amount_usd), 
                        'tax': str(item_tax_usd),
                        'source_currency': wallet_currency,
                    },
                    **cls._reference_kwargs(item)
                )
                platform_wallet.available_balance += platform_revenue_usd
                platform_wallet.save()

            # Audit log for each order item payment
            cls.log_action(
                action_type='ORDER_PAYMENT_PROCESSED',
                user=None, # System automated
                wallet=vendor_wallet,
                amount=vendor_payout_amount,
                details={
                    'order_id': order.id,
                    'order_number': order.order_number,
                    'item_id': item.id,
                    'payout_amount': str(vendor_payout_amount),
                    'tax_amount': str(item_tax_usd),
                    'commission': str(commission_amount_usd),
                    'payment_method': payment_method
                }
            )

    @classmethod
    @transaction.atomic
    def process_cod_settlement(cls, settlement_request, status, admin_user, admin_notes=''):
        """
        Processes a COD settlement request from a vendor.
        If approved, reduces the vendor's liability balance.
        """
        
        if settlement_request.status != 'pending':
            raise ValueError("This settlement request has already been processed.")
        
        if status == 'approved':
            wallet = settlement_request.wallet
            amount = settlement_request.amount
            
            cls.settle_cod_payment(
                vendor=settlement_request.vendor,
                amount_to_settle=amount,
                reference_obj=settlement_request,
                reference_number=settlement_request.reference_number,
            )
            
            # Log high-level audit action
            cls.log_action(
                action_type='COD_SETTLEMENT_APPROVED',
                user=admin_user,
                wallet=wallet,
                amount=amount,
                details={
                    'settlement_request_id': settlement_request.id,
                    'reference_number': settlement_request.reference_number
                }
            )

        settlement_request.status = status
        settlement_request.admin_notes = admin_notes
        settlement_request.processed_by = admin_user
        settlement_request.processed_at = timezone.now()
        settlement_request.save(update_fields=['status', 'admin_notes', 'processed_by', 'processed_at', 'updated_at'])
            
        return settlement_request

    @staticmethod
    def _get_active_commission_rule(vendor, amount):
        """
        Finds the most specific active commission rule for a vendor.
        """
        now = timezone.now().date()
        rules = CommissionRule.objects.filter(
            is_active=True,
            effective_from__lte=now
        ).filter(
            models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=now)
        ).filter(
            models.Q(min_amount__lte=amount),
            models.Q(max_amount__isnull=True) | models.Q(max_amount__gte=amount)
        )

        # Priority 1: Specific Vendor rules
        specific_rule = rules.filter(specific_vendors=vendor).first()
        if specific_rule:
            return specific_rule
        
        # Priority 2: Global rules
        global_rule = rules.filter(applies_to_all_vendors=True).first()
        return global_rule

    @staticmethod
    def _calculate_commission(amount, rule):
        if not rule:
            return Decimal('0.00')
        
        if rule.commission_type == 'percentage':
            return (amount * rule.commission_rate / 100).quantize(Decimal('0.01'))
        elif rule.commission_type == 'fixed_amount':
            return rule.fixed_amount
        elif rule.commission_type == 'tiered':
            # Progressive tiered calculation
            total_commission = Decimal('0.00')
            remaining_amount = amount
            
            tiers = rule.tiers.all().order_by('min_amount')
            if not tiers.exists():
                # Fallback to rule's own rate if no tiers defined
                return (amount * rule.commission_rate / 100).quantize(Decimal('0.01'))
                
            for tier in tiers:
                if remaining_amount <= 0:
                    break
                    
                tier_min = tier.min_amount
                tier_max = tier.max_amount
                
                # Calculate how much of the amount falls into this tier
                if tier_max:
                    tier_size = tier_max - tier_min
                    amount_in_tier = min(remaining_amount, tier_size)
                else:
                    # Last tier (no max)
                    amount_in_tier = remaining_amount
                
                if amount_in_tier > 0:
                    tier_commission = (amount_in_tier * tier.commission_rate / 100) + tier.fixed_amount
                    total_commission += tier_commission
                    remaining_amount -= amount_in_tier
                    
            return total_commission.quantize(Decimal('0.01'))
            
        return Decimal('0.00')

    @classmethod
    @transaction.atomic
    def release_escrow_for_order(cls, order):
        """
        Sets the release date for escrow entries when an order is delivered.
        """
        from .models import Transaction, EscrowEntry
        from django.contrib.contenttypes.models import ContentType
        
        if not order.items.exists():
            return
            
        order_item_ct = ContentType.objects.get_for_model(order.items.first())
        
        # Find all pending escrow entries for this order's items
        escrow_entries = EscrowEntry.objects.filter(
            transaction__reference_content_type=order_item_ct,
            transaction__reference_id__in=order.items.values_list('id', flat=True),
            is_released=False
        )
        
        # Update release date to 3 days from NOW (Delivery date + return window)
        new_release_date = timezone.now() + timezone.timedelta(days=3)
        for entry in escrow_entries:
            entry.release_date = new_release_date
            entry.save()
            
        return escrow_entries

    @classmethod
    @transaction.atomic
    def trigger_delivery_settlement(cls, order):
        """
        Triggers financial settlement when an order is marked as delivered.
        Specifically handles COD payment recording and escrow release.
        """
        # 1. Record payment for any items that haven't been recorded yet
        # This acts as a fallback for online orders and a primary trigger for COD/Manual
        # For manual sales, we treat them as COD (vendor has the money)
        method = 'cod' if (order.payment_method == 'cash_on_delivery' or order.is_manual_sale) else 'online'
        cls.record_order_payment(order, payment_method=method)

        # 2. Update payment status for ALL delivered orders if not already completed
        # Reasoning: If an order is delivered, we consider the transaction cycle complete from a customer perspective.
        # For COD: The driver collected cash.
        # For Online: The payment was already collected (or authorized).
        # For Manual: The vendor collected payment.
        
        # Reload order to ensure we have the latest status from DB, especially if record_order_payment took time
        order.refresh_from_db()
        
        if order.payment_status != 'completed':
            order.payment_status = 'completed'
            # Use a specific list of fields to avoid race conditions or overwriting other changes
            order.save(update_fields=['payment_status', 'updated_at'] if hasattr(order, 'updated_at') else ['payment_status'])

        # 3. Handle Escrow Release Countdown (for online payments)
        cls.release_escrow_for_order(order)

    @classmethod
    @transaction.atomic
    def settle_cod_payment(cls, vendor, amount_to_settle, reference_obj=None, reference_number=None):
        """
        MasterAdmin confirms that vendor has handed over COD cash.
        """
        vendor_wallet = cls.get_or_create_wallet(vendor)
        platform_wallet = None
        try:
            platform_wallet = cls.get_platform_wallet()
        except ValueError:
            platform_wallet = None

        if vendor_wallet.liability_balance < amount_to_settle:
            raise ValueError("Settlement amount exceeds vendor liability.")

        # Record Transaction
        Transaction.objects.create(
            source_wallet=vendor_wallet,
            destination_wallet=platform_wallet,
            amount_base=amount_to_settle,
            amount_display=amount_to_settle,
            exchange_rate=Decimal('1.000000'),
            currency=vendor_wallet.currency,
            transaction_type='COD_SETTLEMENT',
            metadata={'reference_number': reference_number} if reference_number else {},
            **cls._reference_kwargs(reference_obj)
        )

        # Update Balances
        vendor_wallet.liability_balance -= amount_to_settle
        vendor_wallet.save()

    @classmethod
    @transaction.atomic
    def reverse_transaction(cls, transaction_id, reason="Refund"):
        """
        Reverses a specific transaction (Refund/Cancellation).
        """
        original_txn = Transaction.objects.select_for_update().get(id=transaction_id)
        
        if original_txn.status == 'reversed':
            return original_txn # Already reversed
            
        # 1. Create a Reversal Transaction (Negative Entry)
        reversal_txn = Transaction.objects.create(
            source_wallet=original_txn.destination_wallet,
            destination_wallet=original_txn.source_wallet,
            amount_base=original_txn.amount_base,
            amount_display=original_txn.amount_display,
            exchange_rate=original_txn.exchange_rate,
            currency=original_txn.currency,
            transaction_type='REFUND',
            reference_content_type=original_txn.reference_content_type,
            reference_id=original_txn.reference_id,
            metadata={'original_transaction_id': original_txn.id, 'reason': reason}
        )
        
        # 2. Update Balances
        if original_txn.destination_wallet:
            # If it was a payment to vendor, check if it's still in escrow
            wallet = original_txn.destination_wallet
            escrow_entry = EscrowEntry.objects.filter(transaction=original_txn, is_released=False).first()
            
            if escrow_entry:
                wallet.escrow_balance -= original_txn.amount_base
                # We don't delete the entry, we just mark it as released
                # For now, marking as released prevents it from being matured
                escrow_entry.is_released = True 
                escrow_entry.save()
            else:
                wallet.available_balance -= original_txn.amount_base
            
            wallet.save()
            
        if original_txn.source_wallet:
            wallet = original_txn.source_wallet
            wallet.available_balance += original_txn.amount_base
            wallet.save()
            
        # 3. Mark original as reversed
        original_txn.status = 'reversed'
        original_txn.save()
        return reversal_txn

    @staticmethod
    def _create_escrow_entry(wallet, transaction, amount, vendor):
        # Set a placeholder release date far in the future (e.g., 1 year)
        # It will be updated to (Delivery Date + 3 days) once order is delivered
        release_date = timezone.now() + timezone.timedelta(days=365)
        
        return EscrowEntry.objects.create(
            wallet=wallet,
            transaction=transaction,
            amount=amount,
            release_date=release_date
        )

    @classmethod
    @transaction.atomic
    def record_subscription_payment(cls, subscription_payment):
        """
        Records a subscription payment to platform revenue.
        """
        user = subscription_payment.subscription.user
        platform_wallet = cls.get_platform_wallet()
        
        # We don't necessarily need a user wallet for subscriptions unless they have a "Wallet Balance"
        # For now, we record it as direct Platform Revenue
        
        Transaction.objects.create(
            destination_wallet=platform_wallet,
            amount_base=subscription_payment.amount,
            amount_display=subscription_payment.amount,
            exchange_rate=Decimal('1.000000'),
            currency='USD',
            transaction_type='SUBSCRIPTION',
            metadata={'subscription_id': subscription_payment.subscription.id},
            **cls._reference_kwargs(subscription_payment)
        )
        
        platform_wallet.available_balance += subscription_payment.amount
        platform_wallet.save()

    @classmethod
    @transaction.atomic
    def release_matured_escrow_entries(cls, now=None):
        now = now or timezone.now()
        matured_entries = (
            EscrowEntry.objects.select_for_update()
            .filter(release_date__lte=now, is_released=False)
            .select_related('wallet', 'transaction')
        )

        count = 0
        for entry in matured_entries:
            try:
                cls._release_single_escrow_entry(entry)
                count += 1
            except Exception:
                logger.exception("Failed to release escrow entry %s", entry.id)
        return count

    @classmethod
    def _release_single_escrow_entry(cls, entry):
        entry.refresh_from_db()
        if entry.is_released:
            return False

        wallet = Wallet.objects.select_for_update().get(id=entry.wallet_id)
        amount = entry.amount

        wallet.escrow_balance -= amount
        wallet.available_balance += amount
        wallet.save(update_fields=['escrow_balance', 'available_balance', 'updated_at'])

        entry.is_released = True
        entry.save(update_fields=['is_released'])

        Transaction.objects.create(
            source_wallet=wallet,
            destination_wallet=wallet,
            amount_base=amount,
            amount_display=amount,
            exchange_rate=Decimal('1.000000'),
            currency=wallet.currency,
            transaction_type='ESCROW_RELEASE',
            metadata={'escrow_entry_id': entry.id, 'reason': 'Escrow Maturity Release'},
            reference_content_type=entry.transaction.reference_content_type,
            reference_id=entry.transaction.reference_id,
        )

        cls.log_action(
            action_type='ESCROW_RELEASED',
            user=None,
            wallet=wallet,
            amount=amount,
            details={'escrow_entry_id': entry.id, 'original_transaction': entry.transaction_id},
        )

        return True
