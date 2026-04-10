"""
Vendor Order Management Views
Handles vendor-specific order processing, order management, and order-related functionality
for business partners (vendors).
"""
import logging
import traceback
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib import messages
from django.views.decorators.http import require_http_methods, require_POST
from django.views.generic import ListView, DetailView, UpdateView
from django.urls import reverse_lazy
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseBadRequest, JsonResponse, HttpResponseServerError, Http404
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Count, Sum, F, Prefetch, Case, When, Value, Avg, Subquery, OuterRef, DecimalField
from django.db import transaction
from django.utils.decorators import method_decorator
from django.core.paginator import Paginator
from django.utils import timezone
from datetime import timedelta, datetime
from decimal import Decimal
import json

from django.contrib.auth import get_user_model
User = get_user_model()

from parts.models import Order, OrderItem, OrderStatusHistory, OrderShipping, OrderDiscount, VendorOrderItemStatus, Part
from procurement.models import PurchaseOrder
from .models import BusinessPartner, VendorProfile
from .decorators import vendor_required
from vendor_employees.utils import get_vendor_context
from vendor_employees.permissions import VendorPermissionRequiredMixin, vendor_permission_required
from .forms import ManualSaleForm, OrderItemFormSet


class VendorOrderListView(VendorPermissionRequiredMixin, ListView):
    """Vendor-specific view to list orders containing their parts."""
    model = Order
    template_name = 'vendors/orders.html'
    context_object_name = 'orders'
    paginate_by = 20
    vendor_permission_code = 'sales.orders'
    vendor_permission_action = 'view'
    
    def get_queryset(self):
        """Return orders that contain parts from the current vendor."""
        user = self.request.user
        vendor_partner = get_vendor_context(user)
        
        if not vendor_partner:
            return []
        
        # Base filters for Orders
        from vendor_employees.utils import apply_location_filter
        qs = Order.objects.filter(items__part__vendor=vendor_partner).exclude(status='created')
        qs = apply_location_filter(user, qs, part_field_prefix='items__part').distinct()

        # Check for Logistics role restriction
        from vendor_employees.models import VendorEmployee
        employee = VendorEmployee.objects.filter(user=user, vendor=vendor_partner, is_active=True).select_related('role').first()
        is_logistics = employee and employee.role and employee.role.name == 'Logistics'
        
        if is_logistics:
            qs = qs.filter(is_manual_sale=False)

        # Base filters for Purchase Orders
        po_qs = PurchaseOrder.objects.filter(vendor=vendor_partner)
        # Note: apply_location_filter logic for POs? 
        # POs are usually vendor-wide, but items might be location specific if inventory is location aware.
        # For now, we assume POs are visible to all unless restricted.
        # If is_logistics, maybe they should see POs too? Assuming yes.

        # Apply status filter
        status = self.request.GET.get('status')
        if status:
            qs = qs.filter(status=status)
            
            # Map statuses for POs
            if status == 'confirmed':
                po_qs = po_qs.filter(status__in=['issued', 'acknowledged'])
            elif status == 'shipped':
                po_qs = po_qs.filter(status='partially_received')
            elif status == 'delivered':
                po_qs = po_qs.filter(status='completed')
            elif status == 'cancelled':
                po_qs = po_qs.filter(status='cancelled')
            else:
                po_qs = po_qs.filter(status=status)

        # Apply search filter
        search = self.request.GET.get('search')
        if search:
            qs = qs.filter(
                Q(order_number__icontains=search) |
                Q(customer__first_name__icontains=search) |
                Q(customer__last_name__icontains=search) |
                Q(customer__email__icontains=search) |
                Q(guest_name__icontains=search) |
                Q(guest_email__icontains=search)
            )
            
            po_qs = po_qs.filter(
                Q(po_number__icontains=search) |
                Q(buyer__name__icontains=search) |
                Q(buyer__email__icontains=search)
            )
        
        # Fetch Orders
        orders = list(qs.select_related(
            'customer', 'shipping_info'
        ).prefetch_related(
            'items__part',
            'items__part__brand',
            'items__part__category',
            'status_history'
        ).order_by('-created_at'))
        
        # Fetch POs
        pos = list(po_qs.select_related('buyer', 'buyer__user').prefetch_related('items__part', 'buyer__contacts').order_by('-created_at'))
        
        # Normalize POs to match Order interface
        for po in pos:
            po.order_number = po.po_number
            po.sales_channel = 'Procurement'
            po.customer_name = po.buyer.name if po.buyer else "Unknown Buyer"
            
            # Safe email extraction
            email = ""
            if po.buyer:
                if po.buyer.user and po.buyer.user.email:
                    email = po.buyer.user.email
                else:
                    # Find email in prefetched contacts
                    # Note: We can iterate over all contacts since we prefetched them
                    all_contacts = list(po.buyer.contacts.all())
                    email_contacts = [c for c in all_contacts if c.contact_type == 'email']
                    
                    # Prioritize primary contact
                    primary_contact = next((c for c in email_contacts if c.is_primary), None)
                    if primary_contact:
                        email = primary_contact.value
                    elif email_contacts:
                        email = email_contacts[0].value
            
            po.customer_email = email
            
            po.dashboard_vendor_total = po.total_amount
            po.is_manual_sale = False
            po.payment_method = 'bank_transfer' # Default/Placeholder
            
            # Map status for display consistency if needed, but get_status_display works.
            # Map payment status
            po.payment_status = 'completed' if po.status == 'completed' else 'pending'
            
        # Combine and sort
        combined = orders + pos
        combined.sort(key=lambda x: x.created_at, reverse=True)
        
        return combined
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'My Orders'
        
        # Get vendor context
        vendor_partner = get_vendor_context(self.request.user)
        if vendor_partner:
            context['business_partner'] = vendor_partner
            context['vendor_profile'] = getattr(vendor_partner, 'vendor_profile', None)
            
            # Base queryset for stats
            from vendor_employees.utils import apply_location_filter
            base_qs = Order.objects.filter(items__part__vendor=vendor_partner).exclude(status='created')
            base_qs = apply_location_filter(self.request.user, base_qs, part_field_prefix='items__part').distinct()
            
            # Check for Logistics role restriction
            from vendor_employees.models import VendorEmployee
            employee = VendorEmployee.objects.filter(user=self.request.user, vendor=vendor_partner, is_active=True).select_related('role').first()
            is_logistics = employee and employee.role and employee.role.name == 'Logistics'

            if is_logistics:
                base_qs = base_qs.filter(is_manual_sale=False)

            context['total_orders'] = base_qs.count()
            
            # Variables for revenue calculation and other uses
            # (employee_locations no longer needed here as we use apply_location_filter)
            
            # Status counts for dashboard cards and tabs
            context['status_counts'] = {
                'pending': base_qs.filter(status='pending').count(),
                'processing': base_qs.filter(status='processing').count(),
                'completed': base_qs.filter(status='delivered').count(),
            }
            
            # Individual counts
            context['pending_orders'] = base_qs.filter(status='pending').count()
            context['confirmed_orders'] = base_qs.filter(status='confirmed').count()
            context['processing_orders'] = base_qs.filter(status='processing').count()
            context['shipped_orders'] = base_qs.filter(status='shipped').count()
            context['delivered_orders'] = base_qs.filter(status='delivered').count()
            context['cancelled_orders'] = base_qs.filter(status='cancelled').count()
            
            # Revenue statistics (Vendor Specific)
            revenue_qs = OrderItem.objects.filter(
                part__vendor=vendor_partner,
                order__status__in=['delivered', 'shipped']
            )
            
            # Location-based filtering for vendor employees
            revenue_qs = apply_location_filter(self.request.user, revenue_qs, part_field_prefix='part')
            
            if is_logistics:
                revenue_qs = revenue_qs.filter(order__is_manual_sale=False)

            context['total_revenue'] = revenue_qs.aggregate(
                total=Sum(F('quantity') * F('price'))
            )['total'] or 0
            
            # Recent activity
            context['recent_orders'] = base_qs.order_by('-created_at')[:5]
            
            # Status filter from URL
            status_filter = self.request.GET.get('status')
            if status_filter:
                context['status_filter'] = status_filter
            
            # Filter parameters for form persistence
            context['search_query'] = self.request.GET.get('search', '')
            context['date_from'] = self.request.GET.get('date_from', '')
            context['date_to'] = self.request.GET.get('date_to', '')
            context['min_amount'] = self.request.GET.get('min_amount', '')
            context['max_amount'] = self.request.GET.get('max_amount', '')
            
            orders_page = context.get('orders')
            if orders_page:
                try:
                    from core.pricing import to_decimal, calculate_item_total, convert_currency
                    
                    for order in orders_page:
                        # Skip Procurement orders as they are pre-calculated
                        if getattr(order, 'sales_channel', '') == 'Procurement':
                            continue
                            
                        try:
                            vendor_total_usd = to_decimal(0.00)
                            
                            # Calculate only for this vendor's items
                            vendor_items = order.items.filter(part__vendor=vendor_partner)
                            
                            # Filter by location for vendor employees
                            from vendor_employees.utils import apply_location_filter
                            vendor_items = apply_location_filter(self.request.user, vendor_items, part_field_prefix='part')
                            
                            for item in vendor_items:
                                # Safe check for part/vendor existence
                                if not item.part_id:
                                    continue
                                    
                                # Use LOCKED prices directly from OrderItem
                                # OrderItem.price is always stored in USD base currency

                                unit_price_usd = to_decimal(item.price)
                                
                                line_total = calculate_item_total(unit_price_usd, item.quantity)
                                
                                # Add tax if applicable (use stored tax amount)
                                tax_amount = to_decimal(item.tax_amount) if item.tax_amount is not None else to_decimal(0.00)
                                
                                vendor_total_usd += line_total + tax_amount

                            order.dashboard_vendor_total = vendor_total_usd
                        except Exception as e:
                            print(f"Error calculating total for order {order.id}: {e}")
                            order.calculated_dashboard_vendor_total = to_decimal(0.00)
                except Exception as e:
                    print(f"Critical error in order processing: {e}")
        
        return context


