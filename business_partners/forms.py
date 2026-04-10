"""
Multi-step vendor registration forms with comprehensive validation.
Handles the complete vendor onboarding process with field-specific validation.
"""

from django import forms
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from decimal import Decimal
import re
import os
from .models import VendorApplication, VendorProfile
from .permissions import get_vendor_profile
from .catalog_models import CatalogItem
from .widgets import VehicleVariantMultiSelectWidget, ProfitMarginCalculatorWidget, InventoryThresholdWidget
from parts.models import Part, Category, Brand, PartFieldConfiguration, Order, OrderItem
from django.db.models import Q
from vendor_employees.models import VendorLocation, StorageLocation
from django.contrib.auth import authenticate

User = get_user_model()


class BaseVendorApplicationForm(forms.ModelForm):
    """Base form for vendor application with common functionality"""
    
    class Meta:
        model = VendorApplication
        fields = []
    
    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        # Add Bootstrap classes to all form fields
        for field_name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.update({'class': 'form-check-input'})
            elif isinstance(field.widget, forms.FileInput):
                field.widget.attrs.update({'class': 'form-control-file'})
            else:
                field.widget.attrs.update({'class': 'form-control'})
    
    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.user:
            instance.user = self.user
        if commit:
            instance.save()
        return instance


class VendorApplicationStep1Form(BaseVendorApplicationForm):
    """Step 1: Business Details Form"""
    
    class Meta:
        model = VendorApplication
        fields = [
            'company_name', 'business_type', 'commercial_registration_number',
            'legal_identifier', 'cr_document', 'business_license',
            'establishment_date', 'business_description'
        ]
        widgets = {
            'establishment_date': forms.DateInput(
                attrs={'type': 'date', 'class': 'form-control'}
            ),
            'business_description': forms.Textarea(
                attrs={'rows': 4, 'class': 'form-control'}
            ),
            'cr_document': forms.FileInput(
                attrs={'accept': '.pdf,.jpg,.jpeg,.png', 'class': 'form-control-file'}
            ),
            'business_license': forms.FileInput(
                attrs={'accept': '.pdf,.jpg,.jpeg,.png', 'class': 'form-control-file'}
            ),
        }




