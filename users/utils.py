from django.conf import settings
from django.urls import reverse
from django.core.mail import send_mail
from django.utils.html import strip_tags
import logging

logger = logging.getLogger('email_notifications')

def send_verification_email(user, new_user=False, request=None):
    print(f"the new user is {new_user}")
    """Send verification email to the user using centralized email service."""
    # Skip if user doesn't require email verification (e.g., vendor employees)
    if not getattr(user, 'requires_email_verification', True):
        return None

    from core.url_utils import build_absolute_url
    # Build absolute URL using reverse and request or SITE_URL
    try:
        path = reverse('users:verify-email', kwargs={'token': user.email_verification_token})
        if request:
            verification_url = request.build_absolute_uri(path)
        else:
            verification_url = build_absolute_url(path)
    except Exception:
        verification_url = build_absolute_url(
            f"/api/users/verify-email/{user.email_verification_token}/"
        )
        
    try:
        from core.email_service.orchestrator import send_email
        
        email_id = send_email(
            email_type='verification',
            to_email=user.email,
            subject='Verify Your Email Address - CarSyncro',
            template_name='email_verification',
            context={
                'user_name': user.first_name or user.email,
                'verification_url': verification_url,
                'expiration_hours': 72  # Updated to 72 hours (3 days) as per requirement
            },
            priority='high'
        )
        
        logger.info(f"Verification email queued for {user.email} with ID: {email_id}")
        return email_id
        
    except Exception as e:
        # Log the error but don't prevent user registration
        logger.error(f"Failed to queue verification email for {user.email}: {e}")
        
        # Fallback to direct sending if orchestrator fails
        try:
            subject = 'Verify your email address'
            html_message = f'''
            <html>
                <body>
                    <h2>Welcome to CarSyncro!</h2>
                    <p>Thank you for registering. Please click the link below to verify your email address:</p>
                    <p><a href="{verification_url}">Verify Email</a></p>
                    <p>This link will expire in 72 hours.</p>
                    <p>If you did not register for a CarSyncro account, please ignore this email.</p>
                </body>
            </html>
            '''
            plain_message = strip_tags(html_message)
            
            send_mail(
                subject,
                plain_message,
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
                html_message=html_message,
                fail_silently=False,
            )
            return True
        except Exception as fallback_error:
            logger.error(f"Fallback email sending also failed for {user.email}: {fallback_error}")
            return False
