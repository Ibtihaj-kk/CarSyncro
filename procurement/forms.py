from django import forms
from django.forms import inlineformset_factory
from django.db.models import Q, F
from .models import VendorQuotation, QuotationItem, PurchaseRequisition, PurchaseRequisitionItem, RFQ, VendorInvoice, VendorManualPurchaseOrder, VendorManualPurchaseOrderItem, GoodsReceipt, GoodsReceiptItem
from business_partners.models import BusinessPartner
from parts.models import Part, City, CityArea, Brand, Category

TAILWIND_INPUT_CLASSES = "w-full px-3 py-2 border border-gray-300 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black transition-colors"
TAILWIND_CHECKBOX_CLASSES = "rounded border-gray-300 text-black focus:ring-black"

# --- VENDOR (SELLER) FORMS ---

class VendorQuotationForm(forms.ModelForm):
    class Meta:
        model = VendorQuotation
        fields = ['quotation_reference', 'valid_until', 'currency', 'total_amount']
        widgets = {
            'valid_until': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'quotation_reference': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'currency': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'total_amount': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'readonly': 'readonly'}),
        }

class QuotationItemForm(forms.ModelForm):
    class Meta:
        model = QuotationItem
        fields = ['pr_item', 'unit_price', 'quantity_offered', 'tax_rate', 'tax_type', 'discount_rate', 'discount_type', 'delivery_date', 'remarks']
        widgets = {
            'unit_price': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'quantity_offered': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'tax_rate': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'placeholder': '0.00'}),
            'tax_type': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'discount_rate': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'placeholder': '0.00'}),
            'discount_type': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'delivery_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'remarks': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'pr_item': forms.HiddenInput(),
        }

QuotationItemFormSet = inlineformset_factory(
    VendorQuotation,
    QuotationItem,
    form=QuotationItemForm,
    extra=0,
    can_delete=False
)

class VendorManualQuotationForm(forms.ModelForm):
    class Meta:
        model = VendorQuotation
        fields = ['quotation_reference', 'customer_name', 'valid_until', 'currency', 'total_amount']
        widgets = {
            'valid_until': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'quotation_reference': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'customer_name': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'placeholder': 'Enter Customer Name'}),
            'currency': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'total_amount': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'readonly': 'readonly'}),
        }

class ManualQuotationItemForm(forms.ModelForm):
    class Meta:
        model = QuotationItem
        fields = ['part', 'item_description', 'unit_price', 'quantity_offered', 'tax_rate', 'tax_type', 'discount_rate', 'discount_type', 'delivery_date', 'remarks']
        widgets = {
            'part': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'item_description': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'placeholder': 'Item Name / Description'}),
            'unit_price': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'quantity_offered': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'tax_rate': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'placeholder': '0.00'}),
            'tax_type': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'discount_rate': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'placeholder': '0.00'}),
            'discount_type': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'delivery_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'remarks': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
        }
    
    def __init__(self, *args, **kwargs):
        vendor = kwargs.pop('vendor', None)
        super().__init__(*args, **kwargs)
        if vendor:
            self.fields['part'].queryset = Part.objects.filter(vendor=vendor).order_by('material_description')
        else:
            self.fields['part'].queryset = Part.objects.none()
        
        # Make both optional initially (validation handled in clean or view)
        self.fields['part'].required = False
        self.fields['item_description'].required = False

