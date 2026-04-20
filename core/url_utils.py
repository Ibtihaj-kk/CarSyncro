"""
core/url_utils.py
-----------------
Centralized helper for building absolute public URLs used in emails and
other server-side link generation.

Priority order:
  1. SITE_URL env var (most explicit — set this on your live server)
  2. FRONTEND_URL env var (if not localhost)
  3. django.contrib.sites framework domain (if configured and not localhost)
  4. First non-localhost entry in ALLOWED_HOSTS
  5. Raise ImproperlyConfigured so the misconfiguration is visible rather
     than silently sending localhost links in production emails.
"""

import logging
from django.conf import settings

logger = logging.getLogger(__name__)

_LOCALHOST_MARKERS = ('localhost', '127.0.0.1', '0.0.0.0', '[::1]')


def _is_localhost(url: str) -> bool:
    """Return True if the URL points to a local development host."""
    url_lower = url.lower()
    return any(marker in url_lower for marker in _LOCALHOST_MARKERS)


def get_site_url(request=None) -> str:
    """
    Return the canonical public base URL (no trailing slash) for this deployment.

    When a ``request`` object is available always prefer
    ``request.build_absolute_uri('/')`` — Django will use the real
    Host header which is correct in production behind a proxy
    (provided USE_X_FORWARDED_HOST / SECURE_PROXY_SSL_HEADER are set).

    Falls back through a priority chain when no request is available
    (e.g. signals, management commands, background tasks).
    """
    # --- 1. Use request if provided (most reliable) ---
    if request is not None:
        url = request.build_absolute_uri('/').rstrip('/')
        if not _is_localhost(url) or settings.DEBUG:
            return url
        # request gave us localhost but we're in production — fall through

    # --- 2. Explicit SITE_URL setting ---
    site_url = getattr(settings, 'SITE_URL', '').strip().rstrip('/')
    if site_url and not _is_localhost(site_url):
        return site_url

    # --- 3. FRONTEND_URL (if not localhost) ---
    frontend_url = getattr(settings, 'FRONTEND_URL', '').strip().rstrip('/')
    if frontend_url and not _is_localhost(frontend_url):
        return frontend_url

    # --- 4. django.contrib.sites framework ---
    try:
        from django.contrib.sites.models import Site
        site = Site.objects.get_current()
        domain = site.domain.strip().rstrip('/')
        if domain and not _is_localhost(domain):
            scheme = 'https'
            return f"{scheme}://{domain}"
    except Exception:
        pass

    # --- 5. ALLOWED_HOSTS (first non-wildcard, non-localhost entry) ---
    for host in getattr(settings, 'ALLOWED_HOSTS', []):
        host = host.strip()
        if host and host != '*' and not _is_localhost(host):
            scheme = 'https'
            return f"{scheme}://{host}"

    # --- 6. In development return localhost with a warning ---
    if settings.DEBUG:
        fallback = (site_url or frontend_url or 'http://localhost:8000')
        logger.debug(f"get_site_url: using local fallback '{fallback}' (DEBUG=True)")
        return fallback

    # --- 7. Production with no valid URL configured — fail loudly ---
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured(
        "No valid public SITE_URL is configured. "
        "Set the SITE_URL environment variable to your live domain "
        "(e.g. SITE_URL=https://carsyncro.com) before sending emails in production."
    )


def build_absolute_url(path: str, request=None) -> str:
    """
    Build a full absolute URL for ``path`` using the public site URL.

    Example:
        build_absolute_url('/api/users/verify-email/abc123/')
        → 'https://carsyncro.com/api/users/verify-email/abc123/'
    """
    base = get_site_url(request=request)
    # Handle legacy API compatibility for email verification
    if '/api/users/verify-email/' in path:
        path = path.replace('/api/users/verify-email/', '/api/verify-email/')
    return f"{base}/{path.lstrip('/')}"
