from functools import wraps
from django.shortcuts import redirect
from django.contrib import messages
from .models import VendorEmployee, VendorPagePermission, VendorRole, VendorRolePermission
from .utils import get_vendor_context
from business_partners.permissions import get_vendor_profile, pending_vendor_redirect_response

DEFAULT_PAGE_PERMISSIONS = [
    # Dashboard & General
    {'code': 'dashboard', 'name': 'Main Dashboard', 'category': 'General'},
    {'code': 'reports', 'name': 'Reports & Analytics', 'category': 'General'},
    {'code': 'settings', 'name': 'Vendor Settings', 'category': 'General'},
    
    # Finance
    {'code': 'finance.dashboard', 'name': 'Finance Dashboard', 'category': 'Finance'},
    {'code': 'finance.ledger', 'name': 'Finance Ledger (Wallet)', 'category': 'Finance'},
    {'code': 'finance.payouts', 'name': 'Payouts & Bank Details', 'category': 'Finance'},
    {'code': 'finance.taxes', 'name': 'Tax Summary', 'category': 'Finance'},
    {'code': 'finance.commissions', 'name': 'Commission Breakdown', 'category': 'Finance'},
    
    # Stock & Source
    {'code': 'stock.inventory', 'name': 'Inventory Management', 'category': 'Stock & Source'},
    {'code': 'stock.products', 'name': 'Product Management', 'category': 'Stock & Source'},
    {'code': 'stock.procurement', 'name': 'Procurement (Legacy)', 'category': 'Stock & Source'},
    
    # Procurement (B2B)
    {'code': 'procurement.buy', 'name': 'Procurement (Buying)', 'category': 'Procurement'},
    {'code': 'procurement.sell', 'name': 'Procurement (Selling)', 'category': 'Procurement'},
    
    # Sales
    {'code': 'sales.orders', 'name': 'Order Management', 'category': 'Sales'},
    {'code': 'sales.leads', 'name': 'Leads Management', 'category': 'Sales'},
    {'code': 'sales.discounts', 'name': 'Offers & Discounts', 'category': 'Sales'},

    # Marketing
    {'code': 'marketing.campaigns', 'name': 'Marketing Campaigns', 'category': 'Marketing'},
    
    # Team Management
    {'code': 'team.employees', 'name': 'Employee Management', 'category': 'Team Management'},
    {'code': 'team.roles', 'name': 'Role Management', 'category': 'Team Management'},
    {'code': 'team.locations', 'name': 'Location Management', 'category': 'Team Management'},
]

DEFAULT_ROLE_DEFINITIONS = [
    {
        'name': 'Owner',
        'description': 'Full access to all modules',
        'permissions': [
            {'code': 'dashboard', 'actions': ['view']},
            {'code': 'reports', 'actions': ['view']},
            {'code': 'settings', 'actions': ['view', 'edit']},
            {'code': 'finance.dashboard', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'finance.ledger', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'finance.payouts', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'finance.taxes', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'finance.commissions', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'stock.inventory', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'stock.products', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'stock.procurement', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'procurement.buy', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'procurement.sell', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'sales.orders', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'sales.leads', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'sales.discounts', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'marketing.campaigns', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'team.employees', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'team.roles', 'actions': ['view', 'create', 'edit', 'delete']},
            {'code': 'team.locations', 'actions': ['view', 'create', 'edit', 'delete']},
        ],
    },
    {
        'name': 'Manager',
        'description': 'Manage team and inventory',
        'permissions': [
            {'code': 'dashboard', 'actions': ['view']},
            {'code': 'reports', 'actions': ['view']},
            {'code': 'finance.dashboard', 'actions': ['view']},
            {'code': 'finance.ledger', 'actions': ['view']},
            {'code': 'stock.inventory', 'actions': ['view', 'create', 'edit']},
            {'code': 'stock.products', 'actions': ['view', 'create', 'edit']},
            {'code': 'sales.orders', 'actions': ['view', 'create', 'edit']},
            {'code': 'sales.leads', 'actions': ['view', 'create', 'edit']},
            {'code': 'team.employees', 'actions': ['view', 'create', 'edit']},
            {'code': 'team.locations', 'actions': ['view', 'create', 'edit']},
        ],
    },
    {
        'name': 'Logistics',
        'description': 'Access to E-Commerce Orders only',
        'permissions': [
            {'code': 'sales.orders', 'actions': ['view', 'edit']},
        ],
    },
    {
        'name': 'Viewer',
        'description': 'Read-only access',
        'permissions': [
            {'code': 'dashboard', 'actions': ['view']},
            {'code': 'reports', 'actions': ['view']},
            {'code': 'finance.dashboard', 'actions': ['view']},
            {'code': 'finance.ledger', 'actions': ['view']},
            {'code': 'stock.inventory', 'actions': ['view']},
            {'code': 'stock.products', 'actions': ['view']},
            {'code': 'sales.orders', 'actions': ['view']},
        ],
    },
]


def ensure_default_permissions():
    codes = [item['code'] for item in DEFAULT_PAGE_PERMISSIONS]
    existing = set(
        VendorPagePermission.objects.filter(vendor__isnull=True, code__in=codes).values_list('code', flat=True)
    )
    to_create = [
        VendorPagePermission(
            code=item['code'],
            name=item['name'],
            category=item['category']
        )
        for item in DEFAULT_PAGE_PERMISSIONS
        if item['code'] not in existing
    ]
    if to_create:
        VendorPagePermission.objects.bulk_create(to_create)


