from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth import get_user_model
from .models import VendorProfile
from .permissions import get_vendor_profile

User = get_user_model()


class VendorLoginForm(forms.Form):
    """Vendor login form with email and password fields"""
    
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your email address',
            'required': True
        }),
        label='Email Address',
        help_text='Enter the email address associated with your vendor account'
    )
    
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your password',
            'required': True
        }),
        label='Password',
        help_text='Enter your password'
    )
    
    remember_me = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={
            'class': 'form-check-input'
        }),
        label='Remember me',
        help_text='Keep me logged in for 30 days'
    )
    
    def clean(self):
        cleaned_data = super().clean()
        email = cleaned_data.get('email')
        password = cleaned_data.get('password')
        
        if email and password:
            try:
                user = User.objects.get(email=email)
                vendor_profile = get_vendor_profile(user)
                
                if not vendor_profile.is_approved:
                    raise forms.ValidationError(
                        'Your vendor application is still under review. You will receive an email once approved.',
                        code='not_approved'
                    )
                    
                if vendor_profile.two_factor_enabled:
                    cleaned_data['requires_2fa'] = True
                    cleaned_data['user'] = user
                
            except (User.DoesNotExist, VendorProfile.DoesNotExist):
                raise forms.ValidationError(
                    'Invalid email or password',
                    code='invalid_login'
                )
                
        return cleaned_data


class Vendor2FAForm(forms.Form):
    """2FA verification form"""
    
    token = forms.CharField(
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter 6-digit code',
            'required': True,
            'autocomplete': 'off',
            'pattern': '[0-9]{6}',
            'inputmode': 'numeric'
        }),
        label='Authentication Code',
        help_text='Enter the 6-digit code from your authenticator app or a backup code'
    )
    
    def clean_token(self):
        token = self.cleaned_data['token'].strip()
        if not token.isdigit():
            raise forms.ValidationError('Please enter a valid 6-digit code.')
        return token


class VendorPasswordResetForm(forms.Form):
    """Password reset request form"""
    
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your email address',
            'required': True
        }),
        label='Email Address',
        help_text='Enter the email address associated with your vendor account'
    )
    
    def clean_email(self):
        email = self.cleaned_data['email']
        try:
            user = User.objects.get(email=email)
            get_vendor_profile(user)
        except User.DoesNotExist:
            # Don't reveal whether email exists for security
            pass
        except VendorProfile.DoesNotExist:
            # Don't reveal whether user is a vendor for security
            pass
        return email


class VendorPasswordChangeForm(forms.Form):
    """Password change form"""
    
    current_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your current password',
            'required': True
        }),
        label='Current Password',
        help_text='Enter your current password'
    )
    
    new_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter new password',
            'required': True
        }),
        label='New Password',
        help_text='Password must be at least 8 characters long and contain at least one uppercase letter, one lowercase letter, and one number'
    )
    
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Confirm new password',
            'required': True
        }),
        label='Confirm New Password',
        help_text='Enter the same password as above'
    )
    
    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
    
    def clean_current_password(self):
        current_password = self.cleaned_data['current_password']
        if not self.user.check_password(current_password):
            raise forms.ValidationError('Your current password is incorrect.')
        return current_password
    
    def clean_new_password(self):
        new_password = self.cleaned_data['new_password']
        
        if len(new_password) < 8:
            raise forms.ValidationError('Password must be at least 8 characters long.')
        
        # Check for complexity
        if not any(c.isupper() for c in new_password):
            raise forms.ValidationError('Password must contain at least one uppercase letter.')
        
        if not any(c.islower() for c in new_password):
            raise forms.ValidationError('Password must contain at least one lowercase letter.')
        
        if not any(c.isdigit() for c in new_password):
            raise forms.ValidationError('Password must contain at least one number.')
        
        return new_password
    
    def clean_confirm_password(self):
        confirm_password = self.cleaned_data['confirm_password']
        if 'new_password' in self.cleaned_data:
            if confirm_password != self.cleaned_data['new_password']:
                raise forms.ValidationError('Passwords do not match.')
        return confirm_password
    
    def save(self):
        self.user.set_password(self.cleaned_data['new_password'])
        self.user.save()
        return self.user


class VendorProfileUpdateForm(forms.Form):
    """Vendor profile update form"""
    
    first_name = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'First name'
        }),
        label='First Name'
    )
    
    last_name = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Last name'
        }),
        label='Last Name'
    )
    
    phone = forms.CharField(
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '+1234567890'
        }),
        label='Phone Number'
    )
    
    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        
        # Set initial values
        self.fields['first_name'].initial = user.first_name
        self.fields['last_name'].initial = user.last_name
        
        try:
            vendor_profile = get_vendor_profile(user)
            self.fields['phone'].initial = vendor_profile.business_phone
        except VendorProfile.DoesNotExist:
            pass
    
    def save(self):
        self.user.first_name = self.cleaned_data['first_name']
        self.user.last_name = self.cleaned_data['last_name']
        self.user.save()
        
        try:
            vendor_profile = get_vendor_profile(self.user)
            vendor_profile.business_phone = self.cleaned_data['phone']
            vendor_profile.save()
        except VendorProfile.DoesNotExist:
            pass
        
        return self.user


