"""
URL configuration for CarSyncro project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth_views
from users.views import LoginView
from django.views.generic import RedirectView

# Simple home view since core app is disabled
def home(request):
    from django.shortcuts import render
    from admin_panel.page_models import Page
    # Look for the exact home path ('/') first, fallback to '/home-demo' if not found for backwards compatibility
    page = Page.objects.filter(full_path='/', status='published').first()
    if not page:
        page = Page.objects.filter(full_path='/home-demo', status='published').first()
    return render(request, 'home/index.html', {'page': page})

def what_we_offer(request):
    from django.shortcuts import render
    from admin_panel.page_models import Page
    page = Page.objects.filter(full_path='/about-demo', status='published').first()
    return render(request, 'home/wwo.html', {'page': page})

def dynamic_page(request):
    from django.shortcuts import render
    from admin_panel.page_models import Page
    page = Page.objects.filter(full_path='/products-demo', status='published').first()
    return render(request, 'home/dynamic.html', {'page': page})

# Custom 404 handler
def custom_404_view(request, exception):
    from django.shortcuts import render
    response = render(request, 'home/coming_soon.html', {'status_code': 404})
    response.status_code = 404
    return response

# Custom 500 handler
def custom_500_view(request):
    from django.shortcuts import render
    response = render(request, 'home/coming_soon.html', {'status_code': 500})
    response.status_code = 500
    return response

from django.views.decorators.csrf import csrf_exempt

@csrf_exempt
def generic_page_view(request, full_path):
    """
    Generic view to handle dynamic pages created in the admin panel.
    """
    from django.shortcuts import render, get_object_or_404
    from django.http import JsonResponse
    from admin_panel.page_models import Page, FormSubmission
    
    # Handle form submissions
    if request.method == 'POST' and request.headers.get('x-requested-with') == 'XMLHttpRequest':
        # Skip CSRF check for this specific API endpoint since it's an open contact form
        # that doesn't rely on session authentication to perform sensitive actions.
        form_type = request.POST.get('form_type')
        first_name = request.POST.get('first_name', '')
        last_name = request.POST.get('last_name', '')
        email = request.POST.get('email', '')
        message = request.POST.get('message', '')
        
        # Collect any extra dynamic fields
        extra_data = {}
        for key, value in request.POST.items():
            if key not in ['form_type', 'first_name', 'last_name', 'email', 'message', 'csrfmiddlewaretoken']:
                extra_data[key] = value
                
        FormSubmission.objects.create(
            form_type=form_type,
            source_page_url=request.path,
            first_name=first_name,
            last_name=last_name,
            email=email,
            message=message,
            extra_data=extra_data
        )
        return JsonResponse({'status': 'success'})

    # Ensure full_path has leading slash
    search_path = full_path if full_path.startswith('/') else '/' + full_path
    
    # Try to find a published page with this path
    page = get_object_or_404(Page, full_path=search_path, status='published')
    
    # Map template types to actual templates
    template_map = {
        'landing_page': 'home/index.html',
        'support_article': 'home/wwo.html',
        'product_overview': 'home/dynamic.html',
        'technical_specs': 'home/dynamic.html',
        'comparison': 'home/dynamic.html',
    }
    template_name = template_map.get(page.template_type, 'home/dynamic.html')
    
    return render(request, template_name, {'page': page})

# API Documentation imports
from rest_framework import permissions
from drf_yasg.views import get_schema_view
from drf_yasg import openapi

# API Documentation Schema
schema_view = get_schema_view(
    openapi.Info(
        title="CarSyncro API",
        default_version='v1',
        description="API documentation for CarSyncro backend",
        contact=openapi.Contact(email="contact@carsyncro.com"),
    ),
    public=True,
    permission_classes=(permissions.AllowAny,),
)

urlpatterns = [
    path('', home, name='home'),
    path('what-we-offer/', what_we_offer, name='what_we_offer'),
    path('dynamic/', dynamic_page, name='dynamic_page'),
    path('admin/', admin.site.urls),
    path('accounts/login/', LoginView.as_view(), name='login'),
    path('accounts/logout/', auth_views.LogoutView.as_view(next_page='home'), name='logout'),
    
    # Password Reset URLs
    path('accounts/password_reset/', auth_views.PasswordResetView.as_view(
        subject_template_name='registration/password_reset_subject.txt',
        extra_email_context={'site_name': 'CarSyncro'}
    ), name='password_reset'),
    path('accounts/password_reset/done/', auth_views.PasswordResetDoneView.as_view(), name='password_reset_done'),
    path('accounts/reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(), name='password_reset_confirm'),
    path('accounts/reset/done/', auth_views.PasswordResetCompleteView.as_view(), name='password_reset_complete'),
    
    # Enabled apps only
    path('api/users/', include('users.urls')),
    path('business-partners/', include('business_partners.urls')),  # Vendor registration system
    path('business-partners/htmx/', include('business_partners.urls_htmx')),  # HTMX endpoints for vendors
    path('business-partners/', include('vendor_employees.urls')),
    path('parts/', include('parts.urls')),
    path('finance/', include('finance.urls')),
    path('procurement/', include('procurement.urls')), # Procurement Module
    path('returns/', include('returns.urls')),
    path('admin_panel/', include('admin_panel.urls')),  # Custom admin panel
    path('vehicles/', include('vehicles.urls')),  # Vehicle management
    
    # Handle favicon
    path('favicon.ico', RedirectView.as_view(url=settings.STATIC_URL + 'images/favicon-cs.png', permanent=True)),

    # API Documentation
    path('api/docs/', schema_view.with_ui('swagger', cache_timeout=0), name='swagger-docs'),
    path('swagger<format>/', schema_view.without_ui(cache_timeout=0), name='schema-json'),
    path('swagger/', schema_view.with_ui('swagger', cache_timeout=0), name='schema-swagger-ui'),
    path('redoc/', schema_view.with_ui('redoc', cache_timeout=0), name='schema-redoc'),
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

urlpatterns += [
    # Generic Page Handler (Must be strictly last)
    path('<path:full_path>', generic_page_view, name='generic_page'),
]

# Custom error handlers
handler404 = 'yallamotor_project.urls.custom_404_view'
handler500 = 'yallamotor_project.urls.custom_500_view'
