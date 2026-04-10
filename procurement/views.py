from django.shortcuts import render, redirect, get_object_or_404
from django.views.generic import TemplateView, ListView, CreateView, DetailView, UpdateView, DeleteView, View
from django.contrib.auth.mixins import LoginRequiredMixin
from django.urls import reverse_lazy, reverse
from django.contrib import messages
from django.db import transaction
from django.utils import timezone
from django.db.models import Q, Count, Sum
from decimal import Decimal

from .models import (
    RFQ, VendorQuotation, QuotationItem, PurchaseOrder, PurchaseOrderItem, 
    VendorInvoice, VendorManualPurchaseOrder, VendorManualPurchaseOrderItem
)
from .forms import (
    VendorQuotationForm, QuotationItemFormSet, 
    VendorManualQuotationForm, ManualQuotationItemFormSet,
    VendorInvoiceForm, VendorManualPurchaseOrderForm, VendorManualPurchaseOrderItemFormSet
)
from .mixins import SellerPermissionRequiredMixin, BuyerPermissionRequiredMixin, VendorPermissionMixin
from business_partners.utils import get_user_currency
from business_partners.models import BusinessPartner, ContactInfo, Address
from parts.models import Part, Inventory, InventoryTransaction, Category, Brand, Order
from django.contrib.contenttypes.models import ContentType
from finance.models import Transaction, Wallet
from finance.services import FinanceService

# Alias for compatibility if used elsewhere
VendorContextMixin = VendorPermissionMixin

# --- Dashboard ---
class VendorProcurementDashboardView(SellerPermissionRequiredMixin, TemplateView):
    template_name = 'procurement/vendor/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor = self.get_vendor()
        
        # 1. Open RFQs (Invited to bid)
        # Assuming RFQ model has invited_vendors M2M field
        open_rfqs = RFQ.objects.filter(
            status='published',
            invited_vendors=vendor
        )
        context['rfq_count'] = open_rfqs.count()
        context['recent_rfqs'] = open_rfqs.order_by('-created_at')[:5]
        
        # 2. Quotation Requests (Submitted Quotes)
        # These are quotes the vendor has sent
        context['quotation_count'] = VendorQuotation.objects.filter(
            vendor=vendor
        ).count()
        
        # 3. Active Orders (Sales Orders from Vendor perspective)
        # Using PurchaseOrder model where this vendor is the SELLER
        context['active_orders_count'] = PurchaseOrder.objects.filter(
            vendor=vendor,
            status__in=['issued', 'acknowledged', 'partially_received']
        ).count()
        
        # 4. Pending Invoices (Waiting for payment)
        # Using VendorInvoice model linked to POs
        context['pending_invoices_count'] = VendorInvoice.objects.filter(
            po__vendor=vendor,
            status__in=['received', 'under_review', 'approved'] # Approved but not paid
        ).count()
        
        return context

# --- RFQs ---
class VendorRFQListView(SellerPermissionRequiredMixin, ListView):
    model = RFQ
    template_name = 'procurement/vendor/rfq_list.html'
    context_object_name = 'rfqs'
    
    def get_queryset(self):
        vendor = self.get_vendor()
        return RFQ.objects.filter(
            status='published',
            invited_vendors=vendor
        ).order_by('-created_at')

class VendorRFQDetailView(SellerPermissionRequiredMixin, DetailView):
    model = RFQ
    template_name = 'procurement/vendor/rfq_detail.html'
    context_object_name = 'rfq'

    def get_queryset(self):
        vendor = self.get_vendor()
        return RFQ.objects.filter(invited_vendors=vendor)

# --- Quotations ---
class VendorQuotationListView(SellerPermissionRequiredMixin, ListView):
    model = VendorQuotation
    template_name = 'procurement/vendor/quotation_list.html'
    context_object_name = 'quotations'
    
    def get_queryset(self):
        vendor = self.get_vendor()
        return VendorQuotation.objects.filter(vendor=vendor).order_by('-created_at')

