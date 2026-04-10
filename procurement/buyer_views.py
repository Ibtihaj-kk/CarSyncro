from django.shortcuts import render, redirect, get_object_or_404
from django.views.generic import TemplateView, ListView, CreateView, DetailView, FormView, View, UpdateView
from django.contrib import messages
from django.urls import reverse_lazy, reverse
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.core.mail import send_mail
from django.conf import settings
from decimal import Decimal

from .models import PurchaseRequisition, PurchaseRequisitionItem, RFQ, VendorQuotation, PurchaseOrder, PurchaseOrderItem, GoodsReceipt, GoodsReceiptItem, VendorInvoice
from .forms import PurchaseRequisitionForm, PRItemFormSet, RFQCreateForm, ManualVendorCreationForm, GoodsReceiptForm, GRNItemFormSet
from .mixins import BuyerPermissionRequiredMixin
from business_partners.utils import get_user_currency
from business_partners.models import BusinessPartner, VendorProfile, BusinessPartnerRole, ContactInfo, Address
from business_partners.document_models import VendorDocument, DocumentCategory
from parts.models import Inventory, Part
from finance.models import Wallet, Transaction

class BuyerDashboardView(BuyerPermissionRequiredMixin, TemplateView):
    template_name = 'procurement/buyer/dashboard.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Stats
        context['pr_pending_count'] = PurchaseRequisition.objects.filter(
            buyer=self.vendor,
            status__in=['draft', 'pending_approval']
        ).count()
        
        context['rfq_active_count'] = RFQ.objects.filter(
            buyer=self.vendor,
            status='published'
        ).count()
        
        context['po_count'] = PurchaseOrder.objects.filter(
            buyer=self.vendor
        ).count()

        context['invoice_pending_count'] = VendorInvoice.objects.filter(
            po__buyer=self.vendor,
            status__in=['received', 'under_review', 'matched']
        ).count()
        
        return context

class PRListView(BuyerPermissionRequiredMixin, ListView):
    model = PurchaseRequisition
    template_name = 'procurement/buyer/pr_list.html'
    context_object_name = 'requisitions'
    
    def get_queryset(self):
        return PurchaseRequisition.objects.filter(buyer=self.vendor).order_by('-created_at')

class PRCreateView(BuyerPermissionRequiredMixin, CreateView):
    model = PurchaseRequisition
    form_class = PurchaseRequisitionForm
    template_name = 'procurement/buyer/pr_form.html'
    success_url = reverse_lazy('procurement:buyer_pr_list')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.POST:
            context['items_formset'] = PRItemFormSet(self.request.POST, buyer_vendor=self.vendor)
        else:
            context['items_formset'] = PRItemFormSet(buyer_vendor=self.vendor)
        return context
        
    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            with transaction.atomic():
                self.object = form.save(commit=False)
                self.object.buyer = self.vendor
                self.object.requested_by = self.request.user
                self.object.pr_number = f"PR-{timezone.now().strftime('%Y%m%d%H%M%S')}" # Simple generator
                self.object.status = 'draft' # Set to draft initially so it appears in pending count
                self.object.save()
                
                items = items_formset.save(commit=False)
                # Get buyer's preferred currency (inherited if employee)
                preferred_currency = get_user_currency(self.request.user, self.request)
                
                for item in items:
                    item.requisition = self.object
                    item.currency = preferred_currency
                    item.save()
            
            messages.success(self.request, "Purchase Requisition created.")
            return redirect(self.success_url)
        else:
            return self.render_to_response(self.get_context_data(form=form))

class PRDetailView(BuyerPermissionRequiredMixin, DetailView):
    model = PurchaseRequisition
    template_name = 'procurement/buyer/pr_detail.html'
    context_object_name = 'pr'
    
    def get_queryset(self):
        return PurchaseRequisition.objects.filter(buyer=self.vendor)