class VendorOrderDetailView(VendorPermissionRequiredMixin, DetailView):
    """Detailed view of an order for vendors (only shows their parts)."""
    model = Order
    template_name = 'vendors/order_details.html'
    context_object_name = 'order'
    vendor_permission_code = 'sales.orders'
    vendor_permission_action = 'view'
    
    def get_object(self):
        """Get order and verify vendor has parts in this order."""
        # Use select_related to reduce initial DB hits
        queryset = super().get_queryset().select_related('customer')
        
        try:
            order = queryset.get(pk=self.kwargs.get('pk'))
        except self.model.DoesNotExist:
            raise Http404("Order not found")
        
        # Hide draft/created orders from vendors
        if order.status == 'created':
            raise Http404("Order not found")
            
        user = self.request.user
        vendor_partner = get_vendor_context(user)
        
        if not vendor_partner:
            raise PermissionDenied("You don't have vendor access.")
        
        # Check if this order contains parts from this vendor
        # We check existence efficiently
        from vendor_employees.utils import apply_location_filter
        item_qs = order.items.filter(part__vendor=vendor_partner)
        item_qs = apply_location_filter(user, item_qs, part_field_prefix='part')
        
        if not item_qs.exists():
            raise PermissionDenied("This order doesn't contain any of your parts for your assigned locations.")
        
        # Check for Logistics role restriction
        from vendor_employees.models import VendorEmployee
        employee = VendorEmployee.objects.filter(user=user, vendor=vendor_partner, is_active=True).select_related('role').first()
        if employee and employee.role and employee.role.name == 'Logistics':
            if order.is_manual_sale:
                raise PermissionDenied("Logistics role cannot access Retail Orders.")

        return order
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = f'Order #{self.object.order_number}'
        
        vendor_partner = get_vendor_context(self.request.user)
        
        # Prefetch specifically the status for THIS vendor to avoid fetching other vendors' statuses
        status_prefetch = Prefetch(
            'vendor_statuses',
            queryset=VendorOrderItemStatus.objects.filter(vendor=vendor_partner),
            to_attr='current_vendor_status' # Store in a specific attribute
        )

        # Get vendor's items with optimized queries
        from vendor_employees.utils import apply_location_filter
        vendor_items = self.object.items.filter(part__vendor=vendor_partner)
        vendor_items = apply_location_filter(self.request.user, vendor_items, part_field_prefix='part')
        
        vendor_items = vendor_items.select_related(
            'part', 'part__brand', 'part__category'
        ).prefetch_related(
            status_prefetch
        )
        
        enhanced_vendor_items = []
        vendor_statuses_list = []

        for item in vendor_items:
            # PERFORMANCE FIX: Use the prefetched list (to_attr) instead of .filter()
            # which would hit the DB again for every item.
            vendor_status_obj = item.current_vendor_status[0] if item.current_vendor_status else None
            
            current_status = vendor_status_obj.status if vendor_status_obj else self.object.status
            # Fallback for display if no vendor specific status exists
            status_display = vendor_status_obj.get_status_display() if vendor_status_obj else self.object.get_status_display()

            try:
                from core.models import ExchangeRate
                from core.pricing import to_decimal, quantize_price, calculate_item_total
                from decimal import Decimal as D
            except Exception:
                ExchangeRate = None
                D = Decimal
                def to_decimal(x): return D(str(x)) if x is not None else D('0.00')

            # Use stored price directly for consistency
            unit_price_usd = to_decimal(item.price)

            line_subtotal_usd = calculate_item_total(unit_price_usd, item.quantity)
            item_tax = getattr(item, 'tax_amount', None)
            if item_tax is None:
                item_tax = Decimal('0.00')
            item_tax = to_decimal(item_tax)
            
            # Fallback: If item.tax_amount is 0 but order has tax settings, recalculate it dynamically for display
            # This handles existing orders where items weren't updated with tax_amount yet
            if item_tax == 0 and (self.object.tax_rate > 0 or self.object.tax_amount > 0):
                 if self.object.tax_type == 'percent':
                     item_tax = line_subtotal_usd * (self.object.tax_rate / 100)
                 elif self.object.tax_type == 'fixed' and self.object.total_price > 0:
                     # Approximate distribution for display
                     ratio = line_subtotal_usd / (self.object.total_price - self.object.tax_amount + self.object.discount_amount) if (self.object.total_price - self.object.tax_amount + self.object.discount_amount) > 0 else 0
                     item_tax = self.object.tax_amount * ratio # This is an approximation
                     # Better approach: If total_price is stored, use ratio of item price to subtotal
                     # But we don't have easy access to total subtotal here inside the loop without pre-calculation
                     # So we will rely on tax_rate calculation below to fix the display ratio
            
            # Calculate effective tax rate ratio for currency conversion and display fallback
            tax_rate = (item_tax / line_subtotal_usd).quantize(Decimal('0.0001')) if line_subtotal_usd else Decimal('0.0000')

            if self.object.tax_type == 'fixed':
                tax_rate_display = 'Fixed'
            elif self.object.tax_type == 'percent' and self.object.tax_rate > 0:
                tax_rate_display = f"{self.object.tax_rate}%"
            else:
                tax_classification = getattr(item.part, 'tax_classification_material', None)
                if tax_classification == 'VAT_5':
                    tax_rate_display = '5%'
                elif tax_classification == 'ZERO':
                    tax_rate_display = '0% (Zero Rated)'
                elif tax_classification == 'EXEMPT':
                    tax_rate_display = 'Exempt'
                else:
                    tax_rate_display = f"{(tax_rate * Decimal('100')).quantize(Decimal('0.01'))}%"
            
            item_total_with_tax = line_subtotal_usd + item_tax
            
            # Get vendor currency amounts using locked exchange rates
            vendor_currency_amount = None
            vendor_currency_code = None
            vendor_currency_total = None
            vendor_currency_tax = None
            vendor_currency_grand_total = None
            
            if hasattr(item, 'vendor_currency_amount') and item.vendor_currency_amount:
                vendor_currency_amount = item.vendor_currency_amount
                vendor_currency_code = item.original_currency_code if hasattr(item, 'original_currency_code') else 'USD'
                vendor_currency_total = item.quantity * vendor_currency_amount
                vendor_currency_tax = vendor_currency_total * tax_rate
                vendor_currency_grand_total = vendor_currency_total + vendor_currency_tax
            else:
                vendor_currency_code = (getattr(item.part, 'original_currency', None) or getattr(item, 'original_currency_code', None) or 'USD').upper()
                vendor_currency_amount = item.part.standard_price
                vendor_currency_total = item.quantity * vendor_currency_amount
                vendor_currency_tax = vendor_currency_total * tax_rate
                vendor_currency_grand_total = vendor_currency_total + vendor_currency_tax

            item_data = {
                'item': item,
                'vendor_status': vendor_status_obj,
                'current_status': current_status,
                'status_display': status_display,
                'tracking_number': vendor_status_obj.tracking_number if vendor_status_obj else None,
                'status_updated_at': vendor_status_obj.updated_at if vendor_status_obj else None,
                'unit_price_usd': unit_price_usd,
                'line_subtotal_usd': line_subtotal_usd,
                'tax_rate': tax_rate,
                'tax_rate_display': tax_rate_display,
                'tax_amount': item_tax,
                'total_with_tax': item_total_with_tax,
                'vendor_currency_amount': vendor_currency_amount,
                'vendor_currency_code': vendor_currency_code,
                'vendor_currency_total': vendor_currency_total,
                'vendor_currency_tax': vendor_currency_tax,
                'vendor_currency_grand_total': vendor_currency_grand_total
            }
            enhanced_vendor_items.append(item_data)
            vendor_statuses_list.append(current_status)
        
        # Calculate vendor's overall status
        vendor_overall_status = 'pending'
        vendor_overall_status_display = 'Pending'
        vendor_next_action = 'confirm'

        if vendor_statuses_list:
            if all(s == 'delivered' for s in vendor_statuses_list):
                vendor_overall_status = 'delivered'
                vendor_overall_status_display = 'Delivered'
                vendor_next_action = None
            elif all(s == 'cancelled' for s in vendor_statuses_list):
                vendor_overall_status = 'cancelled'
                vendor_overall_status_display = 'Cancelled'
                vendor_next_action = None
            elif 'shipped' in vendor_statuses_list:
                vendor_overall_status = 'shipped'
                vendor_overall_status_display = 'Shipped'
                vendor_next_action = 'deliver'
            elif 'processing' in vendor_statuses_list:
                vendor_overall_status = 'processing'
                vendor_overall_status_display = 'Processing'
                vendor_next_action = 'ship'
            elif 'confirmed' in vendor_statuses_list:
                vendor_overall_status = 'confirmed'
                vendor_overall_status_display = 'Confirmed'
                vendor_next_action = 'process'
            elif all(s == 'pending' for s in vendor_statuses_list):
                vendor_overall_status = 'pending'
                vendor_overall_status_display = 'Pending'
                vendor_next_action = 'confirm'
            else:
                # Mixed/Fallthrough state
                vendor_overall_status = 'pending'
                vendor_overall_status_display = 'Pending'
        
        context['enhanced_vendor_items'] = enhanced_vendor_items
        # context['vendor_items'] = vendor_items # Removed redundant queryset to prevent confusion in template
        context['vendor_overall_status'] = vendor_overall_status
        context['vendor_overall_status_display'] = vendor_overall_status_display
        context['vendor_next_action'] = vendor_next_action
        
        # Calculate Total Price (Quantity * Price) and Tax
        vendor_items_total = Decimal('0.00')
        vendor_tax_total = Decimal('0.00')
        
        for item_data in enhanced_vendor_items:
            vendor_items_total += item_data.get('line_subtotal_usd') or Decimal('0.00')
            vendor_tax_total += item_data['tax_amount']
            
        context['vendor_items_total'] = vendor_items_total
        context['vendor_tax_total'] = vendor_tax_total
        
        # Calculate Discount
        vendor_discount = Decimal('0.00')
        if self.object.discount_amount > 0:
             if self.object.discount_type == 'percent':
                 vendor_discount = vendor_items_total * (self.object.discount_amount / 100)
             else:
                 vendor_discount = self.object.discount_amount
        
        context['vendor_discount'] = vendor_discount
        context['vendor_grand_total'] = max(Decimal('0.00'), vendor_items_total + vendor_tax_total - vendor_discount)
        
        # Status History
        context['vendor_status_history'] = VendorOrderItemStatus.objects.filter(
            order_item__order=self.object,
            vendor=vendor_partner
        ).select_related('order_item', 'order_item__part').order_by('-updated_at')
        
        context['status_history'] = self.object.status_history.order_by('-timestamp')
        
        # Handle RelatedObjectDoesNotExist safely
        context['shipping_info'] = getattr(self.object, 'shipping_info', None)
        context['discount_info'] = getattr(self.object, 'discount_info', None)
        
        return context


