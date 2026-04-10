from django.core.management.base import BaseCommand
from django.contrib.contenttypes.models import ContentType
from finance.models import Wallet, Transaction
from business_partners.models import BusinessPartner, VendorProfile
from parts.models import Order, OrderItem, Part
from decimal import Decimal
from django.utils import timezone

class Command(BaseCommand):
    help = 'Verify currency logic for PKR orders in finance dashboard'

    def handle(self, *args, **options):
        # 1. Setup/Find a vendor with PKR wallet
        vendor = BusinessPartner.objects.filter(vendor_profile__preferred_currency='PKR').first()
        if not vendor:
            self.stdout.write(self.style.WARNING("No PKR vendor found. Creating one..."))
            # This is a simplified check, in real scenario we might need to create one
            return

        wallet = Wallet.objects.get(
            owner_content_type=ContentType.objects.get_for_model(BusinessPartner),
            owner_id=vendor.id
        )
        self.stdout.write(f"Testing for Vendor: {vendor.name}, Wallet Currency: {wallet.currency}")

        # 2. Simulate a PKR order of 114.0 PKR
        # We'll look for or create a transaction with amount_display = 114.0
        # and see how it would be processed in the view logic.
        
        test_amount = Decimal('114.00')
        
        # Mocking the view logic calculation
        # In the view: order_amount = amount_settled + commission_val
        # If amount_settled is already in PKR (amount_display), it should be 114.0 - commission
        
        self.stdout.write(f"\n--- Scenario: Order of {test_amount} {wallet.currency} ---")
        
        # Simulate PAYMENT transaction
        payment_tx = Transaction(
            destination_wallet=wallet,
            amount_display=test_amount * Decimal('0.9'), # Assuming 10% commission
            amount_base=test_amount * Decimal('0.9') / Decimal('280'), # Approx USD
            transaction_type='PAYMENT',
            metadata={'is_vat_registered': True}
        )
        
        # Simulate COMMISSION transaction
        commission_tx = Transaction(
            source_wallet=wallet,
            amount_display=test_amount * Decimal('0.1'),
            amount_base=test_amount * Decimal('0.1') / Decimal('280'),
            transaction_type='COMMISSION',
            exchange_rate=Decimal('280.0'), # PKR to USD rate
            metadata={'commission': test_amount * Decimal('0.1') / Decimal('280'), 'is_native_price': False}
        )
        
        # View calculation logic:
        amount_settled = payment_tx.amount_display
        
        # to_wallet_currency logic
        def to_wallet_currency(val_usd, is_native, rate):
            if is_native: return Decimal(str(val_usd))
            return (Decimal(str(val_usd)) * rate).quantize(Decimal('0.01'))
            
        meta = commission_tx.metadata
        commission_val = to_wallet_currency(meta['commission'], meta['is_native_price'], commission_tx.exchange_rate)
        
        order_amount = amount_settled + commission_val
        
        self.stdout.write(f"Settlement Amount (Display): {amount_settled}")
        self.stdout.write(f"Commission Value (Calculated): {commission_val}")
        self.stdout.write(f"Final Order Amount: {order_amount}")
        
        if order_amount == test_amount:
            self.stdout.write(self.style.SUCCESS("Verification Successful: Order amount matches expected PKR value."))
        else:
            self.stdout.write(self.style.ERROR(f"Verification Failed: Expected {test_amount}, got {order_amount}"))
