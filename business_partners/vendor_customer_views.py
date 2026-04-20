from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import ListView, DetailView, FormView
from django.db.models import Count, Q
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.db.models import Prefetch
from django.urls import reverse_lazy
from django.contrib import messages
from django.db import transaction
from decimal import Decimal
from parts.models import Order, OrderItem
from listings.models import VehicleListing
from .analytics import (
    get_order_item_material_tax_rate,
    get_order_item_total_usd,
    sum_order_items_total_usd,
)
from .models import BusinessPartner, BusinessPartnerRole
from .partner_services import provision_customer_partner
from .selectors import (
    annotate_customer_bp_numbers,
    get_vendor_profile_for_runtime_user,
    runtime_user_can_access_customer,
    vendor_customer_queryset_for_runtime_user,
)
from .forms import VendorCustomerCreateForm

User = get_user_model()

class VendorCustomerListView(LoginRequiredMixin, ListView):
    template_name = 'vendors/customers.html'
    context_object_name = 'customers'
    paginate_by = 20

    def _get_base_customer_queryset(self, user, vendor_partner):
        return vendor_customer_queryset_for_runtime_user(user, vendor_partner)

    def get_queryset(self):
        user = self.request.user
        vendor_profile = get_vendor_profile_for_runtime_user(user)
        if not vendor_profile:
            return User.objects.none()

        vendor_partner = vendor_profile.business_partner
        qs = self._get_base_customer_queryset(user, vendor_partner)

        # Search
        search = self.request.GET.get('search')
        if search:
            qs = qs.filter(
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(email__icontains=search)
            )

        # Annotate with stats specific to this vendor
        qs = annotate_customer_bp_numbers(qs).annotate(
            vendor_orders_count=Count(
                'orders',
                filter=Q(orders__items__part__vendor=vendor_partner),
                distinct=True
            ),
        )
        
        # Order by most recent join date by default
        return qs.order_by('-date_joined')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        vendor_profile = get_vendor_profile_for_runtime_user(user)
        if vendor_profile:
            context['vendor_profile'] = vendor_profile
            vendor_partner = vendor_profile.business_partner
            
            # Use the helper to get the same base queryset as the list
            base_qs = self._get_base_customer_queryset(user, vendor_partner)
            
            context['total_customers_count'] = base_qs.count()
            
            # Active customers
            context['active_customers'] = base_qs.filter(is_active=True).count()
            
            # New customers (this month)
            now = timezone.now()
            context['new_customers'] = base_qs.filter(
                date_joined__year=now.year,
                date_joined__month=now.month
            ).count()
            
            # Avg Spend
            total_revenue = Decimal('0.00')
            all_items = (
                OrderItem.objects.filter(
                    part__vendor=vendor_partner,
                    order__status__in=['delivered', 'shipped', 'processing'],
                )
                .select_related('part', 'order')
            )
            for item in all_items:
                total_revenue += get_order_item_total_usd(
                    item,
                    tax_rate_resolver=get_order_item_material_tax_rate,
                )
            
            # For average spend, we only count customers who have actually placed orders
            spending_customers_count = User.objects.filter(
                orders__items__part__vendor=vendor_partner
            ).distinct().count()
            
            context['avg_spend'] = round(total_revenue / spending_customers_count, 0) if spending_customers_count > 0 else 0
            
            context['search_query'] = self.request.GET.get('search', '')

            customers_page = context.get('customers')
            customers_list = list(customers_page) if customers_page else []
            customer_ids = [c.id for c in customers_list]

            page_items = (
                OrderItem.objects.filter(
                    order__customer_id__in=customer_ids,
                    part__vendor=vendor_partner,
                    order__status__in=['delivered', 'shipped', 'processing'],
                )
                .select_related('part', 'order')
            )

            totals_by_customer = {cid: Decimal('0.00') for cid in customer_ids}
            for item in page_items:
                totals_by_customer[item.order.customer_id] += get_order_item_total_usd(
                    item,
                    tax_rate_resolver=get_order_item_material_tax_rate,
                )

            for customer in customers_list:
                customer.vendor_total_spent = totals_by_customer.get(customer.id, Decimal('0.00'))

            vehicles_by_customer = {cid: {'count': 0, 'vins': []} for cid in customer_ids}
            customer_vehicles = (
                VehicleListing.objects.filter(user_id__in=customer_ids)
                .only('id', 'user_id', 'vin', 'make_id', 'model_id', 'year')
                .order_by('-created_at')
            )
            for vehicle in customer_vehicles:
                bucket = vehicles_by_customer.get(vehicle.user_id)
                if not bucket:
                    continue
                bucket['count'] += 1
                if vehicle.vin and len(bucket['vins']) < 3:
                    bucket['vins'].append(vehicle.vin)

            for customer in customers_list:
                vehicle_info = vehicles_by_customer.get(customer.id, {'count': 0, 'vins': []})
                customer.vendor_vehicles_count = vehicle_info['count']
                customer.vendor_vehicle_vins = vehicle_info['vins']
            
        return context