logger = logging.getLogger(__name__)

@login_required
@vendor_required
@require_POST
@transaction.atomic
@vendor_permission_required('sales.orders', action='edit')
def vendor_update_order_status(request, order_id):
    """
    Endpoint for vendors to update order status for their specific items.
    """
    # Helper to return error based on request type
    def send_error(message, status_code=400):
        if request.headers.get('HX-Request'):
            return HttpResponse(message, status=status_code)
        return JsonResponse({'success': False, 'error': message}, status=status_code)

    try:
        order = get_object_or_404(Order, id=order_id)
        
        vendor_partner = get_vendor_context(request.user)
            
        if not vendor_partner:
            return send_error("Vendor access required.", 403)
        
        # Check if this order contains parts from this vendor
        vendor_items = order.items.filter(part__vendor=vendor_partner).select_related('part')

        # Location-based filtering for vendor employees
        from vendor_employees.utils import apply_location_filter
        vendor_items = apply_location_filter(request.user, vendor_items, part_field_prefix='part')
        
        if not vendor_items.exists():
            return send_error("This order doesn't contain any of your parts (or you don't have permission for these locations).", 403)
        
        # Check for Logistics role restriction
        from vendor_employees.models import VendorEmployee
        employee = VendorEmployee.objects.filter(user=request.user, vendor=vendor_partner, is_active=True).select_related('role').first()
        if employee and employee.role and employee.role.name == 'Logistics':
            if order.is_manual_sale:
                return send_error("Logistics role cannot access Retail Orders.", 403)

        # Get inputs
        new_status = request.POST.get('status')
        tracking_number = request.POST.get('tracking_number', '').strip()
        notes = request.POST.get('notes', '').strip()
        
        if not new_status:
            return send_error('Status parameter is required.')
        
        # Validate status
        valid_statuses = ['pending', 'confirmed', 'processing', 'shipped', 'delivered', 'cancelled', 'refunded']
        if new_status not in valid_statuses:
            return send_error(f'Invalid status: {new_status}')
        
        # Update Items
        updated_count = 0
        for item in vendor_items:
            # Get or create vendor-specific status
            vendor_status, created = VendorOrderItemStatus.objects.get_or_create(
                order_item=item,
                vendor=vendor_partner,
                defaults={'status': 'pending'}
            )
            
            previous_status = vendor_status.status
            
            # Update fields
            vendor_status.status = new_status
            if tracking_number:
                vendor_status.tracking_number = tracking_number
            if notes:
                vendor_status.notes = notes
            vendor_status.save()
            
            # Create History Log
            if previous_status != new_status or notes:
                OrderStatusHistory.objects.create(
                    order=order,
                    previous_status=previous_status,
                    new_status=new_status,
                    changed_by=request.user,
                    change_reason=f'Updated by {vendor_partner.name}',
                    notes=f"Item: {item.part.name} - {notes}" if notes else f"Item: {item.part.name} status updated"
                )
                
                # Restore Inventory if Cancelled
                if new_status == 'cancelled' and previous_status != 'cancelled':
                    try:
                        item.restore_inventory()
                    except Exception as inv_err:
                        print(f"Error restoring inventory for item {item.id}: {inv_err}")
            
            updated_count += 1
        
        # Update Overall Order Status (Simplified Logic)
        all_order_items = order.items.all()
        status_list = []
        
        for item in all_order_items:
            # Safely get the status using related manager
            # Adjust 'vendor_statuses' if your related_name is different
            v_stats = item.vendor_statuses.all() 
            if v_stats.exists():
                status_list.append(v_stats.latest('updated_at').status)
            else:
                status_list.append(order.status)
        
        new_order_status = order.status
        if status_list:
            if all(s == 'cancelled' for s in status_list): new_order_status = 'cancelled'
            elif all(s == 'delivered' for s in status_list): new_order_status = 'delivered'
            elif any(s == 'shipped' for s in status_list): new_order_status = 'shipped'
            elif any(s == 'processing' for s in status_list): new_order_status = 'processing'
            elif any(s == 'confirmed' for s in status_list): new_order_status = 'confirmed'
        
        if new_order_status != order.status:
            order.status = new_order_status
            order.save()
            
            # If the order is now delivered, trigger escrow release timer in Finance System
            if new_order_status == 'delivered':
                from finance.services import FinanceService
                # Refetch to ensure we have latest data including payment_status if changed by other threads
                order.refresh_from_db()
                FinanceService.trigger_delivery_settlement(order)

        # Handle Payment Collected for Manual Sales
        # Note: If order was delivered above, payment_status is already 'completed' via trigger_delivery_settlement
        payment_collected = request.POST.get('payment_collected')
        
        if order.is_manual_sale and payment_collected:
            if payment_collected == 'true':
                if order.payment_status != 'completed':
                    order.payment_status = 'completed'
                    order.save()
            elif payment_collected == 'false':
                 # If delivered, we force completed. So we only allow override if NOT delivered?
                 # Actually, if it's delivered, it IS collected.
                 # So we should probably prevent setting it to false if delivered.
                 if order.status != 'delivered':
                    pass # Optional logic

        # HTMX Success Response
        if request.headers.get('HX-Request'):
            response = HttpResponse("Status Updated")
            response['HX-Refresh'] = "true"
            return response

        return JsonResponse({
            'success': True,
            'message': f'Updated items to {new_status}.',
        })
        
    except Exception as e:
        # Print actual error to console for debugging
        print("\n!!!!!!!!!!!! SERVER ERROR !!!!!!!!!!!!")
        print(traceback.format_exc())
        return HttpResponseServerError(f"Server Error: {str(e)}")


