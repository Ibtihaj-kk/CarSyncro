
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.utils.translation import gettext as _
from django.core.exceptions import PermissionDenied
from django.views.generic import ListView, DetailView
from django.contrib.auth.mixins import LoginRequiredMixin

from parts.models import Order, OrderItem
from business_partners.models import BusinessPartner
from business_partners.decorators import vendor_required
from vendor_employees.permissions import vendor_permission_required
from business_partners.utils import get_user_currency
from vendor_employees.utils import get_vendor_context

from .models import ReturnRequest, ReturnItem
from .services import ReturnService
from .forms import ReturnRequestForm, ReturnItemFormSet

# ... (Previous User Views) ...

@login_required
def my_returns(request):
    """List of user's return requests."""
    returns = ReturnRequest.objects.filter(requested_by=request.user).order_by('-created_at')
    
    paginator = Paginator(returns, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'returns/my_returns.html', {'page_obj': page_obj})

@login_required
def return_request_detail(request, rma_number):
    """Detail view of a specific return request."""
    rma = get_object_or_404(ReturnRequest, rma_number=rma_number, requested_by=request.user)
    return render(request, 'returns/return_detail.html', {'rma': rma})

@login_required
def create_return_select_order(request):
    """Step 1: Select an order to return items from."""
    # 1. Get B2C Orders (Retail/E-commerce)
    b2c_orders = Order.objects.filter(
        customer=request.user, 
        status__in=['delivered', 'completed']
    ).order_by('-updated_at')

    # 2. Get B2B Orders (Procurement)
    # Check if user is associated with a BusinessPartner
    b2b_orders = []
    if hasattr(request.user, 'business_partners'):
        # Get all business partners this user manages/belongs to
        # Assuming user.business_partners is the reverse relation to BusinessPartner.user
        # OR using get_vendor_context logic if they are buying AS a vendor?
        # Usually B2B buyers have a profile.
        
        # Let's assume request.user.business_partners is a related manager 
        # based on BusinessPartner model: user = models.ForeignKey(..., related_name='business_partners')
        user_bps = request.user.business_partners.all()
        
        if user_bps.exists():
            from procurement.models import PurchaseOrder
            b2b_orders = PurchaseOrder.objects.filter(
                buyer__in=user_bps,
                status__in=['completed', 'partially_received'] # PO statuses are different
            ).order_by('-updated_at')

    context = {
        'b2c_orders': b2c_orders,
        'b2b_orders': b2b_orders,
    }
    
    return render(request, 'returns/create_select_order.html', context)

@login_required
def create_return_request(request, order_id):
    """Step 2: Select items and quantity to return."""
    
    # Try to find B2C Order first
    order_type = request.GET.get('type', 'order') # 'order' or 'po'
    
    order = None
    items = []
    
    if order_type == 'po':
        from procurement.models import PurchaseOrder
        # Verify ownership via buyer
        user_bps = request.user.business_partners.all()
        order = get_object_or_404(PurchaseOrder, id=order_id, buyer__in=user_bps)
        
        # B2B POs can be returned if they are completed, partially_received, or acknowledged
        # 'acknowledged' means vendor accepted it, but if goods are received (even if status isn't updated), user might want to return.
        # But typically we only return what we received. 
        # Let's stick to 'completed' and 'partially_received' for now as per logic.
        if order.status not in ['completed', 'partially_received']:
            messages.error(request, _("This PO is not eligible for return. Only received orders can be returned."))
            return redirect('returns:select_order')
             
        items = order.items.all() # PurchaseOrderItem
        
    else:
        # Default to B2C Order
        order = get_object_or_404(Order, id=order_id, customer=request.user)
        if order.status not in ['delivered', 'completed']:
            messages.error(request, _("This order is not eligible for return."))
            return redirect('returns:select_order')
        items = order.items.all() # OrderItem

    if request.method == 'POST':
        form = ReturnRequestForm(request.POST)
        
        selected_items = []
        has_errors = False
        
        # Iterate through POST data
        for item in items:
            if request.POST.get(f'item_{item.id}_selected'):
                try:
                    # Handle varying field names (quantity vs quantity_received?)
                    # For Returns, we check against what was bought/received.
                    # OrderItem: quantity
                    # PurchaseOrderItem: quantity_received (or quantity if fully received)
                    
                    max_qty = item.quantity
                    if hasattr(item, 'quantity_received') and item.quantity_received > 0:
                         max_qty = item.quantity_received
                    
                    qty = int(request.POST.get(f'item_{item.id}_qty', 0))
                    
                    if qty > 0 and qty <= max_qty:
                        selected_items.append({
                            'item_id': item.id,
                            'quantity': qty,
                            'condition': request.POST.get(f'item_{item.id}_condition', 'new'),
                            'resolution': request.POST.get(f'item_{item.id}_resolution', 'refund')
                        })
                    else:
                        part_name = item.part.material_description if item.part else (getattr(item, 'part_description', 'Item'))
                        messages.error(request, f"Invalid quantity for {part_name}")
                        has_errors = True
                except ValueError:
                    has_errors = True
        
        if not selected_items:
            messages.error(request, _("Please select at least one item to return."))
            has_errors = True
            
        if not has_errors and form.is_valid():
            try:
                reason = form.cleaned_data['reason']
                rma = ReturnService.create_return_request(
                    user=request.user,
                    order=order,
                    items_data=selected_items,
                    reason=reason
                )
                messages.success(request, _("Return request submitted successfully."))
                return redirect('returns:return_detail', rma_number=rma.rma_number)
            except Exception as e:
                messages.error(request, f"Error creating return: {str(e)}")
    else:
        form = ReturnRequestForm()

    context = {
        'order': order,
        'form': form,
        'items': items,
        'order_type': order_type,
        'currency': get_user_currency(request.user, request)
    }
    return render(request, 'returns/create_request.html', context)

