from django import template
from admin_panel.page_models import get_navigation_tree

register = template.Library()

@register.inclusion_tag('includes/navigation.html', takes_context=True)
def get_navigation(context, location='header'):
    request = context.get('request')
    return {
        'navigation': get_navigation_tree(location_key=location, user=request.user if request else None)
    }

@register.inclusion_tag('includes/breadcrumbs.html')
def render_breadcrumbs(breadcrumbs):
    return {
        'breadcrumbs': breadcrumbs
    }

@register.simple_tag(takes_context=True)
def component_render(context, component):
    # Pass down the request and other necessary context variables
    return component.render(request=context.get('request'))