"""
Multi-step vendor registration views with comprehensive workflow management.
Handles the complete vendor onboarding process with step-by-step validation.
"""

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse, HttpResponseForbidden
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.views.generic import View, TemplateView
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.conf import settings
from django import forms
from django.utils import timezone
from django.db import transaction
from django.contrib.auth import get_user_model
from .models import BusinessPartner, BusinessPartnerRole, ContactInfo, VendorProfile
from .document_models import DocumentCategory, VendorDocument
import json

from .models import VendorApplication
from .forms import (
    VendorApplicationStep1Form, VendorApplicationStep2Form,
    VendorApplicationStep3Form, VendorApplicationStep4Form,
    VendorApplicationSubmissionForm, VendorApplicationReviewForm
)


class VendorRegistrationMixin:
    """Mixin for vendor registration views with common functionality"""
    
    def get_or_create_application(self, user):
        """Get existing application or create new one"""
        if user.is_authenticated:
            # FIX: get_or_create doesn't support status__in lookup
            # Use filter().first() pattern instead
            application = VendorApplication.objects.filter(
                user=user,
                status__in=['draft', 'business_details_completed', 
                           'contact_info_completed', 'bank_details_completed',
                           'requires_changes']
            ).first()
            
            if not application:
                # Create new application if none exists
                application = VendorApplication.objects.create(
                    user=user,
                    status='draft',
                    current_step=1
                )
        else:
            # For anonymous users, create a temporary session-based application
            session_key = self.request.session.session_key
            if not session_key:
                self.request.session.create()
                session_key = self.request.session.session_key
            
            # Try to get existing application for this session
            application = VendorApplication.objects.filter(
                session_key=session_key,
                status__in=['draft', 'business_details_completed', 
                           'contact_info_completed', 'bank_details_completed',
                           'requires_changes']
            ).first()
            
            if not application:
                # Create new application for anonymous user
                application = VendorApplication.objects.create(
                    session_key=session_key,
                    status='draft',
                    current_step=1
                )
        
        return application
    
    def get_step_url(self, step):
        """Get URL for specific step"""
        step_urls = {
            1: 'vendor_registration_step1',
            2: 'vendor_registration_step2', 
        }
        return reverse(f'business_partners:{step_urls.get(step, "vendor_registration_step1")}')
    
    def check_step_access(self, application, requested_step):
        """Check if user can access the requested step"""
        if requested_step == 1:
            return True
        elif requested_step == 2:
            return application.is_step_completed(1)
        return False


class VendorRegistrationStartView(VendorRegistrationMixin, TemplateView):
    """Landing page for vendor registration"""
    template_name = 'business_partners/vendor_registration_start.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # Handle anonymous users
        if not self.request.user.is_authenticated:
            # Check for existing session-based application
            session_key = self.request.session.session_key
            if not session_key:
                self.request.session.create()
                session_key = self.request.session.session_key
            
            application = VendorApplication.objects.filter(
                session_key=session_key,
                status__in=['draft', 'business_details_completed', 
                           'contact_info_completed', 'bank_details_completed',
                           'requires_changes']
            ).first()
            
            context['existing_application'] = application
            context['next_step_url'] = self.get_step_url(application.current_step if application else 1)
            context['requires_login'] = False  # No login required for anonymous users
            return context
        
        # Check if user already has an application
        try:
            application = VendorApplication.objects.get(
                user=self.request.user,
                status__in=['draft', 'business_details_completed', 
                           'contact_info_completed', 'bank_details_completed',
                           'requires_changes']
            )
            context['existing_application'] = application
            context['next_step_url'] = self.get_step_url(application.current_step)
        except VendorApplication.DoesNotExist:
            context['existing_application'] = None
            context['next_step_url'] = self.get_step_url(1)
        
        # Check if user already has approved application
        approved_application = VendorApplication.objects.filter(
            user=self.request.user,
            status='approved'
        ).first()
        
        if approved_application:
            context['approved_application'] = approved_application
        
        return context