class VendorQuotationCreateView(SellerPermissionRequiredMixin, CreateView):
    model = VendorQuotation
    form_class = VendorQuotationForm
    template_name = 'procurement/vendor/quotation_form.html'
    success_url = reverse_lazy('procurement:vendor_quotation_list')

    def dispatch(self, request, *args, **kwargs):
        self.rfq_id = kwargs.get('rfq_id')
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        if self.rfq_id:
            rfq = get_object_or_404(RFQ, pk=self.rfq_id)
            initial['rfq'] = rfq
            # Auto-generate reference for RFQ response
            vendor = self.get_vendor()
            if vendor:
                initial['quotation_reference'] = f"Q-{rfq.rfq_number}-{vendor.id}"
                initial['currency'] = get_user_currency(self.request.user, self.request)
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        if self.rfq_id:
            rfq = get_object_or_404(RFQ, pk=self.rfq_id)
            context['rfq'] = rfq
            
            # Pre-populate items from RFQ items
            if not self.request.POST:
                initial_items = []
                # RFQ does not have 'items', it links to PurchaseRequisitionItems via the 'pr_items' reverse relationship
                # The 'pr_items' related_name is defined on PurchaseRequisitionItem.rfq field.
                
                rfq_items = rfq.pr_items.all()
                
                for item in rfq_items:
                    initial_items.append({
                        'pr_item': item,
                        'unit_price': 0, # Vendor to fill
                        'quantity_offered': item.quantity,
                        'delivery_date': timezone.now().date() + timezone.timedelta(days=7) # Default suggestion
                    })
                
                context['items_formset'] = QuotationItemFormSet(initial=initial_items)
                context['items_formset'].extra = len(initial_items)
                
                # We need to zip for template display of RFQ Item details alongside form
                context['zipped_items'] = zip(context['items_formset'].forms, rfq_items)
            else:
                context['items_formset'] = QuotationItemFormSet(self.request.POST)
                # On POST, we need to reconstruct the rfq items list to zip with the bound forms
                # However, formset order might not match queryset order if not handled carefully.
                # But initial forms usually preserve order.
                rfq_items = rfq.pr_items.all()
                context['zipped_items'] = zip(context['items_formset'].forms, rfq_items)
        
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            with transaction.atomic():
                self.object = form.save(commit=False)
                self.object.vendor = self.get_vendor()
                self.object.status = 'submitted'  # Auto-submit the quotation
                if self.rfq_id:
                    self.object.rfq_id = self.rfq_id
                    # Update RFQ status if needed, or link
                    
                self.object.save()
                
                items = items_formset.save(commit=False)
                for item in items:
                    item.quotation = self.object
                    item.save()
            
            messages.success(self.request, "Quotation submitted successfully.")
            return redirect(self.success_url)
        return self.render_to_response(self.get_context_data(form=form))

class VendorQuotationDetailView(SellerPermissionRequiredMixin, DetailView):
    model = VendorQuotation
    template_name = 'procurement/vendor/quotation_detail.html'
    context_object_name = 'quotation'
    
    def get_queryset(self):
        return VendorQuotation.objects.filter(vendor=self.get_vendor())

# --- Manual Quotations ---
class VendorManualQuotationCreateView(SellerPermissionRequiredMixin, CreateView):
    model = VendorQuotation
    form_class = VendorManualQuotationForm
    template_name = 'procurement/vendor/manual_quotation_form.html'
    success_url = reverse_lazy('procurement:vendor_quotation_list')

    def get_initial(self):
        initial = super().get_initial()
        vendor = self.get_vendor()
        if vendor:
            today_str = timezone.now().strftime('%Y%m%d')
            count = VendorQuotation.objects.filter(vendor=vendor).count() + 1
            initial['quotation_reference'] = f"Q-{vendor.id}-{today_str}-{count:04d}"
            initial['currency'] = get_user_currency(self.request.user, self.request)
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor = self.get_vendor()
        
        if self.request.POST:
            context['items_formset'] = ManualQuotationItemFormSet(self.request.POST, vendor=vendor)
        else:
            context['items_formset'] = ManualQuotationItemFormSet(vendor=vendor)
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            with transaction.atomic():
                self.object = form.save(commit=False)
                self.object.vendor = self.get_vendor()
                self.object.save()
                
                items = items_formset.save(commit=False)
                for item in items:
                    item.quotation = self.object
                    item.save()
            
            messages.success(self.request, "Manual Quotation created successfully.")
            return redirect(self.success_url)
        return self.render_to_response(self.get_context_data(form=form))

class VendorManualQuotationUpdateView(SellerPermissionRequiredMixin, UpdateView):
    model = VendorQuotation
    form_class = VendorManualQuotationForm
    template_name = 'procurement/vendor/manual_quotation_form.html'
    success_url = reverse_lazy('procurement:vendor_quotation_list')

    def get_queryset(self):
        return VendorQuotation.objects.filter(vendor=self.get_vendor())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor = self.get_vendor()
        
        if self.request.POST:
            context['items_formset'] = ManualQuotationItemFormSet(self.request.POST, instance=self.object, vendor=vendor)
        else:
            context['items_formset'] = ManualQuotationItemFormSet(instance=self.object, vendor=vendor)
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            self.object = form.save()
            items_formset.save()
            messages.success(self.request, "Quotation updated.")
            return redirect(self.success_url)
        return self.render_to_response(self.get_context_data(form=form))

class VendorManualQuotationDeleteView(SellerPermissionRequiredMixin, DeleteView):
    model = VendorQuotation
    template_name = 'procurement/vendor/quotation_confirm_delete.html'
    success_url = reverse_lazy('procurement:vendor_quotation_list')
    
    def get_queryset(self):
        return VendorQuotation.objects.filter(vendor=self.get_vendor())

# --- Purchase Orders (Incoming) ---
class VendorPOListView(SellerPermissionRequiredMixin, ListView):
    model = PurchaseOrder
    template_name = 'procurement/vendor/po_list.html'
    context_object_name = 'orders'
    
    def get_queryset(self):
        return PurchaseOrder.objects.filter(vendor=self.get_vendor()).order_by('-created_at')

class VendorPODetailView(SellerPermissionRequiredMixin, DetailView):
    model = PurchaseOrder
    template_name = 'procurement/vendor/po_detail.html'
    context_object_name = 'po'
    
    def get_queryset(self):
        return PurchaseOrder.objects.filter(vendor=self.get_vendor())

