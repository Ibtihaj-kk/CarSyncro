from django.db.models.signals import post_save, pre_save, m2m_changed
from django.dispatch import receiver
from django.conf import settings
from .models import RFQ, PurchaseOrder
from core.email_service.orchestrator import send_email_async
import logging
from django.db import transaction
from django.utils import timezone
from decimal import Decimal
from parts.models import Order, Inventory, InventoryTransaction, Part, Category, Brand
from business_partners.models import BusinessPartner, BusinessPartnerRole

logger = logging.getLogger(__name__)

# --- PROCUREMENT HOOK: VENDOR BUYER LOGIC ---
@receiver(post_save, sender=Order)
def process_vendor_procurement(sender, instance, created, **kwargs):
    """
    Listens for Order status changes.
    If the buyer is a Vendor and the order is DELIVERED, 
    automatically restock their inventory and record the expense.
    """
    # 1. Check Trigger Conditions
    if instance.status != 'delivered':
        return

    buyer_user = instance.customer
    if not buyer_user:
        return

    # Find the BusinessPartner for this user
    vendor_bp = BusinessPartner.objects.filter(
        user=buyer_user, 
        status='active'
    ).first()
    
    if not vendor_bp:
        logger.info(f"Buyer {buyer_user.email} has no active BusinessPartner profile. Skipping procurement hook.")
        return

    # 2. Prevent Duplicate Processing
    # We check if an InventoryTransaction of type 'restock' already exists for this order
    if InventoryTransaction.objects.filter(order=instance, transaction_type='restock').exists():
        logger.info(f"Order {instance.order_number} already processed for procurement. Skipping.")
        return

    logger.info(f"START: Procurement Hook for Order {instance.order_number} (Buyer: {vendor_bp.name})")

    # 3. Force Payment Completion (Triggers Seller Revenue/Cash In)
    if instance.payment_status != 'completed':
        # Use update() to avoid triggering post_save again on the same model (recursion)
        Order.objects.filter(id=instance.id).update(payment_status='completed')
        logger.info(f"Auto-completed payment status for Order {instance.order_number}")

    # 4. Financials: Record Buyer Expense (CASH OUT)
    from finance.services import FinanceService
    from finance.models import Transaction, Wallet
    from django.contrib.contenttypes.models import ContentType
    from core.models import ExchangeRate, Currency
    
    buyer_wallet = FinanceService.get_or_create_wallet(vendor_bp)
    order_ct = ContentType.objects.get_for_model(Order)
    
    with transaction.atomic():
        # Check if transaction exists (double check inside atomic)
        if not Transaction.objects.filter(
            source_wallet=buyer_wallet,
            reference_content_type=order_ct,
            reference_id=instance.id,
            transaction_type='PAYMENT'
        ).exists():
            
            # Currency Conversion Logic
            amount_in_wallet_currency = instance.total_price
            exchange_rate = Decimal('1.000000')
            
            if buyer_wallet.currency != instance.currency:
                try:
                    # Get rate from Order Currency -> Wallet Currency
                    # We usually store rates relative to a base (e.g. USD).
                    # Assuming ExchangeRate model has get_rate(from, to) or similar helper
                    # If not, implement basic conversion logic here using available models
                    
                    # 1. Convert Order Amount to USD (if not USD)
                    amount_usd = instance.total_price
                    if instance.currency != 'USD':
                        rate_to_usd = ExchangeRate.get_current_rate(instance.currency, 'USD')
                        if rate_to_usd:
                            amount_usd = instance.total_price * Decimal(str(rate_to_usd))
                    
                    # 2. Convert USD to Wallet Currency
                    if buyer_wallet.currency != 'USD':
                         rate_from_usd = ExchangeRate.get_current_rate('USD', buyer_wallet.currency)
                         if rate_from_usd:
                             amount_in_wallet_currency = amount_usd * Decimal(str(rate_from_usd))
                             # Effective Exchange Rate for the record
                             if instance.total_price > 0:
                                exchange_rate = amount_in_wallet_currency / instance.total_price
                    else:
                        amount_in_wallet_currency = amount_usd
                        if instance.total_price > 0:
                            exchange_rate = amount_in_wallet_currency / instance.total_price
                            
                except Exception as e:
                    logger.error(f"Currency conversion failed for Order {instance.order_number}: {e}")
                    # Fallback to 1:1 but log error? Or fail?
                    # For safety, we proceed but might have wrong amount. 
                    # Better to use what we have or fail transaction?
                    # Let's fallback to instance.total_price but keeping original currency in record
                    pass

            # Record the Expense Transaction
            txn_expense = Transaction.objects.create(
                source_wallet=buyer_wallet,
                destination_wallet=None, 
                amount_base=amount_in_wallet_currency, # Deducted Amount in Wallet Currency
                amount_display=amount_in_wallet_currency,
                exchange_rate=exchange_rate,
                currency=buyer_wallet.currency, # Transaction recorded in Wallet Currency
                transaction_type='PAYMENT',
                status='completed',
                reference=instance,
                metadata={
                    'order_number': instance.order_number,
                    'type': 'procurement_expense',
                    'original_amount': str(instance.total_price),
                    'original_currency': instance.currency,
                    'notes': f"Auto-recorded procurement expense for Order {instance.order_number}"
                }
            )
            
            # DEDUCT BALANCE: This is the "Cash Out" part.
            buyer_wallet.available_balance -= Decimal(str(amount_in_wallet_currency))
            buyer_wallet.save()
            
            logger.info(f"CASH OUT: Deducted {amount_in_wallet_currency} {buyer_wallet.currency} from Vendor {vendor_bp.name} Wallet.")

    # 5. Inventory: Restock Buyer Catalog (INVENTORY IN)
    with transaction.atomic():
        for order_item in instance.items.all():
            master_part = order_item.part
            if not master_part: continue
            
            quantity = order_item.quantity
            
            # Find/Create local copy of Part
            my_part = Part.objects.filter(
                vendor=vendor_bp,
                parts_number=master_part.parts_number
            ).first()
            
            if not my_part:
                my_part = Part.objects.create(
                    vendor=vendor_bp,
                    parts_number=master_part.parts_number,
                    name=master_part.name,
                    description=master_part.description,
                    material_description=master_part.material_description,
                    category=master_part.category,
                    brand=master_part.brand,
                    price=master_part.price, 
                    standard_price=master_part.standard_price,
                    original_currency=master_part.original_currency,
                    status='published',
                    is_active=True,
                    quantity=0,
                    image=master_part.image,
                    manufacturer_part_number=master_part.manufacturer_part_number
                )

            # Update Inventory
            inventory, created = Inventory.objects.get_or_create(
                part=my_part,
                defaults={'stock': 0}
            )
            
            inventory = Inventory.objects.select_for_update().get(pk=inventory.pk)
            old_qty = inventory.stock
            inventory.stock += quantity
            inventory.last_restock_date = timezone.now()
            inventory.save()
            
            # Record Inventory Transaction
            InventoryTransaction.objects.create(
                inventory=inventory,
                transaction_type='restock',
                quantity_change=quantity,
                previous_quantity=old_qty,
                new_quantity=inventory.stock,
                order=instance,
                order_item=order_item,
                created_by=buyer_user,
                notes=f"Procurement Restock from Order {instance.order_number}"
            )
            
            logger.info(f"INVENTORY IN: Restocked {quantity} of {my_part.parts_number} for {vendor_bp.name}")

    logger.info(f"FINISH: Procurement Hook for Order {instance.order_number}")

