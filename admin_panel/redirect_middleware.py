from django.http import HttpResponsePermanentRedirect, HttpResponseRedirect
from django.core.cache import cache
from .page_models import Redirect

class RedirectMiddleware:
    """
    Middleware to handle URL redirections based on the Redirect model.
    Checks for redirects before processing the view.
    """
    def __init__(self, get_response):
        self.get_response = get_response
    
    def __call__(self, request):
        response = self.get_response(request)
        
        # Only check for redirect if response is 404
        if response.status_code != 404:
            return response
            
        path = request.path_info
        
        # Normalize path
        if path.endswith('/') and len(path) > 1:
            path = path[:-1]
        
        # Check for redirect (cached lookup)
        redirect_obj = self.get_redirect(path)
        
        if redirect_obj:
            # Record hit asynchronously or directly
            redirect_obj.record_hit()
            
            new_url = redirect_obj.new_path
            
            if redirect_obj.redirect_type == 301:
                return HttpResponsePermanentRedirect(new_url)
            elif redirect_obj.redirect_type == 302:
                return HttpResponseRedirect(new_url)
            elif redirect_obj.redirect_type == 307:
                # 307 Temporary Redirect
                resp = HttpResponseRedirect(new_url)
                resp.status_code = 307
                return resp
            elif redirect_obj.redirect_type == 308:
                # 308 Permanent Redirect
                resp = HttpResponsePermanentRedirect(new_url)
                resp.status_code = 308
                return resp
        
        return response
    
    def get_redirect(self, path):
        """Fetch redirect object from cache or database."""
        cache_key = f'redirect_{path}'
        redirect_obj = cache.get(cache_key)
        
        if redirect_obj is None:
            try:
                redirect_obj = Redirect.objects.get(old_path=path, is_active=True)
                cache.set(cache_key, redirect_obj, 3600)
            except Redirect.DoesNotExist:
                # Check with trailing slash variation just in case
                try:
                    alt_path = path + '/'
                    redirect_obj = Redirect.objects.get(old_path=alt_path, is_active=True)
                    cache.set(cache_key, redirect_obj, 3600)
                except Redirect.DoesNotExist:
                    redirect_obj = False # Use False to cache negative result
                    cache.set(cache_key, False, 300) # shorter cache for negative results
        
        return redirect_obj if redirect_obj else None