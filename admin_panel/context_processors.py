from admin_panel.page_models import get_navigation_tree

def navigation_processor(request):
    """Context processor to inject navigation globally."""
    return {
        'navigation_header': get_navigation_tree('header_menu', user=request.user),
        'navigation_footer': get_navigation_tree('footer_menu', user=request.user),
        'navigation_mobile': get_navigation_tree('mobile', user=request.user),
    }

def global_seo_processor(request):
    """Context processor to inject global SEO metadata."""
    return {
        'global_meta': {
            'og_site_name': 'CarSyncro',
            'twitter_site': '@carsyncro',
        }
    }