from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator
from django.utils.translation import gettext_lazy as _
from django.utils import timezone
from decimal import Decimal
import uuid

# We use string references to avoid circular imports, but here are the relationships:
# settings.AUTH_USER_MODEL -> The Employee making the request
# business_partners.BusinessPartner -> The Vendor
# parts.Part -> The Item being bought

class ProcurementMixin(models.Model):
    """
    Base mixin for Procurement models providing audit trails and tenant isolation.
    """
    # Tenant ID for multi-tenancy (matches BusinessPartner approach)
    tenant_id = models.CharField(
        max_length=20, 
        db_index=True, 
        default='public',
        help_text="Tenant ID for data isolation"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.SET_NULL, 
        null=True, 
        related_name="%(class)s_created"
    )

    class Meta:
        abstract = True


class PurchaseRequisition(ProcurementMixin):
    """
    Step 1: Internal demand. 
    "I need these parts by this date."
    """
    buyer = models.ForeignKey(
        'business_partners.BusinessPartner', 
        on_delete=models.CASCADE,
        related_name='buy_requisitions',
        null=True,
        blank=True,
        help_text="The organization making this request"
    )
    
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('pending_approval', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rfq_generated', 'RFQ Generated'),
        ('rejected', 'Rejected'),
    )
    
    # Human readable ID (e.g., PR-2024-001)
    pr_number = models.CharField(max_length=50, unique=True)
    
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE,
        related_name='requisitions'
    )
    department = models.CharField(max_length=100, blank=True)
    required_date = models.DateField()
    priority = models.CharField(max_length=20, choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High')], default='medium')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    notes = models.TextField(blank=True)

    def __str__(self):
        return f"{self.pr_number} - {self.status}"


class PurchaseRequisitionItem(models.Model):
    requisition = models.ForeignKey(PurchaseRequisition, related_name='items', on_delete=models.CASCADE)
    
    # Link to Catalog Part (Optional, allows free-text ordering)
    part = models.ForeignKey('parts.Part', on_delete=models.SET_NULL, null=True, blank=True)
    part_description = models.CharField(max_length=255, help_text="Fallback description if Part ID is null")
    part_number = models.CharField(max_length=100, blank=True)
    brand_manufacturer = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=50, blank=True)
    
    # Link to RFQ (Which RFQ is handling this item?)
    rfq = models.ForeignKey('RFQ', on_delete=models.SET_NULL, null=True, blank=True, related_name='pr_items')
    
    quantity = models.PositiveIntegerField()
    uom = models.CharField(max_length=20, default='PCS', help_text="Unit of Measure")
    currency = models.CharField(max_length=3, default='SAR')
    
    def __str__(self):
        return f"{self.part_description} (x{self.quantity})"


class RFQ(ProcurementMixin):
    """
    Step 2: Request for Quotation.
    Bundles multiple PR items to send to vendors.
    """
    buyer = models.ForeignKey(
        'business_partners.BusinessPartner', 
        on_delete=models.CASCADE,
        related_name='buy_rfqs',
        null=True,
        blank=True,
        help_text="The organization requesting the quote"
    )

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('published', 'Published to Vendors'),
        ('closed', 'Closed for Bidding'),
        ('awarded', 'Awarded'),
        ('cancelled', 'Cancelled'),
    )
    
    rfq_number = models.CharField(max_length=50, unique=True)
    title = models.CharField(max_length=200)
    closing_date = models.DateField()
    notes = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    
    # Which vendors are invited?
    invited_vendors = models.ManyToManyField('business_partners.BusinessPartner', related_name='rfq_invitations')

    def __str__(self):
        return f"{self.rfq_number} - {self.title}"


class VendorQuotation(ProcurementMixin):
    """
    Step 3: The Vendor's Response.
    "I can supply this for $100."
    """
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('accepted', 'Accepted (Winner)'),
        ('rejected', 'Rejected'),
    )

    rfq = models.ForeignKey(RFQ, related_name='quotations', on_delete=models.CASCADE, null=True, blank=True)
    vendor = models.ForeignKey('business_partners.BusinessPartner', related_name='quotations', on_delete=models.CASCADE)
    
    quotation_reference = models.CharField(max_length=100, help_text="Vendor's internal quote #")
    customer_name = models.CharField(max_length=255, null=True, blank=True, help_text="Customer name for manual quotations")
    valid_until = models.DateField()
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    currency = models.CharField(max_length=3, default='SAR')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    
    def __str__(self):
        return f"Quote {self.quotation_reference} from {self.vendor.name}"