class VendorOrderEditView(VendorPermissionRequiredMixin, UpdateView):
    """View for vendors to edit products in their orders using ManualSaleForm logic."""
    model = Order
    template_name = 'vendors/order_edit.html'
    context_object_name = 'order'
    form_class = ManualSaleForm
    vendor_permission_code = 'sales.orders'
    vendor_permission_action = 'edit'
    
    def get_object(self):
        """Get order and verify vendor has parts in this order and order is editable."""
        order = super().get_object()
        
        # Only allow editing of orders in confirmed or processing status
        if order.status not in ['confirmed', 'processing']:
            raise PermissionDenied("This order cannot be edited. Only orders in 'Confirmed' or 'Processing' status can be edited.")
        
        user = self.request.user
        vendor_partner = get_vendor_context(user)
        
        if not vendor_partner:
            raise PermissionDenied("You don't have vendor access.")
        
        # Check if this order contains parts from this vendor
        from vendor_employees.utils import apply_location_filter
        item_qs = order.items.filter(part__vendor=vendor_partner)
        item_qs = apply_location_filter(user, item_qs, part_field_prefix='part')
        
        if not item_qs.exists():
            raise PermissionDenied("This order doesn't contain any of your parts for your assigned locations.")
        
        return order
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = f'Edit Order #{self.object.order_number}'
        
        vendor_partner = get_vendor_context(self.request.user)
        context['vendor_partner'] = vendor_partner
        
        # Initialize FormSet
        # Filter to show only this vendor's items
        qs = self.object.items.filter(part__vendor=vendor_partner)
        from vendor_employees.utils import apply_location_filter
        qs = apply_location_filter(self.request.user, qs, part_field_prefix='part')

        if self.request.POST:
            context['formset'] = OrderItemFormSet(self.request.POST, instance=self.object, vendor=vendor_partner, user=self.request.user, queryset=qs)
        else:
            context['formset'] = OrderItemFormSet(instance=self.object, vendor=vendor_partner, user=self.request.user, queryset=qs)
        
        # --- Product Data for JS (Same as Manual Sale) ---
        from vendor_employees.utils import apply_location_filter
        
        # Available parts
        available_parts = Part.objects.filter(vendor=vendor_partner, is_active=True)
        available_parts = apply_location_filter(self.request.user, available_parts)
        
        # Search
        search_query = self.request.GET.get('search', '').strip()
        if search_query:
            available_parts = available_parts.filter(
                Q(name__icontains=search_query) | 
                Q(sku__icontains=search_query)
            )
            
        # Pagination
        page_number = self.request.GET.get('page', 1)
        per_page = self.request.GET.get('per_page', 10)
        try:
            per_page = int(per_page)
            if per_page not in [10, 25, 50, 100]:
                per_page = 10
        except (ValueError, TypeError):
            per_page = 10
            
        paginator = Paginator(available_parts, per_page)
        page_obj = paginator.get_page(page_number)
        
        products_data = []
        
        # Helper to format part data
        def format_part_data(part):
            retail_price = part.standard_price if part.standard_price else part.price
            wholesale_price = part.wholesale_price
            if not wholesale_price and part.standard_price and part.price:
                wholesale_price = part.price
            
            return {
                'id': part.id,
                'name': part.name,
                'sku': part.sku,
                'quantity': part.quantity,
                'image_url': part.image.url if part.image else None,
                'price': float(retail_price or 0),
                'wholesale_price': float(wholesale_price) if wholesale_price else None,
                'minimum_order_quantity': float(part.minimum_order_quantity) if part.minimum_order_quantity else None,
            }

        # 1. Add parts from the current page
        for part in page_obj:
            products_data.append(format_part_data(part))
            
        # 2. Add parts from the order items (if not already in page)
        # We need these so they appear in the Cart even if they are not on the current page of the catalog
        # Use IDs directly from the order items to avoid reverse relation naming issues
        order_part_ids = self.object.items.values_list('part_id', flat=True)
        order_parts = Part.objects.filter(id__in=order_part_ids)
        
        existing_ids = set(p['id'] for p in products_data)
        
        for part in order_parts:
            if part.id not in existing_ids:
                products_data.append(format_part_data(part))
                existing_ids.add(part.id)
            
        context['products_json'] = json.dumps(products_data)
        context['pagination_meta'] = {
            'has_next': page_obj.has_next(),
            'num_pages': paginator.num_pages,
            'current_page': page_obj.number,
        }
        
        # --- Customer Data for JS (Same as Manual Sale) ---
        # Filter existing customers for autocomplete
        base_filter = Q(role='client')
        
        # Subquery to get the most recent address from orders
        newest_address = Subquery(
            Order.objects.filter(
                customer=OuterRef('pk')
            ).exclude(
                guest_address__isnull=True
            ).exclude(
                guest_address=''
            ).order_by('-created_at').values('guest_address')[:1]
        )
        
        existing_customers = User.objects.filter(
            base_filter
        ).distinct().annotate(
            order_count=Count('orders'),
            address=newest_address
        ).values(
            'id', 'first_name', 'last_name', 'email', 'phone_number', 'address'
        )
        
        customers_list = list(existing_customers)
        context['customers_json'] = json.dumps(customers_list)
        
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        vendor_partner = get_vendor_context(self.request.user)
        
        # Filter to edit only this vendor's items
        qs = self.object.items.filter(part__vendor=vendor_partner)
        from vendor_employees.utils import apply_location_filter
        qs = apply_location_filter(self.request.user, qs, part_field_prefix='part')
        
        formset = OrderItemFormSet(self.request.POST, instance=self.object, vendor=vendor_partner, user=self.request.user, queryset=qs)
        
        if form.is_valid() and formset.is_valid():
            return self.form_valid(form, formset)
        else:
            return self.form_invalid(form, formset)
            
    def form_valid(self, form, formset):
        with transaction.atomic():
            # Release old reservations for pending manual sales to recalculate
            if self.object.is_manual_sale and self.object.payment_status == 'pending':
                self.object.release_reservation()
                
            self.object = form.save()
            
            # Recalculate totals based on formset items
            # The manual sale view does complex logic for tax/discount distribution.
            # We should probably replicate that or assume the user manually updates fields?
            # Actually, ManualSaleForm has tax/discount fields.
            # But the line items need to be saved first.
            
            # Save formset items (Create/Update/Delete)
            items = formset.save(commit=False)
            
            # Handle deletions
            for obj in formset.deleted_objects:
                obj.delete()
                
            # Handle modified/new items
            for item in items:
                item.order = self.object
                
                # Recalculate item total if quantity changed
                # Logic from VendorManualSaleView
                part = item.part
                qty = item.quantity
                
                # Pricing (simplified re-check)
                retail_price = part.standard_price if part.standard_price else part.price
                unit_price = retail_price
                
                wholesale_price = part.wholesale_price
                min_qty = part.minimum_order_quantity
                
                if not wholesale_price and part.standard_price and part.price:
                    wholesale_price = part.price
                    
                if wholesale_price and min_qty and qty >= min_qty:
                    unit_price = wholesale_price
                    
                item.price = unit_price
                
                # Default currency fields if missing (for new items)
                if not item.vendor_currency_amount:
                    item.vendor_currency_amount = unit_price
                    item.original_currency_code = self.object.currency
                    item.locked_exchange_rate = Decimal('1.000000')
                    
                item.save()

            # Now fetch ALL items for this vendor to recalculate totals and distribute tax
            # This ensures even unchanged items get updated tax distribution
            vendor_partner = get_vendor_context(self.request.user)
            
            # Use a fresh queryset from DB to ensure we get all items including those just saved
            # This bypasses any potential caching on self.object.items
            all_vendor_items = Order.objects.get(pk=self.object.pk).items.filter(part__vendor=vendor_partner)
            
            total_price = Decimal('0.00')
            items_to_process = []
            
            for item in all_vendor_items:
                item_total = item.price * item.quantity
                total_price += item_total
                items_to_process.append(item)
                
            # Calculate Tax/Discount
            # IMPORTANT: Re-fetch the object to ensure we have the latest data from form.save()
            # or rely on the form.cleaned_data explicitly.
            # form.save() updated the model instance, so self.object should be current,
            # but let's be safe and use form.cleaned_data which is the source of truth for the edit.
            
            tax_rate = form.cleaned_data.get('tax_rate')
            if tax_rate is None:
                tax_rate = Decimal('0.00')
            
            tax_type = form.cleaned_data.get('tax_type') or 'percent'
            
            discount_value = form.cleaned_data.get('discount_amount')
            if discount_value is None:
                discount_value = Decimal('0.00')
                
            discount_type = form.cleaned_data.get('discount_type') or 'percent'
            
            # Calculate Total Tax
            total_tax_amount = 0
            if tax_rate > 0:
                if tax_type == 'percent':
                    total_tax_amount = total_price * (tax_rate / 100)
                else:
                    total_tax_amount = tax_rate

            # Distribute tax and save items
            for item in items_to_process:
                item_total = item.price * item.quantity
                item_tax = 0
                if total_price > 0:
                    if tax_type == 'percent':
                        item_tax = item_total * (tax_rate / 100)
                    else:
                        ratio = item_total / total_price
                        item_tax = total_tax_amount * ratio
                item.tax_amount = item_tax
                item.save()
                
            # Calculate Discount Amount for Order
            discount_amount = 0
            if discount_value > 0:
                if discount_type == 'percent':
                    discount_amount = total_price * (discount_value / 100)
                else:
                    discount_amount = discount_value

            grand_total = max(0, total_price + total_tax_amount - discount_amount)
            
            self.object.tax_rate = tax_rate
            self.object.tax_type = tax_type
            self.object.discount_amount = discount_value
            self.object.discount_type = discount_type
            self.object.total_price = grand_total
            self.object.tax_amount = total_tax_amount
            self.object.save()
            
            # Re-reserve inventory with new quantities
            if self.object.is_manual_sale and self.object.payment_status == 'pending':
                self.object.reserve_inventory()
            
        messages.success(self.request, f'Order #{self.object.order_number} has been updated successfully.')
        return redirect('business_partners:vendor_order_detail', pk=self.object.pk)

    def form_invalid(self, form, formset):
        return self.render_to_response(self.get_context_data(form=form, formset=formset))