class VendorRegistrationStep1View(VendorRegistrationMixin, View):
    """Step 1: Business Details"""
    template_name = 'business_partners/vendor_registration_step1.html'
    
    def get(self, request):
        application = self.get_or_create_application(request.user)
        
        # Check if user can access this step
        if not self.check_step_access(application, 1):
            messages.error(request, 'Please complete previous steps first.')
            return redirect(self.get_step_url(application.current_step))
        
        form = VendorApplicationStep1Form(instance=application, user=request.user if request.user.is_authenticated else None)
        
        context = {
            'form': form,
            'application': application,
            'current_step': 1,
            'total_steps': 2,
            'step_title': 'Business Details',
            'next_step_url': self.get_step_url(2),
            'completion_percentage': application.get_completion_percentage(),
            'user_authenticated': request.user.is_authenticated
        }
        
        return render(request, self.template_name, context)
    
    def post(self, request):
        application = self.get_or_create_application(request.user)
        form = VendorApplicationStep1Form(
            request.POST, request.FILES, 
            instance=application, user=request.user if request.user.is_authenticated else None
        )
        
        if form.is_valid():
            application = form.save()
            messages.success(request, 'Business details saved successfully!')
            
            # Redirect to next step if this step is completed
            if application.is_step_completed(1):
                return redirect(self.get_step_url(2))
            else:
                return redirect(self.get_step_url(1))
        
        context = {
            'form': form,
            'application': application,
            'current_step': 1,
            'total_steps': 2,
            'step_title': 'Business Details',
            'next_step_url': self.get_step_url(2),
            'completion_percentage': application.get_completion_percentage(),
            'user_authenticated': request.user.is_authenticated
        }
        
        return render(request, self.template_name, context)


class VendorRegistrationStep2View(VendorRegistrationMixin, View):
    """Step 2: Contact Information"""
    template_name = 'business_partners/vendor_registration_step2.html'
    
    def get(self, request):
        application = self.get_or_create_application(request.user)
        
        # Check if user can access this step
        if not self.check_step_access(application, 2):
            messages.error(request, 'Please complete Step 1 first.')
            return redirect(self.get_step_url(1))
        
        form = VendorApplicationStep2Form(instance=application, user=request.user if request.user.is_authenticated else None)
        
        context = {
            'form': form,
            'application': application,
            'current_step': 2,
            'total_steps': 2,
            'step_title': 'Contact Information',
            'prev_step_url': self.get_step_url(1),
            'completion_percentage': application.get_completion_percentage(),
            'user_authenticated': request.user.is_authenticated
        }
        
        return render(request, self.template_name, context)
    
    def post(self, request):
        application = self.get_or_create_application(request.user)
        form = VendorApplicationStep2Form(
            request.POST, instance=application, user=request.user if request.user.is_authenticated else None
        )
        
        if form.is_valid():
            application = form.save()
            messages.success(request, 'Contact information saved successfully!')
            
            # Finalize registration if Step 2 is completed
            if application.is_step_completed(2):
                if application.submit_for_review():
                    messages.success(
                        request, 
                        f'Application {application.application_id} submitted successfully! '
                        'You will receive an email notification once it has been reviewed.'
                    )
                    return redirect('business_partners:vendor_registration_status')
                else:
                    messages.error(request, 'Unable to submit application. Please try again.')
            
            return redirect(self.get_step_url(2))
        
        context = {
            'form': form,
            'application': application,
            'current_step': 2,
            'total_steps': 2,
            'step_title': 'Contact Information',
            'prev_step_url': self.get_step_url(1),
            'completion_percentage': application.get_completion_percentage(),
            'user_authenticated': request.user.is_authenticated
        }
        
        return render(request, self.template_name, context)


@method_decorator(login_required, name='dispatch')
class VendorRegistrationStatusView(TemplateView):
    """View application status"""
    template_name = 'business_partners/vendor_registration_status.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # Get all applications for the user
        applications = VendorApplication.objects.filter(
            user=self.request.user
        ).order_by('-created_at')
        
        context['applications'] = applications
        
        # Get current active application
        current_application = applications.filter(
            status__in=['draft', 'business_details_completed', 
                       'contact_info_completed', 'bank_details_completed',
                       'submitted', 'under_review', 'requires_changes']
        ).first()
        
        context['current_application'] = current_application
        
        # Get vendor profile if exists
        from .permissions import get_vendor_profile
        vendor_profile = get_vendor_profile(self.request.user)
        context['vendor_profile'] = vendor_profile
        context['is_approved'] = vendor_profile.is_approved if vendor_profile else False
        
        return context