class QuotationItem(models.Model):
    quotation = models.ForeignKey(VendorQuotation, related_name='items', on_delete=models.CASCADE)
    
    # Links back to the original PR Item for comparison (optional for manual quotes)
    pr_item = models.ForeignKey(PurchaseRequisitionItem, on_delete=models.CASCADE, null=True, blank=True)
    # Link to Catalog Part for manual quotes (optional, allows picking from inventory)
    part = models.ForeignKey('parts.Part', on_delete=models.SET_NULL, null=True, blank=True, help_text="Linked inventory part for manual quotes")
    item_description = models.CharField(max_length=255, null=True, blank=True, help_text="Item name/description for manual quotes")
    
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    quantity_offered = models.PositiveIntegerField()
    
    # Tax and Discount
    tax_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    tax_type = models.CharField(
        max_length=10, 
        choices=[('percent', 'Percent'), ('fixed', 'Fixed')],
        default='percent'
    )
    discount_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount_type = models.CharField(
        max_length=10, 
        choices=[('percent', 'Percent'), ('fixed', 'Fixed')],
        default='percent'
    )
    
    # Vendor promises
    delivery_date = models.DateField(null=True, blank=True)
    remarks = models.CharField(max_length=255, blank=True)

    @property
    def line_total(self):
        # Base Total
        base = self.unit_price * self.quantity_offered
        
        # Apply Discount first
        if self.discount_type == 'percent':
            discount_amount = base * (self.discount_rate / 100)
        else:
            discount_amount = self.discount_rate
        
        after_discount = max(Decimal('0.00'), base - discount_amount)
        
        # Apply Tax on discounted amount
        if self.tax_type == 'percent':
            tax_amount = after_discount * (self.tax_rate / 100)
        else:
            tax_amount = self.tax_rate
            
        return after_discount + tax_amount


class PurchaseOrder(ProcurementMixin):
    """
    Step 4: The Legal Contract.
    Created from an accepted VendorQuotation.
    """
    buyer = models.ForeignKey(
        'business_partners.BusinessPartner', 
        on_delete=models.CASCADE,
        related_name='buy_orders',
        null=True,
        blank=True,
        help_text="The organization buying the goods"
    )

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('pending_approval', 'Pending Approval'),
        ('issued', 'Issued to Vendor'),
        ('acknowledged', 'Acknowledged by Vendor'),
        ('partially_received', 'Partially Received'),
        ('completed', 'Completed (All Goods Received)'),
        ('cancelled', 'Cancelled'),
    )

    po_number = models.CharField(max_length=50, unique=True)
    quotation = models.OneToOneField(VendorQuotation, on_delete=models.PROTECT, null=True, blank=True)
    vendor = models.ForeignKey('business_partners.BusinessPartner', related_name='purchase_orders', on_delete=models.PROTECT)
    
    total_amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, default='SAR')
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    
    # Links to Finance
    payment_terms = models.CharField(max_length=100, blank=True, help_text="e.g. Net 30")
    
    @property
    def has_sufficient_inventory(self):
        """
        Check if the vendor has sufficient stock for all items in the PO.
        Aggregates quantities by part number to handle multiple items for the same part.
        Finds the specific part record for THIS vendor to check actual stock.
        """
        from collections import defaultdict
        from parts.models import Part
        
        needed = defaultdict(int)
        
        # First pass: aggregate quantities needed per part number
        for item in self.items.all():
            if item.part and item.part.parts_number:
                needed[item.part.parts_number] += item.quantity
        
        # Second pass: check against available stock in VENDOR'S inventory
        for part_number, qty_needed in needed.items():
            # Clean the part number to handle potential whitespace issues
            clean_part_number = part_number.strip() if part_number else part_number
            
            # Find the part record belonging specifically to this PO's vendor
            # Use iexact to handle case sensitivity
            vendor_part = Part.objects.filter(
                vendor=self.vendor,
                parts_number__iexact=clean_part_number
            ).first()
            
            if not vendor_part:
                # Vendor hasn't listed this part, so they have 0 stock
                return False
                
            # Refresh to ensure we catch late inventory updates
            vendor_part.refresh_from_db()
            
            if vendor_part.quantity < qty_needed:
                return False
        
        return True

    @property
    def total_tax(self):
        return sum(item.tax_amount for item in self.items.all())

    @property
    def total_discount(self):
        return sum(item.discount_amount for item in self.items.all())

    @property
    def has_paid_invoice(self):
        return self.invoices.filter(status='paid').exists()

    @property
    def can_receive_goods(self):
        valid_status = self.status in ['issued', 'acknowledged', 'partially_received']
        return valid_status and self.has_paid_invoice

    def __str__(self):
        return f"PO {self.po_number} - {self.vendor.name}"