class VendorPOAcknowledgeView(SellerPermissionRequiredMixin, View):
    def post(self, request, pk):
        po = get_object_or_404(PurchaseOrder, pk=pk, vendor=self.get_vendor())
        if po.status == 'issued':
            po.status = 'acknowledged'
            po.save()
            messages.success(request, f"PO {po.po_number} acknowledged.")
        return redirect('procurement:vendor_po_detail', pk=pk)

# --- Invoices ---
class VendorInvoiceListView(SellerPermissionRequiredMixin, ListView):
    model = VendorInvoice
    template_name = 'procurement/vendor/invoice_list.html'
    context_object_name = 'invoices'
    
    def get_queryset(self):
        return VendorInvoice.objects.filter(po__vendor=self.get_vendor()).order_by('-created_at')

class VendorInvoiceCreateView(SellerPermissionRequiredMixin, CreateView):
    model = VendorInvoice
    form_class = VendorInvoiceForm
    template_name = 'procurement/vendor/invoice_form.html'
    success_url = reverse_lazy('procurement:vendor_invoice_list')
    
    def dispatch(self, request, *args, **kwargs):
        self.po_id = kwargs.get('po_id')
        return super().dispatch(request, *args, **kwargs)
        
    def get_initial(self):
        initial = super().get_initial()
        if self.po_id:
            # Fix: Ensure we are looking up by pk, not po_id in get_object_or_404 if not consistent
            po = get_object_or_404(PurchaseOrder, pk=self.po_id, vendor=self.get_vendor())
            initial['po'] = po
            initial['total_amount'] = po.total_amount # Default to full amount
            initial['currency'] = po.currency
            
            # Auto-generate Invoice Number
            # Format: INV-{PO_NUMBER}-{Count}
            count = VendorInvoice.objects.filter(po=po).count() + 1
            initial['invoice_number'] = f"INV-{po.po_number}-{count:02d}"
            
        return initial

    def form_valid(self, form):
        form.instance.po_id = self.po_id
        self.object = form.save()
        # Ensure self.po_id is converted to int if it's a string, although Django handles it.
        # Check if the URL name matches the urls.py: 'vendor_po_detail'
        return redirect('procurement:vendor_po_detail', pk=int(self.po_id))