class VendorRegistrationSubmittedView(TemplateView):
    """View for displaying application submission confirmation"""
    template_name = 'business_partners/vendor_registration_submitted.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # Get the most recent submitted application for the user (or create a demo one)
        if self.request.user.is_authenticated:
            application = VendorApplication.objects.filter(
                user=self.request.user,
                status='submitted'
            ).order_by('-submitted_at').first()
        else:
            # Create a demo application for testing
            from datetime import datetime
            application = type('obj', (object,), {
                'application_id': 'DEMO-APP-12345',
                'company_name': 'Demo Business LLC',
                'business_type': 'corporation',
                'business_email': 'demo@business.com',
                'created_at': datetime.now(),
                'submitted_at': datetime.now(),
                'status': 'submitted'
            })()
        
        if not application:
            # If no submitted application found, redirect to status page
            from django.shortcuts import redirect
            return redirect('vendor_registration_status')
        
        context['application'] = application
        
        # Calculate estimated review time
        from datetime import timedelta
        from django.utils import timezone
        
        estimated_review_date = application.submitted_at + timedelta(days=3)
        context['estimated_review_date'] = estimated_review_date
        
        # Next steps timeline
        context['next_steps'] = [
            {
                'step': 'Document Verification',
                'description': 'Our team will verify all submitted documents and information',
                'duration': '1-2 business days',
                'icon': 'fas fa-file-alt'
            },
            {
                'step': 'Business Verification',
                'description': 'We will conduct business verification and reference checks',
                'duration': '1 business day',
                'icon': 'fas fa-building'
            },
            {
                'step': 'Final Review',
                'description': 'Final review and approval decision will be made',
                'duration': '1 business day',
                'icon': 'fas fa-check-circle'
            },
            {
                'step': 'Account Activation',
                'description': 'You will receive login credentials and can start selling',
                'duration': 'Immediate',
                'icon': 'fas fa-rocket'
            }
        ]
        
        return context


# AJAX endpoints for dynamic functionality
@login_required
@require_http_methods(["POST"])
def validate_iban_ajax(request):
    """AJAX endpoint to validate IBAN"""
    iban = request.POST.get('iban', '').strip().upper()
    
    if not iban:
        return JsonResponse({'valid': False, 'message': 'IBAN is required'})
    
    # Use the same validation logic from the form
    from .forms import VendorApplicationStep3Form
    form = VendorApplicationStep3Form()
    
    try:
        validated_iban = form.clean_iban.__func__(form, iban)
        return JsonResponse({
            'valid': True, 
            'message': 'Valid IBAN',
            'formatted_iban': validated_iban
        })
    except Exception as e:
        return JsonResponse({'valid': False, 'message': str(e)})


@login_required
@require_http_methods(["GET"])
def application_progress_ajax(request):
    """AJAX endpoint to get application progress"""
    try:
        application = VendorApplication.objects.get(
            user=request.user,
            status__in=['draft', 'business_details_completed', 
                       'contact_info_completed', 'bank_details_completed',
                       'requires_changes']
        )
        
        return JsonResponse({
            'exists': True,
            'current_step': application.current_step,
            'status': application.status,
            'completion_percentage': application.get_completion_percentage(),
            'can_submit': application.can_submit(),
            'application_id': application.application_id
        })
    except VendorApplication.DoesNotExist:
        return JsonResponse({'exists': False})


# Admin views for reviewing applications
@login_required
def admin_vendor_applications(request):
    """Admin view to list and manage vendor applications"""
    if not request.user.is_staff:
        raise PermissionDenied
    
    applications = VendorApplication.objects.all().order_by('-created_at')
    
    # Filter by status if provided
    status_filter = request.GET.get('status')
    if status_filter:
        applications = applications.filter(status=status_filter)
    
    context = {
        'applications': applications,
        'status_filter': status_filter,
        'status_choices': VendorApplication.APPLICATION_STATUS
    }
    
    return render(request, 'business_partners/admin_vendor_applications.html', context)


@login_required
def admin_review_application(request, application_id):
    """Admin view to review a specific vendor application"""
    if not request.user.is_staff:
        raise PermissionDenied
    
    application = get_object_or_404(VendorApplication, application_id=application_id)
    
    if request.method == 'POST':
        form = VendorApplicationReviewForm(request.POST, instance=application)
        if form.is_valid():
            action = form.cleaned_data['action']
            notes = form.cleaned_data.get('review_notes', '')
            reason = form.cleaned_data.get('rejection_reason', '')
            
            if action == 'approve':
                business_partner = application.approve(request.user, notes)
                messages.success(
                    request, 
                    f'Application {application.application_id} approved successfully! '
                    f'Business Partner {business_partner.bp_number} created.'
                )
            elif action == 'reject':
                application.reject(request.user, reason, notes)
                messages.success(
                    request, 
                    f'Application {application.application_id} rejected.'
                )
            elif action == 'request_changes':
                application.request_changes(request.user, reason, notes)
                messages.success(
                    request, 
                    f'Changes requested for application {application.application_id}.'
                )
            
            return redirect('admin_vendor_applications')
    else:
        form = VendorApplicationReviewForm(instance=application)
    
    context = {
        'application': application,
        'form': form
    }
    
    return render(request, 'business_partners/admin_review_application.html', context)