class VendorCustomerDetailView(LoginRequiredMixin, DetailView):
    model = User
    template_name = 'vendors/customer_detail.html'
    context_object_name = 'customer'

    def get_object(self):
        user_id = self.kwargs.get('pk')
        customer = get_object_or_404(User, pk=user_id)
        
        # Verify this customer belongs to the vendor
        user = self.request.user
        vendor_profile = get_vendor_profile_for_runtime_user(user)
        if not vendor_profile:
            raise PermissionDenied
            
        vendor_partner = vendor_profile.business_partner

        if not runtime_user_can_access_customer(user, customer, vendor_partner):
            raise PermissionDenied
            
        return customer

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor_profile = get_vendor_profile_for_runtime_user(self.request.user)
        customer = self.object
        
        if vendor_profile:
            vendor_partner = vendor_profile.business_partner

            # Get orders for this customer from this vendor
            from vendor_employees.utils import apply_location_filter
            item_qs = OrderItem.objects.filter(part__vendor=vendor_partner).select_related('part')
            item_qs = apply_location_filter(self.request.user, item_qs, part_field_prefix='part')
            
            vendor_items_prefetch = Prefetch(
                'items',
                queryset=item_qs,
                to_attr='vendor_items',
            )

            orders_qs = Order.objects.filter(
                customer=customer,
                items__part__vendor=vendor_partner,
            )
            orders_qs = apply_location_filter(self.request.user, orders_qs, part_field_prefix='items__part')
            
            orders = (
                orders_qs
                .distinct()
                .order_by('-created_at')
                .prefetch_related(vendor_items_prefetch)
            )

            orders_list = list(orders)
            total_spent = Decimal('0.00')
            for order in orders_list:
                items = getattr(order, 'vendor_items', []) or []
                order_total = sum_order_items_total_usd(
                    items,
                    tax_rate_resolver=get_order_item_material_tax_rate,
                )
                order.calculated_vendor_total = order_total
                order.vendor_items_count = len(items)
                if order.status in ['delivered', 'shipped', 'processing']:
                    total_spent += order_total
            
            context['orders'] = orders_list
            context['orders_count'] = len(orders_list)
            context['vendor_total_spent'] = total_spent

            customer_vehicles = (
                VehicleListing.objects.filter(user=customer)
                .select_related('make', 'model', 'body_type', 'fuel_type', 'transmission')
                .order_by('-created_at')
            )
            context['customer_vehicles'] = customer_vehicles
            context['customer_vehicles_count'] = customer_vehicles.count()
            
            # Last order date
            last_order = orders_list[0] if orders_list else None
            context['last_order_date'] = last_order.created_at if last_order else None
            
            context['vendor_profile'] = vendor_profile
            
        return context


class VendorCustomerVehicleDetailView(LoginRequiredMixin, DetailView):
    model = VehicleListing
    template_name = 'vendors/customer_vehicle_detail.html'
    context_object_name = 'vehicle'

    def get_object(self):
        customer_id = self.kwargs.get('customer_id')
        slug = self.kwargs.get('slug')
        customer = get_object_or_404(User, pk=customer_id)

        user = self.request.user
        vendor_profile = get_vendor_profile_for_runtime_user(user)
        if not vendor_profile:
            raise PermissionDenied

        vendor_partner = vendor_profile.business_partner
        if not runtime_user_can_access_customer(user, customer, vendor_partner):
            raise PermissionDenied

        vehicle = get_object_or_404(VehicleListing, slug=slug, user=customer)
        self.customer = customer
        return vehicle

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['customer'] = getattr(self, 'customer', None)
        vendor_profile = get_vendor_profile_for_runtime_user(self.request.user)
        if vendor_profile:
            context['vendor_profile'] = vendor_profile
        return context

class VendorCustomerCreateView(LoginRequiredMixin, FormView):
    """
    View for vendors to manually create customers.
    """
    template_name = 'vendors/customer_create.html'
    form_class = VendorCustomerCreateForm
    success_url = reverse_lazy('business_partners:vendor_customers_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor_profile = get_vendor_profile_for_runtime_user(self.request.user)
        if vendor_profile:
            context['vendor_profile'] = vendor_profile
        return context

    def form_valid(self, form):
        vendor_profile = get_vendor_profile_for_runtime_user(self.request.user)
        if not vendor_profile:
            messages.error(self.request, "Only vendors can create customers.")
            return redirect('business_partners:vendor_customers_list')

        try:
            with transaction.atomic():
                # Create user
                email = form.cleaned_data['email']
                first_name = form.cleaned_data['first_name']
                last_name = form.cleaned_data['last_name']
                phone_number = form.cleaned_data.get('phone_number', '')
                
                # Generate a random password since they are being created manually
                import secrets
                import string
                alphabet = string.ascii_letters + string.digits
                password = ''.join(secrets.choice(alphabet) for i in range(12))
                
                from users.models import UserRole
                user = User.objects.create_user(
                    email=email,
                    password=password,
                    first_name=first_name,
                    last_name=last_name,
                    phone_number=phone_number,
                    role=UserRole.CLIENT,
                    is_verified=True
                )
                
                # The signal in users/signals.py automatically assigns bp_number to User (IND type)
                # matching the registration process (e.g., BP-SA-IND-00000044).
                user.refresh_from_db()
                user_bp_number = user.bp_number
                
                # Generate series-wise BP number for BusinessPartner (e.g., BP000041)
                from core.bp_number_system import BPNumberSystem
                bp_system = BPNumberSystem()
                partner_bp_number = bp_system.generate_partner_bp_number()
                
                # Create BusinessPartner record
                bp_name = f"{first_name} {last_name}"

                business_partner, _ = provision_customer_partner(
                    user=user,
                    name=bp_name,
                    created_by=self.request.user,
                    partner_type='individual',
                    status='active',
                    email=email,
                    phone=phone_number,
                    customer_profile_defaults={},
                )
                if business_partner.bp_number != partner_bp_number:
                    business_partner.bp_number = partner_bp_number
                    business_partner.save(update_fields=['bp_number'])

                # Create UserProfile to match registration process
                from users.models import UserProfile
                UserProfile.objects.get_or_create(
                    user=user,
                    defaults={
                        'preferred_currency': 'AED' # Default or based on vendor?
                    }
                )
                
                messages.success(self.request, f"Customer {bp_name} created successfully.")
                return super().form_valid(form)
                
        except Exception as e:
            messages.error(self.request, f"Error creating customer: {str(e)}")
            return self.form_invalid(form)
