from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import ListView, DetailView, FormView
from django.db.models import Count, Sum, F, Q, OuterRef, Subquery, CharField
from django.db.models.functions import Coalesce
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
from .models import BusinessPartner, BusinessPartnerRole
from .utils import get_vendor_profile
from .forms import VendorCustomerCreateForm

User = get_user_model()

class VendorCustomerListView(LoginRequiredMixin, ListView):
    template_name = 'vendors/customers.html'
    context_object_name = 'customers'
    paginate_by = 20

    def _get_base_customer_queryset(self, user, vendor_partner):
        """Helper to get the base queryset of customers for this vendor/employee."""
        # Base filter: either they have orders from this vendor OR were created by this vendor
        base_filter = Q(orders__items__part__vendor=vendor_partner) | Q(business_partners__created_by=user)
        
        # Exclude users who are vendors
        qs = User.objects.filter(base_filter).exclude(business_partners__roles__role_type='vendor')
        
        # Apply location filter for vendor employees
        from vendor_employees.models import VendorEmployee
        vendor_employee = VendorEmployee.objects.filter(user=user, is_active=True).first()
        
        if vendor_employee:
            employee_locations = list(vendor_employee.locations.filter(is_active=True).values_list('name', flat=True))
            if employee_locations:
                # Keep customers created by the employee OR customers with orders in their locations
                location_filter = (
                    Q(business_partners__created_by=user) |
                    Q(orders__items__part__plant__in=employee_locations) | 
                    Q(orders__items__part__storage_location__in=employee_locations) | 
                    Q(orders__items__part__warehouse_number__in=employee_locations)
                )
                qs = qs.filter(location_filter)
            else:
                # Employee with no locations can only see customers they created themselves
                qs = qs.filter(business_partners__created_by=user)
        
        return qs.distinct()

    def get_queryset(self):
        user = self.request.user
        vendor_profile = get_vendor_profile(user)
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
        customer_bp_number_subquery = BusinessPartner.objects.filter(
            user=OuterRef('pk'),
            roles__role_type='customer',
        ).order_by('-created_at').values('bp_number')[:1]
        any_bp_number_subquery = BusinessPartner.objects.filter(
            user=OuterRef('pk'),
        ).order_by('-created_at').values('bp_number')[:1]

        qs = qs.annotate(
            vendor_orders_count=Count(
                'orders',
                filter=Q(orders__items__part__vendor=vendor_partner),
                distinct=True
            ),
            customer_bp_number=Coalesce(
                Subquery(customer_bp_number_subquery),
                Subquery(any_bp_number_subquery),
                output_field=CharField(),
            ),
        )
        
        # Order by most recent join date by default
        return qs.order_by('-date_joined')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        vendor_profile = get_vendor_profile(user)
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
            try:
                from core.models import ExchangeRate
                from decimal import Decimal as D
            except Exception:
                ExchangeRate = None
                D = Decimal

            def _tax_rate(order_item):
                tax_classification = getattr(order_item.part, 'tax_classification_material', None)
                if tax_classification == 'VAT_5':
                    return Decimal('0.05')
                if tax_classification in ('ZERO', 'EXEMPT'):
                    return Decimal('0.00')
                return Decimal('0.15')

            currency_rates_to_usd = {}

            def _unit_price_usd(order_item):
                original_currency_code = (getattr(order_item, 'original_currency_code', None) or getattr(order_item.part, 'original_currency', None) or 'USD').upper()
                if getattr(order_item, 'vendor_currency_amount', None):
                    vendor_amount = order_item.vendor_currency_amount
                    if getattr(order_item, 'locked_exchange_rate', None):
                        if original_currency_code == 'USD':
                            return vendor_amount
                        return vendor_amount * order_item.locked_exchange_rate
                    if original_currency_code == 'USD':
                        return vendor_amount
                    if ExchangeRate:
                        if original_currency_code not in currency_rates_to_usd:
                            currency_rates_to_usd[original_currency_code] = D(str(ExchangeRate.get_current_rate(original_currency_code, 'USD')))
                        return vendor_amount * currency_rates_to_usd[original_currency_code]
                    return order_item.price

                if original_currency_code == 'USD':
                    return order_item.part.standard_price
                if ExchangeRate:
                    if original_currency_code not in currency_rates_to_usd:
                        currency_rates_to_usd[original_currency_code] = D(str(ExchangeRate.get_current_rate(original_currency_code, 'USD')))
                    return order_item.part.standard_price * currency_rates_to_usd[original_currency_code]
                return order_item.price

            total_revenue = Decimal('0.00')
            all_items = (
                OrderItem.objects.filter(
                    part__vendor=vendor_partner,
                    order__status__in=['delivered', 'shipped', 'processing'],
                )
                .select_related('part', 'order')
            )
            for item in all_items:
                line_subtotal = (_unit_price_usd(item) or Decimal('0.00')) * item.quantity
                item_tax = getattr(item, 'tax_amount', None)
                if item_tax is None:
                    item_tax = line_subtotal * _tax_rate(item)
                total_revenue += line_subtotal + item_tax
            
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
                line_subtotal = (_unit_price_usd(item) or Decimal('0.00')) * item.quantity
                item_tax = getattr(item, 'tax_amount', None)
                if item_tax is None:
                    item_tax = line_subtotal * _tax_rate(item)
                totals_by_customer[item.order.customer_id] += line_subtotal + item_tax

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
        vendor_profile = get_vendor_profile(user)
        if not vendor_profile:
            raise PermissionDenied
            
        vendor_partner = vendor_profile.business_partner
        
        # Check if customer has orders with this vendor
        order_filters = Q(customer=customer, items__part__vendor=vendor_partner)
        
        # Location-based filtering for vendor employees
        from vendor_employees.utils import apply_location_filter
        order_qs = Order.objects.filter(order_filters)
        order_qs = apply_location_filter(user, order_qs, part_field_prefix='items__part')
        
        has_orders = order_qs.exists()
        
        # Check if customer was created by this user (e.g. manually added)
        is_created_by_user = customer.business_partners.filter(created_by=user).exists()
        
        if not has_orders and not is_created_by_user:
            raise PermissionDenied
            
        return customer

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor_profile = get_vendor_profile(self.request.user)
        customer = self.object
        
        if vendor_profile:
            vendor_partner = vendor_profile.business_partner

            try:
                from core.models import ExchangeRate
                from decimal import Decimal as D
            except Exception:
                ExchangeRate = None
                D = Decimal

            currency_rates_to_usd = {}

            def _tax_rate(order_item):
                tax_classification = getattr(order_item.part, 'tax_classification_material', None)
                if tax_classification == 'VAT_5':
                    return Decimal('0.05')
                if tax_classification in ('ZERO', 'EXEMPT'):
                    return Decimal('0.00')
                return Decimal('0.15')

            def _unit_price_usd(order_item):
                original_currency_code = (getattr(order_item, 'original_currency_code', None) or getattr(order_item.part, 'original_currency', None) or 'USD').upper()
                if getattr(order_item, 'vendor_currency_amount', None):
                    vendor_amount = order_item.vendor_currency_amount
                    if getattr(order_item, 'locked_exchange_rate', None):
                        if original_currency_code == 'USD':
                            return vendor_amount
                        return vendor_amount * order_item.locked_exchange_rate
                    if original_currency_code == 'USD':
                        return vendor_amount
                    if ExchangeRate:
                        if original_currency_code not in currency_rates_to_usd:
                            currency_rates_to_usd[original_currency_code] = D(str(ExchangeRate.get_current_rate(original_currency_code, 'USD')))
                        return vendor_amount * currency_rates_to_usd[original_currency_code]
                    return order_item.price

                if original_currency_code == 'USD':
                    return order_item.part.standard_price
                if ExchangeRate:
                    if original_currency_code not in currency_rates_to_usd:
                        currency_rates_to_usd[original_currency_code] = D(str(ExchangeRate.get_current_rate(original_currency_code, 'USD')))
                    return order_item.part.standard_price * currency_rates_to_usd[original_currency_code]
                return order_item.price
            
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
                order_total = Decimal('0.00')
                items = getattr(order, 'vendor_items', []) or []
                for item in items:
                    line_subtotal = (_unit_price_usd(item) or Decimal('0.00')) * item.quantity
                    item_tax = getattr(item, 'tax_amount', None)
                    if item_tax is None:
                        item_tax = line_subtotal * _tax_rate(item)
                    order_total += line_subtotal + item_tax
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
        vendor_profile = get_vendor_profile(user)
        if not vendor_profile:
            raise PermissionDenied

        vendor_partner = vendor_profile.business_partner
        order_filters = Q(customer=customer, items__part__vendor=vendor_partner)
        from vendor_employees.utils import apply_location_filter
        order_qs = Order.objects.filter(order_filters)
        order_qs = apply_location_filter(user, order_qs, part_field_prefix='items__part')
        has_orders = order_qs.exists()
        is_created_by_user = customer.business_partners.filter(created_by=user).exists()
        if not has_orders and not is_created_by_user:
            raise PermissionDenied

        vehicle = get_object_or_404(VehicleListing, slug=slug, user=customer)
        self.customer = customer
        return vehicle

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['customer'] = getattr(self, 'customer', None)
        vendor_profile = get_vendor_profile(self.request.user)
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
        vendor_profile = get_vendor_profile(self.request.user)
        if vendor_profile:
            context['vendor_profile'] = vendor_profile
        return context

    def form_valid(self, form):
        vendor_profile = get_vendor_profile(self.request.user)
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
                
                business_partner = BusinessPartner.objects.create(
                    bp_number=partner_bp_number,
                    name=bp_name,
                    type='individual',
                    status='active',
                    user=user,
                    created_by=self.request.user
                )

                # Create UserProfile to match registration process
                from users.models import UserProfile
                UserProfile.objects.get_or_create(
                    user=user,
                    defaults={
                        'preferred_currency': 'AED' # Default or based on vendor?
                    }
                )
                
                # Add Customer Role to BusinessPartner
                BusinessPartnerRole.objects.get_or_create(
                    business_partner=business_partner,
                    role_type='customer'
                )
                
                # Create Customer Profile
                from .models import CustomerProfile, ContactInfo
                CustomerProfile.objects.create(
                    business_partner=business_partner
                )
                
                # Add phone contact info if provided
                if phone_number:
                    ContactInfo.objects.create(
                        business_partner=business_partner,
                        contact_type='phone',
                        value=phone_number,
                        is_primary=True
                    )
                
                # Add email contact info
                ContactInfo.objects.create(
                    business_partner=business_partner,
                    contact_type='email',
                    value=email,
                    is_primary=True
                )
                
                messages.success(self.request, f"Customer {bp_name} created successfully.")
                return super().form_valid(form)
                
        except Exception as e:
            messages.error(self.request, f"Error creating customer: {str(e)}")
            return self.form_invalid(form)