@login_required
@vendor_required
@vendor_permission_required('reports', action='view')
def vendor_order_analytics(request):
    """Vendor-specific order analytics dashboard."""
    vendor_partner = get_vendor_context(request.user)
    
    if not vendor_partner:
        messages.error(request, 'Vendor access required.')
        return redirect('business_partners:vendor_dashboard')
    
    # Get date range from request
    date_from = request.GET.get('date_from')
    date_to = request.GET.get('date_to')
    
    if not date_from:
        date_from = (timezone.now() - timedelta(days=30)).strftime('%Y-%m-%d')
    if not date_to:
        date_to = timezone.now().strftime('%Y-%m-%d')
    
    # Convert to datetime objects
    try:
        date_from_dt = datetime.strptime(date_from, '%Y-%m-%d')
        date_to_dt = datetime.strptime(date_to, '%Y-%m-%d') + timedelta(days=1)
    except ValueError:
        date_from_dt = timezone.now() - timedelta(days=30)
        date_to_dt = timezone.now()
    
    # Get vendor e-commerce/retail orders in date range
    vendor_orders = Order.objects.filter(
        items__part__vendor=vendor_partner,
        created_at__range=[date_from_dt, date_to_dt]
    ).distinct()

    # Check for Logistics role restriction
    from vendor_employees.models import VendorEmployee
    employee = VendorEmployee.objects.filter(user=request.user, vendor=vendor_partner, is_active=True).select_related('role').first()
    if employee and employee.role and employee.role.name == 'Logistics':
        vendor_orders = vendor_orders.filter(is_manual_sale=False)

    # Location-based filtering for vendor employees
    vendor_employee = getattr(request.user, 'vendor_employee', None)
    if vendor_employee and vendor_employee.is_active:
        employee_locations = vendor_employee.locations.filter(is_active=True).values_list('name', flat=True)
        if employee_locations:
            location_filter = (
                Q(items__part__plant__in=employee_locations) | 
                Q(items__part__storage_location__in=employee_locations) | 
                Q(items__part__warehouse_number__in=employee_locations)
            )
            vendor_orders = vendor_orders.filter(location_filter)
        else:
            vendor_orders = Order.objects.none()

    # Procurement orders (vendor side)
    procurement_orders = PurchaseOrder.objects.filter(
        vendor=vendor_partner,
        created_at__range=[date_from_dt, date_to_dt]
    )

    # Split channels for visibility
    ecommerce_orders = vendor_orders.filter(is_manual_sale=False)
    retail_orders = vendor_orders.filter(is_manual_sale=True)

    # Realized revenue querysets
    completed_orders = vendor_orders.filter(
        status='delivered', 
        payment_status='completed'
    )
    completed_procurement_orders = procurement_orders.filter(status='completed')

    # Status breakdown (e-commerce + retail)
    status_breakdown_orders = vendor_orders.values('status').annotate(
        count=Count('id', distinct=True),
        total_revenue=Sum(
            Case(
                When(status='delivered', payment_status='completed', then=F('items__quantity') * F('items__price')),
                default=Value(0),
                output_field=DecimalField(max_digits=14, decimal_places=2),
            )
        )
    ).order_by('status')

    # Status breakdown (procurement)
    status_breakdown_procurement = procurement_orders.values('status').annotate(
        count=Count('id'),
        total_revenue=Sum(
            Case(
                When(status='completed', then=F('total_amount')),
                default=Value(0),
                output_field=DecimalField(max_digits=14, decimal_places=2),
            )
        ),
    )

    merged_status = {}
    for row in status_breakdown_orders:
        key = row['status']
        merged_status.setdefault(key, {'status': key, 'count': 0, 'total_revenue': Decimal('0')})
        merged_status[key]['count'] += row.get('count') or 0
        merged_status[key]['total_revenue'] += row.get('total_revenue') or Decimal('0')
    for row in status_breakdown_procurement:
        key = row['status']
        merged_status.setdefault(key, {'status': key, 'count': 0, 'total_revenue': Decimal('0')})
        merged_status[key]['count'] += row.get('count') or 0
        merged_status[key]['total_revenue'] += row.get('total_revenue') or Decimal('0')

    status_breakdown = sorted(merged_status.values(), key=lambda item: item['status'])
    
    # Daily order trends
    # Use conditional aggregation for revenue to only count realized sales
    daily_orders_ecom_retail = vendor_orders.extra(
        select={'day': 'date(parts_order.created_at)'}
    ).values('day').annotate(
        order_count=Count('id', distinct=True),
        revenue=Sum(
            Case(
                When(status='delivered', payment_status='completed', then=F('items__quantity') * F('items__price')),
                default=0,
                output_field=DecimalField()
            )
        )
    ).order_by('day')
    daily_orders_procurement = procurement_orders.extra(
        select={'day': 'date(procurement_purchaseorder.created_at)'}
    ).values('day').annotate(
        order_count=Count('id'),
        revenue=Sum(
            Case(
                When(status='completed', then=F('total_amount')),
                default=Value(0),
                output_field=DecimalField(max_digits=14, decimal_places=2),
            )
        )
    ).order_by('day')

    merged_daily = {}
    for row in daily_orders_ecom_retail:
        day_key = row['day']
        merged_daily.setdefault(day_key, {'day': day_key, 'order_count': 0, 'revenue': Decimal('0')})
        merged_daily[day_key]['order_count'] += row.get('order_count') or 0
        merged_daily[day_key]['revenue'] += row.get('revenue') or Decimal('0')
    for row in daily_orders_procurement:
        day_key = row['day']
        merged_daily.setdefault(day_key, {'day': day_key, 'order_count': 0, 'revenue': Decimal('0')})
        merged_daily[day_key]['order_count'] += row.get('order_count') or 0
        merged_daily[day_key]['revenue'] += row.get('revenue') or Decimal('0')

    daily_orders = [merged_daily[key] for key in sorted(merged_daily.keys())]
    
    # Top selling parts
    top_parts = completed_orders.values(
        'items__part__name',
        'items__part__sku'
    ).annotate(
        total_quantity=Sum('items__quantity'),
        total_revenue=Sum(F('items__quantity') * F('items__price'))
    ).order_by('-total_quantity')[:10]
    
    # Recent activity (all channels)
    recent_orders = list(vendor_orders.order_by('-created_at')[:10])
    for order in recent_orders:
        order.analytics_channel = 'Retail Sale' if getattr(order, 'is_manual_sale', False) else 'E-Commerce'

    recent_procurements = list(procurement_orders.order_by('-created_at')[:10])
    for po in recent_procurements:
        po.order_number = po.po_number
        po.analytics_channel = 'Procurement'

    recent_orders = sorted(
        recent_orders + recent_procurements,
        key=lambda item: item.created_at,
        reverse=True
    )[:10]

    total_orders_count = vendor_orders.count() + procurement_orders.count()
    total_revenue_orders = completed_orders.aggregate(total=Sum(F('items__quantity') * F('items__price')))['total'] or Decimal('0')
    total_revenue_procurement = completed_procurement_orders.aggregate(total=Sum('total_amount'))['total'] or Decimal('0')
    total_revenue = total_revenue_orders + total_revenue_procurement
    average_order_value = (total_revenue / total_orders_count) if total_orders_count else Decimal('0')
    
    context = {
        'title': 'Order Analytics',
        'business_partner': vendor_partner,
        'vendor_profile': getattr(vendor_partner, 'vendor_profile', None),
        'date_from': date_from,
        'date_to': date_to,
        'total_orders': total_orders_count,
        'total_revenue': total_revenue,
        'status_breakdown': status_breakdown,
        'daily_orders': daily_orders,
        'top_parts': top_parts,
        'recent_orders': recent_orders,
        'average_order_value': average_order_value,
        'channel_counts': {
            'ecommerce': ecommerce_orders.count(),
            'retail': retail_orders.count(),
            'procurement': procurement_orders.count(),
        },
    }
    
    return render(request, 'business_partners/vendor_order_analytics.html', context)