class BaseManualQuotationItemFormSet(forms.BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        self.vendor = kwargs.pop('vendor', None)
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs['vendor'] = self.vendor
        return kwargs

ManualQuotationItemFormSet = inlineformset_factory(
    VendorQuotation,
    QuotationItem,
    form=ManualQuotationItemForm,
    formset=BaseManualQuotationItemFormSet,
    extra=1,
    can_delete=True
)

class VendorInvoiceForm(forms.ModelForm):
    class Meta:
        model = VendorInvoice
        fields = ['invoice_number', 'invoice_date', 'due_date', 'total_amount', 'currency', 'invoice_file']
        widgets = {
            'invoice_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'invoice_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'due_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'total_amount': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'currency': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'invoice_file': forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}),
        }

# --- BUYER FORMS ---

class PurchaseRequisitionForm(forms.ModelForm):
    class Meta:
        model = PurchaseRequisition
        fields = ['required_date', 'priority', 'department', 'notes']
        widgets = {
            'required_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'priority': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'department': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'notes': forms.Textarea(attrs={'class': TAILWIND_INPUT_CLASSES, 'rows': 3}),
        }

class PurchaseRequisitionItemForm(forms.ModelForm):
    # Override fields to use ModelChoiceField for dropdowns
    brand_manufacturer = forms.ModelChoiceField(
        queryset=Brand.objects.all().order_by('name'),
        required=False,
        widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
        empty_label="Select Make"
    )
    category = forms.ModelChoiceField(
        queryset=Category.objects.all().order_by('name'),
        required=False,
        widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
        empty_label="Select Category"
    )

    class Meta:
        model = PurchaseRequisitionItem
        fields = ['part', 'part_description', 'quantity', 'uom', 'brand_manufacturer', 'category']
        widgets = {
            'part': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'part_description': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'placeholder': 'Part Name / Number (if not in catalog)'}),
            'quantity': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'uom': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'placeholder': 'PCS'}),
        }

    def __init__(self, *args, **kwargs):
        buyer_vendor = kwargs.pop('buyer_vendor', None)
        super().__init__(*args, **kwargs)
        if buyer_vendor:
            # Show all products
            self.fields['part'].queryset = Part.objects.all().order_by('material_description')
        else:
            self.fields['part'].queryset = Part.objects.all().order_by('material_description')
        
        # Make part required, part_description optional
        self.fields['part'].required = False # Allow manual entry without catalog part
        self.fields['part_description'].required = True

    def clean(self):
        cleaned_data = super().clean()
        
        # Convert Model objects back to string names for the CharField model storage
        brand = cleaned_data.get('brand_manufacturer')
        if brand and hasattr(brand, 'name'):
            cleaned_data['brand_manufacturer'] = brand.name
            
        category = cleaned_data.get('category')
        if category and hasattr(category, 'name'):
            cleaned_data['category'] = category.name
            
        return cleaned_data

class BasePRItemFormSet(forms.BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        self.buyer_vendor = kwargs.pop('buyer_vendor', None)
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs['buyer_vendor'] = self.buyer_vendor
        return kwargs

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        
        has_items = False
        for form in self.forms:
            if not form.cleaned_data:
                continue
            if form.cleaned_data.get('DELETE'):
                continue
            has_items = True
            break
        
        if not has_items:
            raise forms.ValidationError("At least one item is required.")

PRItemFormSet = inlineformset_factory(
    PurchaseRequisition,
    PurchaseRequisitionItem,
    form=PurchaseRequisitionItemForm,
    formset=BasePRItemFormSet,
    extra=1,
    can_delete=True
)

class RFQCreateForm(forms.ModelForm):
    invited_vendors = forms.ModelMultipleChoiceField(
        queryset=BusinessPartner.objects.none(),
        widget=forms.CheckboxSelectMultiple(attrs={'class': TAILWIND_CHECKBOX_CLASSES}),
        required=False
    )
    
    class Meta:
        model = RFQ
        fields = ['title', 'closing_date', 'notes', 'invited_vendors']
        widgets = {
            'title': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'closing_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'notes': forms.Textarea(attrs={'class': TAILWIND_INPUT_CLASSES, 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if self.user:
            # Show:
            # 1. Vendors created by this user (My Manual Vendors)
            # 2. Vendors who created themselves (Public Self-Registered)
            # 3. Vendors created by Admins (System/Public)
            # 4. Vendors with no creator (Legacy/System)
            self.fields['invited_vendors'].queryset = BusinessPartner.objects.filter(
                roles__role_type='vendor'
            ).filter(
                Q(created_by=self.user) | 
                Q(created_by=F('user')) |
                Q(created_by__is_superuser=True) |
                Q(created_by__isnull=True)
            ).distinct()
        else:
             # Fallback if user is not passed
             self.fields['invited_vendors'].queryset = BusinessPartner.objects.filter(roles__role_type='vendor')

class ManualVendorCreationForm(forms.Form):
    # Account Info
    business_email = forms.EmailField(widget=forms.EmailInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    
    # Business Info
    business_name = forms.CharField(widget=forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    
    # Location
    COUNTRY_CHOICES = [
        ('AE', 'United Arab Emirates'),
        ('SA', 'Saudi Arabia'),
        ('QA', 'Qatar'),
        ('OM', 'Oman'),
        ('BH', 'Bahrain'),
        ('PK', 'Pakistan'),
    ]
    country = forms.ChoiceField(choices=COUNTRY_CHOICES, widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}))
    
    city = forms.ModelChoiceField(queryset=City.objects.all(), widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}))
    city_area = forms.ModelChoiceField(queryset=CityArea.objects.all(), required=False, widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}))
    address = forms.CharField(widget=forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    postal_code = forms.CharField(widget=forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    
    # Currency
    CURRENCY_CHOICES = [
        ('AED', 'AED - United Arab Emirates Dirham'),
        ('SAR', 'SAR - Saudi Riyal'),
        ('QAR', 'QAR - Qatari Riyal'),
        ('OMR', 'OMR - Omani Rial'),
        ('BHD', 'BHD - Bahraini Dinar'),
        ('PKR', 'PKR - Pakistani Rupee'),
        ('USD', 'USD - US Dollar'),
    ]
    currency = forms.ChoiceField(choices=CURRENCY_CHOICES, widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}))
    
    # Contact & Legal
    business_phone = forms.CharField(widget=forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    commercial_register_no = forms.CharField(widget=forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    tax_id_no = forms.CharField(widget=forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}))
    
    # Files
    commercial_register_file = forms.FileField(widget=forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}))
    tax_certificate_file = forms.FileField(widget=forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}))