class PurchaseOrderItem(models.Model):
    po = models.ForeignKey(PurchaseOrder, related_name='items', on_delete=models.CASCADE)
    part_description = models.CharField(max_length=255)
    part = models.ForeignKey('parts.Part', on_delete=models.SET_NULL, null=True, blank=True)
    
    quantity = models.PositiveIntegerField()
    quantity_received = models.PositiveIntegerField(default=0)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    
    # Tax and Discount
    tax_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    tax_type = models.CharField(
        max_length=10, 
        choices=[('percent', 'Percent'), ('fixed', 'Fixed')],
        default='percent'
    )
    discount_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount_type = models.CharField(
        max_length=10, 
        choices=[('percent', 'Percent'), ('fixed', 'Fixed')],
        default='percent'
    )

    @property
    def discount_amount(self):
        base = self.unit_price * self.quantity
        if self.discount_type == 'percent':
            return base * (self.discount_rate / 100)
        return self.discount_rate

    @property
    def tax_amount(self):
        base = self.unit_price * self.quantity
        discount = self.discount_amount
        after_discount = max(Decimal('0.00'), base - discount)
        
        if self.tax_type == 'percent':
            return after_discount * (self.tax_rate / 100)
        return self.tax_rate

    @property
    def line_total(self):
        base = self.unit_price * self.quantity
        discount = self.discount_amount
        after_discount = max(Decimal('0.00'), base - discount)
        return after_discount + self.tax_amount

    def __str__(self):
        return f"{self.part_description} - {self.quantity}"


class GoodsReceipt(ProcurementMixin):
    """
    Step 5: GRN (Goods Receipt Note).
    "We received the shipment."
    """
    po = models.ForeignKey(PurchaseOrder, related_name='goods_receipts', on_delete=models.PROTECT)
    grn_number = models.CharField(max_length=50, unique=True)
    received_date = models.DateField(default=timezone.now)
    delivery_note_number = models.CharField(max_length=100, blank=True, help_text="Vendor's delivery note #")
    
    notes = models.TextField(blank=True)
    
    def __str__(self):
        return f"GRN {self.grn_number} for {self.po.po_number}"


class GoodsReceiptItem(models.Model):
    grn = models.ForeignKey(GoodsReceipt, related_name='items', on_delete=models.CASCADE)
    po_item = models.ForeignKey(PurchaseOrderItem, on_delete=models.PROTECT)
    
    quantity_received = models.PositiveIntegerField()
    quantity_accepted = models.PositiveIntegerField()
    quantity_rejected = models.PositiveIntegerField(default=0)
    
    rejection_reason = models.CharField(max_length=255, blank=True)
    
    batch_number = models.CharField(max_length=50, blank=True)
    expiry_date = models.DateField(null=True, blank=True)

    def save(self, *args, **kwargs):
        # Auto-calculate accepted if not set
        if self.quantity_accepted is None:
            self.quantity_accepted = self.quantity_received - self.quantity_rejected
        super().save(*args, **kwargs)


class VendorInvoice(ProcurementMixin):
    """
    Step 6: Invoice.
    "Pay us for the goods."
    """
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('received', 'Received'),
        ('under_review', 'Under Review'),
        ('matched', 'Matched with PO/GRN'),
        ('approved', 'Approved for Payment'),
        ('paid', 'Paid'),
        ('disputed', 'Disputed'),
        ('cancelled', 'Cancelled'),
    )

    po = models.ForeignKey(PurchaseOrder, related_name='invoices', on_delete=models.PROTECT)
    invoice_number = models.CharField(max_length=50, help_text="Vendor's invoice number")
    
    invoice_date = models.DateField()
    due_date = models.DateField()
    
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.00'))])
    currency = models.CharField(max_length=3, default='SAR')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='received')
    
    # File attachment
    invoice_file = models.FileField(upload_to='procurement/invoices/', null=True, blank=True)

    @property
    def total_tax(self):
        total = Decimal('0.00')
        for item in self.po.items.all():
             total += item.tax_amount
        return total

    @property
    def total_discount(self):
        total = Decimal('0.00')
        for item in self.po.items.all():
             total += item.discount_amount
        return total

    class Meta:
        unique_together = ('po', 'invoice_number')

    def __str__(self):
        return f"Invoice {self.invoice_number} from {self.po.vendor.name}"