# ================= VENDOR VIEWS =================

@login_required
@vendor_required
def vendor_return_list(request):
    """Vendor view to manage inbound return requests."""
    vendor = get_vendor_context(request.user)
    
    returns = ReturnRequest.objects.filter(vendor=vendor).order_by('-created_at')
    
    # Filtering
    status = request.GET.get('status')
    if status:
        returns = returns.filter(status=status)
        
    search = request.GET.get('search')
    if search:
        returns = returns.filter(
            Q(rma_number__icontains=search) | 
            Q(order__order_number__icontains=search) |
            Q(requested_by__email__icontains=search)
        )
        
    paginator = Paginator(returns, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'returns/vendor/return_list.html', {
        'page_obj': page_obj,
        'status_filter': status,
        'search_query': search
    })

@login_required
@vendor_required
def vendor_my_returns(request):
    """List of vendor's return requests (Vendor as Buyer)."""
    vendor = get_vendor_context(request.user)
    
    # Filter returns where this vendor is the 'requested_by' user
    # NOTE: ReturnRequest.requested_by is a USER. 
    # If the vendor made the request, it's linked to the user who made it.
    # However, for B2B, we might want to see ALL returns for this Vendor Organization.
    
    # Option 1: Just filter by user (simple, but only shows what THIS employee returned)
    # returns = ReturnRequest.objects.filter(requested_by=request.user).order_by('-created_at')
    
    # Option 2: Filter by Vendor Organization (requires ReturnRequest to have a 'buyer' field or check Order ownership)
    # Currently ReturnRequest only has 'requested_by' (User) and 'vendor' (Seller).
    # We should probably filter by the User, assuming the user is acting for the vendor.
    # OR better: Filter by requests where the source order's buyer is this vendor.
    
    # Let's stick to requested_by=request.user for now as it's the safest bet without schema changes,
    # assuming the user is the one who made the request.
    # Ideally, we should add a 'buyer_organization' field to ReturnRequest for B2B context.
    
    # For now, let's just use the same logic as my_returns but render a vendor template.
    returns = ReturnRequest.objects.filter(requested_by=request.user).order_by('-created_at')
    
    paginator = Paginator(returns, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'returns/vendor/my_returns.html', {'page_obj': page_obj})

@login_required
@vendor_required
def vendor_create_return_select_order(request):
    """Step 1: Select a B2B order to return items from (Vendor as Buyer)."""
    # Get B2B Orders (Procurement) where this vendor is the buyer
    user_bps = request.user.business_partners.all()
    b2b_orders = []
    
    # Also fetch Platform Orders where this user (as vendor) is the customer
    from parts.models import Order
    platform_orders = Order.objects.filter(
        customer=request.user,
        status__in=['delivered', 'completed']
    ).order_by('-updated_at')
    
    if user_bps.exists():
        from procurement.models import PurchaseOrder
        b2b_orders = PurchaseOrder.objects.filter(
            buyer__in=user_bps,
            status__in=['completed', 'partially_received']
        ).order_by('-updated_at')
        
    context = {
        'b2b_orders': b2b_orders,
        'platform_orders': platform_orders,
    }
    
    return render(request, 'returns/vendor/create_select_order.html', context)