class GoodsReceiptForm(forms.ModelForm):
    class Meta:
        model = GoodsReceipt
        fields = ['received_date', 'delivery_note_number', 'notes']
        widgets = {
            'received_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'delivery_note_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'notes': forms.Textarea(attrs={'class': TAILWIND_INPUT_CLASSES, 'rows': 3}),
        }

class GoodsReceiptItemForm(forms.ModelForm):
    class Meta:
        model = GoodsReceiptItem
        fields = ['po_item', 'quantity_received', 'quantity_rejected', 'rejection_reason', 'batch_number', 'expiry_date']
        widgets = {
            'quantity_received': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'quantity_rejected': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'rejection_reason': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'batch_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'expiry_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'po_item': forms.HiddenInput(),
        }

    def clean(self):
        cleaned_data = super().clean()
        quantity_received = cleaned_data.get('quantity_received') or 0
        quantity_rejected = cleaned_data.get('quantity_rejected') or 0
        
        if quantity_rejected > quantity_received:
            self.add_error('quantity_rejected', "Rejected quantity cannot exceed received quantity.")
            
        if quantity_received < 0:
            self.add_error('quantity_received', "Received quantity cannot be negative.")
            
        if quantity_rejected < 0:
            self.add_error('quantity_rejected', "Rejected quantity cannot be negative.")
            
        return cleaned_data

GRNItemFormSet = inlineformset_factory(
    GoodsReceipt,
    GoodsReceiptItem,
    form=GoodsReceiptItemForm,
    extra=0,
    can_delete=False
)

class VendorManualPurchaseOrderForm(forms.ModelForm):
    class Meta:
        model = VendorManualPurchaseOrder
        exclude = ['vendor', 'created_by', 'created_at', 'updated_by', 'updated_at', 'tenant_id', 'po_version', 'audit_log_reference', 'subtotal', 'total_discount', 'taxable_amount', 'total_tax_amount', 'grand_total_amount']
        widgets = {
            'po_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES + ' bg-gray-100', 'readonly': 'readonly'}),
            'po_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'priority': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'department': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'currency': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'payment_terms': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'delivery_terms': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'validity_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'supplier_id': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'supplier_name': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'supplier_type': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'contact_person': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'phone_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'email_address': forms.EmailInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'supplier_address': forms.Textarea(attrs={'class': TAILWIND_INPUT_CLASSES, 'rows': 3}),
            'tax_registration_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'payment_method': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'delivery_address': forms.Textarea(attrs={'class': TAILWIND_INPUT_CLASSES, 'rows': 3}),
            'previous_po_reference': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'goods_receipt_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'received_quantity': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'backordered_quantity': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'invoice_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'invoice_date': forms.DateInput(attrs={'type': 'date', 'class': TAILWIND_INPUT_CLASSES}),
            'invoice_amount': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'payment_status': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'payment_reference': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'shipping_charges': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'handling_charges': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'other_charges': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            # File inputs
            'vendor_quotation': forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}),
            'technical_specification': forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}),
            'part_diagrams': forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}),
            'contract_document': forms.FileInput(attrs={'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-black file:text-white hover:file:bg-gray-800'}),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Make tracking and financial fields optional in the form
        optional_fields = [
            'received_quantity', 'backordered_quantity', 'invoice_amount',
            'shipping_charges', 'handling_charges', 'other_charges',
            'invoice_number', 'payment_status', 'payment_reference'
        ]
        for field in optional_fields:
            if field in self.fields:
                self.fields[field].required = False
    
    def clean(self):
        cleaned_data = super().clean()
        # Set default 0.00 for DecimalFields if empty
        decimal_fields = [
            'received_quantity', 'backordered_quantity', 'invoice_amount',
            'shipping_charges', 'handling_charges', 'other_charges'
        ]
        for field in decimal_fields:
            val = cleaned_data.get(field)
            if val is None:
                cleaned_data[field] = 0
        return cleaned_data