class VendorManualPurchaseOrder(ProcurementMixin):
    """
    Purchase Order created manually by a Vendor for their own suppliers.
    """
    PRIORITY_CHOICES = (
        ('normal', 'Normal'),
        ('urgent', 'Urgent'),
        ('emergency', 'Emergency'),
    )
    PAYMENT_TERMS_CHOICES = (
        ('net_15', 'Net 15'),
        ('net_30', 'Net 30'),
        ('cod', 'COD'),
    )
    DELIVERY_TERMS_CHOICES = (
        ('fob', 'FOB'),
        ('cif', 'CIF'),
        ('exw', 'EXW'),
    )
    SUPPLIER_TYPE_CHOICES = (
        ('oem', 'OEM'),
        ('distributor', 'Distributor'),
        ('local_vendor', 'Local Vendor'),
    )
    PAYMENT_METHOD_CHOICES = (
        ('bank_transfer', 'Bank Transfer'),
        ('check', 'Check'),
        ('credit', 'Credit'),
    )

    # The vendor who owns this PO (acting as the buyer)
    vendor = models.ForeignKey(
        'business_partners.BusinessPartner', 
        related_name='manual_purchase_orders', 
        on_delete=models.CASCADE,
        help_text="The vendor creating this purchase order"
    )

    po_number = models.CharField(max_length=50, unique=True, help_text="Auto-generated PO Number")
    po_date = models.DateField(default=timezone.now)
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='normal')
    department = models.CharField(max_length=100, blank=True, help_text="Department / Cost Center")
    currency = models.CharField(max_length=3, default='SAR')
    payment_terms = models.CharField(max_length=20, choices=PAYMENT_TERMS_CHOICES, blank=True)
    delivery_terms = models.CharField(max_length=20, choices=DELIVERY_TERMS_CHOICES, blank=True)
    validity_date = models.DateField(null=True, blank=True)

    # Supplier Details (Vendor's supplier)
    supplier_id = models.CharField(max_length=50, blank=True)
    supplier_name = models.CharField(max_length=255)
    supplier_type = models.CharField(max_length=20, choices=SUPPLIER_TYPE_CHOICES, blank=True)
    contact_person = models.CharField(max_length=100, blank=True)
    phone_number = models.CharField(max_length=50, blank=True)
    email_address = models.EmailField(blank=True)
    supplier_address = models.TextField(blank=True)
    tax_registration_number = models.CharField(max_length=50, blank=True, help_text="EIN / VAT / GST")
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, blank=True)

    delivery_address = models.TextField(blank=True)

    # Documents
    vendor_quotation = models.FileField(upload_to='procurement/manual_po/quotations/', null=True, blank=True)
    technical_specification = models.FileField(upload_to='procurement/manual_po/specs/', null=True, blank=True)
    part_diagrams = models.FileField(upload_to='procurement/manual_po/diagrams/', null=True, blank=True)
    previous_po_reference = models.CharField(max_length=100, blank=True)
    contract_document = models.FileField(upload_to='procurement/manual_po/contracts/', null=True, blank=True)

    po_version = models.PositiveIntegerField(default=1)
    audit_log_reference = models.TextField(blank=True)

    # Financials (Stored aggregates)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_discount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    taxable_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, help_text="Sales Tax / VAT / GST")
    shipping_charges = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    handling_charges = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    other_charges = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    grand_total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)

    # Status / Tracking
    goods_receipt_number = models.CharField(max_length=50, blank=True)
    received_quantity = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    backordered_quantity = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    invoice_number = models.CharField(max_length=50, blank=True)
    invoice_date = models.DateField(null=True, blank=True)
    invoice_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    payment_status = models.CharField(max_length=50, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return f"{self.po_number} - {self.supplier_name}"


class VendorManualPurchaseOrderItem(models.Model):
    purchase_order = models.ForeignKey(VendorManualPurchaseOrder, related_name='items', on_delete=models.CASCADE)
    line_item_number = models.PositiveIntegerField()
    
    part_number = models.CharField(max_length=100, blank=True)
    part_description = models.CharField(max_length=255)
    brand_manufacturer = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=50, blank=True, choices=[
        ('engine', 'Engine'),
        ('brake', 'Brake'),
        ('suspension', 'Suspension'),
        ('electrical', 'Electrical'),
    ])
    
    quantity_ordered = models.DecimalField(max_digits=12, decimal_places=2)
    uom = models.CharField(max_length=20, default='PCS', choices=[
        ('PCS', 'PCS'),
        ('SET', 'SET'),
        ('LTR', 'LTR'),
    ])
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    
    discount_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount_type = models.CharField(
        max_length=10, 
        choices=[('percent', 'Percent'), ('fixed', 'Fixed')],
        default='percent'
    )
    
    tax_code = models.CharField(max_length=20, blank=True)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0.00) # Assuming rate is needed to calc amount
    
    # Stored calculated fields for line
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    line_total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    
    warranty_applicable = models.BooleanField(default=False)
    warranty_duration = models.CharField(max_length=50, blank=True)

    def save(self, *args, **kwargs):
        # Calculate totals
        base = self.unit_price * self.quantity_ordered
        if self.discount_type == 'percent':
            discount_val = base * (self.discount_rate / 100)
        else:
            discount_val = self.discount_rate
        
        taxable = max(Decimal('0.00'), base - discount_val)
        self.tax_amount = taxable * (self.tax_rate / 100) # Simple tax calculation
        self.line_total_amount = taxable + self.tax_amount
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.part_description} (x{self.quantity_ordered})"
