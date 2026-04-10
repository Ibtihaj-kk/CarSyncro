from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.contrib import messages
from business_partners.models import BusinessPartner
from business_partners.permissions import get_vendor_profile, pending_vendor_redirect_response

class VendorPermissionMixin(LoginRequiredMixin):
    """
    Base mixin to ensure user is associated with a BusinessPartner.
    """
    def get_vendor(self):
        user = self.request.user
        # Logic adapted from existing vendor views
        
        # 1. Main Vendor Owner
        if hasattr(user, 'business_partners'):
            vendor = user.business_partners.filter(roles__role_type='vendor').first()
            if vendor:
                return vendor
        
        # 2. Vendor Employee
        if hasattr(user, 'vendor_employee'):
            return user.vendor_employee.vendor
            
        return None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
            
        self.vendor = self.get_vendor()
        if not self.vendor:
            messages.error(request, "You must be a Vendor to access this area.")
            return redirect('home')

        vendor_profile = get_vendor_profile(request.user)
        pending_redirect = pending_vendor_redirect_response(request, vendor_profile)
        if pending_redirect:
            return pending_redirect
            
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['vendor'] = self.vendor
        return context

class BuyerPermissionRequiredMixin(VendorPermissionMixin):
    """
    Ensures user has 'procurement.buy' permission.
    """
    def dispatch(self, request, *args, **kwargs):
        # Check parent first (sets self.vendor)
        parent_dispatch = super().dispatch(request, *args, **kwargs)
        if parent_dispatch.status_code != 200 and parent_dispatch.status_code is not None:
             # If parent redirected (e.g. login), return that
             return parent_dispatch

        user = request.user
        
        # 1. Main Vendor Owner has all permissions
        if hasattr(user, 'business_partners') and user.business_partners.filter(pk=self.vendor.pk).exists():
            return super(VendorPermissionMixin, self).dispatch(request, *args, **kwargs)
            
        # 2. Employee Check
        if hasattr(user, 'vendor_employee'):
            employee = user.vendor_employee
            # Check if role has permission
            # Permission code: 'procurement.buy'
            has_perm = employee.role.permissions.filter(code='procurement.buy').exists()
            if has_perm:
                return super(VendorPermissionMixin, self).dispatch(request, *args, **kwargs)
        
        messages.error(request, "You do not have permission to access Procurement (Buying) features.")
        return redirect('procurement:vendor_dashboard')

class SellerPermissionRequiredMixin(VendorPermissionMixin):
    """
    Ensures user has 'procurement.sell' permission.
    """
    def dispatch(self, request, *args, **kwargs):
        parent_dispatch = super().dispatch(request, *args, **kwargs)
        if parent_dispatch.status_code != 200 and parent_dispatch.status_code is not None:
             return parent_dispatch

        user = request.user
        
        # 1. Main Vendor Owner
        if hasattr(user, 'business_partners') and user.business_partners.filter(pk=self.vendor.pk).exists():
            return super(VendorPermissionMixin, self).dispatch(request, *args, **kwargs)
            
        # 2. Employee Check
        if hasattr(user, 'vendor_employee'):
            employee = user.vendor_employee
            has_perm = employee.role.permissions.filter(code='procurement.sell').exists()
            if has_perm:
                return super(VendorPermissionMixin, self).dispatch(request, *args, **kwargs)
        
        messages.error(request, "You do not have permission to access Sales features.")
        return redirect('procurement:vendor_dashboard')