class PRApprovalView(BuyerPermissionRequiredMixin, View):
    def post(self, request, pk):
        pr = get_object_or_404(PurchaseRequisition, pk=pk, buyer=self.vendor)
        
        action = request.POST.get('action')
        if action == 'approve':
            pr.status = 'approved'
            messages.success(request, f"Purchase Requisition {pr.pr_number} approved.")
        elif action == 'reject':
            pr.status = 'rejected'
            messages.warning(request, f"Purchase Requisition {pr.pr_number} rejected.")
        else:
            messages.error(request, "Invalid action.")
            return redirect('procurement:buyer_pr_detail', pk=pk)
            
        pr.save()
        return redirect('procurement:buyer_pr_detail', pk=pk)

class RFQCreateView(BuyerPermissionRequiredMixin, CreateView):
    model = RFQ
    form_class = RFQCreateForm
    template_name = 'procurement/buyer/rfq_form.html'
    success_url = reverse_lazy('procurement:buyer_rfq_list')
    
    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs
        
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get approved requisition items that are not yet assigned to an RFQ
        context['pending_items'] = PurchaseRequisitionItem.objects.filter(
            requisition__buyer=self.vendor,
            requisition__status='approved',
            rfq__isnull=True
        ).select_related('requisition', 'part')
        return context

    def form_valid(self, form):
        self.object = form.save(commit=False)
        self.object.buyer = self.vendor
        self.object.created_by = self.request.user
        self.object.rfq_number = f"RFQ-{timezone.now().strftime('%Y%m%d%H%M%S')}"
        self.object.status = 'published'
        self.object.save()
        form.save_m2m()
        
        # Link selected PR items to this RFQ
        selected_items = self.request.POST.getlist('selected_items')
        if selected_items:
            items_to_update = PurchaseRequisitionItem.objects.filter(
                id__in=selected_items,
                requisition__buyer=self.vendor,
                rfq__isnull=True
            )
            items_to_update.update(rfq=self.object)
            
        messages.success(self.request, "RFQ created and vendors invited.")
        return redirect(self.success_url)

class RFQUpdateView(BuyerPermissionRequiredMixin, UpdateView):
    model = RFQ
    form_class = RFQCreateForm
    template_name = 'procurement/buyer/rfq_form.html'
    success_url = reverse_lazy('procurement:buyer_rfq_list')
    
    def get_queryset(self):
        return RFQ.objects.filter(buyer=self.vendor, status__in=['draft', 'published'])
        
    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get approved requisition items that are EITHER pending OR already assigned to this RFQ
        # This allows adding new items or seeing existing ones
        context['pending_items'] = PurchaseRequisitionItem.objects.filter(
            Q(requisition__buyer=self.vendor, requisition__status='approved', rfq__isnull=True) |
            Q(rfq=self.object)
        ).select_related('requisition', 'part').distinct()
        
        # Pass already selected items IDs to template to check checkboxes
        context['selected_item_ids'] = list(self.object.pr_items.values_list('id', flat=True))
        return context

    def form_valid(self, form):
        self.object = form.save()
        
        # Handle Items
        # 1. Unlink items not in selection
        selected_items = [int(x) for x in self.request.POST.getlist('selected_items')]
        
        # Remove items that were previously linked but not selected now
        self.object.pr_items.exclude(id__in=selected_items).update(rfq=None)
        
        # 2. Link newly selected items
        if selected_items:
            PurchaseRequisitionItem.objects.filter(
                id__in=selected_items,
                requisition__buyer=self.vendor
            ).update(rfq=self.object)
            
        messages.success(self.request, "RFQ updated successfully.")
        return redirect(self.success_url)

class RFQListView(BuyerPermissionRequiredMixin, ListView):
    model = RFQ
    template_name = 'procurement/buyer/rfq_list.html'
    context_object_name = 'rfqs'
    
    def get_queryset(self):
        return RFQ.objects.filter(buyer=self.vendor).order_by('-created_at')