class VendorPartSearchForm(forms.Form):
    """
    Form for searching and filtering vendor parts.
    """
    search = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Search by part number, description, or OEM number...'
        })
    )
    
    category = forms.ModelChoiceField(
        queryset=Category.objects.all(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        empty_label="All Categories"
    )
    
    brand = forms.ModelChoiceField(
        queryset=Brand.objects.all(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        empty_label="All Brands"
    )
    
    is_active = forms.ChoiceField(
        choices=[
            ('', 'All Statuses'),
            ('true', 'Active'),
            ('false', 'Inactive'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    
    stock_status = forms.ChoiceField(
        choices=[
            ('', 'All Stock Levels'),
            ('in_stock', 'In Stock'),
            ('low_stock', 'Low Stock'),
            ('out_of_stock', 'Out of Stock'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    
    is_featured = forms.ChoiceField(
        choices=[
            ('', 'All'),
            ('true', 'Featured'),
            ('false', 'Standard'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    
    min_price = forms.DecimalField(
        required=False,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Min'})
    )
    
    max_price = forms.DecimalField(
        required=False,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Max'})
    )
    
    material_type = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Material Type'})
    )
    
    plant = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Plant'})
    )
    
    material_group = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Material Group'})
    )
    
    abc_indicator = forms.ChoiceField(
        choices=[('', 'All')],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    
    sort_by = forms.ChoiceField(
        choices=[
            ('created_at', 'Newest First'),
            ('parts_number', 'Part Number'),
            ('price', 'Price: Low to High'),
            ('-price', 'Price: High to Low'),
            ('quantity', 'Quantity'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )


class VendorApplicationStep2Form(BaseVendorApplicationForm):
    """Step 2: Contact Information Form"""
    
    class Meta:
        model = VendorApplication
        fields = [
            'contact_person_name', 'contact_person_title',
            'business_phone', 'business_email', 'website',
            'street_address', 'city', 'state_province',
            'postal_code', 'country'
        ]
        widgets = {
            'street_address': forms.Textarea(
                attrs={'rows': 3, 'class': 'form-control'}
            ),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Make required fields
        required_fields = [
            'contact_person_name', 'business_phone', 'business_email',
            'street_address', 'city', 'country'
        ]
        for field_name in required_fields:
            if field_name in self.fields:
                self.fields[field_name].required = True
        
        # Add placeholders and validation
        self.fields['contact_person_name'].widget.attrs.update({
            'placeholder': 'Full name of primary contact person'
        })
        self.fields['contact_person_title'].widget.attrs.update({
            'placeholder': 'Job title (e.g., General Manager)'
        })
        self.fields['business_phone'].widget.attrs.update({
            'placeholder': '+966 50 123 4567'
        })
        self.fields['business_email'].widget.attrs.update({
            'placeholder': 'business@company.com'
        })
        self.fields['website'].widget.attrs.update({
            'placeholder': 'https://www.company.com'
        })
        self.fields['postal_code'].widget.attrs.update({
            'placeholder': '12345'
        })
    
    def clean_business_phone(self):
        """Validate business phone number"""
        phone = self.cleaned_data.get('business_phone')
        if phone:
            # Remove spaces, dashes, and parentheses
            phone = re.sub(r'[\s\-\(\)]', '', phone)
            
            # Validate Saudi phone number format
            if not re.match(r'^(\+966|966|0)?[5][0-9]{8}$', phone):
                raise ValidationError(
                    'Please enter a valid Saudi phone number (e.g., +966501234567)'
                )
            
            # Normalize to international format
            if phone.startswith('0'):
                phone = '+966' + phone[1:]
            elif phone.startswith('966'):
                phone = '+' + phone
            elif not phone.startswith('+966'):
                phone = '+966' + phone
                
        return phone
    
    def clean_business_email(self):
        """Validate business email uniqueness"""
        email = self.cleaned_data.get('business_email')
        if email:
            # Check if email already exists in approved applications
            existing = VendorApplication.objects.filter(
                business_email__iexact=email,
                status='approved'
            ).exclude(pk=self.instance.pk if self.instance else None)
            
            if existing.exists():
                raise ValidationError(
                    'A vendor with this email address is already registered.'
                )
        return email
    
    def clean_website(self):
        """Validate website URL"""
        website = self.cleaned_data.get('website')
        if website and not website.startswith(('http://', 'https://')):
            website = 'https://' + website
        return website
    
    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.current_step = 2
        if instance.is_step_completed(2):
            instance.status = 'contact_info_completed'
        if commit:
            instance.save()
        return instance


class VendorApplicationStep3Form(BaseVendorApplicationForm):
    """Step 3: Bank Details Form with IBAN validation"""
    
    class Meta:
        model = VendorApplication
        fields = [
            'bank_name', 'bank_branch', 'account_holder_name',
            'account_number', 'iban', 'swift_code', 'bank_statement'
        ]
        widgets = {
            'bank_statement': forms.FileInput(
                attrs={'accept': '.pdf,.jpg,.jpeg,.png', 'class': 'form-control-file'}
            ),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Make required fields
        required_fields = [
            'bank_name', 'account_holder_name', 'account_number', 'iban'
        ]
        for field_name in required_fields:
            if field_name in self.fields:
                self.fields[field_name].required = True
        
        # Add placeholders and help text
        self.fields['bank_name'].widget.attrs.update({
            'placeholder': 'e.g., Saudi National Bank'
        })
        self.fields['bank_branch'].widget.attrs.update({
            'placeholder': 'Branch name or code'
        })
        self.fields['account_holder_name'].widget.attrs.update({
            'placeholder': 'Must match company name exactly'
        })
        self.fields['account_number'].widget.attrs.update({
            'placeholder': 'Bank account number'
        })
        self.fields['iban'].widget.attrs.update({
            'placeholder': 'SA0380000000608010167519',
            'maxlength': '34'
        })
        self.fields['swift_code'].widget.attrs.update({
            'placeholder': 'e.g., NCBKSAJE',
            'maxlength': '11'
        })
    
    def clean_iban(self):
        """Validate IBAN format and checksum"""
        iban = self.cleaned_data.get('iban')
        if iban:
            # Remove spaces and convert to uppercase
            iban = re.sub(r'\s+', '', iban.upper())
            
            # Check if it's a Saudi IBAN (starts with SA and is 24 characters)
            if not re.match(r'^SA\d{22}$', iban):
                raise ValidationError(
                    'Please enter a valid Saudi IBAN (24 characters starting with SA)'
                )
            
            # Validate IBAN checksum using mod-97 algorithm
            if not self._validate_iban_checksum(iban):
                raise ValidationError(
                    'Invalid IBAN checksum. Please check your IBAN number.'
                )
        
        return iban
    
    def _validate_iban_checksum(self, iban):
        """Validate IBAN using mod-97 algorithm"""
        try:
            # Move first 4 characters to end
            rearranged = iban[4:] + iban[:4]
            
            # Replace letters with numbers (A=10, B=11, ..., Z=35)
            numeric_string = ''
            for char in rearranged:
                if char.isalpha():
                    numeric_string += str(ord(char) - ord('A') + 10)
                else:
                    numeric_string += char
            
            # Calculate mod 97
            return int(numeric_string) % 97 == 1
        except (ValueError, TypeError):
            return False
    
    def clean_account_holder_name(self):
        """Validate account holder name matches company name"""
        account_holder = self.cleaned_data.get('account_holder_name')
        if account_holder and self.instance and self.instance.company_name:
            # Check if account holder name is similar to company name
            company_name = self.instance.company_name.lower()
            holder_name = account_holder.lower()
            
            # Remove common business suffixes for comparison
            suffixes = ['llc', 'ltd', 'limited', 'company', 'corp', 'corporation']
            for suffix in suffixes:
                company_name = company_name.replace(suffix, '').strip()
                holder_name = holder_name.replace(suffix, '').strip()
            
            # Check if names are reasonably similar (at least 70% match)
            if not self._names_similar(company_name, holder_name):
                raise ValidationError(
                    'Account holder name should match or be similar to the company name.'
                )
        
        return account_holder
    
    def _names_similar(self, name1, name2, threshold=0.7):
        """Check if two names are similar using simple string matching"""
        # Simple similarity check - can be enhanced with more sophisticated algorithms
        words1 = set(name1.split())
        words2 = set(name2.split())
        
        if not words1 or not words2:
            return False
        
        intersection = len(words1.intersection(words2))
        union = len(words1.union(words2))
        
        return (intersection / union) >= threshold
    
    def clean_swift_code(self):
        """Validate SWIFT code format"""
        swift = self.cleaned_data.get('swift_code')
        if swift:
            swift = swift.upper().replace(' ', '')
            # SWIFT code format: 8 or 11 characters
            if not re.match(r'^[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?$', swift):
                raise ValidationError(
                    'Please enter a valid SWIFT code (8 or 11 characters)'
                )
        return swift
    
    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.current_step = 3
        if instance.is_step_completed(3):
            instance.status = 'bank_details_completed'
        if commit:
            instance.save()
        return instance


class VendorApplicationStep4Form(BaseVendorApplicationForm):
    """Step 4: Additional Information Form (Optional)"""
    
    class Meta:
        model = VendorApplication
        fields = [
            'expected_monthly_volume', 'product_categories',
            'years_in_business', 'references'
        ]
        widgets = {
            'product_categories': forms.Textarea(
                attrs={'rows': 4, 'class': 'form-control'}
            ),
            'references': forms.Textarea(
                attrs={'rows': 4, 'class': 'form-control'}
            ),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Add placeholders and help text
        self.fields['expected_monthly_volume'].widget.attrs.update({
            'placeholder': '0.00',
            'step': '0.01'
        })
        self.fields['product_categories'].widget.attrs.update({
            'placeholder': 'e.g., Engine parts, Brake systems, Electrical components...'
        })
        self.fields['years_in_business'].widget.attrs.update({
            'placeholder': 'Number of years in automotive parts business'
        })
        self.fields['references'].widget.attrs.update({
            'placeholder': 'Previous business partnerships, supplier references, etc.'
        })
    
    def clean_expected_monthly_volume(self):
        """Validate expected monthly volume"""
        volume = self.cleaned_data.get('expected_monthly_volume')
        if volume is not None and volume < 0:
            raise ValidationError('Expected monthly volume cannot be negative.')
        return volume
    
    def clean_years_in_business(self):
        """Validate years in business"""
        years = self.cleaned_data.get('years_in_business')
        if years is not None and (years < 0 or years > 100):
            raise ValidationError('Years in business must be between 0 and 100.')
        return years
    
    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.current_step = 4
        
        # Check if application can be submitted
        if instance.can_submit():
            instance.status = 'ready_for_submission'
        
        if commit:
            instance.save()
        return instance


class VendorApplicationSubmissionForm(forms.Form):
    """Final submission form with terms and conditions"""
    
    terms_accepted = forms.BooleanField(
        required=True,
        label="I accept the terms and conditions",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    
    privacy_accepted = forms.BooleanField(
        required=True,
        label="I accept the privacy policy",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    
    data_accuracy = forms.BooleanField(
        required=True,
        label="I confirm that all provided information is accurate and complete",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    
    def __init__(self, *args, **kwargs):
        self.application = kwargs.pop('application', None)
        super().__init__(*args, **kwargs)
    
    def clean(self):
        cleaned_data = super().clean()
        
        # Verify application can be submitted
        if self.application and not self.application.can_submit():
            raise ValidationError(
                'Application is not complete. Please complete all required steps.'
            )
        
        return cleaned_data


class ManualSaleForm(forms.ModelForm):
    """Form for vendors to create manual sales."""
    
    class Meta:
        model = Order
        fields = [
            'guest_name', 'guest_email', 'guest_phone', 'guest_address',
            'payment_method', 'notes', 'tax_type', 'tax_rate', 
            'discount_type', 'discount_amount'
        ]
        widgets = {
            'guest_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Customer Name'}),
            'guest_email': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'Customer Email (Optional)'}),
            'guest_phone': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Customer Phone (Optional)'}),
            'guest_address': forms.Textarea(attrs={'class': 'form-control', 'placeholder': 'Customer Address (Optional)', 'rows': 3}),
            'payment_method': forms.Select(attrs={'class': 'form-select'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'placeholder': 'Order Notes', 'rows': 2}),
            'tax_type': forms.Select(attrs={'class': 'form-select', 'id': 'tax-type'}),
            'tax_rate': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'id': 'tax-rate', 'placeholder': '0.00'}),
            'discount_type': forms.Select(attrs={'class': 'form-select', 'id': 'discount-type'}),
            'discount_amount': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'id': 'discount-amount', 'placeholder': '0.00'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['payment_method'].required = True
        self.fields['guest_name'].required = True
        
        # Update labels to remove "Guest" prefix
        self.fields['guest_name'].label = "Name"
        self.fields['guest_email'].label = "Email"
        self.fields['guest_phone'].label = "Phone Number"
        self.fields['guest_address'].label = "Address"
        
        # Explicitly make tax fields optional
        self.fields['tax_type'].required = False
        self.fields['tax_rate'].required = False
        
        # Explicitly make discount fields optional
        self.fields['discount_type'].required = False
        self.fields['discount_amount'].required = False
        
        # Override initial values if not provided to prevent defaulting
        if not self.initial.get('tax_rate'):
            self.initial['tax_rate'] = 0.00
        if not self.initial.get('discount_amount'):
            self.initial['discount_amount'] = 0.00


class OrderItemForm(forms.ModelForm):
    """Form for individual items in a manual sale."""
    
    class Meta:
        model = OrderItem
        fields = ['part', 'quantity']
        widgets = {
            'part': forms.Select(attrs={'class': 'form-select part-selector'}),
            'quantity': forms.NumberInput(attrs={'class': 'form-control quantity-input', 'min': 1}),
        }

    def __init__(self, *args, **kwargs):
        vendor = kwargs.pop('vendor', None)
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        if vendor:
            parts_qs = Part.objects.filter(vendor=vendor, is_active=True)
            
            # Filter parts for vendor employees based on their locations
            from vendor_employees.utils import apply_location_filter
            parts_qs = apply_location_filter(user, parts_qs)
            
            # Ensure the current part is included even if inactive or filtered out
            if self.instance and self.instance.pk and self.instance.part_id:
                parts_qs = parts_qs | Part.objects.filter(pk=self.instance.part_id)
            
            self.fields['part'].queryset = parts_qs.distinct().order_by('name')


class BaseOrderItemFormSet(forms.BaseInlineFormSet):
    """Custom FormSet to pass vendor and user to individual forms."""
    def __init__(self, *args, **kwargs):
        self.vendor = kwargs.pop('vendor', None)
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

    def _construct_form(self, i, **kwargs):
        kwargs['vendor'] = self.vendor
        kwargs['user'] = self.user
        return super()._construct_form(i, **kwargs)


OrderItemFormSet = forms.inlineformset_factory(
    Order, OrderItem,
    form=OrderItemForm,
    formset=BaseOrderItemFormSet,
    extra=1,
    can_delete=True
)


class VendorPartBulkUpdateForm(forms.Form):
    """
    Form for bulk updating vendor parts.
    """
    # Price adjustments
    price_adjustment_type = forms.ChoiceField(
        choices=[
            ('', '--- Select Adjustment ---'),
            ('percentage_increase', 'Increase by Percentage (%)'),
            ('percentage_decrease', 'Decrease by Percentage (%)'),
            ('fixed_amount_increase', 'Increase by Fixed Amount'),
            ('fixed_amount_decrease', 'Decrease by Fixed Amount'),
            ('set_price', 'Set Specific Price'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    price_adjustment_value = forms.DecimalField(
        required=False,
        decimal_places=2,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'})
    )

    # Quantity adjustments
    quantity_adjustment_type = forms.ChoiceField(
        choices=[
            ('', '--- Select Adjustment ---'),
            ('add', 'Add to Stock'),
            ('subtract', 'Subtract from Stock'),
            ('set', 'Set Exact Quantity'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    quantity_adjustment_value = forms.DecimalField(
        required=False,
        decimal_places=3,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'})
    )

    # Status updates
    set_active_status = forms.ChoiceField(
        choices=[
            ('', '--- No Change ---'),
            ('true', 'Active'),
            ('false', 'Inactive'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    set_featured_status = forms.ChoiceField(
        choices=[
            ('', '--- No Change ---'),
            ('true', 'Featured'),
            ('false', 'Not Featured'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )

    # Vendor-specific updates
    update_material_type = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )
    update_plant = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )
    update_material_group = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )
    
    def clean(self):
        cleaned_data = super().clean()
        
        # Validate price adjustment
        price_type = cleaned_data.get('price_adjustment_type')
        price_value = cleaned_data.get('price_adjustment_value')
        
        if price_type and price_value is None:
            self.add_error('price_adjustment_value', 'Value is required when an adjustment type is selected.')
        if price_value is not None and not price_type:
            self.add_error('price_adjustment_type', 'Type is required when a value is entered.')
            
        # Validate quantity adjustment
        qty_type = cleaned_data.get('quantity_adjustment_type')
        qty_value = cleaned_data.get('quantity_adjustment_value')
        
        if qty_type and qty_value is None:
            self.add_error('quantity_adjustment_value', 'Value is required when an adjustment type is selected.')
        if qty_value is not None and not qty_type:
            self.add_error('quantity_adjustment_type', 'Type is required when a value is entered.')
            
        return cleaned_data


class VendorPartForm(forms.ModelForm):
    """
    Form for vendors to add/edit parts with access to all Excel fields.
    """
    inventory_threshold = forms.IntegerField(
        required=False,
        initial=10,
        min_value=0,
        widget=InventoryThresholdWidget(),
        label="Low Stock Alert Threshold",
        help_text="Notify when stock falls below this level"
    )

    plant = forms.ModelChoiceField(
        queryset=VendorLocation.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label="Plant"
    )

    storage_location = forms.ModelChoiceField(
        queryset=StorageLocation.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label="Storage Location"
    )

    warehouse_number = forms.ModelChoiceField(
        queryset=StorageLocation.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label="Warehouse Number"
    )

    class Meta:
        model = Part
        exclude = [
            'vendor', 'dealer', 'slug', 'view_count', 
            'created_at', 'updated_at', 'is_featured', 
            'average_rating', 'review_count', 'is_active'
        ]
        widgets = {
            # Basic Info
            'parts_number': forms.TextInput(attrs={'class': 'form-control'}),
            'material_description': forms.TextInput(attrs={'class': 'form-control'}),
            'material_description_ar': forms.TextInput(attrs={'class': 'form-control', 'dir': 'rtl'}),
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'manufacturer_part_number': forms.TextInput(attrs={'class': 'form-control'}),
            'manufacturer_oem_number': forms.TextInput(attrs={'class': 'form-control'}),
            
            # Classification
            'category': forms.Select(attrs={'class': 'form-select'}),
            'brand': forms.Select(attrs={'class': 'form-select'}),
            'material_type': forms.TextInput(attrs={'class': 'form-control'}),
            'material_group': forms.TextInput(attrs={'class': 'form-control'}),
            'division': forms.TextInput(attrs={'class': 'form-control'}),
            
            # Weights & Dimensions
            'base_unit_of_measure': forms.TextInput(attrs={'class': 'form-control'}),
            'gross_weight': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'net_weight': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'weight_of_unit': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'size_dimensions': forms.TextInput(attrs={'class': 'form-control'}),
            'weight': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'dimensions': forms.TextInput(attrs={'class': 'form-control'}),
            'warranty_period': forms.NumberInput(attrs={'class': 'form-control'}),
            
            # Pricing & Valuation
            'price': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'standard_price': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'moving_average_price': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'valuation_class': forms.TextInput(attrs={'class': 'form-control'}),
            'price_control_indicator': forms.Select(attrs={'class': 'form-select'}),
            'price_unit_peinh': forms.NumberInput(attrs={'class': 'form-control'}),
            'quantity': forms.NumberInput(attrs={'class': 'form-control'}),
            
            # Logistics
            'storage_bin': forms.TextInput(attrs={'class': 'form-control'}),
            'minimum_order_quantity': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'safety_stock': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'minimum_safety_stock': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'reorder_point': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            'lot_size': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
            
            # Planning
            'mrp_type': forms.TextInput(attrs={'class': 'form-control'}),
            'mrp_controller': forms.TextInput(attrs={'class': 'form-control'}),
            'mrp_group': forms.TextInput(attrs={'class': 'form-control'}),
            'procurement_type': forms.Select(attrs={'class': 'form-select'}),
            'planned_delivery_time_days': forms.NumberInput(attrs={'class': 'form-control'}),
            'goods_receipt_processing_time_days': forms.NumberInput(attrs={'class': 'form-control'}),
            'total_replenishment_lead_time': forms.NumberInput(attrs={'class': 'form-control'}),
            
            # Forecasting
            'forecast_model': forms.TextInput(attrs={'class': 'form-control'}),
            'forecast_periods': forms.NumberInput(attrs={'class': 'form-control'}),
            'historical_periods': forms.NumberInput(attrs={'class': 'form-control'}),
            'initialization_indicator': forms.Select(attrs={'class': 'form-select'}),
            'period_indicator': forms.Select(attrs={'class': 'form-select'}),
            
            # Sales
            'sales_organization': forms.TextInput(attrs={'class': 'form-control'}),
            'distribution_channel': forms.TextInput(attrs={'class': 'form-control'}),
            'material_pricing_group': forms.TextInput(attrs={'class': 'form-control'}),
            'account_assignment_group': forms.TextInput(attrs={'class': 'form-control'}),
            'item_category_group': forms.TextInput(attrs={'class': 'form-control'}),
            'general_item_category_group': forms.TextInput(attrs={'class': 'form-control'}),
            'tax_classification_material': forms.TextInput(attrs={'class': 'form-control'}),
            'transportation_group': forms.TextInput(attrs={'class': 'form-control'}),
            'loading_group': forms.TextInput(attrs={'class': 'form-control'}),
            'profit_center': forms.TextInput(attrs={'class': 'form-control'}),
            'purchasing_group': forms.TextInput(attrs={'class': 'form-control'}),
            'availability_check': forms.TextInput(attrs={'class': 'form-control'}),
            
            # Status
            'status': forms.Select(attrs={'class': 'form-select'}),
            'abc_indicator': forms.Select(attrs={'class': 'form-select'}),
            'valuation_category': forms.TextInput(attrs={'class': 'form-control'}),
            
            # Media
            'image': forms.FileInput(attrs={'class': 'form-control'}),
            'image_url': forms.URLInput(attrs={'class': 'form-control'}),
            
            # Other
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'old_material_number': forms.TextInput(attrs={'class': 'form-control'}),
            'expiration_xchpf': forms.TextInput(attrs={'class': 'form-control'}),
            'external_material_group': forms.TextInput(attrs={'class': 'form-control'}),
            'industry_sector': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        self.vendor = kwargs.pop('vendor', None)
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        # Apply dynamic configurations
        try:
            configs = PartFieldConfiguration.objects.all()
            if configs.exists():
                for config in configs:
                    if config.field_name in self.fields:
                        self.fields[config.field_name].required = config.is_required
                        # Label can also be dynamic
                        if config.label:
                            self.fields[config.field_name].label = config.label
            else:
                # Default requirements if no config exists yet
                self.fields['parts_number'].required = True
                self.fields['material_description'].required = True
                self.fields['category'].required = True
                self.fields['brand'].required = True
        except Exception:
            # Fallback for migrations/other issues
            if 'parts_number' in self.fields: self.fields['parts_number'].required = True
            if 'material_description' in self.fields: self.fields['material_description'].required = True
            if 'category' in self.fields: self.fields['category'].required = True
            if 'brand' in self.fields: self.fields['brand'].required = True

        # Always show all active brands and all categories
        self.fields['category'].queryset = Category.objects.all().order_by('name')
        self.fields['brand'].queryset = Brand.objects.filter(is_active=True).order_by('name')

        if hasattr(self.fields['category'], 'empty_label'):
            self.fields['category'].empty_label = "Select Category"
        if hasattr(self.fields['brand'], 'empty_label'):
            self.fields['brand'].empty_label = "Select Make"
        
        # Populate plant and storage location based on vendor
        if self.vendor:
            location_qs = VendorLocation.objects.filter(vendor=self.vendor, is_active=True)
            
            # Filter locations for vendor employees
            if self.user and not (self.user.is_staff or self.user.is_superuser):
                vendor_employee = getattr(self.user, 'vendor_employee', None)
                if vendor_employee and vendor_employee.is_active:
                    location_qs = vendor_employee.locations.filter(is_active=True)
            
            self.fields['plant'].queryset = location_qs.order_by('name')
            
            # If plant is selected (from POST data or instance), filter storage locations
            plant_id = None
            if 'plant' in self.data:
                try:
                    plant_id = int(self.data.get('plant'))
                except (ValueError, TypeError):
                    pass
            elif self.instance and self.instance.pk:
                # Handle the case where the model field is a CharField but stores the ID as string
                try:
                    plant_id = int(self.instance.plant) if self.instance.plant and self.instance.plant.isdigit() else None
                    if plant_id:
                        self.initial['plant'] = plant_id
                        
                    storage_loc_id = int(self.instance.storage_location) if self.instance.storage_location and self.instance.storage_location.isdigit() else None
                    if storage_loc_id:
                        self.initial['storage_location'] = storage_loc_id
                        
                    warehouse_id = int(self.instance.warehouse_number) if self.instance.warehouse_number and self.instance.warehouse_number.isdigit() else None
                    if warehouse_id:
                        self.initial['warehouse_number'] = warehouse_id
                except (ValueError, TypeError):
                    pass
            
            if plant_id:
                self.fields['storage_location'].queryset = StorageLocation.objects.filter(plant_id=plant_id, is_active=True).order_by('name')
                self.fields['warehouse_number'].queryset = StorageLocation.objects.filter(plant_id=plant_id, is_active=True).order_by('name')
            else:
                self.fields['storage_location'].queryset = StorageLocation.objects.none()
                self.fields['warehouse_number'].queryset = StorageLocation.objects.none()

        # Add help texts where needed
        self.fields['parts_number'].help_text = "Unique identifier for this part"
        self.fields['material_description'].help_text = "Short descriptive name"

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.vendor:
            instance.vendor = self.vendor
            preferred_currency = getattr(getattr(self.vendor, 'vendor_profile', None), 'preferred_currency', None)
            submitted_currency = None
            if hasattr(self, 'cleaned_data'):
                submitted_currency = self.cleaned_data.get('original_currency')
            if not submitted_currency and preferred_currency:
                instance.original_currency = preferred_currency
        
        # Convert ModelChoiceField values to strings for CharFields in Part model
        if hasattr(self, 'cleaned_data'):
            plant = self.cleaned_data.get('plant')
            if plant:
                instance.plant = str(plant.id)
            
            storage_location = self.cleaned_data.get('storage_location')
            if storage_location:
                instance.storage_location = str(storage_location.id)

            warehouse_number = self.cleaned_data.get('warehouse_number')
            if warehouse_number:
                instance.warehouse_number = str(warehouse_number.id)

        if commit:
            instance.save()
        return instance


class VendorPartBulkImportForm(forms.Form):
    """
    Form for bulk importing vendor parts from CSV or Excel files.
    Supports comprehensive validation and error reporting.
    """
    
    file = forms.FileField(
        widget=forms.FileInput(attrs={
            'class': 'form-control',
            'accept': '.csv,.xlsx,.xls',
            'id': 'bulk-import-file'
        }),
        help_text='Upload CSV or Excel file with part data. Maximum file size: 10MB'
    )

    import_status = forms.ChoiceField(
        required=False,
        initial='published',
        choices=[
            ('published', 'Publish'),
            ('draft', 'Draft'),
        ],
        widget=forms.Select(attrs={'class': 'form-control'}),
        help_text='Status for newly created parts in this import'
    )
    
    update_existing = forms.BooleanField(
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text='Update existing parts if they already exist (based on parts number)'
    )
    
    validate_only = forms.BooleanField(
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text='Only validate the file without importing (useful for testing)'
    )

    chunk_size = forms.IntegerField(
        required=False,
        initial=5000,
        min_value=500,
        max_value=50000,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        help_text='Rows per write batch (500–50000)'
    )
    
    def clean_file(self):
        """Validate uploaded file"""
        file = self.cleaned_data.get('file')
        
        if not file:
            raise ValidationError(_('Please select a file to upload.'))
        
        max_size_mb = 500
        if file.size > max_size_mb * 1024 * 1024:
            raise ValidationError(_(f'File size must be less than {max_size_mb}MB.'))
        
        # Check file extension
        allowed_extensions = ['.csv', '.xlsx']
        file_extension = os.path.splitext(file.name)[1].lower()
        
        if file_extension not in allowed_extensions:
            raise ValidationError(
                _('Invalid file format. Please upload CSV or XLSX files only.')
            )
        
        return file


class VendorVehicleBulkImportForm(forms.Form):
    """
    Form for bulk importing vendor vehicles from CSV or Excel files.
    """
    
    file = forms.FileField(
        widget=forms.FileInput(attrs={
            'class': 'form-control',
            'accept': '.csv,.xlsx,.xls',
            'id': 'bulk-import-file'
        }),
        help_text='Upload CSV or Excel file with vehicle data. Maximum file size: 10MB'
    )

    import_status = forms.ChoiceField(
        required=False,
        initial='published',
        choices=[
            ('published', 'Publish'),
            ('draft', 'Draft'),
        ],
        widget=forms.Select(attrs={'class': 'form-control'}),
        help_text='Status for newly created vehicles in this import'
    )
    
    update_existing = forms.BooleanField(
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text='Update existing vehicles if they already exist (based on VIN or SKU)'
    )
    
    validate_only = forms.BooleanField(
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text='Only validate the file without importing (useful for testing)'
    )

    chunk_size = forms.IntegerField(
        required=False,
        initial=5000,
        min_value=500,
        max_value=50000,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        help_text='Number of rows to process per batch'
    )

class VendorPartExportForm(forms.Form):
    """
    Form for configuring part export options.
    """
    
    export_format = forms.ChoiceField(
        choices=[
            ('csv', 'CSV'),
            ('xlsx', 'Excel (XLSX)'),
        ],
        initial='xlsx',
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    
    include_inactive = forms.BooleanField(
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        label=_('Include Inactive Parts'),
        help_text=_('Include parts that are marked as inactive or out of stock')
    )

    category = forms.ModelChoiceField(
        queryset=Category.objects.all(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-control'}),
        label=_('Filter by Category'),
        help_text=_('Export only parts from specific category')
    )


class VendorLoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'class': 'appearance-none rounded-none relative block w-full px-3 py-2 border border-gray-300 placeholder-gray-500 text-gray-900 rounded-t-md focus:outline-none focus:ring-black focus:border-black focus:z-10 sm:text-sm',
        'placeholder': 'Email address'
    }))
    password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'appearance-none rounded-none relative block w-full px-3 py-2 border border-gray-300 placeholder-gray-500 text-gray-900 rounded-b-md focus:outline-none focus:ring-black focus:border-black focus:z-10 sm:text-sm',
        'placeholder': 'Password'
    }))


class Vendor2FAForm(forms.Form):
    token = forms.CharField(
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={
            'class': 'shadow-sm focus:ring-black focus:border-black block w-full sm:text-sm border-gray-300 rounded-md text-center tracking-widest text-2xl font-mono',
            'placeholder': '000000',
            'autocomplete': 'one-time-code',
            'pattern': '[0-9]*',
            'inputmode': 'numeric'
        }),
        help_text='Enter the 6-digit code from your authenticator app'
    )


class VendorPasswordResetForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'class': 'appearance-none block w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm placeholder-gray-400 focus:outline-none focus:ring-black focus:border-black sm:text-sm',
        'placeholder': 'Email address'
    }))


class VendorApplicationReviewForm(forms.Form):
    """Form for reviewing vendor applications"""
    
    REVIEW_ACTIONS = [
        ('approve', 'Approve Application'),
        ('reject', 'Reject Application'),
        ('request_info', 'Request Additional Information'),
        ('escalate', 'Escalate for Review'),
    ]
    
    action = forms.ChoiceField(
        choices=REVIEW_ACTIONS,
        widget=forms.RadioSelect(attrs={'class': 'form-check-input'}),
        label="Review Action"
    )
    
    review_notes = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control',
            'rows': 4,
            'placeholder': 'Enter your review notes and observations...'
        }),
        required=False,
        label="Review Notes"
    )
    
    rejection_reason = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control',
            'rows': 3,
            'placeholder': 'If rejecting, provide detailed reason...'
        }),
        required=False,
        label="Rejection Reason (if applicable)"
    )
    
    required_info = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control',
            'rows': 3,
            'placeholder': 'Specify what additional information is needed...'
        }),
        required=False,
        label="Required Information (if requesting info)"
    )


class VendorCustomerCreateForm(forms.Form):
    """
    Form for vendors to manually create customers (clients).
    """
    first_name = forms.CharField(
        max_length=150, 
        required=True,
        widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'placeholder': 'First Name'})
    )
    last_name = forms.CharField(
        max_length=150, 
        required=True,
        widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'placeholder': 'Last Name'})
    )
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'placeholder': 'Email Address'})
    )
    phone_number = forms.CharField(
        max_length=20, 
        required=False,
        widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'placeholder': 'Phone Number (Optional)'})
    )
    
    def clean_email(self):
        email = self.cleaned_data.get('email')
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError(_("A user with this email already exists."))
        return email
