
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from .models import ReturnRequest, ReturnItem, ReturnLog
from finance.services import FinanceService
from decimal import Decimal

from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.conf import settings
from business_partners.utils import get_user_currency
from core.models import ExchangeRate, Currency

class ReturnService:
    @staticmethod
    def send_notification(rma, recipient_type='buyer', action='created'):
        """
        Sends email notification with currency conversion.
        recipient_type: 'buyer' or 'vendor'
        action: 'created', 'approved', 'rejected', 'completed'
        """
        try:
            if recipient_type == 'vendor':
                recipient = rma.vendor
                user = recipient.user if recipient.user else None # Vendor might have multiple users, simplify for now
                if not user:
                    # Try to find an admin for the vendor
                    # Simplified: just return if no user linked directly
                    return
                
                target_currency_code = get_user_currency(user)
                email = user.email
                
            else: # buyer
                recipient = rma.requested_by
                user = recipient
                target_currency_code = get_user_currency(user)
                email = user.email

            # Calculate Amount
            amount = rma.total_refund_amount
            source_currency = rma.currency # e.g. PKR
            
            converted_amount = amount
            if source_currency != target_currency_code:
                try:
                    # Convert source -> USD -> target
                    rate_to_usd = ExchangeRate.get_current_rate(source_currency, 'USD')
                    rate_from_usd = ExchangeRate.get_current_rate('USD', target_currency_code)
                    converted_amount = amount * Decimal(str(rate_to_usd)) * Decimal(str(rate_from_usd))
                except Exception:
                    pass # Fallback to original
            
            # Format Amount
            formatted_amount = f"{target_currency_code} {converted_amount:,.2f}"
            
            subject = f"Return Request {rma.rma_number} - {action.title()}"
            message = f"""
            Hello {user.get_full_name() or user.username},
            
            The return request {rma.rma_number} status is now: {action.upper()}.
            
            Refund Amount: {formatted_amount}
            
            Thank you,
            CarSyncro Team
            """
            
            send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [email],
                fail_silently=True
            )
        except Exception as e:
            print(f"Failed to send notification: {e}")

    @staticmethod
    @transaction.atomic
    def create_return_request(user, order, items_data, reason, vendor=None):
        """
        Creates a new Return Request (RMA) for an order.
        
        Args:
            user: The user requesting the return (Customer or Buyer).
            order: The source order object (Order or PurchaseOrder).
            items_data: List of dicts [{'item_id': int, 'quantity': int, 'condition': str, 'resolution': str}]
            reason: Main reason for return.
            vendor: The vendor receiving the return (optional, if not inferred from order).
        """
        
        # 1. Validate Order
        # Check if order is eligible for return (e.g. delivered status)
        # Assuming 'delivered' or 'completed' status is required.
        if hasattr(order, 'status') and order.status not in ['delivered', 'completed', 'shipped']:
             # Allow 'shipped' for early returns/refusals
             pass 
             # raise ValidationError("Order must be delivered to request a return.")

        # 2. Determine Vendor
        # If order has a vendor field, use it.
        # If order is a marketplace order with multiple vendors, this logic might need adjustment 
        # (e.g. split RMA per vendor).
        # For now, we assume the passed 'vendor' is correct or inferred.
        if not vendor:
            if hasattr(order, 'vendor'):
                vendor = order.vendor
            elif hasattr(order, 'items'):
                # Try to get vendor from first item
                first_item = order.items.first()
                if hasattr(first_item, 'part') and first_item.part.vendor:
                    vendor = first_item.part.vendor

        # 3. Create Return Request Header
        rma = ReturnRequest.objects.create(
            requested_by=user,
            vendor=vendor,
            content_type=ContentType.objects.get_for_model(order),
            object_id=order.id,
            reason=reason,
            status='requested',
            currency=getattr(order, 'currency', 'USD')
        )

        # 4. Create Return Items
        total_refund = Decimal('0.00')
        
        for item_data in items_data:
            item_id = item_data.get('item_id')
            quantity = item_data.get('quantity')
            
            # Get the original order item
            # We assume items_data passes the ID of the OrderItem/PurchaseOrderItem
            # We need to find the correct model.
            # Usually order.items.model gives the class.
            ItemModel = order.items.model
            try:
                original_item = ItemModel.objects.get(id=item_id)
            except ItemModel.DoesNotExist:
                raise ValidationError(f"Item {item_id} not found in order.")

            # Validate Quantity
            # Ideally check if already returned.
            # (Skipping deep validation for MVP, assuming frontend checks)
            
            # Calculate Refund Amount
            # Logic: (Unit Price * Quantity)
            # Check for tax?
            unit_price = getattr(original_item, 'unit_price', getattr(original_item, 'price', 0))
            item_refund = Decimal(unit_price) * Decimal(quantity)
            total_refund += item_refund

            ReturnItem.objects.create(
                return_request=rma,
                content_type=ContentType.objects.get_for_model(original_item),
                object_id=original_item.id,
                quantity=quantity,
                refund_amount=item_refund,
                condition=item_data.get('condition', 'new'),
                resolution=item_data.get('resolution', 'refund')
            )

        rma.total_refund_amount = total_refund
        rma.save()

        # Log
        ReturnLog.objects.create(
            return_request=rma,
            action='created',
            user=user,
            notes=f"RMA Created with {len(items_data)} items."
        )
        
        # Notify Vendor
        ReturnService.send_notification(rma, recipient_type='vendor', action='created')

        return rma

    @staticmethod
    @transaction.atomic
    def process_inspection(user, return_request, inspection_results):
        """
        Updates items after physical inspection at warehouse.
        
        Args:
            inspection_results: List of dicts [{'return_item_id': int, 'is_restockable': bool, 'notes': str}]
        """
        for result in inspection_results:
            try:
                ritem = ReturnItem.objects.get(id=result['return_item_id'], return_request=return_request)
                ritem.is_restockable = result.get('is_restockable', False)
                ritem.inspection_notes = result.get('notes', '')
                
                # If restockable, maybe update condition to 'new' or keep as inspected?
                # We trust the inspector's flag.
                ritem.save()
            except ReturnItem.DoesNotExist:
                continue
        
        return_request.status = 'inspected'
        return_request.save()
        
        ReturnLog.objects.create(
            return_request=return_request,
            action='inspected',
            user=user,
            notes="Items inspected."
        )

    @staticmethod
    @transaction.atomic
    def complete_return(user, return_request):
        """
        Finalizes the return:
        1. Restocks inventory if applicable.
        2. Triggers financial refund.
        3. Marks as completed.
        """
        if return_request.status == 'completed':
            return

        # 1. Inventory Restock (Vendor/Seller Side)
        for ritem in return_request.items.all():
            if ritem.is_restockable:
                # Get the original item's Part
                # The original item is an OrderItem, which links to a Part
                original_item = ritem.order_item
                
                # Check if it's a Part object or just a description
                if hasattr(original_item, 'part') and original_item.part:
                    part = original_item.part
                    part.quantity += ritem.quantity
                    part.save()
                    
                    # Log Restock?
        
        # 1b. Buyer Inventory Deduction (Inventory OUT for B2B)
        # If the return is from a BusinessPartner (Buyer), we must deduct the items from their inventory.
        # This logic assumes the buyer has added the item to their inventory previously.
        buyer = None
        if hasattr(return_request.order, 'buyer') and return_request.order.buyer:
             buyer = return_request.order.buyer
        elif hasattr(return_request.order, 'customer') and hasattr(return_request.order.customer, 'business_partners'):
             # Fallback: check if customer is a vendor/business partner
             # This handles "Platform Order" where customer is a User but might be a Vendor
             user_bps = return_request.order.customer.business_partners.all()
             if user_bps.exists():
                 buyer = user_bps.first()

        if buyer:
            from parts.models import Part  # Import locally
            
            for ritem in return_request.items.all():
                # Get the part info from the returned item
                original_item = ritem.order_item
                part_number = None
                
                # Try to get part number from the linked part
                if hasattr(original_item, 'part') and original_item.part:
                    part_number = original_item.part.parts_number
                # Or from manual field
                elif hasattr(original_item, 'part_number') and original_item.part_number:
                    part_number = original_item.part_number

                if part_number:
                    # Find this part in the Buyer's inventory
                    # Logic: Buyer bought Part A, added it to their inventory as Part B (with same part_number?)
                    # If they are just returning it, we assume they decrement their stock.
                    buyer_parts = Part.objects.filter(
                        vendor=buyer, 
                        parts_number=part_number
                    )
                    
                    for buyer_part in buyer_parts:
                        if buyer_part.quantity >= ritem.quantity:
                            buyer_part.quantity -= ritem.quantity
                            buyer_part.save()
                            break # Deducted from first match
                        else:
                            # Partial deduction? Or just set to 0?
                            # If they have multiple batches, maybe deduct across?
                            # For simplicity, deduct what we can
                            ritem.quantity -= buyer_part.quantity
                            buyer_part.quantity = 0
                            buyer_part.save()
                            if ritem.quantity <= 0:
                                break
        
        # 2. Financial Settlement
        # Only if resolution is Refund (which is default)
        if return_request.total_refund_amount > 0:
            from finance.services import FinanceService
            FinanceService.process_refund(return_request)
            
        # 3. Update Status
        return_request.status = 'completed'
        return_request.completed_at = timezone.now()
        return_request.save()
        
        ReturnLog.objects.create(
            return_request=return_request,
            action='completed',
            user=user,
            notes="Return completed, inventory updated, refund processed."
        )

        # Notify Buyer
        ReturnService.send_notification(return_request, recipient_type='buyer', action='completed')
        
        # Notify Vendor (Confirmation)
        ReturnService.send_notification(return_request, recipient_type='vendor', action='completed')
