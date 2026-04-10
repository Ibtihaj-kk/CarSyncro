from django.db.models import Q
from business_partners.utils import get_business_partner_for_user

def get_vendor_context(user):
    """
    Get the vendor (BusinessPartner) associated with the user.
    Handles both master vendor users and vendor employees.
    """
    # Check if user is a master vendor
    # Specifically look for a business partner with the 'vendor' role
    # and include 'pending' status for unapproved vendors
    business_partner = get_business_partner_for_user(
        user, 
        status=['active', 'pending'], 
        role_type='vendor'
    )
    if business_partner:
        return business_partner
    
    # Check if user is a vendor employee
    from .models import VendorEmployee
    employee = VendorEmployee.objects.select_related('vendor').filter(
        user=user, 
        is_active=True
    ).first()
    
    if employee:
        return employee.vendor
        
    return None

def apply_location_filter(user, queryset, part_field_prefix=''):
    """
    Applies location-based filtering to a queryset of parts or objects related to parts.
    Restricts vendor employees to their assigned locations.
    """
    if not user or user.is_staff or user.is_superuser:
        return queryset

    # Check if user is a vendor employee
    from .models import VendorEmployee
    vendor_employee = VendorEmployee.objects.filter(user=user, is_active=True).first()
    
    if not vendor_employee:
        # If not an employee, no filtering needed (assuming they are the owner/master)
        return queryset

    # Get employee locations
    employee_locations = vendor_employee.locations.filter(is_active=True).values_list('name', flat=True)
    
    if employee_locations:
        # Apply filter based on part fields
        prefix = f"{part_field_prefix}__" if part_field_prefix else ""
        location_filter = (
            Q(**{f"{prefix}plant__in": employee_locations}) | 
            Q(**{f"{prefix}storage_location__in": employee_locations}) | 
            Q(**{f"{prefix}warehouse_number__in": employee_locations})
        )
        return queryset.filter(location_filter)
    else:
        # If an employee has no locations assigned, they shouldn't see anything
        return queryset.none()