class RFQDetailView(BuyerPermissionRequiredMixin, DetailView):
    model = RFQ
    template_name = 'procurement/buyer/rfq_detail.html'
    context_object_name = 'rfq'
    
    def get_queryset(self):
        return RFQ.objects.filter(buyer=self.vendor)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        rfq = self.object
        quotations = rfq.quotations.filter(status='submitted')
        
        bids = []
        if quotations.exists():
            # Find best metrics for highlighting
            min_price = min(q.total_amount for q in quotations)
            # earliest_delivery might be null, so handle that
            valid_dates = [q.items.first().delivery_date for q in quotations if q.items.exists() and q.items.first().delivery_date]
            best_date = min(valid_dates) if valid_dates else None

            for quote in quotations:
                first_item = quote.items.first()
                delivery_date = first_item.delivery_date if first_item else None
                
                # Calculate total quantity and financials
                total_qty = quote.items.aggregate(total=Sum('quantity_offered'))['total'] or 0
                
                # Calculate aggregated tax and discount
                total_tax = Decimal('0.00')
                total_discount = Decimal('0.00')
                
                for item in quote.items.all():
                    # Recalculate per item to be safe, or use properties if available
                    # Item Total = (Unit Price * Qty) - Discount + Tax
                    base = item.unit_price * item.quantity_offered
                    
                    # Discount
                    if item.discount_type == 'percent':
                        discount_amount = base * (item.discount_rate / 100)
                    else:
                        discount_amount = item.discount_rate
                    total_discount += discount_amount
                    
                    after_discount = max(Decimal('0.00'), base - discount_amount)
                    
                    # Tax
                    if item.tax_type == 'percent':
                        tax_amount = after_discount * (item.tax_rate / 100)
                    else:
                        tax_amount = item.tax_rate
                    total_tax += tax_amount

                bid_data = {
                    'quote_id': quote.id,
                    'vendor_name': quote.vendor.name,
                    'items_count': total_qty,
                    'currency': quote.currency,
                    'total_amount': quote.total_amount,
                    'avg_unit_price': quote.total_amount / total_qty if total_qty > 0 else 0, # Kept for backward compat if needed
                    'original_unit_price': quote.items.first().unit_price if quote.items.exists() else 0, # Assuming consistent unit price for display
                    'total_tax': total_tax,
                    'total_discount': total_discount,
                    'tax_rate': first_item.tax_rate if first_item else 0,
                    'tax_type': first_item.tax_type if first_item else 'percent',
                    'discount_rate': first_item.discount_rate if first_item else 0,
                    'discount_type': first_item.discount_type if first_item else 'percent',
                    'earliest_delivery': delivery_date,
                    'is_cheapest': quote.total_amount == min_price,
                    'is_fastest': delivery_date == best_date if best_date else False,
                }
                bids.append(bid_data)
        
        context['analysis'] = {'bids': bids}
        return context

class AwardPOView(BuyerPermissionRequiredMixin, View):
    def post(self, request, pk):
        quotation = get_object_or_404(VendorQuotation, pk=pk, rfq__buyer=self.vendor)
        
        # Check if already awarded or RFQ closed?
        if quotation.rfq.status == 'closed':
            messages.error(request, "This RFQ is already closed.")
            return redirect('procurement:buyer_rfq_detail', pk=quotation.rfq.pk)

        with transaction.atomic():
            # 1. Update Quotation Status
            quotation.status = 'accepted'
            quotation.save()
            
            # 2. Update RFQ Status
            rfq = quotation.rfq
            rfq.status = 'closed'
            rfq.save()
            
            # 3. Create Purchase Order
            # Generate unique e-commerce style PO number
            import secrets
            import string
            
            def generate_unique_po_number():
                while True:
                    # Format: PO-YYYYMMDD-XXXX (4 random alphanumeric)
                    date_str = timezone.now().strftime('%Y%m%d')
                    random_str = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(4))
                    po_num = f"PO-{date_str}-{random_str}"
                    if not PurchaseOrder.objects.filter(po_number=po_num).exists():
                        return po_num

            po = PurchaseOrder.objects.create(
                po_number=generate_unique_po_number(),
                quotation=quotation,  # Use quotation instead of rfq directly if needed, or check model
                vendor=quotation.vendor,
                buyer=self.vendor,
                created_by=request.user,
                total_amount=quotation.total_amount,
                currency=quotation.currency, # Propagate currency from quotation
                status='issued'
            )
            
            # 4. Create PO Items from Quotation Items
            for q_item in quotation.items.all():
                # Attempt to find the winning vendor's part version
                # This ensures inventory deductions target the correct vendor's stock
                vendor_part = None
                original_part = q_item.pr_item.part if q_item.pr_item else None
                
                if original_part and original_part.parts_number:
                    clean_part_number = original_part.parts_number.strip()
                    # Try to find part belonging to the winning vendor
                    vendor_part = Part.objects.filter(
                        vendor=quotation.vendor,
                        parts_number__iexact=clean_part_number
                    ).first()
                
                # If not found, fallback to original part (though this may be from another vendor)
                # Ideally, we should create a part record for the vendor if missing, but for now we link what we have
                final_part = vendor_part if vendor_part else original_part

                PurchaseOrderItem.objects.create(
                    po=po,
                    part=final_part,
                    part_description=q_item.pr_item.part_description if q_item.pr_item else "Unknown Item",
                    quantity=q_item.quantity_offered,
                    unit_price=q_item.unit_price,
                    # Copy tax and discount from QuotationItem
                    tax_rate=q_item.tax_rate,
                    tax_type=q_item.tax_type,
                    discount_rate=q_item.discount_rate,
                    discount_type=q_item.discount_type,
                )
                
            messages.success(request, f"Purchase Order {po.po_number} created for {quotation.vendor.name}")
            
        return redirect('procurement:buyer_po_detail', pk=po.pk)