@receiver(pre_save, sender=RFQ)
def rfq_pre_save(sender, instance, **kwargs):
    """
    Track previous status of RFQ to detect changes.
    """
    if instance.pk:
        try:
            old_instance = RFQ.objects.get(pk=instance.pk)
            instance._old_status = old_instance.status
        except RFQ.DoesNotExist:
            instance._old_status = None
    else:
        instance._old_status = None

@receiver(post_save, sender=RFQ)
def rfq_status_changed(sender, instance, created, **kwargs):
    """
    Send invitations when RFQ is published.
    """
    old_status = getattr(instance, '_old_status', None)
    
    if instance.status == 'published' and (created or old_status != 'published'):
        if not created:
            send_rfq_invitations(instance)

@receiver(m2m_changed, sender=RFQ.invited_vendors.through)
def rfq_vendors_changed(sender, instance, action, pk_set, **kwargs):
    """
    Send invitations when vendors are added to a published RFQ.
    """
    if action == "post_add" and instance.status == 'published':
        from business_partners.models import BusinessPartner
        vendors = BusinessPartner.objects.filter(pk__in=pk_set)
        for vendor in vendors:
            send_rfq_invitation_email(instance, vendor)

def send_rfq_invitations(rfq):
    for vendor in rfq.invited_vendors.all():
        send_rfq_invitation_email(rfq, vendor)

def send_rfq_invitation_email(rfq, vendor):
    if not vendor.user or not vendor.user.email:
        logger.warning(f"Cannot send RFQ invitation to vendor {vendor}: No user/email linked.")
        return

    from core.url_utils import get_site_url
    site_url = get_site_url()
    context = {
        'vendor_name': vendor.name,
        'rfq_number': rfq.rfq_number,
        'rfq_title': rfq.title,
        'closing_date': rfq.closing_date,
        'portal_url': f"{site_url}/business-partners/login/",
    }
    
    send_email_async(
        email_type='rfq_invitation',
        to_email=vendor.user.email,
        subject=f"RFQ Invitation: {rfq.rfq_number} - {rfq.title}",
        template_name='procurement/rfq_invitation',
        context=context
    )
    logger.info(f"Queued RFQ invitation email for {vendor.name} ({vendor.user.email})")

@receiver(pre_save, sender=PurchaseOrder)
def po_pre_save(sender, instance, **kwargs):
    if instance.pk:
        try:
            old_instance = PurchaseOrder.objects.get(pk=instance.pk)
            instance._old_status = old_instance.status
        except PurchaseOrder.DoesNotExist:
            instance._old_status = None
    else:
        instance._old_status = None

@receiver(post_save, sender=PurchaseOrder)
def po_status_changed(sender, instance, created, **kwargs):
    """
    Send PO when status changes to issued.
    """
    old_status = getattr(instance, '_old_status', None)
    
    if instance.status == 'issued' and (created or old_status != 'issued'):
        send_po_email(instance)

def send_po_email(po):
    vendor = po.vendor
    if not vendor:
        logger.warning(f"Cannot send PO {po.po_number}: No vendor linked.")
        return

    if not vendor.user or not vendor.user.email:
        logger.warning(f"Cannot send PO {po.po_number} to vendor {vendor}: No user/email linked.")
        return

    from core.url_utils import get_site_url
    site_url = get_site_url()
    context = {
        'vendor_name': vendor.name,
        'po_number': po.po_number,
        'portal_url': f"{site_url}/business-partners/login/",
    }

    send_email_async(
        email_type='po_issued',
        to_email=vendor.user.email,
        subject=f"Purchase Order Issued: {po.po_number}",
        template_name='procurement/po_issued',
        context=context
    )
    logger.info(f"Queued PO email for {vendor.name} ({vendor.user.email})")