class VendorSettingsForm(forms.ModelForm):
    """
    Form for managing vendor settings.
    Allows vendors to update their preferences and configuration.
    """
    
    # Business Partner Fields
    business_name = forms.CharField(max_length=255, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    registration_number = forms.CharField(max_length=100, required=False, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    description = forms.CharField(widget=forms.Textarea(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'rows': 4}), required=False)
    
    # Contact Details
    contact_email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    contact_phone = forms.CharField(max_length=20, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    
    # Logo & Documents
    logo = forms.ImageField(required=False, widget=forms.FileInput(attrs={'class': 'absolute inset-0 w-full h-full opacity-0 cursor-pointer'}))
    
    # Address
    address = forms.CharField(widget=forms.Textarea(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'rows': 3}))
    city = forms.CharField(max_length=100, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    zip_code = forms.CharField(max_length=20, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    
    # Bank Details
    bank_account_holder_name = forms.CharField(max_length=255, required=False, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    bank_account_number = forms.CharField(max_length=50, required=False, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))
    bank_routing_number = forms.CharField(max_length=100, required=False, widget=forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}))

    preferred_currency = forms.ChoiceField(
        choices=[('USD', 'USD - US Dollar'), ('SAR', 'SAR - Saudi Riyal'), ('AED', 'AED - UAE Dirham'), ('EUR', 'EUR - Euro'), ('GBP', 'GBP - British Pound')],
        required=True,
        widget=forms.Select(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'})
    )
    
    two_factor_enabled = forms.BooleanField(
        required=False,
        label='Enable Two-Factor Authentication (2FA)',
        help_text='Secure your account with 2FA.',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    
    class Meta:
        model = VendorProfile
        fields = [
            'business_structure', 'establishment_date', 'contact_person_name',
            'contact_person_title', 'bank_name', 'bank_account_holder_name',
            'bank_account_number', 'bank_routing_number', 'iban', 'swift_code', 'tax_id', 'preferred_currency',
            'payment_terms', 'expected_monthly_volume', 'years_in_business',
            'product_categories', 'references', 'cr_document', 'business_license',
            'bank_statement', 'vat_certificate', 'commercial_invoice_sample',
            'company_profile', 'quality_certificate', 'insurance_certificate',
            'import_export_license', 'supplier_certification', 'two_factor_enabled'
        ]
        widgets = {
            'business_structure': forms.Select(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'establishment_date': forms.DateInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'type': 'date'}),
            'contact_person_name': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'contact_person_title': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'bank_name': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'bank_account_holder_name': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'bank_account_number': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'bank_routing_number': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'iban': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'swift_code': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'tax_id': forms.TextInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'payment_terms': forms.Select(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'expected_monthly_volume': forms.NumberInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'years_in_business': forms.NumberInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'product_categories': forms.Textarea(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'rows': 3}),
            'references': forms.Textarea(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors', 'rows': 3}),
            'cr_document': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'business_license': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'bank_statement': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'vat_certificate': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'commercial_invoice_sample': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'company_profile': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'quality_certificate': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'insurance_certificate': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'import_export_license': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
            'supplier_certification': forms.FileInput(attrs={'class': 'w-full px-4 py-2 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:border-black focus:ring-1 focus:ring-black text-sm transition-colors'}),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Load currency choices
        try:
            from core.models import Currency
            if Currency.objects.exists():
                self.fields['preferred_currency'].choices = [
                    (c.code, f"{c.code} - {c.name}") 
                    for c in Currency.objects.filter(is_active=True)
                ]
        except (ImportError, RuntimeError):
            pass

        # Initialize BusinessPartner and other related fields if instance exists
        if self.instance and self.instance.pk:
            bp = self.instance.business_partner
            self.fields['business_name'].initial = bp.name
            self.fields['registration_number'].initial = bp.legal_identifier
            self.fields['description'].initial = bp.description
            
            # Contact Info
            primary_email = bp.contacts.filter(contact_type='email', is_primary=True).first()
            if primary_email:
                self.fields['contact_email'].initial = primary_email.value
            
            primary_phone = bp.contacts.filter(contact_type='phone', is_primary=True).first()
            if primary_phone:
                self.fields['contact_phone'].initial = primary_phone.value
            
            # Address
            primary_addr = bp.addresses.filter(is_primary=True).first()
            if primary_addr:
                self.fields['address'].initial = primary_addr.street
                self.fields['city'].initial = primary_addr.city
                self.fields['zip_code'].initial = primary_addr.postal_code

    def save(self, commit=True):
        vendor_profile = super().save(commit=False)
        
        # Check if bank details changed to reset verification
        bank_fields = [
            'bank_name', 'bank_account_holder_name', 'bank_account_number', 
            'bank_routing_number', 'iban', 'swift_code'
        ]
        bank_changed = any(field in self.changed_data for field in bank_fields)
        
        if bank_changed:
            # Update bank_account_details summary field
            lines = []
            if self.cleaned_data.get('bank_account_holder_name'):
                lines.append(f"Account Holder: {self.cleaned_data.get('bank_account_holder_name')}")
            if self.cleaned_data.get('bank_name'):
                lines.append(f"Bank: {self.cleaned_data.get('bank_name')}")
            if self.cleaned_data.get('bank_routing_number'):
                lines.append(f"Branch/Routing: {self.cleaned_data.get('bank_routing_number')}")
            if self.cleaned_data.get('bank_account_number'):
                lines.append(f"Account Number: {self.cleaned_data.get('bank_account_number')}")
            if self.cleaned_data.get('iban'):
                lines.append(f"IBAN: {self.cleaned_data.get('iban')}")
            if self.cleaned_data.get('swift_code'):
                lines.append(f"SWIFT: {self.cleaned_data.get('swift_code')}")
            
            vendor_profile.bank_account_details = "\n".join(lines)
            
            # Reset verification status when bank details change
            vendor_profile.bank_details_verified = False
            vendor_profile.bank_verification_date = None
            vendor_profile.bank_verified_by = None

        # Handle preferred_currency change and price conversion
        if 'preferred_currency' in self.changed_data and self.instance.pk:
            old_currency = self.initial.get('preferred_currency')
            new_currency = self.cleaned_data.get('preferred_currency')
            
            if old_currency and new_currency and old_currency != new_currency:
                # Import here to avoid circular dependency
                from parts.models import Part
                from core.models import ExchangeRate
                from decimal import Decimal, ROUND_HALF_UP
                
                try:
                    # Get conversion rate from old to new currency
                    rate = ExchangeRate.get_current_rate(old_currency, new_currency)
                    rate_decimal = Decimal(str(rate))
                    
                    # Update all parts for this vendor
                    vendor_parts = Part.objects.filter(vendor=vendor_profile.business_partner)
                    
                    for part in vendor_parts:
                        # Convert all relevant price fields
                        price_fields = [
                            'standard_price', 'price', 'wholesale_price', 
                            'moving_average_price', 'weight_of_unit'
                        ]
                        updated_fields = ['original_currency']
                        
                        for field_name in price_fields:
                            val = getattr(part, field_name)
                            if val:
                                new_val = (val * rate_decimal).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                                setattr(part, field_name, new_val)
                                updated_fields.append(field_name)
                        
                        part.original_currency = new_currency
                        part.save(update_fields=updated_fields)
                        
                except Exception as e:
                    # Log error but don't block form submission in a real app you'd use a logger
                    import logging
                    logger = logging.getLogger(__name__)
                    logger.error(f"Error converting prices for vendor {vendor_profile.id} from {old_currency} to {new_currency}: {e}")
            
        if commit:
            vendor_profile.save()
            
            # Update BusinessPartner
            bp = vendor_profile.business_partner
            bp.name = self.cleaned_data.get('business_name')
            bp.legal_identifier = self.cleaned_data.get('registration_number')
            bp.description = self.cleaned_data.get('description')
            
            logo = self.cleaned_data.get('logo')
            if logo:
                bp.logo = logo
                
            bp.save()
            
            # Update/Create Contact Info
            from .models import ContactInfo
            contact_email = self.cleaned_data.get('contact_email')
            if contact_email:
                ContactInfo.objects.update_or_create(
                    business_partner=bp,
                    contact_type='email',
                    is_primary=True,
                    defaults={'value': contact_email}
                )
                
            contact_phone = self.cleaned_data.get('contact_phone')
            if contact_phone:
                ContactInfo.objects.update_or_create(
                    business_partner=bp,
                    contact_type='phone',
                    is_primary=True,
                    defaults={'value': contact_phone}
                )
                
            # Update/Create Address
            from .models import Address
            street = self.cleaned_data.get('address')
            if street:
                Address.objects.update_or_create(
                    business_partner=bp,
                    is_primary=True,
                    defaults={
                        'street': street,
                        'city': self.cleaned_data.get('city'),
                        'postal_code': self.cleaned_data.get('zip_code'),
                        'address_type': 'office' # Default to office
                    }
                )
        
        return vendor_profile