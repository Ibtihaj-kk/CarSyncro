"""
Vendor Inventory Management Views
Comprehensive inventory CRUD operations for vendor portal
"""

from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q, F, Sum, Count, Case, When, Value, Subquery, DecimalField
from django.db import transaction
from django.core.paginator import Paginator
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_POST, require_http_methods
from django.utils import timezone
from django.db.models import Exists, OuterRef
from datetime import datetime, timedelta
from decimal import Decimal
import csv
import io
from django.contrib.auth import get_user_model

User = get_user_model()

from parts.models import Part, Inventory, InventoryTransaction, OrderItem, Brand, Category, PartFieldConfiguration, Order
from business_partners.models import VendorProfile, BusinessPartner, BusinessPartnerRole, Address
from procurement.models import PurchaseOrder
from business_partners.permissions import get_vendor_profile, vendor_required
from vendor_employees.utils import get_vendor_context, apply_location_filter
from vendor_employees.permissions import vendor_permission_required
from parts.forms import InventoryForm, PartForm
from .forms import VendorPartForm, ManualSaleForm, OrderItemFormSet
from .catalog_models import CatalogItem
from core.models import Currency
from vendor_employees.models import VendorEmployee
import json
import re


@login_required
@vendor_required
@vendor_permission_required('sales.orders', action='create')
def manual_sale_create(request):
    """
    View for vendors to create manual sales (single or bulk).
    Applies wholesale pricing if quantity threshold is met.
    Restricts vendor employees to location-specific products.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    # Get all users who are either the vendor owner or employees of this vendor
    employee_user_ids = list(VendorEmployee.objects.filter(vendor=business_partner).values_list('user_id', flat=True))
    creator_ids = employee_user_ids + [business_partner.user_id]
    
    # Base filter: either they have orders from this vendor OR were created by this vendor/its employees
    base_filter = Q(orders__items__part__vendor=business_partner) | Q(business_partners__created_by_id__in=creator_ids)
    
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
    
    # Convert to list for JSON serialization if needed, or pass query directly if simple
    customers_list = list(existing_customers)
    
    if request.method == 'POST':
        form = ManualSaleForm(request.POST)
        formset = OrderItemFormSet(request.POST, vendor=business_partner, user=request.user)
        
        if form.is_valid() and formset.is_valid():
            try:
                with transaction.atomic():
                    order = form.save(commit=False)
                    order.is_manual_sale = True
                    
                    # Handle Customer Creation/Linking
                    guest_email = form.cleaned_data.get('guest_email')
                    if guest_email:
                        # Try to find existing user
                        try:
                            customer = User.objects.get(email__iexact=guest_email)
                            order.customer = customer
                        except User.DoesNotExist:
                            # Create new customer user
                            guest_name = form.cleaned_data.get('guest_name', '').strip()
                            guest_phone = form.cleaned_data.get('guest_phone', '')
                            
                            # Split name into first and last
                            name_parts = guest_name.split(' ', 1)
                            first_name = name_parts[0]
                            last_name = name_parts[1] if len(name_parts) > 1 else ''
                            
                            # Create user with unusable password
                            # Use _create_user directly or pass a dummy password to create_user
                            # Since create_user validates password presence
                            
                            # Option 1: Create empty user instance then set password
                            customer = User(
                                email=guest_email,
                                first_name=first_name,
                                last_name=last_name,
                                phone_number=guest_phone,
                                is_active=True,
                                role='client'
                            )
                            customer.set_unusable_password()
                            customer.save()
                            order.customer = customer
                            
                            # Create Business Partner for the new customer
                            # This will auto-generate the BP number via the model's save method
                            new_bp = BusinessPartner.objects.create(
                                name=f"{first_name} {last_name}".strip() or guest_email,
                                type='individual', # Assuming individual for manual sales customers
                                status='active',
                                user=customer,
                                created_by=request.user
                            )
                            
                            # Assign Customer Role
                            BusinessPartnerRole.objects.create(
                                business_partner=new_bp,
                                role_type='customer'
                            )
                            
                            # Create Contact Info
                            if guest_phone:
                                from business_partners.models import ContactInfo
                                ContactInfo.objects.create(
                                    business_partner=new_bp,
                                    contact_type='phone',
                                    value=guest_phone,
                                    is_primary=True
                                )
                            
                            from business_partners.models import ContactInfo
                            ContactInfo.objects.create(
                                business_partner=new_bp,
                                contact_type='email',
                                value=guest_email,
                                is_primary=True
                            )
                            
                            # Create Address
                            guest_address = form.cleaned_data.get('guest_address')
                            if guest_address:
                                Address.objects.create(
                                    business_partner=new_bp,
                                    address_type='shipping',
                                    street=guest_address,
                                    city='-', # Default
                                    country='SA', # Default
                                    is_primary=True
                                )
                    
                    # Set order currency to vendor's preferred currency
                    order.currency = vendor_profile.preferred_currency or 'USD'
                    
                    # Initialize total_price to 0 before saving to satisfy NOT NULL constraint
                    order.total_price = 0 
                    order.save()
                    
                    total_price = 0
                    items_to_save = []
                    
                    # Calculate Tax Info (needed for distribution)
                    tax_rate = form.cleaned_data.get('tax_rate')
                    if tax_rate is None:
                        tax_rate = Decimal('0.00')
                    
                    tax_type = form.cleaned_data.get('tax_type') or 'percent'
                    
                    # Calculate Discount Info
                    discount_value = getattr(order, 'discount_amount', Decimal('0.00'))
                    if discount_value is None:
                        discount_value = Decimal('0.00')
                        
                    discount_type = getattr(order, 'discount_type', 'percent')

                    for item_form in formset:
                        # Skip deleted forms and empty forms
                        if not item_form.cleaned_data:
                            continue
                            
                        if item_form.cleaned_data.get('DELETE'):
                            continue
                            
                        item = item_form.save(commit=False)
                        item.order = order
                        
                        part = item.part
                        qty = item.quantity
                        
                        # Determine pricing
                        retail_price = part.standard_price if part.standard_price else part.price
                        unit_price = retail_price
                        
                        # Apply wholesale logic
                        wholesale_price = part.wholesale_price
                        min_qty = part.minimum_order_quantity
                        
                        if not wholesale_price and part.standard_price and part.price:
                            wholesale_price = part.price

                        # Check if wholesale applies
                        if wholesale_price and min_qty and qty >= min_qty:
                            unit_price = wholesale_price
                            
                        # Set item price and calculate total
                        item.price = unit_price
                        item_total = unit_price * qty
                        
                        # Set currency fields to lock in vendor currency
                        item.vendor_currency_amount = unit_price
                        item.original_currency_code = order.currency
                        item.locked_exchange_rate = Decimal('1.000000')
                        
                        items_to_save.append(item)
                        total_price += item_total
                    
                    if not items_to_save:
                        messages.error(request, 'Please add at least one item to the sale.')
                        raise ValueError("No items in sale")
                    
                    # Calculate Total Tax
                    total_tax_amount = 0
                    if tax_rate > 0:
                        if tax_type == 'percent':
                            total_tax_amount = total_price * (tax_rate / 100)
                        else:
                            total_tax_amount = tax_rate

                    # Distribute tax to items and save
                    for item in items_to_save:
                        item_total = item.price * item.quantity
                        item_tax = 0
                        
                        if total_price > 0:
                            if tax_type == 'percent':
                                # Simple percentage calculation per item
                                item_tax = item_total * (tax_rate / 100)
                            else:
                                # Proportional distribution for fixed tax
                                ratio = item_total / total_price
                                item_tax = total_tax_amount * ratio
                        
                        item.tax_amount = item_tax
                        item.save()
                    
                    # Update order total and status
                    order.total_price = total_price
                    order.tax_amount = total_tax_amount
                    order.tax_rate = tax_rate
                    order.tax_type = tax_type
                    
                    # Calculate Discount
                    discount_amount = 0
                    if discount_value > 0:
                        if discount_type == 'percent':
                            discount_amount = total_price * (discount_value / 100)
                        else:
                            discount_amount = discount_value
                    
                    # Ensure total doesn't go below zero
                    grand_total = max(0, total_price + total_tax_amount - discount_amount)
                    
                    order.total_price = grand_total # Grand total
                    
                    order.status = 'confirmed' # Manual sales are typically confirmed immediately
                    order.save()
                    
                    # Reserve inventory instead of direct deduction to follow 2-phase commit
                    order.reserve_inventory()
                    
                    # Double-check location permissions for items (extra safety)
                    for item in items_to_save:
                        parts_qs = apply_location_filter(request.user, Part.objects.filter(id=item.part.id))
                        if not parts_qs.exists():
                            messages.error(request, f"You don't have permission to sell product from this location: {item.part.parts_number}")
                            raise ValueError(f"Location access denied for {item.part.parts_number}")

                    messages.success(request, f'Manual sale {order.order_number} created successfully.')
                    return redirect('business_partners:vendor_inventory_overview')
                    
            except Exception as e:
                messages.error(request, f'Error creating manual sale: {str(e)}')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = ManualSaleForm()
        formset = OrderItemFormSet(vendor=business_partner, user=request.user)
    
    # Get product data for JS calculations (Support AJAX and Pagination)
    available_parts = formset.forms[0].fields['part'].queryset if formset.forms else Part.objects.none()
    
    # Filter by search if provided
    search_query = request.GET.get('search', '').strip()
    if search_query:
        available_parts = available_parts.filter(
            Q(name__icontains=search_query) | 
            Q(sku__icontains=search_query)
        )
    
    # Pagination
    page_number = request.GET.get('page', 1)
    per_page = request.GET.get('per_page', 10)
    try:
        per_page = int(per_page)
        if per_page not in [10, 25, 50, 100]:
            per_page = 10
    except (ValueError, TypeError):
        per_page = 10
        
    paginator = Paginator(available_parts, per_page)
    page_obj = paginator.get_page(page_number)
    
    products_data = []
    for part in page_obj:
        # Determine pricing (mirroring POST logic)
        retail_price = part.standard_price if part.standard_price else part.price
        wholesale_price = part.wholesale_price
        if not wholesale_price and part.standard_price and part.price:
            wholesale_price = part.price
            
        products_data.append({
            'id': part.id,
            'name': part.name,
            'sku': part.sku,
            'quantity': part.quantity,
            'image_url': part.image.url if part.image else None,
            'price': float(retail_price or 0),
            'wholesale_price': float(wholesale_price) if wholesale_price else None,
            'minimum_order_quantity': float(part.minimum_order_quantity) if part.minimum_order_quantity else None,
        })

    # Return JSON for AJAX requests
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({
            'products': products_data,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'num_pages': paginator.num_pages,
            'current_page': page_obj.number,
        })

    context = {
        'form': form,
        'formset': formset,
        'vendor_profile': vendor_profile,
        'business_partner': business_partner,
        'products_json': json.dumps(products_data),
        'customers_json': json.dumps(customers_list), # Pass customers to template
        'pagination_meta': {
            'has_next': page_obj.has_next(),
            'num_pages': paginator.num_pages,
            'current_page': page_obj.number,
        }
    }
    return render(request, 'vendors/manual_sale.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='view')
def vendor_inventory_overview(request):
    """
    Overview page for vendor inventory features.
    """
    business_partner = get_vendor_context(request.user)
    if not business_partner:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    # Get vendor profile for context if needed
    vendor_profile = getattr(business_partner, 'vendor_profile', None)
    
    # Calculate statistics
    # 1. Order Amount (Total Revenue from confirmed/delivered orders)
    order_items = OrderItem.objects.filter(
        part__vendor=business_partner,
        order__status__in=['confirmed', 'processing', 'shipped', 'delivered']
    )
    
    # Filter for realized sales (delivered & paid)
    completed_order_items = OrderItem.objects.filter(
        part__vendor=business_partner,
        order__status='delivered',
        order__payment_status='completed'
    )
    
    # Location-based filtering for vendor employees
    order_items = apply_location_filter(request.user, order_items, part_field_prefix='part')
    completed_order_items = apply_location_filter(request.user, completed_order_items, part_field_prefix='part')
    
    total_revenue = completed_order_items.aggregate(
        total=Sum(F('price') * F('quantity'))
    )['total'] or 0
    
    # 2. Order Units (Total units sold - realized)
    total_units = completed_order_items.aggregate(total=Sum('quantity'))['total'] or 0
    
    # 3. Monthly Sales (Revenue last 30 days - realized)
    last_30_days = timezone.now() - timedelta(days=30)
    previous_30_days = timezone.now() - timedelta(days=60)
    
    monthly_sales = completed_order_items.filter(
        order__created_at__gte=last_30_days
    ).aggregate(
        total=Sum(F('price') * F('quantity'))
    )['total'] or 0
    
    prev_monthly_sales = completed_order_items.filter(
        order__created_at__gte=previous_30_days,
        order__created_at__lt=last_30_days
    ).aggregate(
        total=Sum(F('price') * F('quantity'))
    )['total'] or 0

    procurement_monthly_sales = PurchaseOrder.objects.filter(
        vendor=business_partner,
        status='completed',
        created_at__gte=last_30_days
    ).aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')

    procurement_prev_monthly_sales = PurchaseOrder.objects.filter(
        vendor=business_partner,
        status='completed',
        created_at__gte=previous_30_days,
        created_at__lt=last_30_days
    ).aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')

    monthly_sales = (monthly_sales or Decimal('0.00')) + procurement_monthly_sales
    prev_monthly_sales = (prev_monthly_sales or Decimal('0.00')) + procurement_prev_monthly_sales
    
    if prev_monthly_sales > 0:
        sales_growth = ((float(monthly_sales) - float(prev_monthly_sales)) / float(prev_monthly_sales)) * 100
    else:
        sales_growth = 100 if monthly_sales > 0 else 0
    
    # 4. Inventory Value (Current stock value)
    vendor_parts = Part.objects.filter(vendor=business_partner)
    
    # Location-based filtering for vendor employees
    vendor_parts = apply_location_filter(request.user, vendor_parts)

    # Calculate inventory value by converting each part's value to the target currency
    from core.models import ExchangeRate, Currency
    from business_partners.templatetags.vendor_currency import get_user_currency
    
    user_currency_code = get_user_currency(request.user, request) if request.user.is_authenticated else 'SAR'
    
    inventory_value = 0
    # Use iterator for memory efficiency if there are many parts
    # Inventory Value uses wholesale_price (cost), falling back to standard_price
    for part in vendor_parts.only('wholesale_price', 'standard_price', 'quantity', 'original_currency', 'moving_average_price'):
        # Use wholesale_price if available, otherwise fallback to standard_price
        price_to_use = part.moving_average_price or part.wholesale_price
        if price_to_use and part.quantity:
            part_value = price_to_use * part.quantity
            if part.original_currency != user_currency_code:
                try:
                    rate = ExchangeRate.get_current_rate(part.original_currency, user_currency_code)
                    part_value = part_value * Decimal(str(rate))
                except ValueError:
                    # Fallback if no rate found, keep original value or handle as needed
                    pass
            inventory_value += part_value
            
    active_parts_count = vendor_parts.filter(is_active=True).count()
    
    context = {
        'vendor_profile': vendor_profile,
        'business_partner': business_partner,
        'stats': {
            'total_revenue': total_revenue,
            'total_units': total_units,
            'monthly_sales': monthly_sales,
            'sales_growth': round(sales_growth, 1),
            'inventory_value': inventory_value,
            'active_parts_count': active_parts_count,
        }
    }
    return render(request, 'vendors/inventory_feature.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='view')
def vendor_inventory_list(request):
    """
    Main vendor inventory dashboard with comprehensive filtering and analytics.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    # Get all vendor parts with inventory data
    parts_queryset = Part.objects.filter(vendor=business_partner).select_related('inventory', 'category', 'brand')
    
    # Location-based filtering for vendor employees
    parts_queryset = apply_location_filter(request.user, parts_queryset)
    
    # Apply filters
    search_query = request.GET.get('search', '')
    if search_query:
        parts_queryset = parts_queryset.filter(
            Q(parts_number__icontains=search_query) |
            Q(material_description__icontains=search_query) |
            Q(manufacturer_part_number__icontains=search_query) |
            Q(manufacturer_oem_number__icontains=search_query)
        )
    
    # Stock status filter
    stock_status = request.GET.get('stock_status', '')
    if stock_status:
        if stock_status == 'in_stock':
            parts_queryset = parts_queryset.filter(quantity__gt=10)
        elif stock_status == 'low_stock':
            parts_queryset = parts_queryset.filter(quantity__gt=0, quantity__lte=10)
        elif stock_status == 'out_of_stock':
            parts_queryset = parts_queryset.filter(quantity=0)
        elif stock_status == 'below_safety':
            parts_queryset = parts_queryset.filter(
                safety_stock__isnull=False,
                quantity__lt=F('safety_stock')
            )
        elif stock_status == 'dead_stock':
            one_month_ago = timezone.now() - timedelta(days=30)
            recent_sale_exists = InventoryTransaction.objects.filter(
                inventory__part_id=OuterRef('pk'),
                transaction_type='sale',
                timestamp__gte=one_month_ago,
            )
            parts_queryset = parts_queryset.filter(quantity__gt=0).annotate(
                has_recent_sale=Exists(recent_sale_exists)
            ).filter(has_recent_sale=False)
    
    # Category filter
    category_filter = request.GET.get('category', '')
    if category_filter:
        parts_queryset = parts_queryset.filter(category_id=category_filter)
    
    # Brand filter
    brand_filter = request.GET.get('brand', '')
    if brand_filter:
        parts_queryset = parts_queryset.filter(brand_id=brand_filter)
    
    # Price range filter
    price_min = request.GET.get('price_min', '')
    price_max = request.GET.get('price_max', '')
    if price_min:
        parts_queryset = parts_queryset.filter(standard_price__gte=price_min)
    if price_max:
        parts_queryset = parts_queryset.filter(standard_price__lte=price_max)
    
    # Sorting
    sort_by = request.GET.get('sort', '-created_at')
    valid_sort_fields = [
        'parts_number', '-parts_number',
        'material_description', '-material_description',
        'standard_price', '-standard_price',
        'quantity', '-quantity',
        'created_at', '-created_at',
        'updated_at', '-updated_at'
    ]
    if sort_by in valid_sort_fields:
        parts_queryset = parts_queryset.order_by(sort_by)
    elif sort_by == 'price':
        parts_queryset = parts_queryset.order_by('standard_price')
    elif sort_by == '-price':
        parts_queryset = parts_queryset.order_by('-standard_price')
    else:
        sort_by = '-created_at'
        parts_queryset = parts_queryset.order_by(sort_by)
    
    per_page = 25
    per_page_raw = request.GET.get('per_page')
    if per_page_raw:
        try:
            per_page_candidate = int(per_page_raw)
        except (TypeError, ValueError):
            per_page_candidate = None

        if per_page_candidate in {10, 25, 50, 100}:
            per_page = per_page_candidate
    
    try:
        limit = int(request.GET.get('limit') or per_page)
    except (TypeError, ValueError):
        limit = per_page
    if limit not in {10, 25, 50, 100}:
        limit = per_page
    per_page = limit

    try:
        offset = int(request.GET.get('offset') or 0)
    except (TypeError, ValueError):
        offset = 0
    if offset < 0:
        offset = 0
    
    # Calculate inventory statistics
    total_parts = parts_queryset.count()
    
    # Calculate inventory value by converting each part's value to the target currency
    from core.models import ExchangeRate
    from business_partners.templatetags.vendor_currency import get_user_currency
    
    user_currency_code = get_user_currency(request.user, request) if request.user.is_authenticated else 'SAR'
    
    total_value = 0
    # Use iterator for memory efficiency
    # Removed .only() to avoid FieldError with select_related('category', 'brand')
    # Stock Value uses moving_avg_price (cost), falling back to price (purchase price)
    for part in parts_queryset.iterator():
        # Use moving_avg_price if available, falling back to price (purchase price)
        price_to_use = part.moving_average_price or part.price
        if price_to_use and part.quantity:
            part_value = price_to_use * part.quantity
            if part.original_currency != user_currency_code:
                try:
                    rate = ExchangeRate.get_current_rate(part.original_currency, user_currency_code)
                    part_value = part_value * Decimal(str(rate))
                except ValueError:
                    pass
            total_value += part_value
    
    # Stock status breakdown
    stock_stats = parts_queryset.aggregate(
        in_stock=Count(Case(When(quantity__gt=10, then=1))),
        low_stock=Count(Case(When(quantity__gt=0, quantity__lte=10, then=1))),
        out_of_stock=Count(Case(When(quantity=0, then=1))),
        below_safety=Count(Case(
            When(safety_stock__isnull=False, quantity__lt=F('safety_stock'), then=1)
        ))
    )
    
    one_month_ago = timezone.now() - timedelta(days=30)
    recent_sale_exists = InventoryTransaction.objects.filter(
        inventory__part_id=OuterRef('pk'),
        transaction_type='sale',
        timestamp__gte=one_month_ago,
    )
    dead_stock_count = parts_queryset.filter(quantity__gt=0).annotate(
        has_recent_sale=Exists(recent_sale_exists)
    ).filter(has_recent_sale=False).count()
    stock_stats['dead_stock'] = dead_stock_count
    
    # Get categories and brands for filters
    categories = parts_queryset.values('category__id', 'category__name').distinct().order_by('category__name')
    brands = parts_queryset.values('brand__id', 'brand__name').distinct().order_by('brand__name')

    if offset >= total_parts and total_parts > 0:
        offset = max(((total_parts - 1) // per_page) * per_page, 0)

    parts = list(parts_queryset[offset:offset + per_page])
    start_index = 0
    end_index = 0
    if total_parts > 0:
        start_index = offset + 1
        end_index = min(offset + len(parts), total_parts)

    total_pages = 1
    if per_page > 0:
        total_pages = max((total_parts + per_page - 1) // per_page, 1)
    current_page = (offset // per_page) + 1 if per_page > 0 else 1
    has_previous = offset > 0
    has_next = (offset + per_page) < total_parts
    prev_offset = max(offset - per_page, 0)
    next_offset = offset + per_page

    preserved_params = request.GET.copy()
    preserved_params.pop('offset', None)
    preserved_params.pop('page', None)
    preserved_params['per_page'] = str(per_page)
    preserved_params['limit'] = str(per_page)
    base_querystring = preserved_params.urlencode()
    
    context = {
        'vendor_profile': vendor_profile,
        'business_partner': business_partner,
        'parts': parts,
        'total_parts': total_parts,
        'total_value': total_value,
        'stock_stats': stock_stats,
        'incoming_stock': 0,  # Placeholder for incoming stock
        'categories': categories,
        'brands': brands,
        'search_query': search_query,
        'stock_status': stock_status,
        'category_filter': category_filter,
        'brand_filter': brand_filter,
        'price_min': price_min,
        'price_max': price_max,
        'sort_by': sort_by,
        'per_page': per_page,
        'offset': offset,
        'limit': per_page,
        'start_index': start_index,
        'end_index': end_index,
        'current_page': current_page,
        'total_pages': total_pages,
        'has_previous': has_previous,
        'has_next': has_next,
        'prev_offset': prev_offset,
        'next_offset': next_offset,
        'base_querystring': base_querystring,
    }
    
    # Check if this is an HTMX request
    if request.headers.get('HX-Request'):
        return render(request, 'vendors/inventory_management_table.html', context)
    
    return render(request, 'vendors/inventory_management.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='view')
def vendor_inventory_detail(request, part_id):
    """
    Detailed view of a specific part's inventory with transaction history.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    # Get the part and ensure it belongs to this vendor
    part = get_object_or_404(Part, id=part_id, vendor=business_partner)
    
    # Location-based access control for vendor employees
    parts_qs = apply_location_filter(request.user, Part.objects.filter(id=part_id))
    if not parts_qs.exists():
        messages.error(request, "You don't have permission to view inventory for this location.")
        return redirect('business_partners:vendor_inventory_list')
    
    # Get or create inventory record
    inventory, created = Inventory.objects.get_or_create(
        part=part,
        defaults={
            'stock': part.quantity,
            'reorder_level': 10,
            'last_restock_date': timezone.now() if part.quantity > 0 else None,
        }
    )
    
    # Get recent inventory transactions
    recent_transactions = InventoryTransaction.objects.filter(
        inventory=inventory
    ).select_related('order', 'created_by').order_by('-timestamp')[:50]
    
    # Calculate inventory metrics
    total_sold = InventoryTransaction.objects.filter(
        inventory=inventory,
        transaction_type='sale'
    ).aggregate(total=Sum('quantity_change'))['total'] or 0
    
    total_restocked = InventoryTransaction.objects.filter(
        inventory=inventory,
        transaction_type='restock'
    ).aggregate(total=Sum('quantity_change'))['total'] or 0
    
    # Get monthly transaction summary for the last 6 months
    six_months_ago = timezone.now() - timedelta(days=180)
    monthly_summary = InventoryTransaction.objects.filter(
        inventory=inventory,
        timestamp__gte=six_months_ago
    ).extra(
        select={'month': "TO_CHAR(timestamp, 'YYYY-MM')"}
    ).values('month', 'transaction_type').annotate(
        total_quantity=Sum('quantity_change'),
        transaction_count=Count('id')
    ).order_by('month', 'transaction_type')
    
    context = {
        'vendor_profile': vendor_profile,
        'business_partner': business_partner,
        'part': part,
        'inventory': inventory,
        'recent_transactions': recent_transactions,
        'total_sold': abs(total_sold),  # Make positive for display
        'total_restocked': total_restocked,
        'monthly_summary': monthly_summary,
        'created': created,
    }
    
    return render(request, 'business_partners/vendor_inventory_detail.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='edit')
def vendor_inventory_update(request, part_id):
    """
    Update inventory levels for a specific part.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    # Get the part and ensure it belongs to this vendor
    part = get_object_or_404(Part, id=part_id, vendor=business_partner)

    # Location-based access control for vendor employees
    parts_qs = apply_location_filter(request.user, Part.objects.filter(id=part_id))
    if not parts_qs.exists():
        messages.error(request, "You don't have permission to update inventory for this location.")
        return redirect('business_partners:vendor_inventory_list')

    # Get or create inventory record
    inventory, created = Inventory.objects.get_or_create(
        part=part,
        defaults={
            'stock': part.quantity,
            'reorder_level': 10,
            'last_restock_date': timezone.now() if part.quantity > 0 else None,
        }
    )
    
    if request.method == 'POST':
        form = InventoryForm(request.POST, instance=inventory)
        if form.is_valid():
            # Track the change
            old_stock = inventory.stock
            new_stock = form.cleaned_data['stock']
            
            # Save the inventory update
            inventory = form.save(commit=False)
            
            # Update the part quantity to match inventory
            if old_stock != new_stock:
                part.quantity = new_stock
                part.save()
                
                # Create inventory transaction record
                if old_stock != new_stock:
                    InventoryTransaction.objects.create(
                        inventory=inventory,
                        transaction_type='adjustment',
                        quantity_change=new_stock - old_stock,
                        previous_quantity=old_stock,
                        new_quantity=new_stock,
                        created_by=request.user,
                        notes=f"Manual inventory adjustment by {request.user.email}"
                    )
            
            inventory.save()
            
            messages.success(request, f'Inventory updated successfully for {part.material_description}.')
            return redirect('business_partners:vendor_inventory_detail', part_id=part.id)
    else:
        form = InventoryForm(instance=inventory)
    
    context = {
        'vendor_profile': vendor_profile,
        'business_partner': business_partner,
        'part': part,
        'inventory': inventory,
        'form': form,
        'created': created,
    }
    
    return render(request, 'business_partners/vendor_inventory_update.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='edit')
def vendor_inventory_bulk_update(request):
    """
    Bulk update inventory levels for multiple parts.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    if request.method == 'POST':
        # Get the selected parts and new quantities
        part_ids = request.POST.getlist('part_ids')
        quantities = request.POST.getlist('quantities')
        
        if not part_ids or not quantities:
            messages.error(request, 'No parts selected for update.')
            return redirect('business_partners:vendor_inventory_list')
        
        updated_count = 0
        error_count = 0
        
        with transaction.atomic():
            # Apply location-based filtering for vendor employees
            parts_to_update = Part.objects.filter(id__in=part_ids, vendor=business_partner)
            parts_to_update = apply_location_filter(request.user, parts_to_update)
            valid_part_ids = set(parts_to_update.values_list('id', flat=True))

            for part_id, new_quantity in zip(part_ids, quantities):
                try:
                    # Convert part_id to int for comparison if needed, or keep as string
                    # But the values_list returns integers usually
                    if int(part_id) not in valid_part_ids:
                        messages.warning(request, f'Access denied for part ID {part_id}.')
                        error_count += 1
                        continue

                    part = Part.objects.get(id=part_id, vendor=business_partner)
                    new_quantity = int(new_quantity)
                    
                    if new_quantity < 0:
                        messages.warning(request, f'Invalid quantity for {part.material_description}.')
                        error_count += 1
                        continue
                    
                    # Get or create inventory record
                    inventory, created = Inventory.objects.get_or_create(
                        part=part,
                        defaults={
                            'stock': part.quantity,
                            'reorder_level': 10,
                        }
                    )
                    
                    # Track the change
                    old_stock = inventory.stock
                    
                    # Update both part quantity and inventory stock
                    if old_stock != new_quantity:
                        part.quantity = new_quantity
                        part.save()
                        
                        inventory.stock = new_quantity
                        if new_quantity > old_stock:
                            inventory.last_restock_date = timezone.now()
                        inventory.save()
                        
                        # Create inventory transaction record
                        InventoryTransaction.objects.create(
                            inventory=inventory,
                            transaction_type='adjustment',
                            quantity_change=new_quantity - old_stock,
                            previous_quantity=old_stock,
                            new_quantity=new_quantity,
                            created_by=request.user,
                            notes=f"Bulk inventory update by {request.user.email}"
                        )
                    
                    updated_count += 1
                    
                except (Part.DoesNotExist, ValueError) as e:
                    messages.warning(request, f'Error updating part {part_id}: {str(e)}')
                    error_count += 1
        
        if updated_count > 0:
            messages.success(request, f'Successfully updated {updated_count} parts.')
        
        if error_count > 0:
            messages.warning(request, f'{error_count} parts could not be updated.')
        
        return redirect('business_partners:vendor_inventory_list')
    
    # If not POST, redirect to list view
    return redirect('business_partners:vendor_inventory_list')


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='edit')
def vendor_inventory_adjustment(request, part_id):
    """
    Quick inventory adjustment (add/remove stock) with reason tracking.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    # Get the part and ensure it belongs to this vendor
    part = get_object_or_404(Part, id=part_id, vendor=business_partner)
    
    # Location-based access control for vendor employees
    parts_qs = apply_location_filter(request.user, Part.objects.filter(id=part_id))
    if not parts_qs.exists():
        messages.error(request, "You don't have permission to adjust inventory for this location.")
        return redirect('business_partners:vendor_inventory_list')
    
    # Get or create inventory record
    inventory, created = Inventory.objects.get_or_create(
        part=part,
        defaults={
            'stock': part.quantity,
            'reorder_level': 10,
        }
    )
    
    if request.method == 'POST':
        adjustment_type = request.POST.get('adjustment_type')
        quantity = request.POST.get('quantity')
        reason = request.POST.get('reason', '')
        
        if not adjustment_type or not quantity:
            messages.error(request, 'Please provide all required fields.')
            return redirect('business_partners:vendor_inventory_detail', part_id=part.id)
        
        try:
            quantity = int(quantity)
            if quantity <= 0:
                messages.error(request, 'Quantity must be positive.')
                return redirect('business_partners:vendor_inventory_detail', part_id=part.id)
            
            old_stock = inventory.stock
            
            if adjustment_type == 'add':
                new_stock = old_stock + quantity
                transaction_type = 'restock'
            elif adjustment_type == 'remove':
                if quantity > old_stock:
                    messages.error(request, 'Cannot remove more stock than available.')
                    return redirect('business_partners:vendor_inventory_detail', part_id=part.id)
                new_stock = old_stock - quantity
                transaction_type = 'adjustment'
            else:
                messages.error(request, 'Invalid adjustment type.')
                return redirect('business_partners:vendor_inventory_detail', part_id=part.id)
            
            # Update both part quantity and inventory stock
            part.quantity = new_stock
            part.save()
            
            inventory.stock = new_stock
            if adjustment_type == 'add':
                inventory.last_restock_date = timezone.now()
            inventory.save()
            
            # Create inventory transaction record
            InventoryTransaction.objects.create(
                inventory=inventory,
                transaction_type=transaction_type,
                quantity_change=quantity if adjustment_type == 'add' else -quantity,
                previous_quantity=old_stock,
                new_quantity=new_stock,
                created_by=request.user,
                notes=f"Manual adjustment: {reason}"
            )
            
            messages.success(request, f'Inventory adjusted successfully. New stock level: {new_stock}')
            
        except ValueError:
            messages.error(request, 'Invalid quantity provided.')
        
        # Check for next parameter to redirect back to list if needed
        next_url = request.POST.get('next')
        if next_url:
            return redirect(next_url)
            
        return redirect('business_partners:vendor_inventory_detail', part_id=part.id)
    
    # If not POST, redirect to detail view
    return redirect('business_partners:vendor_inventory_detail', part_id=part.id)


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='view')
def vendor_inventory_export(request):
    """
    Export vendor inventory data to CSV or Excel format.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    # Get filtered data based on request parameters
    parts_queryset = Part.objects.filter(vendor=business_partner).select_related('inventory', 'category', 'brand')
    
    # Location-based filtering for vendor employees
    parts_queryset = apply_location_filter(request.user, parts_queryset)
    
    # Apply same filters as list view
    search_query = request.GET.get('search', '')
    if search_query:
        parts_queryset = parts_queryset.filter(
            Q(parts_number__icontains=search_query) |
            Q(material_description__icontains=search_query)
        )
    
    stock_status = request.GET.get('stock_status', '')
    if stock_status:
        if stock_status == 'in_stock':
            parts_queryset = parts_queryset.filter(quantity__gt=10)
        elif stock_status == 'low_stock':
            parts_queryset = parts_queryset.filter(quantity__gt=0, quantity__lte=10)
        elif stock_status == 'out_of_stock':
            parts_queryset = parts_queryset.filter(quantity=0)
    
    # Create CSV response
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="inventory_export_{timezone.now().strftime("%Y%m%d_%H%M%S")}.csv"'
    
    writer = csv.writer(response)
    
    # Write header
    writer.writerow([
        'Parts Number', 'Description', 'Category', 'Brand', 
        'Current Stock', 'Reorder Level', 'Safety Stock',
        'Cost (Wholesale)', 'Purchase Price', 'Selling Price (Standard)', 
        'Currency', 'Total Inventory Value', 'Stock Status', 'Last Restock Date'
    ])
    
    # Write data rows
    for part in parts_queryset:
        inventory = getattr(part, 'inventory', None)
        stock_status = 'In Stock'
        if part.quantity == 0:
            stock_status = 'Out of Stock'
        elif part.quantity <= 10:
            stock_status = 'Low Stock'
        elif part.safety_stock and part.quantity < part.safety_stock:
            stock_status = 'Below Safety'
        
        # Inventory Value uses wholesale_price (cost), falling back to standard_price
        price_to_use = part.wholesale_price or part.standard_price or 0
        total_value = price_to_use * part.quantity

        writer.writerow([
            part.parts_number,
            part.material_description,
            part.category.name if part.category else '',
            part.brand.name if part.brand else '',
            part.quantity,
            inventory.reorder_level if inventory else 10,
            part.safety_stock or '',
            part.wholesale_price or '',
            part.price or '',
            part.standard_price or '',
            part.original_currency or 'PKR',
            total_value,
            stock_status,
            inventory.last_restock_date.strftime('%Y-%m-%d') if inventory and inventory.last_restock_date else ''
        ])
    
    return response


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='edit')
def vendor_inventory_api(request, part_id):
    """
    API endpoint for quick inventory updates (AJAX).
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        return JsonResponse({'error': 'Vendor access required'}, status=403)
    
    business_partner = vendor_profile.business_partner
    
    # Get the part and ensure it belongs to this vendor
    try:
        parts_qs = Part.objects.filter(id=part_id, vendor=business_partner)
        
        # Location-based access control for vendor employees
        parts_qs = apply_location_filter(request.user, parts_qs)
        
        part = parts_qs.get()
    except Part.DoesNotExist:
        return JsonResponse({'error': 'Part not found or access denied'}, status=404)
    
    if request.method == 'POST':
        try:
            # Get or create inventory record
            inventory, created = Inventory.objects.get_or_create(
                part=part,
                defaults={
                    'stock': part.quantity,
                    'reorder_level': 10,
                }
            )
            
            # Get new quantity from request
            new_quantity = int(request.POST.get('quantity', part.quantity))
            
            if new_quantity < 0:
                return JsonResponse({'error': 'Quantity cannot be negative'}, status=400)
            
            old_stock = inventory.stock
            
            # Update both part quantity and inventory stock
            if old_stock != new_quantity:
                part.quantity = new_quantity
                part.save()
                
                inventory.stock = new_quantity
                if new_quantity > old_stock:
                    inventory.last_restock_date = timezone.now()
                inventory.save()
                
                # Create inventory transaction record
                InventoryTransaction.objects.create(
                    inventory=inventory,
                    transaction_type='adjustment',
                    quantity_change=new_quantity - old_stock,
                    previous_quantity=old_stock,
                    new_quantity=new_quantity,
                    created_by=request.user,
                    notes="Quick update via API"
                )
            
            return JsonResponse({
                'success': True,
                'new_quantity': new_quantity,
                'stock_status': 'In Stock' if new_quantity > 10 else 'Low Stock' if new_quantity > 0 else 'Out of Stock'
            })
            
        except ValueError:
            return JsonResponse({'error': 'Invalid quantity'}, status=400)
        except Exception as e:
            return JsonResponse({'error': str(e)}, status=500)
    
    # GET request - return current inventory data
    inventory = getattr(part, 'inventory', None)
    return JsonResponse({
        'part_id': part.id,
        'parts_number': part.parts_number,
        'description': part.material_description,
        'current_quantity': part.quantity,
        'reorder_level': inventory.reorder_level if inventory else 10,
        'stock_status': 'In Stock' if part.quantity > 10 else 'Low Stock' if part.quantity > 0 else 'Out of Stock'
    })


@login_required
@vendor_required
@vendor_permission_required('stock.inventory', action='view')
def vendor_inventory_alerts_json(request):
    """
    API endpoint for inventory alerts (AJAX).
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        return JsonResponse({'error': 'Vendor access required'}, status=403)
    
    business_partner = vendor_profile.business_partner
    
    from vendor_employees.utils import apply_location_filter
    
    # Get parts with stock issues
    out_of_stock_qs = apply_location_filter(request.user, Part.objects.filter(vendor=business_partner, quantity=0, is_active=True))
    out_of_stock = out_of_stock_qs.count()
    
    low_stock_qs = apply_location_filter(request.user, Part.objects.filter(
        vendor=business_partner, 
        quantity__gt=0, 
        quantity__lte=10, 
        is_active=True
    ))
    low_stock = low_stock_qs.count()
    
    below_safety_stock_qs = apply_location_filter(request.user, Part.objects.filter(
        vendor=business_partner,
        safety_stock__isnull=False,
        quantity__lt=F('safety_stock'),
        is_active=True
    ))
    below_safety_stock = below_safety_stock_qs.count()
    
    total_alerts = out_of_stock + low_stock + below_safety_stock
    return JsonResponse({
        'total_alerts': total_alerts,
        'out_of_stock': out_of_stock,
        'low_stock': low_stock,
        'below_safety_stock': below_safety_stock,
        'has_alerts': total_alerts > 0
    })


from vehicles.models import VehicleListing, VehicleModel, VehicleMake


def _get_vehicle_makes_for_form():
    master_make_names = [
        value.strip()
        for value in Brand.objects.filter(is_active=True).exclude(name__isnull=True).exclude(name__exact='').values_list('name', flat=True)
        if value and str(value).strip()
    ]
    if not master_make_names:
        return VehicleMake.objects.none()

    master_name_map = {name.lower(): name for name in master_make_names}
    existing_qs = VehicleMake.objects.filter(is_active=True)
    existing_name_map = {obj.name.strip().lower(): obj for obj in existing_qs if obj.name}

    for normalized_name, display_name in master_name_map.items():
        if normalized_name not in existing_name_map:
            VehicleMake.objects.create(name=display_name, is_active=True)

    return VehicleMake.objects.filter(name__in=list(master_name_map.values()), is_active=True).order_by('name')


def _generate_vehicle_sku(business_partner, brand_name='', model_name=''):
    partner_code = f"V{getattr(business_partner, 'id', 0):04d}"
    brand_token = re.sub(r'[^A-Z0-9]+', '', (brand_name or 'GEN').upper())[:4] or 'GEN'
    model_token = re.sub(r'[^A-Z0-9]+', '', (model_name or 'MOD').upper())[:4] or 'MOD'
    date_token = timezone.now().strftime('%y%m%d')
    base = f"{partner_code}-{brand_token}-{model_token}-{date_token}"

    existing = (
        VehicleListing.objects.filter(sku__startswith=base)
        .values_list('sku', flat=True)
    )
    existing_serials = set()
    for sku in existing:
        try:
            existing_serials.add(int(str(sku).split('-')[-1]))
        except (TypeError, ValueError):
            continue

    serial = 1
    while serial in existing_serials:
        serial += 1
    return f"{base}-{serial:03d}"


def _build_vehicle_catalog_dropdown_options(business_partner):
    catalog_queryset = CatalogItem.objects.select_related('category').filter(
        Q(vehicle_type__isnull=False) | Q(category__isnull=True)
    )
    catalog_items = list(catalog_queryset)
    dynamic_attribute_fields = [
        'primary_status',
        'secondary_status',
        'availability_status',
        'body_style',
        'doors',
        'vehicle_category',
        'procurement_type',
        'induction_type',
        'fuel_type',
        'fuel_delivery',
        'engine_layout',
        'emission_standard_spec',
        'transmission_type',
        'drivetrain_td',
        'rim_material',
        'headlamp_type',
        'fog_lights',
        'mirror_type',
        'door_handles',
        'seat_material',
        'navigation_availability',
        'ac_type',
        'seat_configuration',
        'cruise_control',
        'parking_sensors',
        'rear_camera',
        'position',
        'part_group',
    ]

    dynamic_attribute_options = {field_name: set() for field_name in dynamic_attribute_fields}

    def add_attribute_values(field_name, raw_value):
        if field_name not in dynamic_attribute_options or raw_value in (None, ''):
            return
        if isinstance(raw_value, list):
            values = raw_value
        else:
            values = str(raw_value).split(',')
        for value in values:
            normalized = str(value).strip()
            if normalized:
                dynamic_attribute_options[field_name].add(normalized)

    vehicle_types = sorted(
        {
            item.vehicle_type.strip()
            for item in catalog_items
            if item.vehicle_type and item.vehicle_type.strip()
        },
        key=lambda value: value.lower()
    )
    models = sorted(
        {
            item.model.strip()
            for item in catalog_items
            if item.model and item.model.strip()
        },
        key=lambda value: value.lower()
    )
    years = sorted(
        {
            str(item.year)
            for item in catalog_items
            if item.year is not None
        },
        key=lambda value: int(value),
        reverse=True
    )
    trims = sorted(
        {
            item.trim.strip()
            for item in catalog_items
            if item.trim and item.trim.strip()
        },
        key=lambda value: value.lower()
    )
    engines = sorted(
        {
            item.engine.strip()
            for item in catalog_items
            if item.engine and item.engine.strip()
        },
        key=lambda value: value.lower()
    )

    model_by_make = {}
    model_details = {}
    for item in catalog_items:
        make_name = (item.make or '').strip()
        model_name = (item.model or '').strip()
        trim_name = (item.trim or '').strip()
        engine_name = (item.engine or '').strip()
        year_name = str(item.year).strip() if item.year is not None else ''
        attribute_options = item.attribute_options or {}

        if make_name and model_name:
            model_by_make.setdefault(make_name, set()).add(model_name)

        if model_name:
            model_details.setdefault(model_name, {'years': set(), 'trims': set(), 'engines': set()})
            if year_name:
                model_details[model_name]['years'].add(year_name)
            if trim_name:
                model_details[model_name]['trims'].add(trim_name)
            if engine_name:
                model_details[model_name]['engines'].add(engine_name)

        for field_name in dynamic_attribute_fields:
            add_attribute_values(field_name, attribute_options.get(field_name))

    model_by_make = {
        make_key: sorted(model_set, key=lambda value: value.lower())
        for make_key, model_set in model_by_make.items()
    }
    model_details = {
        model_key: {
            'years': sorted(detail['years'], key=lambda value: int(value), reverse=True),
            'trims': sorted(detail['trims'], key=lambda value: value.lower()),
            'engines': sorted(detail['engines'], key=lambda value: value.lower()),
        }
        for model_key, detail in model_details.items()
    }
    dynamic_attribute_options = {
        field_name: sorted(values, key=lambda value: value.lower())
        for field_name, values in dynamic_attribute_options.items()
    }

    return {
        'categories': dynamic_attribute_options.get('vehicle_category', []),
        'vehicle_types': vehicle_types,
        'models': models,
        'years': years,
        'trims': trims,
        'engines': engines,
        'model_by_make': model_by_make,
        'model_details': model_details,
        **dynamic_attribute_options,
    }

@login_required
@vendor_required
@vendor_permission_required('stock.products', action='view')
def vendor_vehicle_dashboard(request):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')

    business_partner = vendor_profile.business_partner
    owner_vendor_profile = getattr(business_partner, 'vendor_profile', None)
    preferred_currency = (
        getattr(owner_vendor_profile, 'preferred_currency', None)
        or getattr(vendor_profile, 'preferred_currency', None)
        or 'AED'
    )
    vehicle_queryset = VehicleListing.objects.filter(vendor=business_partner, is_active=True)

    now = timezone.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous_month_end = month_start - timedelta(seconds=1)
    previous_month_start = previous_month_end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    display_price_expression = Case(
        When(price__isnull=False, then=F('price')),
        When(standard_price__isnull=False, then=F('standard_price')),
        default=Value(0),
        output_field=DecimalField(max_digits=14, decimal_places=2)
    )

    inventory_value = vehicle_queryset.aggregate(total=Sum(display_price_expression))['total'] or Decimal('0')
    active_vehicles_count = vehicle_queryset.filter(status='published').count()
    total_vehicles_in_stock = vehicle_queryset.count()
    available_vehicles = vehicle_queryset.filter(quantity__gt=0).count()
    monthly_vehicle_sales = vehicle_queryset.filter(
        status='sold',
        updated_at__gte=month_start
    ).aggregate(total=Sum(display_price_expression))['total'] or Decimal('0')
    previous_month_sales = vehicle_queryset.filter(
        status='sold',
        updated_at__gte=previous_month_start,
        updated_at__lte=previous_month_end
    ).aggregate(total=Sum(display_price_expression))['total'] or Decimal('0')

    if previous_month_sales and previous_month_sales != 0:
        sales_growth = ((monthly_vehicle_sales - previous_month_sales) / previous_month_sales) * 100
    else:
        sales_growth = Decimal('0')

    sold_queryset = vehicle_queryset.filter(status='sold', updated_at__isnull=False)
    sold_count = sold_queryset.count()
    if sold_count > 0:
        avg_days_on_market = int(sum(
            max((v.updated_at - v.created_at).days, 0) for v in sold_queryset.only('created_at', 'updated_at')
        ) / sold_count)
    else:
        avg_days_on_market = 0

    context = {
        'vendor_profile': vendor_profile,
        'preferred_currency': preferred_currency,
        'stats': {
            'vehicle_inventory_value': inventory_value,
            'active_vehicles_count': active_vehicles_count,
            'total_vehicles_in_stock': total_vehicles_in_stock,
            'available_vehicles': available_vehicles,
            'monthly_vehicle_sales': monthly_vehicle_sales,
            'sales_growth': sales_growth,
            'avg_days_on_market': avg_days_on_market,
        }
    }
    return render(request, 'vendors/vehicle_dashboard.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.products', action='view')
def vendor_vehicle_detail(request, vehicle_id):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')

    business_partner = vendor_profile.business_partner
    vehicle = get_object_or_404(
        VehicleListing.objects.select_related('brand', 'model'),
        id=vehicle_id,
        vendor=business_partner,
        is_active=True,
    )

    return render(request, 'vendors/vehicle_detail.html', {
        'vendor_profile': vendor_profile,
        'vehicle': vehicle,
    })


@login_required
@vendor_required
@vendor_permission_required('stock.products', action='view')
def vendor_vehicle_list(request):
    """
    List view for vendor's vehicles with filtering, search and pagination.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
        
    business_partner = vendor_profile.business_partner
    owner_vendor_profile = getattr(business_partner, 'vendor_profile', None)
    preferred_currency = (
        getattr(owner_vendor_profile, 'preferred_currency', None)
        or getattr(vendor_profile, 'preferred_currency', None)
        or 'AED'
    )
    
    display_price_expression = Case(
        When(price__isnull=False, then=F('price')),
        When(standard_price__isnull=False, then=F('standard_price')),
        default=Value(0),
        output_field=DecimalField(max_digits=14, decimal_places=2)
    )

    base_queryset = VehicleListing.objects.filter(vendor=business_partner, is_active=True).select_related('brand', 'model').annotate(
        display_price=display_price_expression
    )
    vehicles = base_queryset
    
    # Filter by location if applicable
    # vehicles = apply_location_filter(request.user, vehicles)  # Add later if location filtering applies to vehicles
    
    # Filtering
    search_query = request.GET.get('search', '')
    if search_query:
        vehicles = vehicles.filter(
            Q(vin_number__icontains=search_query) |
            Q(sku__icontains=search_query) |
            Q(name__icontains=search_query) |
            Q(brand__name__icontains=search_query) |
            Q(model__name__icontains=search_query)
        )
        
    make_filter = request.GET.get('make', '')
    if make_filter:
        vehicles = vehicles.filter(brand__name=make_filter)
        
    status_filter = request.GET.get('status', '')
    if status_filter:
        vehicles = vehicles.filter(status=status_filter)
        
    # Order by newest first
    vehicles = vehicles.order_by('-created_at')

    # Calculate stats from complete vendor inventory (not filtered page state)
    total_vehicles = base_queryset.count()
    total_value = base_queryset.aggregate(total=Sum('display_price'))['total'] or Decimal('0')
    draft_count = base_queryset.filter(status='draft').count()
    published_count = base_queryset.filter(status='published').count()
    
    # Available makes for filter dropdown
    makes = base_queryset.exclude(brand__isnull=True).values_list('brand__name', flat=True).distinct().order_by('brand__name')

    # Pagination
    paginator = Paginator(vehicles, 20)  # 20 per page
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    context = {
        'vehicles': page_obj,
        'total_vehicles': total_vehicles,
        'total_value': total_value,
        'draft_count': draft_count,
        'published_count': published_count,
        'makes': makes,
        'preferred_currency': preferred_currency,
        'vendor_profile': vendor_profile,
    }
    
    return render(request, 'vendors/vehicle_list.html', context)


@login_required
@vendor_required
@vendor_permission_required('stock.products', action='delete')
@require_http_methods(["POST", "DELETE"])
def vendor_vehicle_delete(request, vehicle_id):
    """
    Delete a vehicle listing.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        return JsonResponse({'success': False, 'error': 'Unauthorized'}, status=403)
        
    business_partner = vendor_profile.business_partner
    
    try:
        vehicle = get_object_or_404(VehicleListing, id=vehicle_id, vendor=business_partner)
        vehicle_name = vehicle.name
        vehicle.delete()
        
        # If it's an AJAX request (like fetch API)
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.headers.get('accept') == 'application/json':
            return JsonResponse({
                'success': True,
                'message': f'Vehicle "{vehicle_name}" deleted successfully.'
            })
            
        messages.success(request, f'Vehicle "{vehicle_name}" deleted successfully.')
        return redirect('business_partners:vendor_vehicles_list')
        
    except Exception as e:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.headers.get('accept') == 'application/json':
            return JsonResponse({'success': False, 'error': str(e)}, status=400)
            
        messages.error(request, f'Error deleting vehicle: {str(e)}')
        return redirect('business_partners:vendor_vehicles_list')


@login_required
@vendor_required
@require_http_methods(["POST"])
@vendor_permission_required('stock.products', action='edit')
def vendor_vehicles_bulk_status_update(request):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')

    business_partner = vendor_profile.business_partner
    new_status = request.POST.get('status')
    vehicle_ids = request.POST.getlist('vehicle_ids')

    if new_status not in ['draft', 'published', 'sold', 'archived']:
        messages.error(request, 'Invalid status.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_vehicles_list'))

    if not vehicle_ids:
        messages.error(request, 'No vehicles selected.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_vehicles_list'))

    vehicles = VehicleListing.objects.filter(id__in=vehicle_ids, vendor=business_partner, is_active=True)
    updated_count = vehicles.update(status=new_status)

    messages.success(request, f'Updated status to {new_status} for {updated_count} vehicle(s).')
    return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_vehicles_list'))


@login_required
@vendor_required
@require_http_methods(["POST"])
@vendor_permission_required('stock.products', action='delete')
def vendor_vehicles_bulk_delete(request):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')

    business_partner = vendor_profile.business_partner
    vehicle_ids = request.POST.getlist('vehicle_ids')

    if not vehicle_ids:
        messages.error(request, 'No vehicles selected for deletion.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_vehicles_list'))

    vehicles = VehicleListing.objects.filter(id__in=vehicle_ids, vendor=business_partner, is_active=True)
    deleted_count, _ = vehicles.delete()

    if deleted_count > 0:
        messages.success(request, f'Successfully deleted {deleted_count} vehicle(s).')
    else:
        messages.warning(request, 'No vehicles were deleted.')

    return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_vehicles_list'))


@login_required
@vendor_required
@vendor_permission_required('stock.products', action='create')
def add_vehicle(request):
    """
    View for vendors to add new vehicle listings with draft/publish functionality.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    vehicle_makes = _get_vehicle_makes_for_form()
    owner_vendor_profile = getattr(business_partner, 'vendor_profile', None)
    preferred_currency = (
        getattr(owner_vendor_profile, 'preferred_currency', None)
        or getattr(vendor_profile, 'preferred_currency', None)
        or 'AED'
    )
    
    # Get available currencies for dropdown
    from core.models import Currency
    available_currencies = Currency.objects.filter(is_active=True)
    
    # Get vendor locations
    from vendor_employees.models import VendorLocation, StorageLocation
    location_qs = VendorLocation.objects.filter(vendor=business_partner, is_active=True)
    
    # Filter locations for vendor employees
    if request.user and not (request.user.is_staff or request.user.is_superuser):
        vendor_employee = getattr(request.user, 'vendor_employee', None)
        if vendor_employee and vendor_employee.is_active:
            location_qs = vendor_employee.locations.filter(is_active=True)
            
    plants = location_qs.order_by('name')
    
    # Get all storage locations for the allowed plants
    storage_locations = StorageLocation.objects.filter(plant__in=plants, is_active=True).order_by('name')
    catalog_master_options = _build_vehicle_catalog_dropdown_options(business_partner)
    
    if request.method == 'POST':
        post_data = request.POST.copy()
        
        # Extract core fields
        vin_number = post_data.get('vin_number')
        name = post_data.get('name')
        brand_id = post_data.get('brand')
        model_name = post_data.get('model')
        vehicle_category = post_data.get('vehicle_category', '')
        model_year_value = post_data.get('year', '')
        trim_value = post_data.get('trim', '')
        engine_type_value = post_data.get('engine_type', '')
        
        try:
            if vehicle_category and vehicle_category not in catalog_master_options.get('vehicle_category', []):
                raise ValueError('Selected category is not in master catalog values.')
            if model_name and model_name not in catalog_master_options.get('models', []):
                raise ValueError('Selected model is not in master catalog values.')
            if model_year_value and str(model_year_value) not in catalog_master_options.get('years', []):
                raise ValueError('Selected year is not in master catalog values.')
            if trim_value and trim_value not in catalog_master_options.get('trims', []):
                raise ValueError('Selected trim is not in master catalog values.')
            if engine_type_value and engine_type_value not in catalog_master_options.get('engines', []):
                raise ValueError('Selected engine is not in master catalog values.')

            # Handle Brand (now actually pointing to VehicleMake ID from the form)
            brand_obj = None
            if brand_id:
                brand_obj = VehicleMake.objects.get(id=brand_id)
            
            # Handle Model
            model_obj = None
            if brand_obj and model_name:
                model_obj, _ = VehicleModel.objects.get_or_create(
                    brand=brand_obj,
                    name=model_name,
                    defaults={'is_active': True}
                )
            sku = _generate_vehicle_sku(
                business_partner=business_partner,
                brand_name=brand_obj.name if brand_obj else '',
                model_name=model_name or '',
            )
            
            # Create listing
            listing = VehicleListing(
                vendor=business_partner,
                brand=brand_obj,
                model=model_obj,
                vin_number=vin_number,
                sku=sku,
                name=name,
                number_plate=post_data.get('number_plate', ''),
                material_description=post_data.get('material_description', ''),
                material_description_ar=post_data.get('material_description_ar', ''),
                current_mileage=int(post_data.get('current_mileage') or 0),
                vehicle_type=post_data.get('vehicle_type', ''),
                primary_status=post_data.get('primary_status', ''),
                secondary_status=post_data.get('secondary_status', ''),
                availability_status=post_data.get('availability_status', ''),
                moving_average_price=post_data.get('moving_average_price') or None,
                cost_price=post_data.get('cost_price') or None,
                support_value=post_data.get('support_value') or None,
                standard_price=post_data.get('standard_price') or 0,
                price=post_data.get('price') or None,
                original_currency=preferred_currency,
                quantity=int(post_data.get('quantity') or 1),
                valuation_class=post_data.get('valuation_class', ''),
                sales_organization=post_data.get('sales_organization', ''),
                distribution_channel=post_data.get('distribution_channel', ''),
                tax_classification_material=post_data.get('tax_classification_material', ''),
                item_category_group=post_data.get('item_category_group', ''),
                plant=post_data.get('plant', ''),
                warehouse_number=post_data.get('warehouse_number', ''),
                storage_bin=post_data.get('storage_bin', ''),
                gross_weight=post_data.get('gross_weight') or None,
                net_weight=post_data.get('net_weight') or None,
                warranty_period=post_data.get('warranty_period', ''),
                transportation_group=post_data.get('transportation_group', ''),
                inventory_threshold=int(post_data.get('inventory_threshold') or 0),
                mrp_type=post_data.get('mrp_type', ''),
                mrp_controller=post_data.get('mrp_controller', ''),
                procurement_type=post_data.get('procurement_type', ''),
                planned_delivery_time_days=post_data.get('planned_delivery_time_days') or None,
                availability_check=post_data.get('availability_check', ''),
                status=post_data.get('status', 'draft')
            )
            
            # Handle media
            if 'image' in request.FILES:
                listing.image = request.FILES['image']
            listing.video_url = post_data.get('video_url', '')
            
            # Build catalog_data from all other form fields
            standard_fields = [
                'csrfmiddlewaretoken', 'status', 'vin_number', 'sku', 'name', 'brand', 'model',
                'material_description', 'material_description_ar', 'current_mileage',
                'vehicle_type', 'primary_status', 'secondary_status', 'availability_status',
                'moving_average_price', 'cost_price', 'support_value', 'standard_price', 'price', 'original_currency',
                'quantity', 'valuation_class', 'sales_organization', 'distribution_channel',
                'tax_classification_material', 'item_category_group', 'plant', 'warehouse_number',
                'storage_bin', 'gross_weight', 'net_weight', 'warranty_period', 'transportation_group',
                'inventory_threshold', 'mrp_type', 'mrp_controller', 'procurement_type',
                'planned_delivery_time_days', 'availability_check', 'video_url', 'image'
            ]
            
            catalog_data = {}
            for key, value in post_data.items():
                if key not in standard_fields:
                    # Handle multiple values (like checkboxes)
                    values = post_data.getlist(key)
                    if len(values) > 1:
                        catalog_data[key] = values
                    else:
                        catalog_data[key] = value
            catalog_data['currency_comm'] = preferred_currency
                        
            listing.catalog_data = catalog_data
            listing.save()
            
            messages.success(request, f'Vehicle "{listing.name}" saved successfully as {listing.status}.')
            return redirect('business_partners:vendor_vehicle_dashboard')
            
        except Exception as e:
            messages.error(request, f'Error saving vehicle: {str(e)}')
            
    return render(request, 'vendors/add_vehicle.html', {
        'vendor_profile': vendor_profile,
        'vehicle_makes': vehicle_makes,
        'available_currencies': available_currencies,
        'preferred_currency': preferred_currency,
        'plants': plants,
        'storage_locations': storage_locations,
        'catalog_master_options': catalog_master_options,
        'action': 'Add',
        'vehicle_prefill': {},
    })

@login_required
@vendor_required
@vendor_permission_required('stock.products', action='edit')
def vendor_vehicle_edit(request, vehicle_id):
    """
    View for vendors to edit an existing vehicle listing.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    owner_vendor_profile = getattr(business_partner, 'vendor_profile', None)
    preferred_currency = (
        getattr(owner_vendor_profile, 'preferred_currency', None)
        or getattr(vendor_profile, 'preferred_currency', None)
        or 'AED'
    )
    
    # Get the vehicle and ensure it belongs to this vendor
    vehicle = get_object_or_404(VehicleListing, id=vehicle_id, vendor=business_partner, is_active=True)
    
    vehicle_makes = _get_vehicle_makes_for_form()
    
    # Get available currencies for dropdown
    from core.models import Currency
    available_currencies = Currency.objects.filter(is_active=True)
    
    # Get vendor locations
    from vendor_employees.models import VendorLocation, StorageLocation
    location_qs = VendorLocation.objects.filter(vendor=business_partner, is_active=True)
    
    if request.user and not (request.user.is_staff or request.user.is_superuser):
        vendor_employee = getattr(request.user, 'vendor_employee', None)
        if vendor_employee and vendor_employee.is_active:
            location_qs = vendor_employee.locations.filter(is_active=True)
            
    plants = location_qs.order_by('name')
    storage_locations = StorageLocation.objects.filter(plant__in=plants, is_active=True).order_by('name')
    catalog_master_options = _build_vehicle_catalog_dropdown_options(business_partner)
    
    if request.method == 'POST':
        post_data = request.POST.copy()
        
        # Update core fields
        vehicle.vin_number = post_data.get('vin_number')
        vehicle.sku = post_data.get('sku')
        vehicle.name = post_data.get('name')
        vehicle.number_plate = post_data.get('number_plate', '')
        
        brand_id = post_data.get('brand')
        model_name = post_data.get('model')
        vehicle_category = post_data.get('vehicle_category', '')
        model_year_value = post_data.get('year', '')
        trim_value = post_data.get('trim', '')
        engine_type_value = post_data.get('engine_type', '')
        
        try:
            if vehicle_category and vehicle_category not in catalog_master_options.get('vehicle_category', []):
                raise ValueError('Selected category is not in master catalog values.')
            if model_name and model_name not in catalog_master_options.get('models', []):
                raise ValueError('Selected model is not in master catalog values.')
            if model_year_value and str(model_year_value) not in catalog_master_options.get('years', []):
                raise ValueError('Selected year is not in master catalog values.')
            if trim_value and trim_value not in catalog_master_options.get('trims', []):
                raise ValueError('Selected trim is not in master catalog values.')
            if engine_type_value and engine_type_value not in catalog_master_options.get('engines', []):
                raise ValueError('Selected engine is not in master catalog values.')

            if brand_id:
                vehicle.brand = VehicleMake.objects.get(id=brand_id)
            
            if vehicle.brand and model_name:
                model_obj, _ = VehicleModel.objects.get_or_create(
                    brand=vehicle.brand,
                    name=model_name,
                    defaults={'is_active': True}
                )
                vehicle.model = model_obj
            if not vehicle.sku:
                vehicle.sku = _generate_vehicle_sku(
                    business_partner=business_partner,
                    brand_name=vehicle.brand.name if vehicle.brand else '',
                    model_name=model_name or '',
                )
            
            # Update regular fields
            vehicle.material_description = post_data.get('material_description', '')
            vehicle.material_description_ar = post_data.get('material_description_ar', '')
            vehicle.current_mileage = int(post_data.get('current_mileage') or 0)
            vehicle.vehicle_type = post_data.get('vehicle_type', '')
            vehicle.primary_status = post_data.get('primary_status', '')
            vehicle.secondary_status = post_data.get('secondary_status', '')
            vehicle.availability_status = post_data.get('availability_status', '')
            vehicle.moving_average_price = post_data.get('moving_average_price') or None
            vehicle.cost_price = post_data.get('cost_price') or None
            vehicle.support_value = post_data.get('support_value') or None
            vehicle.standard_price = post_data.get('standard_price') or 0
            vehicle.price = post_data.get('price') or None
            vehicle.original_currency = preferred_currency
            vehicle.quantity = int(post_data.get('quantity') or 1)
            vehicle.valuation_class = post_data.get('valuation_class', '')
            vehicle.sales_organization = post_data.get('sales_organization', '')
            vehicle.distribution_channel = post_data.get('distribution_channel', '')
            vehicle.tax_classification_material = post_data.get('tax_classification_material', '')
            vehicle.item_category_group = post_data.get('item_category_group', '')
            vehicle.plant = post_data.get('plant', '')
            vehicle.warehouse_number = post_data.get('warehouse_number', '')
            vehicle.storage_bin = post_data.get('storage_bin', '')
            vehicle.gross_weight = post_data.get('gross_weight') or None
            vehicle.net_weight = post_data.get('net_weight') or None
            vehicle.warranty_period = post_data.get('warranty_period', '')
            vehicle.transportation_group = post_data.get('transportation_group', '')
            vehicle.inventory_threshold = int(post_data.get('inventory_threshold') or 0)
            vehicle.mrp_type = post_data.get('mrp_type', '')
            vehicle.mrp_controller = post_data.get('mrp_controller', '')
            vehicle.procurement_type = post_data.get('procurement_type', '')
            vehicle.planned_delivery_time_days = post_data.get('planned_delivery_time_days') or None
            vehicle.availability_check = post_data.get('availability_check', '')
            vehicle.status = post_data.get('status', vehicle.status)
            
            # Handle media
            if 'image' in request.FILES:
                vehicle.image = request.FILES['image']
            vehicle.video_url = post_data.get('video_url', '')
            
            # Build catalog_data from all other form fields
            standard_fields = [
                'csrfmiddlewaretoken', 'status', 'vin_number', 'sku', 'name', 'brand', 'model',
                'material_description', 'material_description_ar', 'current_mileage',
                'vehicle_type', 'primary_status', 'secondary_status', 'availability_status',
                'moving_average_price', 'cost_price', 'support_value', 'standard_price', 'price', 'original_currency',
                'quantity', 'valuation_class', 'sales_organization', 'distribution_channel',
                'tax_classification_material', 'item_category_group', 'plant', 'warehouse_number',
                'storage_bin', 'gross_weight', 'net_weight', 'warranty_period', 'transportation_group',
                'inventory_threshold', 'mrp_type', 'mrp_controller', 'procurement_type',
                'planned_delivery_time_days', 'availability_check', 'video_url', 'image'
            ]
            
            catalog_data = vehicle.catalog_data or {}
            for key, value in post_data.items():
                if key not in standard_fields:
                    values = post_data.getlist(key)
                    if len(values) > 1:
                        catalog_data[key] = values
                    else:
                        catalog_data[key] = value
            catalog_data['currency_comm'] = preferred_currency
                        
            vehicle.catalog_data = catalog_data
            vehicle.save()
            
            messages.success(request, f'Vehicle "{vehicle.name}" updated successfully.')
            return redirect('business_partners:vendor_vehicles_list')
            
        except Exception as e:
            messages.error(request, f'Error updating vehicle: {str(e)}')
    
    vehicle_prefill = dict(vehicle.catalog_data or {})
    vehicle_prefill.update({
        'vin_number': vehicle.vin_number,
        'sku': vehicle.sku,
        'name': vehicle.name,
        'number_plate': vehicle.number_plate,
        'material_description': vehicle.material_description,
        'material_description_ar': vehicle.material_description_ar,
        'current_mileage': vehicle.current_mileage,
        'vehicle_type': vehicle.vehicle_type,
        'primary_status': vehicle.primary_status,
        'secondary_status': vehicle.secondary_status,
        'availability_status': vehicle.availability_status,
        'brand': vehicle.brand_id,
        'model': vehicle.model.name if vehicle.model else '',
        'moving_average_price': vehicle.moving_average_price,
        'cost_price': vehicle.cost_price,
        'support_value': vehicle.support_value,
        'standard_price': vehicle.standard_price,
        'price': vehicle.price,
        'original_currency': vehicle.original_currency,
        'quantity': vehicle.quantity,
        'valuation_class': vehicle.valuation_class,
        'sales_organization': vehicle.sales_organization,
        'distribution_channel': vehicle.distribution_channel,
        'tax_classification_material': vehicle.tax_classification_material,
        'item_category_group': vehicle.item_category_group,
        'plant': vehicle.plant,
        'warehouse_number': vehicle.warehouse_number,
        'storage_bin': vehicle.storage_bin,
        'gross_weight': vehicle.gross_weight,
        'net_weight': vehicle.net_weight,
        'warranty_period': vehicle.warranty_period,
        'transportation_group': vehicle.transportation_group,
        'inventory_threshold': vehicle.inventory_threshold,
        'mrp_type': vehicle.mrp_type,
        'mrp_controller': vehicle.mrp_controller,
        'procurement_type': vehicle.procurement_type,
        'planned_delivery_time_days': vehicle.planned_delivery_time_days,
        'availability_check': vehicle.availability_check,
        'video_url': vehicle.video_url,
        'currency_comm': preferred_currency,
    })

    return render(request, 'vendors/add_vehicle.html', {
        'vendor_profile': vendor_profile,
        'vehicle_makes': vehicle_makes,
        'available_currencies': available_currencies,
        'preferred_currency': preferred_currency,
        'plants': plants,
        'storage_locations': storage_locations,
        'catalog_master_options': catalog_master_options,
        'vehicle': vehicle,
        'vehicle_prefill': vehicle_prefill,
        'action': 'Edit',
        'is_edit': True,
    })

@login_required
@vendor_required
@vendor_permission_required('stock.products', action='create')
def vendor_vehicles_import(request):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
        
    business_partner = vendor_profile.business_partner
    
    from business_partners.forms import VendorVehicleBulkImportForm
    
    results = None

    if request.method == 'POST':
        form = VendorVehicleBulkImportForm(request.POST, request.FILES)
        if form.is_valid():
            import_file = form.cleaned_data['file']
            import_status = form.cleaned_data.get('import_status') or 'published'
            update_existing = form.cleaned_data['update_existing']
            validate_only = form.cleaned_data.get('validate_only', False)
            
            try:
                # Read CSV
                decoded_file = import_file.read().decode('utf-8')
                io_string = io.StringIO(decoded_file)
                reader = csv.DictReader(io_string)
                
                created_count = 0
                updated_count = 0
                error_count = 0
                errors = []
                total_rows = 0
                
                with transaction.atomic():
                    for row_num, row in enumerate(reader, start=2):
                        total_rows += 1
                        try:
                            vin = row.get('vin_number') or row.get('VIN')
                            sku = row.get('sku') or row.get('SKU')
                            name = row.get('name') or row.get('Title')
                            brand_name = row.get('make') or row.get('Brand')
                            model_name = row.get('model') or row.get('Model')
                            
                            if not vin or not name:
                                error_count += 1
                                errors.append(f"Row {row_num}: Missing VIN or Name")
                                continue
                                
                            # Handle Brand and Model
                            brand_obj = None
                            if brand_name:
                                brand_obj, _ = VehicleMake.objects.get_or_create(name=brand_name)
                                
                            model_obj = None
                            if brand_obj and model_name:
                                model_obj, _ = VehicleModel.objects.get_or_create(
                                    brand=brand_obj,
                                    name=model_name,
                                    defaults={'is_active': True}
                                )
                                
                            # Check existing
                            existing = VehicleListing.objects.filter(vendor=business_partner, vin_number=vin).first()
                            
                            if existing and not update_existing:
                                error_count += 1
                                errors.append(f"Row {row_num}: Vehicle with VIN {vin} already exists.")
                                continue
                                
                            # Extract catalog_data (all other columns)
                            standard_cols = [
                                'vin_number', 'VIN', 'sku', 'SKU', 'name', 'Title', 'make', 'Brand', 'model', 'Model', 'status',
                                'material_description', 'material_description_ar', 'current_mileage', 'vehicle_type',
                                'primary_status', 'secondary_status', 'availability_status', 'moving_average_price',
                                'cost_price', 'support_value', 'standard_price', 'price', 'original_currency', 'quantity'
                            ]
                            catalog_data = {}
                            for k, v in row.items():
                                if k not in standard_cols and v:
                                    catalog_data[k] = v

                            if validate_only:
                                continue
                            elif existing:
                                existing.sku = sku or existing.sku
                                existing.name = name
                                existing.brand = brand_obj
                                existing.model = model_obj
                                existing.status = import_status
                                existing.material_description = row.get('material_description') or existing.material_description
                                existing.material_description_ar = row.get('material_description_ar') or existing.material_description_ar
                                existing.current_mileage = int(row.get('current_mileage') or existing.current_mileage or 0)
                                existing.vehicle_type = row.get('vehicle_type') or existing.vehicle_type
                                existing.primary_status = row.get('primary_status') or existing.primary_status
                                existing.secondary_status = row.get('secondary_status') or existing.secondary_status
                                existing.availability_status = row.get('availability_status') or existing.availability_status
                                existing.moving_average_price = row.get('moving_average_price') or existing.moving_average_price
                                existing.cost_price = row.get('cost_price') or existing.cost_price
                                existing.support_value = row.get('support_value') or existing.support_value
                                existing.standard_price = row.get('standard_price') or existing.standard_price
                                existing.price = row.get('price') or existing.price
                                existing.original_currency = row.get('original_currency') or existing.original_currency or preferred_currency
                                existing.quantity = int(row.get('quantity') or existing.quantity or 1)
                                existing.catalog_data.update(catalog_data)
                                existing.save()
                                updated_count += 1
                            else:
                                VehicleListing.objects.create(
                                    vendor=business_partner,
                                    vin_number=vin,
                                    sku=sku or vin,
                                    name=name,
                                    brand=brand_obj,
                                    model=model_obj,
                                    material_description=row.get('material_description') or '',
                                    material_description_ar=row.get('material_description_ar') or '',
                                    current_mileage=int(row.get('current_mileage') or 0),
                                    vehicle_type=row.get('vehicle_type') or '',
                                    primary_status=row.get('primary_status') or '',
                                    secondary_status=row.get('secondary_status') or '',
                                    availability_status=row.get('availability_status') or '',
                                    moving_average_price=row.get('moving_average_price') or None,
                                    cost_price=row.get('cost_price') or None,
                                    support_value=row.get('support_value') or None,
                                    standard_price=row.get('standard_price') or 0,
                                    price=row.get('price') or None,
                                    original_currency=row.get('original_currency') or preferred_currency,
                                    quantity=int(row.get('quantity') or 1),
                                    status=import_status,
                                    catalog_data=catalog_data
                                )
                                created_count += 1
                                
                        except Exception as e:
                            error_count += 1
                            errors.append(f"Row {row_num}: {str(e)}")

                if validate_only:
                    transaction.set_rollback(True)

                results = {
                    'total_rows': total_rows,
                    'created_count': created_count,
                    'updated_count': updated_count,
                    'error_count': error_count,
                    'errors': errors[:100],
                    'warnings': [],
                    'validate_only': validate_only,
                }
                
                request.session['import_results'] = results

                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({
                        'success': True,
                        'message': 'Validation complete.' if validate_only else f'Import complete: {created_count} created, {updated_count} updated, {error_count} errors.',
                        'results': results,
                    })

                if validate_only:
                    messages.success(request, f"Validation complete: {total_rows} rows checked, {error_count} errors.")
                else:
                    messages.success(request, f"Import complete: {created_count} created, {updated_count} updated, {error_count} errors.")
                if errors:
                    for err in errors[:10]:
                        messages.warning(request, err)
                
            except Exception as e:
                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({'success': False, 'message': f'Error processing file: {str(e)}'}, status=400)
                messages.error(request, f"Error processing file: {str(e)}")
        elif request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'errors': form.errors}, status=400)
    else:
        form = VendorVehicleBulkImportForm()
        
    results_from_session = request.session.get('import_results')
    if results_from_session:
        results = results_from_session
        del request.session['import_results']
        
    return render(request, 'vendors/import_vehicles.html', {
        'form': form,
        'vendor_profile': vendor_profile,
        'results': results,
        'recent_uploads': [],
    })

@login_required
@vendor_required
@vendor_permission_required('stock.products', action='create')
def vendor_vehicles_import_template(request):
    """
    Generate a CSV template for bulk vehicle import.
    """
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="vendor_vehicles_import_template.csv"'
    
    writer = csv.writer(response)
    headers = [
        'vin_number', 'sku', 'name', 'material_description', 'material_description_ar', 'current_mileage', 'vehicle_type',
        'primary_status', 'secondary_status', 'availability_status', 'brand', 'moving_average_price',
        'cost_price', 'support_value', 'standard_price', 'price', 'original_currency', 'quantity', 'valuation_class', 'sales_organization',
        'distribution_channel', 'tax_classification_material', 'item_category_group', 'plant', 'warehouse_number', 'storage_bin',
        'gross_weight', 'net_weight', 'warranty_period', 'transportation_group', 'inventory_threshold', 'mrp_type', 'mrp_controller',
        'procurement_type', 'planned_delivery_time_days', 'availability_check', 'image', 'video_url', 'brand_code', 'family_series',
        'model', 'model_variant', 'model_description', 'year', 'trim', 'sub_trim', 'launch_year', 'discontinued_year', 'body_type',
        'body_style', 'doors', 'vehicle_category', 'country_region', 'market_spec', 'vin_prefix_wmi', 'full_vin_pattern',
        'oem_model_code', 'oem_sales_code', 'oem_option_code', 'engine_code', 'transmission_code', 'chassis_code', 'platform_code',
        'generation_code', 'grade_code', 'configuration_code', 'engine_type', 'engine_code_spec', 'displacement', 'cylinders',
        'induction_type', 'fuel_type', 'fuel_delivery', 'horsepower', 'torque', 'compression_ratio', 'engine_layout', 'engine_family',
        'emission_standard_spec', 'transmission_type', 'transmission_speeds', 'transmission_code_td', 'drivetrain_td', 'differential_type',
        'gear_ratios', 'wheelbase', 'vehicle_length', 'width', 'height', 'ground_clearance', 'curb_weight', 'gvw', 'boot_capacity',
        'fuel_tank_capacity', 'wheel_size', 'tyre_size', 'tyre_type', 'rim_material', 'front_brake_type', 'rear_brake_type',
        'exterior_colors', 'headlamp_type', 'fog_lights', 'sunroof_type', 'mirror_type', 'door_handles', 'interior_colors',
        'seat_material', 'infotainment_system', 'audio_system', 'navigation_availability', 'ac_type', 'seat_configuration',
        'airbags_count', 'safety_features', 'cruise_control', 'parking_sensors', 'rear_camera', 'fuel_economy', 'fuel_tank_capacity_perf',
        'range_fuel', 'top_speed', 'acceleration', 'battery_capacity', 'motor_torque', 'drive_motor_type', 'charger_type', 'range_ev',
        'charging_time', 'part_number', 'alternate_part_numbers', 'oem_part_number', 'supplier_manufacturer', 'compatible_model',
        'compatible_model_year', 'compatible_trim', 'fitment_notes', 'position', 'part_group', 'subgroup', 'supersession_parts',
        'lifecycle_status', 'msrp', 'dealer_price', 'currency_comm', 'warranty', 'freight_charges', 'hs_code', 'tax_percentage', 'status'
    ]
    writer.writerow(headers)
    sample_row = {key: '' for key in headers}
    sample_row.update({
        'vin_number': '1HGCM82633A00000',
        'sku': 'SKU-CIVIC-01',
        'name': '2023 Honda Civic EX',
        'material_description': 'Great condition, single owner.',
        'material_description_ar': 'حالة ممتازة، مالك واحد.',
        'current_mileage': '15000',
        'vehicle_type': 'used',
        'primary_status': 'active',
        'secondary_status': 'ready_for_delivery',
        'availability_status': 'available',
        'brand': 'Honda',
        'model': 'Civic',
        'model_variant': 'EX',
        'year': '2023',
        'body_style': 'Sedan',
        'fuel_type': 'Petrol',
        'transmission_type': 'Automatic',
        'drivetrain_td': 'FWD',
        'horsepower': '158',
        'torque': '187',
        'exterior_colors': 'White',
        'standard_price': '25000',
        'price': '23000',
        'cost_price': '21000',
        'support_value': '500',
        'original_currency': 'AED',
        'currency_comm': 'AED',
        'quantity': '1',
        'warranty': '3 Years / 100k KM',
        'status': 'published',
    })
    writer.writerow([sample_row.get(h, '') for h in headers])
    
    return response

@login_required
@vendor_required
@vendor_permission_required('stock.products', action='create')
def add_part(request):
    """
    View for vendors to add new parts with draft/publish functionality.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    vendor_catalog_items = list(
        CatalogItem.objects.filter(vendor=business_partner)
        .order_by('part_number')
        .values('part_number', 'description', 'make', 'model', 'year', 'trim', 'engine', 'category_id', 'category__name')
    )
    
    if request.method == 'POST':
        post_data = request.POST.copy()
        brand_text = (post_data.get('brand_text') or '').strip()
        if brand_text and not post_data.get('brand'):
            brand_obj, _ = Brand.objects.get_or_create(name=brand_text)
            post_data['brand'] = str(brand_obj.pk)

        material_description = (post_data.get('material_description') or '').strip()
        parts_number = (post_data.get('parts_number') or '').strip()
        if not material_description and parts_number:
            catalog_item = CatalogItem.objects.filter(vendor=business_partner, part_number=parts_number).first()
            if catalog_item and catalog_item.description:
                post_data['material_description'] = catalog_item.description

        form = VendorPartForm(post_data, request.FILES, vendor=business_partner)
        if form.is_valid():
            part = form.save(commit=False)
            part.vendor = business_partner
            # Set the original currency from vendor's preferred currency
            part.original_currency = vendor_profile.preferred_currency
            part.save()
            
            # Create inventory record for the new part
            # Use inventory_threshold from form if available, else default to 10
            reorder_level = form.cleaned_data.get('inventory_threshold') or 10
            
            Inventory.objects.update_or_create(
                part=part,
                defaults={
                    'stock': part.quantity,
                    'reorder_level': reorder_level,
                    'last_restock_date': timezone.now() if part.quantity > 0 else None,
                }
            )
            
            if part.status == 'draft':
                messages.success(request, f'Part "{part.material_description}" saved as draft successfully.')
                return redirect('business_partners:vendor_inventory_list')
            else:
                messages.success(request, f'Part "{part.material_description}" published successfully.')
                return redirect('business_partners:vendor_inventory_list')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = VendorPartForm(vendor=business_partner)
    
    return render(request, 'vendors/add_part.html', {
        'form': form,
        'vendor_profile': vendor_profile,
        'vendor_catalog_items': vendor_catalog_items,
        'field_configs': {c.field_name: c for c in PartFieldConfiguration.objects.filter(is_visible=True)},
        'available_currencies': Currency.objects.filter(is_active=True).order_by('code'),
    })


@login_required
@vendor_required
@vendor_permission_required('stock.products', action='create')
def add_part_htmx(request):
    """
    HTMX-compatible API endpoint for adding new parts.
    Returns HTML partial with validation errors or triggers redirect on success.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        return HttpResponse("You do not have vendor access.", status=403)
    
    business_partner = vendor_profile.business_partner
    vendor_catalog_items = list(
        CatalogItem.objects.filter(vendor=business_partner)
        .order_by('part_number')
        .values('part_number', 'description', 'make', 'model', 'year', 'trim', 'engine', 'category_id', 'category__name')
    )
    
    if request.method == 'POST':
        post_data = request.POST.copy()
        brand_text = (post_data.get('brand_text') or '').strip()
        if brand_text and not post_data.get('brand'):
            brand_obj, _ = Brand.objects.get_or_create(name=brand_text)
            post_data['brand'] = str(brand_obj.pk)

        material_description = (post_data.get('material_description') or '').strip()
        parts_number = (post_data.get('parts_number') or '').strip()
        if not material_description and parts_number:
            catalog_item = CatalogItem.objects.filter(vendor=business_partner, part_number=parts_number).first()
            if catalog_item and catalog_item.description:
                post_data['material_description'] = catalog_item.description

        form = VendorPartForm(post_data, request.FILES, vendor=business_partner)
        if form.is_valid():
            part = form.save(commit=False)
            part.vendor = business_partner
            # Set the original currency from vendor's preferred currency
            part.original_currency = vendor_profile.preferred_currency
            part.save()
            
            # Create inventory record for the new part
            reorder_level = form.cleaned_data.get('inventory_threshold') or 10
            
            Inventory.objects.update_or_create(
                part=part,
                defaults={
                    'stock': part.quantity,
                    'reorder_level': reorder_level,
                    'last_restock_date': timezone.now() if part.quantity > 0 else None,
                }
            )
            
            # Success message
            msg = f'Part "{part.material_description}" saved successfully.'
            messages.success(request, msg)
            
            # Return empty response with HX-Redirect header to redirect client
            response = HttpResponse()
            response['HX-Redirect'] = reverse('business_partners:vendor_inventory_list')
            return response
        else:
            # Return form with errors rendered as HTML partial
            return render(request, 'vendors/partials/part_form.html', {
        'form': form,
        'vendor_profile': vendor_profile,
        'vendor_catalog_items': vendor_catalog_items,
        'field_configs': {c.field_name: c for c in PartFieldConfiguration.objects.filter(is_visible=True)},
        'available_currencies': Currency.objects.filter(is_active=True).order_by('code'),
    })
    
    return HttpResponse("Invalid request method.", status=405)


@login_required
@vendor_required
@require_http_methods(["POST"])
@vendor_permission_required('stock.products', action='edit')
def vendor_part_status_update(request, part_id):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    part = get_object_or_404(Part, id=part_id, vendor=business_partner)

    if request.POST.get('toggle_is_active') == '1':
        part.is_active = not part.is_active
        part.save(update_fields=['is_active', 'updated_at'])
        state = 'active' if part.is_active else 'inactive'
        messages.success(request, f'Part "{part.material_description}" is now {state}.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))

    new_status = request.POST.get('status')
    
    if new_status not in ['draft', 'published', 'archived']:
        messages.error(request, 'Invalid status.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))
    
    if part.status != new_status:
        part.status = new_status
        part.save(update_fields=['status', 'updated_at'])
    
    messages.success(request, f'Part "{part.material_description}" status updated to {new_status}.')
    return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))


@login_required
@vendor_required
@require_http_methods(["POST"])
@vendor_permission_required('stock.products', action='edit')
def vendor_part_toggle_active(request, part_id):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')

    business_partner = vendor_profile.business_partner
    part = get_object_or_404(Part, id=part_id, vendor=business_partner)

    part.is_active = not part.is_active
    part.save(update_fields=['is_active', 'updated_at'])

    state = 'active' if part.is_active else 'inactive'
    messages.success(request, f'Part "{part.material_description}" is now {state}.')
    return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))


@login_required
@vendor_required
@require_http_methods(["POST"])
@vendor_permission_required('stock.products', action='edit')
def vendor_parts_bulk_status_update(request):
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    new_status = request.POST.get('status')
    part_ids = request.POST.getlist('part_ids')
    
    if new_status not in ['draft', 'published', 'archived']:
        messages.error(request, 'Invalid status.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))
    
    if not part_ids:
        messages.error(request, 'No parts selected.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))
    
    parts = Part.objects.filter(id__in=part_ids, vendor=business_partner)
    updated_count = parts.update(status=new_status)
    
    messages.success(request, f'Updated status to {new_status} for {updated_count} parts.')
    return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))


@login_required
@vendor_required
@require_http_methods(["POST"])
@vendor_permission_required('stock.products', action='delete')
def vendor_parts_bulk_delete(request):
    """
    Bulk delete parts from inventory/catalog.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    part_ids = request.POST.getlist('part_ids')
    
    if not part_ids:
        messages.error(request, 'No parts selected for deletion.')
        return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))
    
    # Filter parts by business partner
    from vendor_employees.utils import apply_location_filter
    parts_queryset = Part.objects.filter(id__in=part_ids, vendor=business_partner)
    parts_queryset = apply_location_filter(request.user, parts_queryset)
    
    # Perform deletion
    deleted_count, _ = parts_queryset.delete()
    
    if deleted_count > 0:
        messages.success(request, f'Successfully deleted {deleted_count} item(s).')
    else:
        messages.warning(request, 'No items were deleted. You might not have permission for the selected items.')
        
    return redirect(request.POST.get('next') or request.META.get('HTTP_REFERER') or reverse('business_partners:vendor_inventory_list'))


@login_required
@vendor_required
@require_http_methods(["DELETE"])
@vendor_permission_required('stock.inventory', action='delete')
def vendor_inventory_delete_htmx(request, part_id):
    """
    HTMX endpoint to delete a part from inventory/catalog.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        return HttpResponse("Unauthorized", status=403)
    
    business_partner = vendor_profile.business_partner
    
    # Get the part and ensure it belongs to this vendor
    part = get_object_or_404(Part, id=part_id, vendor=business_partner)
    
    # Location-based access control for vendor employees
    vendor_employee = getattr(request.user, 'vendor_employee', None)
    if vendor_employee and vendor_employee.is_active:
        employee_locations = vendor_employee.locations.filter(is_active=True).values_list('name', flat=True)
        if employee_locations:
            if not (part.plant in employee_locations or 
                    part.storage_location in employee_locations or 
                    part.warehouse_number in employee_locations):
                return HttpResponse("Unauthorized: Location access denied", status=403)
        else:
            return HttpResponse("Unauthorized: No locations assigned", status=403)
    
    # Delete the part
    part.delete()
    
    # Return empty response to remove the row
    return HttpResponse("")


@login_required
@vendor_required
@vendor_permission_required('stock.products', action='view')
def vendor_catalog_management(request):
    """
    Catalog management view for vendors.
    Similar to inventory list but uses the inventory.html template.
    """
    vendor_profile = get_vendor_profile(request.user)
    if not vendor_profile:
        messages.error(request, 'You do not have vendor access.')
        return redirect('home')
    
    business_partner = vendor_profile.business_partner
    
    catalog_queryset = CatalogItem.objects.filter(vendor=business_partner).select_related('category').prefetch_related('images')
    
    # Apply filters
    search_query = request.GET.get('search', '')
    if search_query:
        catalog_queryset = catalog_queryset.filter(
            Q(part_number__icontains=search_query) |
            Q(description__icontains=search_query) |
            Q(category__name__icontains=search_query) |
            Q(make__icontains=search_query) |
            Q(model__icontains=search_query) |
            Q(trim__icontains=search_query) |
            Q(engine__icontains=search_query)
        )

    category_filter = request.GET.get('category', '').strip()
    if category_filter:
        try:
            catalog_queryset = catalog_queryset.filter(category_id=int(category_filter))
        except ValueError:
            pass

    make_filter = request.GET.get('make', '').strip()
    if make_filter:
        catalog_queryset = catalog_queryset.filter(make__iexact=make_filter)

    model_filter = request.GET.get('model', '').strip()
    if model_filter:
        catalog_queryset = catalog_queryset.filter(model__iexact=model_filter)

    year_filter = request.GET.get('year', '').strip()
    if year_filter:
        try:
            catalog_queryset = catalog_queryset.filter(year=int(year_filter))
        except ValueError:
            pass

    catalog_queryset = catalog_queryset.order_by('-created_at')
    
    # Pagination
    paginator = Paginator(catalog_queryset, 25)
    page_number = request.GET.get('page')
    catalog_items = paginator.get_page(page_number)

    base_queryset = CatalogItem.objects.filter(vendor=business_partner).select_related('category')
    makes = base_queryset.values_list('make', flat=True).distinct().order_by('make')
    models = (
        base_queryset.filter(make__iexact=make_filter)
        .exclude(model__isnull=True)
        .values_list('model', flat=True).distinct().order_by('model')
        if make_filter
        else base_queryset.exclude(model__isnull=True).values_list('model', flat=True).distinct().order_by('model')
    )
    years = (
        base_queryset.filter(make__iexact=make_filter, model__iexact=model_filter)
        .exclude(year__isnull=True)
        .values_list('year', flat=True).distinct().order_by('-year')
        if make_filter and model_filter
        else base_queryset.exclude(year__isnull=True).values_list('year', flat=True).distinct().order_by('-year')
    )

    total_items = catalog_queryset.count()
    categories = Category.objects.filter(vendor_catalog_items__vendor=business_partner).distinct().order_by('name')
    category_count = base_queryset.exclude(category__isnull=True).values('category').distinct().count()
    make_count = base_queryset.values('make').distinct().count()
    model_count = base_queryset.values('model').distinct().count()
    year_count = base_queryset.exclude(year__isnull=True).values('year').distinct().count()
    
    context = {
        'vendor_profile': vendor_profile,
        'business_partner': business_partner,
        'catalog_items': catalog_items,
        'parts': catalog_items,
        'total_items': total_items,
        'total_parts': total_items,
        'total_skus': total_items,
        'categories': categories,
        'category_count': category_count,
        'make_count': make_count,
        'model_count': model_count,
        'year_count': year_count,
        'makes': makes,
        'models': models,
        'years': years,
        'search_query': search_query,
        'category_filter': category_filter,
        'make_filter': make_filter,
        'model_filter': model_filter,
        'year_filter': year_filter,
    }
    
    return render(request, 'vendors/catalog_management.html', context)
