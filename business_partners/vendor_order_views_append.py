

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
    total = subtotal + tax_total
    
    context = {
        'order': order,
        'business_partner': vendor_partner,
        'vendor_items': vendor_items,
        'subtotal': subtotal,
        'tax_total': tax_total,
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