def ensure_default_roles(vendor, created_by=None):
    ensure_default_permissions()
    permissions_by_code = {
        permission.code: permission
        for permission in VendorPagePermission.objects.filter(vendor__isnull=True, is_active=True)
    }
    for definition in DEFAULT_ROLE_DEFINITIONS:
        role, created = VendorRole.objects.get_or_create(
            vendor=vendor,
            name=definition['name'],
            defaults={
                'description': definition['description'],
                'is_system': True,
                'created_by': created_by
            }
        )
        if created or VendorRolePermission.objects.filter(role=role).count() == 0:
            to_create = []
            for perm_def in definition['permissions']:
                code = perm_def['code']
                if code in permissions_by_code:
                    actions = perm_def['actions']
                    to_create.append(VendorRolePermission(
                        role=role,
                        permission=permissions_by_code[code],
                        can_view='view' in actions,
                        can_create='create' in actions,
                        can_edit='edit' in actions,
                        can_delete='delete' in actions
                    ))
            if to_create:
                VendorRolePermission.objects.bulk_create(to_create)


def is_vendor_master(user, vendor):
    if not vendor:
        return False
    return vendor.user_id == user.id


def user_has_permission(user, vendor, code, action='view'):
    if user.is_staff or user.is_superuser:
        return True
    if is_vendor_master(user, vendor):
        return True
    employee = VendorEmployee.objects.select_related('role').filter(
        user=user,
        vendor=vendor,
        is_active=True
    ).first()
    if not employee or not employee.role_id:
        return False
    
    return VendorRolePermission.objects.filter(
        role=employee.role,
        permission__code=code,
        permission__is_active=True,
        **{f'can_{action}': True}
    ).exists()


def vendor_permission_required(permission_code, action='view'):
    """
    Decorator for views that checks if the user has a specific vendor permission.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('login')
            
            vendor = get_vendor_context(request.user)
            if not vendor:
                messages.error(request, "You don't have vendor access.")
                return redirect('users:user-dashboard')

            vendor_profile = get_vendor_profile(request.user)
            pending_redirect = pending_vendor_redirect_response(request, vendor_profile)
            if pending_redirect:
                return pending_redirect
            
            if not user_has_permission(request.user, vendor, permission_code, action):
                messages.error(request, f"You don't have permission to {action} {permission_code}.")
                
                # If they are blocked from the dashboard itself, we need a smart fallback
                if permission_code == 'dashboard':
                    # Try to find ANY page they have access to
                    employee = VendorEmployee.objects.select_related('role').filter(user=request.user, vendor=vendor, is_active=True).first()
                    if employee and employee.role:
                        # Find the first permission they have 'view' access to
                        first_perm = VendorRolePermission.objects.filter(
                            role=employee.role, 
                            can_view=True,
                            permission__is_active=True
                        ).select_related('permission').first()
                        
                        if first_perm:
                            code = first_perm.permission.code
                            # Map codes to URL names (basic mapping)
                            url_map = {
                                'dashboard': 'business_partners:vendor_dashboard',
                                'settings': 'business_partners:vendor_settings',
                                'reports': 'business_partners:vendor_order_reports',
                                'finance.dashboard': 'business_partners:vendor_finance_dashboard',
                                'finance.ledger': 'business_partners:vendor_finance_ledger',
                                'finance.payouts': 'business_partners:vendor_payout_tracking',
                                'finance.taxes': 'business_partners:vendor_tax_summary',
                                'finance.commissions': 'business_partners:vendor_commission_breakdown',
                                'stock.inventory': 'business_partners:vendor_inventory_list',
                                'stock.products': 'business_partners:vendor_catalog_list',
                                'sales.orders': 'business_partners:vendor_orders_list',
                                'team.employees': 'vendor_employees:employee_list',
                                'team.roles': 'vendor_employees:role_list',
                                'team.locations': 'vendor_employees:location_list',
                            }
                            if code in url_map:
                                return redirect(url_map[code])
                    
                    # If absolutely no permissions or mapping failed, go to user dashboard
                    return redirect('users:user-dashboard')

                # Default fallback for other pages is dashboard
                return redirect('business_partners:vendor_dashboard')
            
            return view_func(request, *args, **kwargs)
        return _wrapped_view
    return decorator


class VendorPermissionRequiredMixin:
    """
    Mixin for class-based views that checks if the user has a specific vendor permission.
    """
    vendor_permission_code = None
    vendor_permission_action = 'view'

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        
        vendor = get_vendor_context(request.user)
        if not vendor:
            messages.error(request, "You don't have vendor access.")
            return redirect('users:user-dashboard')

        vendor_profile = get_vendor_profile(request.user)
        pending_redirect = pending_vendor_redirect_response(request, vendor_profile)
        if pending_redirect:
            return pending_redirect
        
        if self.vendor_permission_code and not user_has_permission(
            request.user, vendor, self.vendor_permission_code, self.vendor_permission_action
        ):
            messages.error(request, f"You don't have permission to {self.vendor_permission_action} {self.vendor_permission_code}.")
            return redirect('business_partners:vendor_dashboard')
        
        return super().dispatch(request, *args, **kwargs)