class BuyerPOListView(BuyerPermissionRequiredMixin, ListView):
    model = PurchaseOrder
    template_name = 'procurement/buyer/po_list.html'
    context_object_name = 'orders'
    
    def get_queryset(self):
        return PurchaseOrder.objects.filter(buyer=self.vendor).order_by('-created_at')

class BuyerPODetailView(BuyerPermissionRequiredMixin, DetailView):
    model = PurchaseOrder
    template_name = 'procurement/buyer/po_detail.html'
    context_object_name = 'po'
    
    def get_queryset(self):
        return PurchaseOrder.objects.filter(buyer=self.vendor)
        
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Calculate received status for progress bars if needed
        return context


class ManualVendorCreateView(BuyerPermissionRequiredMixin, FormView):
    template_name = 'procurement/buyer/manual_vendor_create.html'
    form_class = ManualVendorCreationForm
    success_url = reverse_lazy('procurement:buyer_dashboard')

    def form_valid(self, form):
        with transaction.atomic():
            data = form.cleaned_data
            
            # 1. Create User
            User = get_user_model()
            if User.objects.filter(email=data['business_email']).exists():
                form.add_error('business_email', 'User with this email already exists.')
                return self.form_invalid(form)
            
            from django.utils.crypto import get_random_string
            random_password = get_random_string(length=12)
            
            user = User.objects.create_user(
                email=data['business_email'],
                password=random_password,
                is_active=True
            )
            if hasattr(user, 'role'):
                user.role = 'seller'
                user.save()

            # 2. Create BusinessPartner
            bp = BusinessPartner.objects.create(
                user=user,
                name=data['business_name'],
                legal_identifier=data['tax_id_no'],
                type='company',
                status='pending',  # Set to pending initially
                created_by=self.request.user
            )
            
            # Add 'vendor' role
            vendor_role, _ = BusinessPartnerRole.objects.get_or_create(business_partner=bp, role_type='vendor')
            
            # Create ContactInfo
            ContactInfo.objects.create(
                business_partner=bp,
                contact_type='email',
                value=data['business_email'],
                is_primary=True
            )
            ContactInfo.objects.create(
                business_partner=bp,
                contact_type='phone',
                value=data['business_phone'],
                is_primary=True
            )

            # Create Address
            Address.objects.create(
                business_partner=bp,
                address_type='office',
                street=data['address'],
                city=data['city'].name,
            )
            
            # TODO: Handle file uploads (CR, Tax Cert)
            
            messages.success(self.request, f"Vendor {bp.name} created successfully.")
            return super().form_valid(form)

class ManualVendorListView(BuyerPermissionRequiredMixin, ListView):
    model = BusinessPartner
    template_name = 'procurement/buyer/manual_vendor_list.html'
    context_object_name = 'vendors'
    
    def get_queryset(self):
        # Show vendors created by the current user
        return BusinessPartner.objects.filter(
            roles__role_type='vendor',
            created_by=self.request.user
        ).order_by('-created_at')