# def internal_view_caller():
#     # 1. Create a mock request
#     request = HttpRequest()
#     request.method = 'POST'
    
#     # Optional: if you have a user or session, you can add them
#     # request.user = your_user_object
#     # from django.contrib.sessions.middleware import SessionMiddleware
#     # middleware = SessionMiddleware()
#     # middleware.process_request(request)
#     # request.session.save()

#     # 2. Populate the POST data (using QueryDict for the dict-like behavior)
#     # Note: QueryDict expects lists of values
#     post_dict = {'key1': ['value1'], 'key2': ['value2']}
#     request.POST = QueryDict('', mutable=True)
#     request.POST.update(post_dict)

#     # 3. Call the view
#     # MyClassBasedView.as_view() returns a function that expects (request, *args, **kwargs)
#     response = VendorSinglePageRegistrationView.as_view()(request)
    
#     # The view will handle the request and return an HttpResponse object
#     return response

class VendorSinglePageRegistrationView(VendorRegistrationMixin, View):
    """Single-page multi-tab vendor registration view"""
    template_name = 'vendors/vendor_registration.html'
    
    def get(self, request):
        """Display the single-page registration form"""
        application = self.get_or_create_application(request.user)
        
        # Get cities for dropdown
        from parts.models import City
        cities = City.objects.filter(is_active=True).order_by('name')
        
        context = {
            'application': application,
            'user_authenticated': request.user.is_authenticated,
            'cities': cities
        }
        
        return render(request, self.template_name, context)
    
    def post(self, request):
        """Handle complete single-page form submission"""
        application = self.get_or_create_application(request.user)
        
        # Check for duplicate application by email if current one is empty
        business_email = request.POST.get('business_email')
        if business_email and (not application.pk or not application.business_email):
            # Use transaction and select_for_update to prevent race conditions
            with transaction.atomic():
                existing_app = VendorApplication.objects.select_for_update().filter(
                    business_email=business_email,
                    user__isnull=True
                ).order_by('-created_at').first()
                
                if existing_app:
                    if application.pk and application.pk != existing_app.pk:
                        # Delete the empty one we just created
                        if not application.business_email:
                            try:
                                application.delete()
                            except Exception:
                                # Ignore delete errors if already deleted
                                pass
                    application = existing_app
        
        # Create a combined form with all fields
        class SinglePageVendorApplicationForm(forms.ModelForm):
            """Combined form for single-page vendor registration"""
            
            class Meta:
                model = VendorApplication
                fields = [
                    # Step 1: Business Details
                    'company_name', 'business_type', 'commercial_registration_number',
                    'legal_identifier', 'cr_document', 'business_license',
                    'establishment_date', 'business_description',
                    # Step 2: Contact Information  
                    'contact_person_name', 'contact_person_title',
                    'business_phone', 'business_email', 'website',
                    'street_address', 'city', 'state_province',
                    'postal_code', 'country'
                ]
                widgets = {
                    'establishment_date': forms.DateInput(attrs={'type': 'date'}),
                    'business_description': forms.Textarea(attrs={'rows': 4}),
                    'street_address': forms.Textarea(attrs={'rows': 3}),
                    'cr_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg,.png'}),
                    'business_license': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg,.png'}),
                }
            
            def clean_business_email(self):
                email = self.cleaned_data.get('business_email')
                if email:
                    # Validate email format
                    from django.core.validators import validate_email
                    try:
                        validate_email(email)
                    except ValidationError:
                        raise ValidationError("Please enter a valid email address.")
                    
                    # Check if email already exists in approved applications
                    if VendorApplication.objects.filter(
                        business_email=email,
                        status='approved'
                    ).exclude(pk=self.instance.pk).exists():
                        raise ValidationError("This email is already registered with an approved vendor account.")
                
                return email
            
            def clean_commercial_registration_number(self):
                cr_number = self.cleaned_data.get('commercial_registration_number')
                if cr_number:
                    # Validate CR number format (basic validation)
                    if len(cr_number) < 5:
                        raise ValidationError("Commercial registration number must be at least 5 characters long.")
                    
                    # Check if CR number already exists in approved applications
                    if VendorApplication.objects.filter(
                        commercial_registration_number=cr_number,
                        status='approved'
                    ).exclude(pk=self.instance.pk).exists():
                        raise ValidationError("This commercial registration number is already registered with an approved vendor account.")
                
                return cr_number
            
            def clean(self):
                cleaned_data = super().clean()
                
                # Validate required fields based on submission type
                required_fields = [
                    'company_name', 'business_type', 'commercial_registration_number',
                    'contact_person_name', 'business_phone', 'business_email',
                    'street_address', 'city', 'postal_code', 'country'
                ]
                
                # Check password if it's a new user
                password = self.data.get('password')
                if not self.instance.user and not password:
                    required_fields.append('password')
                
                missing_fields = []
                for field in required_fields:
                    if field == 'password':
                        if not password:
                            missing_fields.append('Password')
                    elif not cleaned_data.get(field):
                        missing_fields.append(field)
                
                if missing_fields:
                    raise ValidationError(f"Please fill in all required fields: {', '.join(missing_fields)}")
                
                return cleaned_data
        
        # Handle form submission
        form = SinglePageVendorApplicationForm(
            request.POST, request.FILES,
            instance=application,
        )
        
        if form.is_valid():
            try:
                with transaction.atomic():
                    application = form.save(commit=False)
                    
                    # Set the status to submitted if all required fields are filled
                    if application.can_submit():
                        application.status = 'submitted'
                        application.submitted_at = timezone.now()
                        
                        # Generate application ID if not exists
                        if not application.application_id:
                            application.application_id = f"VENDOR-{timezone.now().strftime('%Y%m%d')}-{application.id:06d}"
                    
                    application.save()
                    
                    # Create User, BP, Profile if password provided
                    password = request.POST.get('password')
                    if password and not application.user and application.status == 'submitted':
                        print(f"the application status is {application.status}")
                        User = get_user_model()
                        if not User.objects.filter(email=application.business_email).exists():
                            # Create User
                            user = User.objects.create_user(
                                email=application.business_email,
                                password=password,
                                first_name=application.company_name[:30] if application.company_name else '',
                                is_active=True
                            )

                            from django.db.models import Q

                            bp = (
                                BusinessPartner.objects.filter(user__isnull=True)
                                .filter(
                                    Q(legal_identifier=application.legal_identifier)
                                    | Q(contacts__contact_type='email', contacts__value__iexact=application.business_email)
                                )
                                .distinct()
                                .first()
                            )

                            if not bp:
                                bp = BusinessPartner(
                                    name=application.company_name,
                                    type='company',
                                    status='active',
                                    user=user,
                                    created_by=user
                                )
                            else:
                                bp.name = application.company_name
                                bp.type = 'company'
                                bp.status = 'active'
                                bp.user = user
                                if not bp.created_by:
                                    bp.created_by = user

                            bp.save()

                            BusinessPartnerRole.objects.get_or_create(
                                business_partner=bp,
                                role_type='vendor'
                            )

                            from .utils import get_currency_for_country
                            currency = get_currency_for_country(application.country) if application.country else 'USD'

                            VendorProfile.objects.update_or_create(
                                business_partner=bp,
                                defaults={
                                    'user': user,
                                    'tax_id': application.legal_identifier,
                                    'is_approved': False,
                                    'registration_date': timezone.now().date(),
                                    'preferred_currency': currency,
                                    'approval_state': 'PENDING',
                                }
                            )

                            application.user = user
                            application.save()

                            from users.utils import send_verification_email
                            send_verification_email(user)

                            from core.authentication import CentralizedAuthenticationService
                            auth_service = CentralizedAuthenticationService()
                            auth_service.establish_secure_session(
                                request,
                                user,
                                backend='django.contrib.auth.backends.ModelBackend'
                            )
                
                messages.success(request, 'Your vendor application has been submitted successfully!')
                
                if application.status == 'submitted':
                    return redirect('business_partners:vendor_dashboard')
                else:
                    return redirect('business_partners:registration')
                    
            except Exception as e:
                messages.error(request, f'Error submitting application: {str(e)}')
                return redirect('business_partners:registration')
        else:
            # Form is invalid, show errors
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f'{field.replace("_", " ").title()}: {error}')
            
            # Re-render the form with errors
            context = {
                'application': application,
                'user_authenticated': request.user.is_authenticated,
                'form_errors': form.errors
            }
            
            return render(request, self.template_name, context)


class VendorRegistrationSuccessView(TemplateView):
    """Success page for vendor registration submission"""
    template_name = 'vendors/vendor_registration_success.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Registration Submitted Successfully'
        return context