@login_required
@vendor_required
@vendor_permission_required('reports', action='view')
def vendor_order_reports(request):
    """Generate and download order reports for vendors."""
    vendor_partner = get_vendor_context(request.user)
    
    if not vendor_partner:
        messages.error(request, 'Vendor access required.')
        return redirect('business_partners:vendor_dashboard')
    
    # Get filter parameters
    report_type = request.GET.get('report_type', 'summary')
    date_from = request.GET.get('date_from')
    date_to = request.GET.get('date_to')
    status = request.GET.get('status')
    
    if not date_from:
        date_from = (timezone.now() - timedelta(days=30)).strftime('%Y-%m-%d')
    if not date_to:
        date_to = timezone.now().strftime('%Y-%m-%d')
    
    # Get vendor orders based on filters
    from vendor_employees.utils import apply_location_filter
    vendor_orders = Order.objects.filter(items__part__vendor=vendor_partner)
    
    # Check for Logistics role restriction
    from vendor_employees.models import VendorEmployee
    employee = VendorEmployee.objects.filter(user=request.user, vendor=vendor_partner, is_active=True).select_related('role').first()
    if employee and employee.role and employee.role.name == 'Logistics':
        vendor_orders = vendor_orders.filter(is_manual_sale=False)
        
    vendor_orders = apply_location_filter(request.user, vendor_orders, part_field_prefix='items__part').distinct()

    # Apply date filter
    try:
        date_from_dt = datetime.strptime(date_from, '%Y-%m-%d')
        date_to_dt = datetime.strptime(date_to, '%Y-%m-%d') + timedelta(days=1)
        vendor_orders = vendor_orders.filter(created_at__range=[date_from_dt, date_to_dt])
    except ValueError:
        pass
    
    # Apply status filter
    if status and status != 'all':
        vendor_orders = vendor_orders.filter(status=status)
    
    if report_type == 'csv':
        # Generate CSV report
        import csv
        from django.http import HttpResponse
        
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="vendor_orders_{date_from}_to_{date_to}.csv"'
        
        writer = csv.writer(response)
        writer.writerow([
            'Order Number', 'Date', 'Customer', 'Status', 'Total Amount',
            'Vendor Items Total', 'Shipping Cost', 'Payment Method', 'Tracking Number'
        ])
        
        for order in vendor_orders:
            items_qs = order.items.filter(part__vendor=vendor_partner)
            
            # Apply location filter for items calculation if needed
            from vendor_employees.utils import apply_location_filter
            items_qs = apply_location_filter(request.user, items_qs, part_field_prefix='part')
            
            vendor_items_total = items_qs.aggregate(total=Sum(F('quantity') * F('price')))['total'] or 0
            
            writer.writerow([
                order.order_number,
                order.created_at.strftime('%Y-%m-%d %H:%M'),
                order.customer.email if order.customer else order.guest_name,
                order.get_status_display(),
                order.total_price,
                vendor_items_total,
                order.shipping_cost,
                order.get_payment_method_display(),
                order.tracking_number or ''
            ])
        
        return response
    
    else:
        # Show report preview
        context = {
            'title': 'Order Reports',
            'business_partner': vendor_partner,
            'vendor_profile': getattr(vendor_partner, 'vendor_profile', None),
            'date_from': date_from,
            'date_to': date_to,
            'status': status,
            'report_type': report_type,
            'orders': vendor_orders,
            'total_orders': vendor_orders.count(),
            'total_revenue': vendor_orders.aggregate(
                total=Sum(F('items__quantity') * F('items__price'))
            )['total'] or 0,
        }
        
        return render(request, 'business_partners/vendor_order_reports.html', context)


