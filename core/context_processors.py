from django.conf import settings

DEBUG = settings.DEBUG


def cache_clearing(request):
    """
    Context processor to enable cache clearing for development environments.
    Returns a flag indicating whether cache clearing should be enabled.
    """
    host = request.get_host()
    
    # Enable cache clearing for localhost and 127.0.0.1 in development
    is_development = (
        host.startswith('localhost:') or 
        host.startswith('127.0.0.1:') or
        (DEBUG and any(host.startswith(dev_host) for dev_host in ['localhost', '127.0.0.1']))
    )
    
    return {
        'SHOW_CACHE_CLEARING': is_development
    }


def currency_processor(request):
    """
    Context processor for multi-currency support
    
    Makes available in templates:
    - current_currency: The user's selected currency object
    - available_currencies: All active currencies for currency selector
    """
    try:
        from core.models import Currency
        allowed_codes = ['AED', 'SAR', 'QAR', 'OMR', 'BHD', 'PKR']
        return {
            'current_currency': getattr(request, 'currency', None),
            'available_currencies': Currency.objects.filter(is_active=True, code__in=allowed_codes).order_by('name'),
        }
    except Exception:
        return {
            'current_currency': None,
            'available_currencies': [],
        }

def verification_processor(request):
    """
    Context processor to check user verification status and deadline.
    """
    if not request.user.is_authenticated:
        return {}
    
    user = request.user
    # Skip verification for verified users and users who don't require verification (e.g., vendor employees)
    if user.is_verified or not user.requires_email_verification:
        return {'show_verification_banner': False}
    
    days_left = user.get_verification_days_left()
    
    return {
        'show_verification_banner': True,
        'verification_days_left': days_left,
        'verification_deadline_passed': user.is_verification_deadline_passed()
    }