class GRNCreateView(BuyerPermissionRequiredMixin, CreateView):
    model = GoodsReceipt
    form_class = GoodsReceiptForm
    template_name = 'procurement/buyer/grn_form.html'
    
    def get_success_url(self):
        return reverse_lazy('procurement:buyer_dashboard')

    def dispatch(self, request, *args, **kwargs):
        # Ensure vendor is available before accessing it
        if not request.user.is_authenticated:
            return redirect('login')
            
        self.vendor = self.get_vendor()
        if not self.vendor:
             return super().dispatch(request, *args, **kwargs)
             
        self.po = get_object_or_404(PurchaseOrder, pk=self.kwargs['po_id'], buyer=self.vendor)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['po'] = self.po
        
        if self.request.POST:
            context['items_formset'] = GRNItemFormSet(self.request.POST)
            # Hydrate forms with po_item object for display in case of errors
            for form in context['items_formset']:
                if form.is_bound:
                    po_item_id = form.data.get(form.prefix + '-po_item')
                    if po_item_id:
                        from .models import PurchaseOrderItem
                        try:
                            po_item = PurchaseOrderItem.objects.get(pk=po_item_id)
                            # Set in initial so template can access it via item_form.initial.po_item
                            form.initial['po_item'] = po_item
                        except PurchaseOrderItem.DoesNotExist:
                            pass
        else:
            initial_data = []
            # Only show items that are not fully received
            for item in self.po.items.all():
                remaining = item.quantity - item.quantity_received
                if remaining > 0:
                    initial_data.append({
                        'po_item': item,
                        'quantity_received': remaining, # Default to receiving all remaining
                        'quantity_rejected': 0
                    })
            
            context['items_formset'] = GRNItemFormSet(initial=initial_data)
            context['items_formset'].extra = len(initial_data)
            
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        items_formset = context['items_formset']
        
        if form.is_valid() and items_formset.is_valid():
            with transaction.atomic():
                self.object = form.save(commit=False)
                self.object.po = self.po
                self.object.created_by = self.request.user
                self.object.grn_number = f"GRN-{timezone.now().strftime('%Y%m%d%H%M%S')}"
                self.object.save()
                
                items = items_formset.save(commit=False)
                all_received = True
                
                for item in items:
                    item.grn = self.object
                    item.save()
                    
                    # Update PO Item
                    po_item = item.po_item
                    po_item.quantity_received += item.quantity_accepted
                    po_item.save()
                    
                    # Update Inventory (Buyer's Stock IN)
                    if po_item.part:
                        # 1. Buyer IN
                        clean_part_number = po_item.part.parts_number.strip() if po_item.part.parts_number else ''
                        buyer_part = Part.objects.filter(
                            vendor=self.vendor,
                            parts_number__iexact=clean_part_number
                        ).first()
                        
                        if not buyer_part:
                            # Clone from Seller's Part
                            original_part = po_item.part
                            buyer_part = Part.objects.create(
                                vendor=self.vendor,
                                parts_number=original_part.parts_number,
                                material_description=original_part.material_description,
                                material_description_ar=original_part.material_description_ar,
                                manufacturer_part_number=original_part.manufacturer_part_number,
                                manufacturer_oem_number=original_part.manufacturer_oem_number,
                                category=original_part.category,
                                brand=original_part.brand,
                                price=po_item.unit_price, # Cost price for buyer
                                original_currency=self.po.currency,
                                status='published',
                                is_active=True
                            )
                        
                        inventory, created = Inventory.objects.get_or_create(
                            part=buyer_part,
                            defaults={'stock': 0}
                        )
                        
                        # Lock for update
                        inventory = Inventory.objects.select_for_update().get(pk=inventory.pk)
                        
                        old_qty = inventory.stock
                        inventory.stock += item.quantity_accepted
                        inventory.last_restock_date = timezone.now()
                        inventory.save()
                        
                        InventoryTransaction.objects.create(
                            inventory=inventory,
                            transaction_type='restock',
                            quantity_change=item.quantity_accepted,
                            previous_quantity=old_qty,
                            new_quantity=inventory.stock,
                            order=None,
                            created_by=self.request.user,
                            notes=f"GRN {self.object.grn_number} (PO {self.po.po_number})"
                        )
                        
                        # 2. Seller OUT
                        # We must ensure we deduct from the correct vendor part
                        # Even if po_item.part points to another vendor's part (e.g. legacy data),
                        # we should try to find the current vendor's version of that part.
                        
                        seller_part = po_item.part
                        
                        # Safety check: If the part doesn't belong to the PO vendor, try to find the correct one
                        if seller_part and seller_part.vendor != self.po.vendor:
                            clean_part_number = seller_part.parts_number.strip() if seller_part.parts_number else ''
                            correct_vendor_part = Part.objects.filter(
                                vendor=self.po.vendor,
                                parts_number__iexact=clean_part_number
                            ).first()
                            
                            if correct_vendor_part:
                                seller_part = correct_vendor_part
                            # If not found, we fall back to the linked part but only if it's not a different vendor (which would be weird)
                            # Actually, if we can't find the vendor's part, we can't deduct their inventory.
                            # But if we deduct from 'seller_part' (Vendor C), that's definitely wrong.
                            elif seller_part.vendor and seller_part.vendor != self.po.vendor:
                                # We shouldn't touch another vendor's part.
                                seller_part = None 

                        if seller_part:
                            # Ensure we default to current part quantity if inventory doesn't exist
                            seller_inv, _ = Inventory.objects.get_or_create(
                                part=seller_part, 
                                defaults={'stock': seller_part.quantity}
                            )
                            
                            # Lock for update
                            seller_inv = Inventory.objects.select_for_update().get(pk=seller_inv.pk)
                            
                            seller_old_qty = seller_inv.stock
                            
                            # Prevent negative stock if system count is lower than actual shipment
                            if seller_inv.stock >= item.quantity_accepted:
                                seller_inv.stock -= item.quantity_accepted
                            else:
                                seller_inv.stock = 0
                                
                            seller_inv.save()
                            
                            InventoryTransaction.objects.create(
                                inventory=seller_inv,
                                transaction_type='sale',
                                quantity_change=seller_inv.stock - seller_old_qty,
                                previous_quantity=seller_old_qty,
                                new_quantity=seller_inv.stock,
                                order=None,
                                created_by=self.request.user, # Technically action by buyer, but affecting seller
                                notes=f"Stock deduction for GRN {self.object.grn_number} (PO {self.po.po_number})"
                            )
                        
                        
                    if po_item.quantity_received < po_item.quantity:
                        all_received = False
                
                # Update PO Status
                if all_received:
                    self.po.status = 'completed'
                elif self.po.items.filter(quantity_received__gt=0).exists():
                    self.po.status = 'partially_received'
                self.po.save()
                
            messages.success(self.request, f"Goods Receipt {self.object.grn_number} created.")
            return redirect(self.get_success_url())
        else:
            return self.render_to_response(self.get_context_data(form=form))