class BaseVendorManualPurchaseOrderItemFormSet(forms.BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        self.vendor = kwargs.pop('vendor', None)
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs['vendor'] = self.vendor
        return kwargs

class VendorManualPurchaseOrderItemForm(forms.ModelForm):
    # Override fields to use ModelChoiceField for dropdowns
    brand_manufacturer = forms.ModelChoiceField(
        queryset=Brand.objects.all().order_by('name'),
        required=False,
        widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
        empty_label="Select Make"
    )
    category = forms.ModelChoiceField(
        queryset=Category.objects.all().order_by('name'),
        required=False,
        widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
        empty_label="Select Category"
    )
    # Helper field for selecting existing part
    selected_part = forms.ModelChoiceField(
        queryset=Part.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
        empty_label="Select Part (Optional)"
    )

    class Meta:
        model = VendorManualPurchaseOrderItem
        fields = ['line_item_number', 'part_number', 'part_description', 'brand_manufacturer', 'category', 'quantity_ordered', 'uom', 'unit_price', 'discount_rate', 'discount_type', 'tax_code', 'tax_rate', 'warranty_applicable', 'warranty_duration']
        widgets = {
            'line_item_number': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'part_number': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'part_description': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'quantity_ordered': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'uom': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'unit_price': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01'}),
            'discount_rate': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'placeholder': '0.00'}),
            'discount_type': forms.Select(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'tax_code': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
            'tax_rate': forms.NumberInput(attrs={'class': TAILWIND_INPUT_CLASSES, 'step': '0.01', 'placeholder': '0.00'}),
            'warranty_applicable': forms.CheckboxInput(attrs={'class': TAILWIND_CHECKBOX_CLASSES}),
            'warranty_duration': forms.TextInput(attrs={'class': TAILWIND_INPUT_CLASSES}),
        }

    def __init__(self, *args, **kwargs):
        vendor = kwargs.pop('vendor', None)
        super().__init__(*args, **kwargs)
        # Set default value for discount_type if not provided
        if 'discount_type' in self.fields:
            self.fields['discount_type'].initial = 'percent'
            self.fields['discount_type'].required = False # It should be optional or have default
            
        if vendor:
            self.fields['selected_part'].queryset = Part.objects.filter(vendor=vendor).order_by('parts_number')
            
            # Try to pre-select existing part if editing
            if self.instance and self.instance.pk and self.instance.part_number:
                part = Part.objects.filter(vendor=vendor, parts_number=self.instance.part_number).first()
                if part:
                    self.fields['selected_part'].initial = part

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get('discount_type'):
            cleaned_data['discount_type'] = 'percent'
            
        # Convert Model objects back to string names for the CharField model storage
        brand = cleaned_data.get('brand_manufacturer')
        if brand and hasattr(brand, 'name'):
            cleaned_data['brand_manufacturer'] = brand.name
            
        category = cleaned_data.get('category')
        if category and hasattr(category, 'name'):
            cleaned_data['category'] = category.name
            
        return cleaned_data

VendorManualPurchaseOrderItemFormSet = inlineformset_factory(
    VendorManualPurchaseOrder,
    VendorManualPurchaseOrderItem,
    form=VendorManualPurchaseOrderItemForm,
    formset=BaseVendorManualPurchaseOrderItemFormSet,
    extra=1,
    can_delete=True
)
