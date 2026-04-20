"""Shared read-side selectors and runtime-scoped query helpers for vendors/customers."""

from django.contrib.auth import get_user_model
from django.db.models import CharField, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce

from .models import BusinessPartner

User = get_user_model()


def business_partner_queryset_for_user(user, status=None, role_type=None) -> QuerySet:
    """Return partner records for a user with optional status and role filtering."""
    if not user or not getattr(user, 'is_authenticated', False):
        return BusinessPartner.objects.none()

    queryset = BusinessPartner.objects.filter(user=user)
    if status:
        if isinstance(status, (list, tuple, set)):
            queryset = queryset.filter(status__in=status)
        else:
            queryset = queryset.filter(status=status)
    if role_type:
        queryset = queryset.filter(roles__role_type=role_type)

    return queryset.distinct().order_by('-created_at')


def get_business_partner_for_user(user, status=None, role_type=None):
    """Return the first matching partner for a user under the shared selection rules."""
    return business_partner_queryset_for_user(user, status=status, role_type=role_type).first()


def get_vendor_business_partner(user, status=('active', 'pending')):
    return get_business_partner_for_user(user, status=status, role_type='vendor')


def get_customer_business_partner(user, status='active'):
    return get_business_partner_for_user(user, status=status, role_type='customer')


def get_vendor_profile_for_user(user, status=('active', 'pending')):
    business_partner = get_vendor_business_partner(user, status=status)
    if not business_partner:
        return None
    return getattr(business_partner, 'vendor_profile', None)


def get_customer_profile_for_user(user, status='active'):
    business_partner = get_customer_business_partner(user, status=status)
    if not business_partner:
        return None
    return getattr(business_partner, 'customer_profile', None)


def get_vendor_partner_for_runtime_user(user):
    """Resolve the active vendor partner for either a vendor owner or vendor employee."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None

    from vendor_employees.utils import get_vendor_context

    return get_vendor_context(user)


def get_vendor_profile_for_runtime_user(user):
    business_partner = get_vendor_partner_for_runtime_user(user)
    if not business_partner:
        return None
    return getattr(business_partner, 'vendor_profile', None)


def get_vendor_currency_for_runtime_user(user, default='AED'):
    vendor_profile = get_vendor_profile_for_runtime_user(user)
    if vendor_profile and getattr(vendor_profile, 'preferred_currency', None):
        return vendor_profile.preferred_currency
    return default


def vendor_customer_queryset_for_runtime_user(user, vendor_partner):
    """Return customers visible to the current vendor runtime user."""
    base_filter = Q(orders__items__part__vendor=vendor_partner) | Q(business_partners__created_by=user)
    queryset = User.objects.filter(base_filter).exclude(business_partners__roles__role_type='vendor')

    from vendor_employees.models import VendorEmployee

    vendor_employee = VendorEmployee.objects.filter(user=user, is_active=True).first()
    if vendor_employee:
        employee_locations = list(vendor_employee.locations.filter(is_active=True).values_list('name', flat=True))
        if employee_locations:
            location_filter = (
                Q(business_partners__created_by=user) |
                Q(orders__items__part__plant__in=employee_locations) |
                Q(orders__items__part__storage_location__in=employee_locations) |
                Q(orders__items__part__warehouse_number__in=employee_locations)
            )
            queryset = queryset.filter(location_filter)
        else:
            queryset = queryset.filter(business_partners__created_by=user)

    return queryset.distinct()


def annotate_customer_bp_numbers(queryset):
    """Attach the most relevant customer BP number for list/detail presentation."""
    customer_bp_number_subquery = BusinessPartner.objects.filter(
        user=OuterRef('pk'),
        roles__role_type='customer',
    ).order_by('-created_at').values('bp_number')[:1]
    any_bp_number_subquery = BusinessPartner.objects.filter(
        user=OuterRef('pk'),
    ).order_by('-created_at').values('bp_number')[:1]

    return queryset.annotate(
        customer_bp_number=Coalesce(
            Subquery(customer_bp_number_subquery),
            Subquery(any_bp_number_subquery),
            output_field=CharField(),
        ),
    )


def runtime_user_can_access_customer(user, customer, vendor_partner):
    """Apply the shared vendor customer-access rule for runtime views."""
    from parts.models import Order
    from vendor_employees.utils import apply_location_filter

    order_filters = Q(customer=customer, items__part__vendor=vendor_partner)
    order_queryset = Order.objects.filter(order_filters)
    order_queryset = apply_location_filter(user, order_queryset, part_field_prefix='items__part')

    has_orders = order_queryset.exists()
    is_created_by_user = customer.business_partners.filter(created_by=user).exists()
    return has_orders or is_created_by_user


def runtime_user_is_logistics_for_vendor(user, vendor_partner):
    """Return whether the runtime user is an active logistics employee for the vendor."""
    from vendor_employees.models import VendorEmployee

    employee = VendorEmployee.objects.filter(
        user=user,
        vendor=vendor_partner,
        is_active=True,
    ).select_related('role').first()
    return bool(employee and employee.role and employee.role.name == 'Logistics')


def vendor_order_queryset_for_runtime_user(user, vendor_partner):
    """Return vendor-visible orders under runtime location and role restrictions."""
    from parts.models import Order
    from vendor_employees.utils import apply_location_filter

    queryset = Order.objects.filter(items__part__vendor=vendor_partner).exclude(status='created')
    queryset = apply_location_filter(user, queryset, part_field_prefix='items__part').distinct()

    if runtime_user_is_logistics_for_vendor(user, vendor_partner):
        queryset = queryset.filter(is_manual_sale=False)

    return queryset


def vendor_order_item_queryset_for_runtime_user(user, vendor_partner, queryset=None):
    """Return vendor-visible order items under runtime location restrictions."""
    from parts.models import OrderItem
    from vendor_employees.utils import apply_location_filter

    if queryset is None:
        queryset = OrderItem.objects.filter(part__vendor=vendor_partner)

    queryset = apply_location_filter(user, queryset, part_field_prefix='part')
    return queryset


def vendor_visible_order_item_queryset_for_runtime_user(user, vendor_partner, queryset=None):
    """Return vendor-visible order items with logistics retail restrictions applied."""
    queryset = vendor_order_item_queryset_for_runtime_user(user, vendor_partner, queryset=queryset)
    if runtime_user_is_logistics_for_vendor(user, vendor_partner):
        queryset = queryset.filter(order__is_manual_sale=False)
    return queryset


def vendor_part_queryset_for_runtime_user(user, vendor_partner, queryset=None):
    """Return vendor-visible parts under runtime location restrictions."""
    from parts.models import Part
    from vendor_employees.utils import apply_location_filter

    if queryset is None:
        queryset = Part.objects.filter(vendor=vendor_partner)

    queryset = apply_location_filter(user, queryset)
    return queryset


def vendor_reorder_notification_queryset_for_runtime_user(user, vendor_partner, queryset=None):
    """Return vendor-visible reorder notifications under runtime location restrictions."""
    from vendor_employees.utils import apply_location_filter
    from .models import ReorderNotification

    if queryset is None:
        queryset = ReorderNotification.objects.filter(vendor=vendor_partner)

    queryset = apply_location_filter(user, queryset, part_field_prefix='part')
    return queryset