class BuyerInvoiceListView(BuyerPermissionRequiredMixin, ListView):
    model = VendorInvoice
    template_name = 'procurement/buyer/invoice_list.html'
    context_object_name = 'invoices'
    
    def get_queryset(self):
        return VendorInvoice.objects.filter(po__buyer=self.vendor).order_by('-created_at')

class BuyerInvoiceDetailView(BuyerPermissionRequiredMixin, DetailView):
    model = VendorInvoice
    template_name = 'procurement/buyer/invoice_detail.html'
    context_object_name = 'invoice'
    
    def get_queryset(self):
        return VendorInvoice.objects.filter(po__buyer=self.vendor)

class BuyerInvoiceActionView(BuyerPermissionRequiredMixin, View):
    def post(self, request, pk):
        invoice = get_object_or_404(VendorInvoice, pk=pk, po__buyer=self.vendor)
        action = request.POST.get('action')
        
        if action == 'approve':
            with transaction.atomic():
                # 1. Update Invoice Status
                invoice.status = 'approved' # Or 'paid' immediately? Let's say approved first, but user asked for "Cash Out"
                # If we do "Cash Out" now, status should be 'paid'.
                invoice.status = 'paid'
                invoice.save()
                
                # 2. Financial Transaction (Wallet Transfer)
                # Get Buyer Wallet
                buyer_wallet, _ = Wallet.objects.get_or_create(
                    owner_content_type__model='businesspartner',
                    owner_id=self.vendor.id,
                    defaults={'currency': invoice.currency} # Assumption
                )
                
                # Get Vendor Wallet
                vendor_wallet, _ = Wallet.objects.get_or_create(
                    owner_content_type__model='businesspartner',
                    owner_id=invoice.po.vendor.id,
                    defaults={'currency': invoice.currency}
                )
                
                # Calculate Tax and Discount totals from Invoice (PO Items)
                total_tax = invoice.total_tax
                total_discount = invoice.total_discount

                # Create Transaction
                trx = Transaction.objects.create(
                    source_wallet=buyer_wallet,
                    destination_wallet=vendor_wallet,
                    amount_base=invoice.total_amount, # Need to handle currency conversion if different
                    amount_display=invoice.total_amount,
                    exchange_rate=Decimal('1.000000'),
                    currency=invoice.currency,
                    transaction_type='PAYMENT', # Or specific procurement type
                    status='completed',
                    metadata={
                        'description': f"Payment for Invoice {invoice.invoice_number} (PO {invoice.po.po_number})",
                        'tax': str(total_tax),
                        'discount': str(total_discount),
                        'order_id': invoice.po.id,
                        'order_number': invoice.po.po_number,
                        'is_procurement': True,
                        'is_native_price': True
                    }
                )
                
                # Inventory Settlement (Seller OUT and Buyer IN) is now handled in GRN (Goods Receipt)
                
                messages.success(request, f"Invoice {invoice.invoice_number} approved and paid.")
                
        elif action == 'reject':
            invoice.status = 'disputed' # or 'rejected' if available in choices
            invoice.save()
            messages.warning(request, f"Invoice {invoice.invoice_number} rejected.")
            
        return redirect('procurement:buyer_invoice_detail', pk=pk)