@login_required
@vendor_required
@vendor_permission_required('sales.orders', action='view')
def vendor_order_invoice(request, order_id):
    """Generate a print-friendly invoice for a specific order (vendor parts only)."""
    vendor_partner = get_vendor_context(request.user)
    if not vendor_partner:
        raise PermissionDenied("Vendor access required.")
        
    order = get_object_or_404(Order, id=order_id)
    
    # Filter items for this vendor
    vendor_items = order.items.filter(part__vendor=vendor_partner).select_related('part')
    
    # Location-based filtering for vendor employees
    from vendor_employees.utils import apply_location_filter
    vendor_items = apply_location_filter(request.user, vendor_items, part_field_prefix='part')
            
    if not vendor_items.exists():
        raise PermissionDenied("This order doesn't contain any of your parts.")
        
    # Calculate totals
    subtotal = sum(item.price * item.quantity for item in vendor_items)
    tax_total = sum(item.tax_amount for item in vendor_items)
    
    # Calculate Discount
    discount_amount = Decimal('0.00')
    if order.discount_amount > 0:
        if order.discount_type == 'percent':
            discount_amount = subtotal * (order.discount_amount / 100)
        else:
            discount_amount = order.discount_amount
            
    total = max(Decimal('0.00'), subtotal + tax_total - discount_amount)
    
    context = {
        'order': order,
        'business_partner': vendor_partner,
        'vendor_items': vendor_items,
        'subtotal': subtotal,
        'tax_total': tax_total,
        'discount_amount': discount_amount,
        'total': total,
        'print_date': timezone.now(),
    }
    
    return render(request, 'vendors/print_invoice.html', context)


@login_required
@vendor_required
@vendor_permission_required('sales.orders', action='view')
def vendor_order_packing_slip(request, order_id):
    """Generate a print-friendly packing slip for a specific order (vendor parts only)."""
    vendor_partner = get_vendor_context(request.user)
    if not vendor_partner:
        raise PermissionDenied("Vendor access required.")
        
    order = get_object_or_404(Order, id=order_id)
    
    # Filter items for this vendor
    vendor_items = order.items.filter(part__vendor=vendor_partner).select_related('part')
    
    # Location-based filtering for vendor employees
    from vendor_employees.utils import apply_location_filter
    vendor_items = apply_location_filter(request.user, vendor_items, part_field_prefix='part')
            
    if not vendor_items.exists():
        raise PermissionDenied("This order doesn't contain any of your parts.")
        
    context = {
        'order': order,
        'business_partner': vendor_partner,
        'vendor_items': vendor_items,
        'print_date': timezone.now(),
    }
    
    return render(request, 'vendors/print_packing_slip.html', context)