@login_required
@vendor_required
def vendor_create_return_request(request, order_id):
    """Step 2: Select items and quantity to return (Vendor as Buyer)."""
    
    # Check if it's a Platform Order or Manual PO
    order_type = request.GET.get('type', 'po') # Default to PO for backward compatibility
    
    order = None
    items = []
    
    if order_type == 'platform':
        from parts.models import Order
        order = get_object_or_404(Order, id=order_id, customer=request.user)
        if order.status not in ['delivered', 'completed']:
             messages.error(request, _("This order is not eligible for return."))
             return redirect('returns:vendor_select_order')
        items = order.items.all()
        
    else:
        from procurement.models import PurchaseOrder
        # Verify ownership via buyer
        user_bps = request.user.business_partners.all()
        order = get_object_or_404(PurchaseOrder, id=order_id, buyer__in=user_bps)
        
        if order.status not in ['completed', 'partially_received']:
            messages.error(request, _("This PO is not eligible for return. Only received orders can be returned."))
            return redirect('returns:vendor_select_order')
                
        items = order.items.all() # PurchaseOrderItem

    if request.method == 'POST':
        form = ReturnRequestForm(request.POST)
        
        selected_items = []
        has_errors = False
        
        # Iterate through POST data
        for item in items:
            if request.POST.get(f'item_{item.id}_selected'):
                try:
                    max_qty = item.quantity
                    if hasattr(item, 'quantity_received') and item.quantity_received > 0:
                         max_qty = item.quantity_received
                    
                    qty = int(request.POST.get(f'item_{item.id}_qty', 0))
                    
                    if qty > 0 and qty <= max_qty:
                        selected_items.append({
                            'item_id': item.id,
                            'quantity': qty,
                            'condition': request.POST.get(f'item_{item.id}_condition', 'new'),
                            'resolution': request.POST.get(f'item_{item.id}_resolution', 'refund')
                        })
                    else:
                        part_name = item.part.material_description if hasattr(item, 'part') and item.part else (getattr(item, 'part_description', 'Item'))
                        messages.error(request, f"Invalid quantity for {part_name}")
                        has_errors = True
                except ValueError:
                    has_errors = True
        
        if not selected_items:
            messages.error(request, _("Please select at least one item to return."))
            has_errors = True
            
        if not has_errors and form.is_valid():
            try:
                reason = form.cleaned_data['reason']
                rma = ReturnService.create_return_request(
                    user=request.user,
                    order=order,
                    items_data=selected_items,
                    reason=reason
                )
                messages.success(request, _("Return request submitted successfully."))
                return redirect('returns:vendor_return_detail', rma_number=rma.rma_number)
            except Exception as e:
                messages.error(request, f"Error creating return: {str(e)}")
    else:
        form = ReturnRequestForm()

    from business_partners.utils import get_user_currency

    context = {
        'order': order,
        'form': form,
        'items': items,
        'order_type': order_type,
        'currency': get_user_currency(request.user, request)
    }
    return render(request, 'returns/vendor/create_request.html', context)

@login_required
@vendor_required
def vendor_return_request_detail(request, rma_number):
    """Detail view of a specific return request for Vendor."""
    # Ensure the vendor is the one who requested it
    rma = get_object_or_404(ReturnRequest, rma_number=rma_number, requested_by=request.user)
    return render(request, 'returns/vendor/return_detail.html', {'rma': rma})


@login_required
@vendor_required
def vendor_return_manage(request, rma_number):
    """Vendor view to inspect and process a return."""
    vendor = get_vendor_context(request.user)
    rma = get_object_or_404(ReturnRequest, rma_number=rma_number, vendor=vendor)
    
    if request.method == 'POST':
        action = request.POST.get('action')
        
        try:
            if action == 'approve':
                if rma.status == 'requested':
                    rma.status = 'approved'
                    rma.save()
                    messages.success(request, f"RMA {rma.rma_number} approved.")
            
            elif action == 'receive':
                if rma.status in ['approved', 'shipped']:
                    rma.status = 'received'
                    rma.save()
                    messages.success(request, f"RMA {rma.rma_number} marked as received.")
                    
            elif action == 'inspect':
                # Process inspection results from form
                inspection_results = []
                for item in rma.items.all():
                    is_restockable = request.POST.get(f'item_{item.id}_restockable') == 'on'
                    notes = request.POST.get(f'item_{item.id}_notes', '')
                    inspection_results.append({
                        'return_item_id': item.id,
                        'is_restockable': is_restockable,
                        'notes': notes
                    })
                
                ReturnService.process_inspection(request.user, rma, inspection_results)
                messages.success(request, "Inspection results saved.")
                
            elif action == 'complete':
                if rma.status == 'inspected':
                    ReturnService.complete_return(request.user, rma)
                    messages.success(request, f"RMA {rma.rma_number} completed. Inventory and Finance updated.")
                    
            elif action == 'reject':
                rma.status = 'rejected'
                rma.admin_notes = request.POST.get('reject_reason', '')
                rma.save()
                messages.warning(request, f"RMA {rma.rma_number} rejected.")
                
        except Exception as e:
            messages.error(request, f"Error processing action: {str(e)}")
            
        return redirect('returns:vendor_manage', rma_number=rma.rma_number)

    return render(request, 'returns/vendor/return_manage.html', {'rma': rma})