# --- Manual Purchase Orders (Vendor Buying) ---
class VendorManualPurchaseCreateView(VendorPermissionMixin, CreateView):
    model = VendorManualPurchaseOrder
    form_class = VendorManualPurchaseOrderForm
    template_name = 'procurement/vendor/manual_purchase_form.html'
    
    def get_initial(self):
        initial = super().get_initial()
        vendor = self.get_vendor()
        if vendor:
            today_str = timezone.now().strftime('%Y%m%d')
            count = VendorManualPurchaseOrder.objects.filter(vendor=vendor).count() + 1
            initial['po_number'] = f"PO-{vendor.id}-{today_str}-{count:04d}"
        return initial

    def get_success_url(self):
        return reverse_lazy('procurement:vendor_manual_purchase_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        preferred_currency = get_user_currency(self.request.user, self.request)
        context['preferred_currency'] = preferred_currency
        
        # --- NEW: Get unique suppliers for autocomplete ---
        vendor = self.get_vendor()
        
        suppliers_data = []
        seen_names = set()
        
        # 1. From "Manual Vendors" (Business Partners created by this user)
        # This includes vendors added via "Manual Sale" or similar features
        manual_vendors = BusinessPartner.objects.filter(
            created_by=self.request.user,
            roles__role_type='vendor'
        ).select_related('vendor_profile').prefetch_related('contacts', 'addresses')
        
        for mv in manual_vendors:
            name = mv.name.strip()
            if not name or name in seen_names:
                continue
            
            # Get Contact Info
            email = ''
            phone = ''
            contact_person = ''
            address_str = ''
            tax_id = ''
            
            # Profile Data
            if hasattr(mv, 'vendor_profile'):
                vp = mv.vendor_profile
                contact_person = vp.contact_person_name or ''
                tax_id = vp.tax_number or vp.tax_id or ''
            
            # Contacts (Python filtering on prefetched data)
            all_contacts = list(mv.contacts.all())
            
            # Email
            email_obj = next((c for c in all_contacts if c.contact_type == 'email' and c.is_primary), None)
            if not email_obj:
                email_obj = next((c for c in all_contacts if c.contact_type == 'email'), None)
            if email_obj:
                email = email_obj.value
                
            # Phone
            phone_obj = next((c for c in all_contacts if c.contact_type in ['phone', 'mobile'] and c.is_primary), None)
            if not phone_obj:
                phone_obj = next((c for c in all_contacts if c.contact_type in ['phone', 'mobile']), None)
            if phone_obj:
                phone = phone_obj.value
            
            # Address
            all_addresses = list(mv.addresses.all())
            addr_obj = next((a for a in all_addresses if a.is_primary), None)
            if not addr_obj and all_addresses:
                addr_obj = all_addresses[0]
                
            if addr_obj:
                address_str = f"{addr_obj.street}, {addr_obj.city}, {addr_obj.country}"
            
            suppliers_data.append({
                'supplier_name': name,
                'supplier_type': mv.type,
                'supplier_id': mv.bp_number,
                'contact_person': contact_person,
                'email_address': email,
                'phone_number': phone,
                'supplier_address': address_str,
                'tax_registration_number': tax_id
            })
            seen_names.add(name)

        # 2. From Historical POs (Fallback/Supplement)
        suppliers_po = VendorManualPurchaseOrder.objects.filter(vendor=vendor).values(
            'supplier_name', 'supplier_type', 'supplier_id', 'contact_person', 'email_address', 'phone_number', 'supplier_address', 'tax_registration_number'
        ).distinct()
        
        for s in suppliers_po:
            name = s['supplier_name']
            if name and name.strip() not in seen_names:
                suppliers_data.append(s)
                seen_names.add(name.strip())
        
        import json
        from django.core.serializers.json import DjangoJSONEncoder
        context['suppliers_json'] = json.dumps(list(suppliers_data), cls=DjangoJSONEncoder)
        
        # Brands for autocomplete
        from parts.models import Brand, Category
        brands = list(Brand.objects.values_list('name', flat=True).distinct().order_by('name'))
        context['brands_json'] = json.dumps(brands, cls=DjangoJSONEncoder)
        
        # Categories for dropdown
        context['categories'] = Category.objects.all().order_by('name')
        
        if self.request.POST:
            # Debugging POST data
            print(f"POST keys: {list(self.request.POST.keys())}")
            context['items_formset'] = VendorManualPurchaseOrderItemFormSet(self.request.POST, vendor=self.get_vendor())
            print(f"Formset Prefix: {context['items_formset'].prefix}")
        else:
            context['items_formset'] = VendorManualPurchaseOrderItemFormSet(vendor=self.get_vendor())
            if 'form' in context:
                context['form'].initial['currency'] = preferred_currency
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            with transaction.atomic():
                self.object = form.save(commit=False)
                self.object.vendor = self.get_vendor()
                self.object.currency = get_user_currency(self.request.user, self.request)
                
                # --- NEW: Auto-create BusinessPartner for Manual Supplier if not exists ---
                supplier_name = self.object.supplier_name.strip()
                if supplier_name:
                    from business_partners.models import BusinessPartner, BusinessPartnerRole, ContactInfo, Address, VendorProfile
                    
                    # Check if exists in "Manual Vendors" created by this user
                    exists = BusinessPartner.objects.filter(
                        created_by=self.request.user,
                        roles__role_type='vendor',
                        name__iexact=supplier_name
                    ).exists()
                    
                    if not exists:
                        try:
                            # Create new BusinessPartner (Manual Vendor)
                            new_bp = BusinessPartner.objects.create(
                                name=supplier_name,
                                type='company',
                                status='active',
                                created_by=self.request.user
                            )
                            # Add Vendor Role
                            BusinessPartnerRole.objects.create(
                                business_partner=new_bp,
                                role_type='vendor'
                            )
                            
                            # Add Contact Info
                            if self.object.email_address:
                                ContactInfo.objects.create(business_partner=new_bp, contact_type='email', value=self.object.email_address, is_primary=True)
                            if self.object.phone_number:
                                ContactInfo.objects.create(business_partner=new_bp, contact_type='phone', value=self.object.phone_number, is_primary=True)
                            
                            # Add Address
                            if self.object.supplier_address:
                                Address.objects.create(business_partner=new_bp, address_type='office', street=self.object.supplier_address, city='-', country='SA', is_primary=True)
                                
                            # Add Profile info
                            VendorProfile.objects.create(
                                business_partner=new_bp,
                                contact_person_name=self.object.contact_person,
                                tax_number=self.object.tax_registration_number,
                                payment_terms=self.object.payment_terms or 'net_30',
                                approval_state='APPROVED'
                            )
                            
                            # --- EMAIL TRIGGER: Send Invite/Notification to New Manual Vendor ---
                            # Note: Manual Vendors might not have user accounts yet. 
                            # If we want to invite them to the platform, we can send an invitation.
                            # For now, we'll just send a "Vendor Created" notification if an email exists.
                            
                            if self.object.email_address:
                                try:
                                    # Use send_email directly with high priority to force immediate sending
                                    from core.email_service.orchestrator import send_email
                                    from django.conf import settings
                                    
                                    site_url = getattr(settings, 'SITE_URL', 'http://localhost:8000')
                                    
                                    context = {
                                        'vendor_name': supplier_name,
                                        'created_by_name': self.request.user.get_full_name() or self.request.user.email,
                                        'po_number': self.object.po_number, # The PO that triggered creation
                                        'portal_url': f"{site_url}/business-partners/register/",
                                    }
                                    
                                    # Send "Vendor Onboarding" email immediately
                                    send_email(
                                        email_type='vendor_manual_onboarding',
                                        to_email=self.object.email_address,
                                        subject=f"Vendor Registration - {supplier_name}",
                                        template_name='manual_vendor_welcome', # Orchestrator prepends 'emails/'
                                        context=context,
                                        priority='high' # Forces immediate processing
                                    )
                                    import logging
                                    logger = logging.getLogger(__name__)
                                    logger.info(f"Sent manual vendor welcome email to {self.object.email_address}")
                                    
                                except Exception as email_err:
                                    import logging
                                    logger = logging.getLogger(__name__)
                                    logger.error(f"Failed to send manual vendor email: {email_err}")

                        except Exception as e:
                            # Log error but don't fail the PO creation
                            import logging
                            logger = logging.getLogger(__name__)
                            logger.error(f"Failed to create manual vendor BP for {supplier_name}: {e}")

                self.object.save()
                
                total_subtotal = 0
                total_discount = 0
                total_tax = 0
                grand_total = 0
                
                items = items_formset.save(commit=False)
                for item in items:
                    item.purchase_order = self.object
                    item.save()
                    # Aggregate
                    base = item.unit_price * item.quantity_ordered
                    if item.discount_type == 'percent':
                        disc = base * (item.discount_rate / 100)
                    else:
                        disc = item.discount_rate
                    
                    taxable = max(0, base - disc)
                    tax = item.tax_amount
                    
                    total_subtotal += base
                    total_discount += disc
                    total_tax += tax
                
                self.object.subtotal = total_subtotal
                self.object.total_discount = total_discount
                self.object.taxable_amount = max(0, total_subtotal - total_discount)
                self.object.total_tax_amount = total_tax
                
                shipping = self.object.shipping_charges or 0
                handling = self.object.handling_charges or 0
                other = self.object.other_charges or 0
                
                self.object.grand_total_amount = self.object.taxable_amount + total_tax + shipping + handling + other
                self.object.save()
                
                # --- Inventory Update ---
                # Add items to inventory automatically
                for item in items:
                    if item.quantity_ordered > 0:
                        # 1. Get or Create Category
                        category_name = item.get_category_display() or "General"
                        category = Category.objects.filter(name__iexact=category_name).first()
                        if not category:
                             category = Category.objects.create(name=category_name)

                        # 2. Get or Create Brand
                        brand_name = item.brand_manufacturer or "Generic"
                        brand = Brand.objects.filter(name__iexact=brand_name).first()
                        if not brand:
                             brand = Brand.objects.create(name=brand_name)
                        
                        # 3. Find or Create Part
                        part_number = item.part_number.strip() if item.part_number else f"MAN-{self.object.id}-{item.id}"
                        
                        # Try to find existing part for this vendor
                        part = Part.objects.filter(
                            vendor=self.object.vendor,
                            parts_number__iexact=part_number
                        ).first()
                        
                        if not part:
                            # Create new part
                            part = Part.objects.create(
                                vendor=self.object.vendor,
                                parts_number=part_number,
                                material_description=item.part_description,
                                category=category,
                                brand=brand,
                                price=item.unit_price, 
                                standard_price=item.unit_price,
                                original_currency=self.object.currency,
                                status='published',
                                is_active=True,
                                quantity=0 # Will be updated via inventory
                            )
                        
                        # 4. Update Inventory
                        inventory, created = Inventory.objects.get_or_create(
                            part=part,
                            defaults={'stock': 0}
                        )
                        
                        # Lock for update
                        inventory = Inventory.objects.select_for_update().get(pk=inventory.pk)
                        old_qty = inventory.stock
                        inventory.stock += int(item.quantity_ordered)
                        inventory.last_restock_date = timezone.now()
                        inventory.save()
                        
                        # 5. Record Transaction
                        InventoryTransaction.objects.create(
                            inventory=inventory,
                            transaction_type='restock',
                            quantity_change=int(item.quantity_ordered),
                            previous_quantity=old_qty,
                            new_quantity=inventory.stock,
                            order=None, 
                            created_by=self.request.user,
                            notes=f"Manual PO {self.object.po_number}"
                        )
                
            messages.success(self.request, "Purchase Order created and Inventory updated successfully.")
            return redirect(self.get_success_url())
        else:
            # Debugging validation errors (Formset invalid but Form valid)
            if not items_formset.is_valid():
                # Flatten formset errors for display
                for i, f_errors in enumerate(items_formset.errors):
                    if f_errors:
                        messages.error(self.request, f"Item {i+1} Error: {f_errors}")
                if items_formset.non_form_errors():
                    messages.error(self.request, f"Items Error: {items_formset.non_form_errors()}")

            return self.render_to_response(self.get_context_data(form=form))

    def form_invalid(self, form):
        context = self.get_context_data(form=form)
        items_formset = context['items_formset']
        
        # Check formset errors too so user sees all errors at once
        if not items_formset.is_valid():
            for i, f_errors in enumerate(items_formset.errors):
                if f_errors:
                    messages.error(self.request, f"Item {i+1} Error: {f_errors}")
            if items_formset.non_form_errors():
                messages.error(self.request, f"Items Error: {items_formset.non_form_errors()}")
                
        messages.error(self.request, f"Form contains errors: {form.errors}")
        return self.render_to_response(context)


class VendorManualPurchaseListView(VendorPermissionMixin, ListView):
    model = VendorManualPurchaseOrder
    template_name = 'procurement/vendor/manual_purchase_list.html'
    context_object_name = 'purchase_orders'
    paginate_by = 20

    def get_queryset(self):
        return VendorManualPurchaseOrder.objects.filter(vendor=self.get_vendor()).order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vendor = self.get_vendor()
        preferred_currency = get_user_currency(self.request.user, self.request)
        
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D
        
        # Fetch Manual Purchase Orders
        manual_orders = list(context['purchase_orders'])
        unified_list = []
        
        for mo in manual_orders:
            # Convert manual order total to preferred currency if different
            total_converted = mo.grand_total_amount
            if mo.currency != preferred_currency:
                try:
                    # Convert to USD first if source is not USD
                    base_amount = D(str(mo.grand_total_amount))
                    if mo.currency != 'USD':
                        rate_to_usd = ExchangeRate.get_current_rate(mo.currency, 'USD')
                        base_amount = base_amount * D(str(rate_to_usd))
                    
                    # Convert from USD to preferred
                    if preferred_currency != 'USD':
                        rate_from_usd = ExchangeRate.get_current_rate('USD', preferred_currency)
                        base_amount = base_amount * D(str(rate_from_usd))
                    
                    total_converted = base_amount.quantize(D('0.01'))
                except Exception as e:
                    logger.error(f"Currency conversion failed for Manual PO {mo.po_number}: {e}")

            unified_list.append({
                'id': mo.id,
                'number': mo.po_number,
                'date': mo.created_at,
                'supplier': mo.supplier_name,
                'total': total_converted,
                'currency': preferred_currency,
                'payment_status': mo.payment_status,
                'status': 'Completed',
                'type': 'Manual',
                'detail_url': reverse_lazy('procurement:vendor_manual_purchase_detail', kwargs={'pk': mo.pk})
            })
            
        # Fetch Platform Procurement Orders (Orders where this vendor/user is the buyer)
        platform_orders = Order.objects.filter(customer=self.request.user).order_by('-created_at')
        
        for po in platform_orders:
            # Convert platform order total to preferred currency if different
            total_converted = po.total_price
            if po.currency != preferred_currency:
                try:
                    base_amount = D(str(po.total_price))
                    if po.currency != 'USD':
                        rate_to_usd = ExchangeRate.get_current_rate(po.currency, 'USD')
                        base_amount = base_amount * D(str(rate_to_usd))
                    
                    if preferred_currency != 'USD':
                        rate_from_usd = ExchangeRate.get_current_rate('USD', preferred_currency)
                        base_amount = base_amount * D(str(rate_from_usd))
                    
                    total_converted = base_amount.quantize(D('0.01'))
                except Exception as e:
                    logger.error(f"Currency conversion failed for Platform Order {po.order_number}: {e}")

            # Get Supplier Name
            first_item = po.items.first()
            supplier_name = first_item.part.vendor.name if first_item and first_item.part and first_item.part.vendor else "Platform Seller"
            
            unified_list.append({
                'id': po.id,
                'number': po.order_number,
                'date': po.created_at,
                'supplier': supplier_name,
                'total': total_converted,
                'currency': preferred_currency,
                'payment_status': po.payment_status,
                'status': po.status,
                'type': 'Platform',
                'detail_url': reverse_lazy('procurement:vendor_buyer_order_detail', kwargs={'pk': po.pk})
            })
            
        # Sort unified list by date descending
        unified_list.sort(key=lambda x: x['date'], reverse=True)
        
        context['unified_orders'] = unified_list
        context['preferred_currency'] = preferred_currency
        return context

class VendorBuyerOrderDetailView(VendorPermissionMixin, DetailView):
    """
    Detail view for a Platform Order where the vendor is the buyer.
    This provides a procurement-focused view of a standard order.
    """
    model = Order
    template_name = 'procurement/vendor/buyer_order_detail.html'
    context_object_name = 'order'

    def get_queryset(self):
        return Order.objects.filter(customer=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = f"Procurement Order {self.object.order_number}"
        return context

class VendorManualPurchaseDetailView(VendorPermissionMixin, DetailView):
    model = VendorManualPurchaseOrder
    template_name = 'procurement/vendor/manual_purchase_detail.html'
    context_object_name = 'order'

    def get_queryset(self):
        return VendorManualPurchaseOrder.objects.filter(vendor=self.get_vendor())

class VendorManualPurchaseUpdateView(VendorPermissionMixin, UpdateView):
    model = VendorManualPurchaseOrder
    form_class = VendorManualPurchaseOrderForm
    template_name = 'procurement/vendor/manual_purchase_form.html'
    
    def get_queryset(self):
        return VendorManualPurchaseOrder.objects.filter(vendor=self.get_vendor())
        
    def get_success_url(self):
        return reverse_lazy('procurement:vendor_manual_purchase_detail', kwargs={'pk': self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        preferred_currency = get_user_currency(self.request.user, self.request)
        context['preferred_currency'] = preferred_currency
        
        # Brands for autocomplete
        from parts.models import Brand, Category
        import json
        from django.core.serializers.json import DjangoJSONEncoder
        brands = list(Brand.objects.values_list('name', flat=True).distinct().order_by('name'))
        context['brands_json'] = json.dumps(brands, cls=DjangoJSONEncoder)
        
        # Categories for dropdown
        context['categories'] = Category.objects.all().order_by('name')
        
        if self.request.POST:
            context['items_formset'] = VendorManualPurchaseOrderItemFormSet(self.request.POST, instance=self.object, vendor=self.get_vendor())
        else:
            context['items_formset'] = VendorManualPurchaseOrderItemFormSet(instance=self.object, vendor=self.get_vendor())
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            with transaction.atomic():
                # 1. Revert Inventory for EXISTING items
                # We need to get the original items from DB before they are modified
                original_items = VendorManualPurchaseOrderItem.objects.filter(purchase_order=self.object)
                for item in original_items:
                    if item.quantity_ordered > 0:
                         part_number = item.part_number.strip() if item.part_number else f"MAN-{self.object.id}-{item.id}"
                         part = Part.objects.filter(
                            vendor=self.object.vendor,
                            parts_number__iexact=part_number
                         ).first()
                         
                         if part and hasattr(part, 'inventory'):
                             inventory = Inventory.objects.select_for_update().get(part=part)
                             old_qty = inventory.stock
                             # Deduct the quantity we added before (Reverse restock)
                             inventory.stock = max(0, inventory.stock - int(item.quantity_ordered))
                             inventory.save()
                             
                             InventoryTransaction.objects.create(
                                inventory=inventory,
                                transaction_type='adjustment',
                                quantity_change=-int(item.quantity_ordered),
                                previous_quantity=old_qty,
                                new_quantity=inventory.stock,
                                order=None, 
                                created_by=self.request.user,
                                notes=f"Reversal for Manual PO Update {self.object.po_number}"
                            )

                # 2. Save Changes
                self.object = form.save()
                items = items_formset.save() # This updates/creates/deletes items in DB
                
                # Recalculate Totals
                total_subtotal = 0
                total_discount = 0
                total_tax = 0
                
                # Iterate over currently saved items
                current_items = self.object.items.all()
                for item in current_items:
                    base = item.unit_price * item.quantity_ordered
                    if item.discount_type == 'percent':
                        disc = base * (item.discount_rate / 100)
                    else:
                        disc = item.discount_rate
                    
                    taxable = max(0, base - disc)
                    tax = item.tax_amount
                    
                    total_subtotal += base
                    total_discount += disc
                    total_tax += tax
                
                self.object.subtotal = total_subtotal
                self.object.total_discount = total_discount
                self.object.taxable_amount = max(0, total_subtotal - total_discount)
                self.object.total_tax_amount = total_tax
                
                shipping = self.object.shipping_charges or 0
                handling = self.object.handling_charges or 0
                other = self.object.other_charges or 0
                
                self.object.grand_total_amount = self.object.taxable_amount + total_tax + shipping + handling + other
                self.object.save()
                
                # 3. Apply Inventory for NEW/UPDATED items
                for item in current_items:
                    if item.quantity_ordered > 0:
                        # Get or Create Category
                        category_name = item.get_category_display() or "General"
                        category = Category.objects.filter(name__iexact=category_name).first()
                        if not category:
                             category = Category.objects.create(name=category_name)

                        # Get or Create Brand
                        brand_name = item.brand_manufacturer or "Generic"
                        brand = Brand.objects.filter(name__iexact=brand_name).first()
                        if not brand:
                             brand = Brand.objects.create(name=brand_name)
                        
                        # Find or Create Part
                        part_number = item.part_number.strip() if item.part_number else f"MAN-{self.object.id}-{item.id}"
                        
                        part = Part.objects.filter(
                            vendor=self.object.vendor,
                            parts_number__iexact=part_number
                        ).first()
                        
                        if not part:
                            part = Part.objects.create(
                                vendor=self.object.vendor,
                                parts_number=part_number,
                                material_description=item.part_description,
                                category=category,
                                brand=brand,
                                price=item.unit_price, 
                                standard_price=item.unit_price,
                                original_currency=self.object.currency,
                                status='published',
                                is_active=True,
                                quantity=0
                            )
                        
                        # Update Inventory
                        inventory, created = Inventory.objects.get_or_create(
                            part=part,
                            defaults={'stock': 0}
                        )
                        
                        inventory = Inventory.objects.select_for_update().get(pk=inventory.pk)
                        old_qty = inventory.stock
                        inventory.stock += int(item.quantity_ordered)
                        inventory.last_restock_date = timezone.now()
                        inventory.save()
                        
                        InventoryTransaction.objects.create(
                            inventory=inventory,
                            transaction_type='restock',
                            quantity_change=int(item.quantity_ordered),
                            previous_quantity=old_qty,
                            new_quantity=inventory.stock,
                            order=None, 
                            created_by=self.request.user,
                            notes=f"Manual PO Update {self.object.po_number}"
                        )

            messages.success(self.request, "Purchase Order updated successfully.")
            return redirect(self.get_success_url())
        else:
             if not items_formset.is_valid():
                for i, f_errors in enumerate(items_formset.errors):
                    if f_errors:
                        messages.error(self.request, f"Item {i+1} Error: {f_errors}")
                if items_formset.non_form_errors():
                    messages.error(self.request, f"Items Error: {items_formset.non_form_errors()}")
             return self.render_to_response(self.get_context_data(form=form))

    def form_invalid(self, form):
        context = self.get_context_data(form=form)
        items_formset = context['items_formset']
        if not items_formset.is_valid():
             for i, f_errors in enumerate(items_formset.errors):
                 if f_errors:
                     messages.error(self.request, f"Item {i+1} Error: {f_errors}")
             if items_formset.non_form_errors():
                 messages.error(self.request, f"Items Error: {items_formset.non_form_errors()}")
        messages.error(self.request, f"Form contains errors: {form.errors}")
        return self.render_to_response(context)


class VendorManualPurchaseDeleteView(VendorPermissionMixin, DeleteView):
    model = VendorManualPurchaseOrder
    template_name = 'procurement/vendor/manual_purchase_confirm_delete.html'
    success_url = reverse_lazy('procurement:vendor_manual_purchase_list')
    context_object_name = 'order'

    def get_queryset(self):
        return VendorManualPurchaseOrder.objects.filter(vendor=self.get_vendor())

    def delete(self, request, *args, **kwargs):
        self.object = self.get_object()
        success_url = self.get_success_url()
        
        with transaction.atomic():
            # Revert Inventory
            for item in self.object.items.all():
                if item.quantity_ordered > 0:
                     part_number = item.part_number.strip() if item.part_number else f"MAN-{self.object.id}-{item.id}"
                     part = Part.objects.filter(
                        vendor=self.object.vendor,
                        parts_number__iexact=part_number
                     ).first()
                     
                     if part and hasattr(part, 'inventory'):
                         inventory = Inventory.objects.select_for_update().get(part=part)
                         old_qty = inventory.stock
                         inventory.stock = max(0, inventory.stock - int(item.quantity_ordered))
                         inventory.save()
                         
                         InventoryTransaction.objects.create(
                            inventory=inventory,
                            transaction_type='adjustment', # Or correction
                            quantity_change=-int(item.quantity_ordered),
                            previous_quantity=old_qty,
                            new_quantity=inventory.stock,
                            order=None, 
                            created_by=request.user,
                            notes=f"Reversal for Manual PO Deletion {self.object.po_number}"
                        )
            
            self.object.delete()
            messages.success(request, "Purchase Order deleted and inventory reversed.")
            
        return redirect(success_url)

class VendorBuyerOrderListView(VendorPermissionMixin, ListView):
    """
    List of orders where the Vendor acted as the Buyer (Procurement from Platform).
    """
    model = Order
    template_name = 'procurement/vendor/buyer_order_list.html'
    context_object_name = 'orders'
    paginate_by = 20

    def get_queryset(self):
        # We need orders where the 'customer' matches the vendor's user
        return Order.objects.filter(
            customer=self.request.user
        ).order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = "My Procurement Orders"
        return context

class VendorManualPurchaseUpdatePaymentView(VendorPermissionMixin, View):
    def post(self, request, pk):
        order = get_object_or_404(VendorManualPurchaseOrder, pk=pk, vendor=self.get_vendor())
        
        # Simple toggle or specific status from form
        new_status = request.POST.get('payment_status')
        payment_reference = request.POST.get('payment_reference')
        
        if new_status:
            order.payment_status = new_status
            if payment_reference:
                order.payment_reference = payment_reference
            
            # If marking as paid, maybe set invoice amount if 0?
            if new_status.lower() == 'paid' and order.invoice_amount == 0:
                order.invoice_amount = order.grand_total_amount
                
            order.save()

            # --- FINANCE INTEGRATION ---
            if new_status.lower() == 'paid':
                try:
                    with transaction.atomic():
                        # 1. Get Vendor Wallet
                        vendor_wallet = FinanceService.get_or_create_wallet(self.get_vendor())
                        
                        # 2. Check for existing transaction to prevent duplicates
                        order_ct = ContentType.objects.get_for_model(VendorManualPurchaseOrder)
                        existing_txn = Transaction.objects.filter(
                            source_wallet=vendor_wallet,
                            reference_content_type=order_ct,
                            reference_id=order.pk,
                            transaction_type='PAYMENT'
                        ).exists()
                        
                        if not existing_txn:
                            amount = order.invoice_amount if order.invoice_amount > 0 else order.grand_total_amount
                            
                            # 3. Create Transaction (Expense)
                            Transaction.objects.create(
                                source_wallet=vendor_wallet,
                                destination_wallet=None, # External Supplier
                                amount_base=amount,
                                amount_display=amount, # Assuming same currency
                                exchange_rate=Decimal('1.000000'),
                                currency=order.currency,
                                transaction_type='PAYMENT',
                                status='completed',
                                reference_content_type=order_ct,
                                reference_id=order.pk,
                                metadata={
                                    'po_number': order.po_number,
                                    'supplier': order.supplier_name,
                                    'notes': f"Manual PO Payment to {order.supplier_name}",
                                    'payment_reference': payment_reference or ''
                                }
                            )
                            
                            # 4. Deduct Balance
                            vendor_wallet.available_balance -= amount
                            vendor_wallet.save()
                            
                            messages.success(request, f"Payment recorded and {order.currency} {amount} deducted from wallet.")
                        else:
                            messages.info(request, "Payment transaction already exists.")
                            
                except Exception as e:
                    messages.error(request, f"Error recording financial transaction: {str(e)}")

            messages.success(request, f"Payment status updated to {new_status}.")
            
        return redirect('procurement:vendor_manual_purchase_detail', pk=pk)