from parts.models import Inventory, Part, InventoryTransaction

class BuyerProcurementLedgerView(BuyerPermissionRequiredMixin, TemplateView):
    template_name = 'procurement/buyer/ledger.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        ledger_entries = []
        
        # 1. Financial Transactions
        buyer_wallet = Wallet.objects.filter(
            owner_content_type__model='businesspartner',
            owner_id=self.vendor.id
        ).first()
        
        if buyer_wallet:
            fin_txs = Transaction.objects.filter(
                Q(source_wallet=buyer_wallet) | Q(destination_wallet=buyer_wallet)
            ).select_related('source_wallet', 'destination_wallet').order_by('-created_at')
            
            for tx in fin_txs:
                is_debit = tx.source_wallet == buyer_wallet
                ledger_entries.append({
                    'type': 'financial',
                    'date': tx.created_at,
                    'reference': f"TRX-{tx.id}",
                    'description': tx.metadata.get('description') or tx.get_transaction_type_display(),
                    'amount': tx.amount_display,
                    'tax': tx.metadata.get('tax', '0.00'),
                    'discount': tx.metadata.get('discount', '0.00'),
                    'currency': tx.currency,
                    'is_debit': is_debit,
                    'status': tx.status
                })
                
        # 2. Inventory Transactions
        # Get all parts owned by this vendor (Buyer)
        inv_txs = InventoryTransaction.objects.filter(
            inventory__part__vendor=self.vendor
        ).select_related('inventory', 'inventory__part').order_by('-timestamp')
        
        for tx in inv_txs:
            ledger_entries.append({
                'type': 'inventory',
                'date': tx.timestamp,
                'reference': f"INV-{tx.id}",
                'description': f"{tx.inventory.part.name} ({tx.get_transaction_type_display()})",
                'amount': abs(tx.quantity_change),
                'unit': 'PCS', # Assumption
                'is_debit': tx.quantity_change < 0, # Out is Debit-like (asset reduction? No, usually Credit asset. But let's stick to Out/In)
                # Let's map: In = Green, Out = Red
                'is_in': tx.quantity_change > 0,
                'status': 'completed'
            })
            
        # Sort by date descending
        ledger_entries.sort(key=lambda x: x['date'], reverse=True)
        
        context['ledger_entries'] = ledger_entries
        return context
