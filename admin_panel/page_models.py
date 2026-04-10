from django.db import models
from django.conf import settings
from django.utils import timezone
from django.template.loader import render_to_string
from django.core.exceptions import ValidationError

class ActiveManager(models.Manager):
    """Custom manager that excludes soft-deleted objects by default."""
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class Page(models.Model):
    """
    Core model representing a dynamic page in the system.
    Handles content structure, SEO, versioning context, and tree hierarchy.
    """
    TEMPLATE_CHOICES = (
        ('product_overview', 'Product Overview'),
        ('technical_specs', 'Technical Specs'),
        ('support_article', 'Support Article'),
        ('comparison', 'Comparison'),
        ('landing_page', 'Landing Page'),
    )
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('published', 'Published'),
        ('archived', 'Archived'),
        ('ready_for_review', 'Ready for Review'),
    )
    SITEMAP_PRIORITY_CHOICES = [
        (0.0, '0.0'), (0.1, '0.1'), (0.2, '0.2'), (0.3, '0.3'),
        (0.4, '0.4'), (0.5, '0.5'), (0.6, '0.6'), (0.7, '0.7'),
        (0.8, '0.8'), (0.9, '0.9'), (1.0, '1.0')
    ]

    title = models.CharField(max_length=255, help_text="Display title of the page.")
    full_path = models.CharField(max_length=512, unique=True, db_index=True, help_text="Complete path like '/products/car-parts/brakes'.")
    template_type = models.CharField(max_length=50, choices=TEMPLATE_CHOICES, help_text="Type of template to render this page.")
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default='draft', help_text="Current publication status.")
    version_number = models.IntegerField(default=1, help_text="Current active version number.")
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children', help_text="Parent page for hierarchical structuring.")
    
    # SEO Fields
    meta_title = models.CharField(max_length=60, blank=True, help_text="SEO meta title. Keep under 60 characters.")
    meta_description = models.TextField(max_length=160, blank=True, help_text="SEO meta description. Keep under 160 characters.")
    canonical_url = models.CharField(max_length=255, blank=True, help_text="Canonical URL to avoid duplicate content issues.")
    robots_index = models.BooleanField(default=True, help_text="Allow search engines to index this page.")
    robots_follow = models.BooleanField(default=True, help_text="Allow search engines to follow links on this page.")
    sitemap_priority = models.FloatField(default=0.5, choices=SITEMAP_PRIORITY_CHOICES, help_text="Priority for XML sitemap.")
    
    # Navigation
    navigation_title = models.CharField(max_length=255, blank=True, help_text="If blank, uses page title.")
    
    # Audit & Timestamps
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='pages_created', help_text="User who initially created the page.")
    modified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='pages_modified', help_text="User who last modified the page.")
    created_at = models.DateTimeField(auto_now_add=True, help_text="Timestamp when the page was created.")
    modified_at = models.DateTimeField(auto_now=True, help_text="Timestamp when the page was last updated.")
    published_at = models.DateTimeField(null=True, blank=True, help_text="Timestamp when the page was first published.")
    deleted_at = models.DateTimeField(null=True, blank=True, help_text="Soft delete timestamp.")
    
    # Auto-redirect
    auto_redirect = models.BooleanField(default=True, help_text="Automatically create redirect when path changes.")

    objects = ActiveManager()
    all_objects = models.Manager()

    class Meta:
        verbose_name = "Page"
        verbose_name_plural = "Pages"
        ordering = ['full_path']
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['full_path']),
            models.Index(fields=['parent']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"{self.title} ({self.full_path})"
        
    def get_components(self):
        """
        Retrieves and sorts all active components associated with this page across all component types.
        Because we use abstract inheritance instead of multi-table inheritance or generic foreign keys,
        we must query each registered component type explicitly and merge the results.
        """
        components = []
        # Import dynamically to avoid circular issues
        from admin_panel.page_models import COMPONENT_REGISTRY
        
        for comp_type, model_class in COMPONENT_REGISTRY.items():
            # Get the related name dynamically (e.g. herocomponents, textcomponents)
            related_name = f"{model_class.__name__.lower()}s"
            if hasattr(self, related_name):
                manager = getattr(self, related_name)
                # Fetch active components
                components.extend(list(manager.filter(is_active=True)))
                
        # Sort all retrieved components by their order field
        components.sort(key=lambda c: c.order)
        return components

    def clean(self):
        """Validation logic for SEO fields."""
        if self.meta_title and len(self.meta_title) > 60:
            raise ValidationError({'meta_title': "Meta title should not exceed 60 characters for optimal SEO."})
        if self.meta_description and len(self.meta_description) > 160:
            raise ValidationError({'meta_description': "Meta description should not exceed 160 characters for optimal SEO."})

    def save(self, *args, **kwargs):
        if self.pk:
            try:
                old = Page.objects.get(pk=self.pk)
                if old.full_path != self.full_path and self.auto_redirect:
                    # Create redirect from old path to new path
                    Redirect.objects.create(
                        old_path=old.full_path,
                        new_path=self.full_path,
                        redirect_type=301,
                        notes=f"Auto-created from page '{self.title}' path change",
                        created_by=self.modified_by
                    )
            except Page.DoesNotExist:
                pass # Should not happen if self.pk exists
        
        super().save(*args, **kwargs)

    def soft_delete(self):
        """Soft deletes the page by setting the deleted_at timestamp."""
        self.deleted_at = timezone.now()
        self.save()



class PageVersion(models.Model):
    """
    Model storing historical versions of a Page.
    Includes full JSON snapshot for point-in-time recovery.
    """
    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name='versions', help_text="The page this version belongs to.")
    version_number = models.IntegerField(help_text="Sequential version number.")
    snapshot_data = models.JSONField(help_text="Complete page state including related components as JSON.")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, help_text="User who created this version.")
    created_at = models.DateTimeField(auto_now_add=True, help_text="Timestamp when this version was created.")
    change_summary = models.TextField(blank=True, help_text="Optional summary of changes made in this version.")
    status_at_version = models.CharField(max_length=50, choices=Page.STATUS_CHOICES, help_text="Status of the page at this specific version.")

    class Meta:
        verbose_name = "Page Version"
        verbose_name_plural = "Page Versions"
        unique_together = ('page', 'version_number')
        ordering = ['-version_number']

    def __str__(self):
        return f"{self.page.title} - v{self.version_number}"


class Redirect(models.Model):
    """
    Manages URL redirections for SEO and legacy path handling.
    """
    REDIRECT_TYPES = [
        (301, 'Permanent (301)'),
        (302, 'Temporary (302)'),
        (307, 'Temporary (307)'),
        (308, 'Permanent (308)'),
    ]
    
    old_path = models.CharField(max_length=512, db_index=True, unique=True, help_text="The incoming path to redirect from.")
    new_path = models.CharField(max_length=512, help_text="Can be internal path or full URL.")
    redirect_type = models.IntegerField(choices=REDIRECT_TYPES, default=301, help_text="HTTP status code for the redirect.")
    is_internal = models.BooleanField(default=True, help_text="If False, treat new_path as external URL.")
    is_active = models.BooleanField(default=True, help_text="Whether this redirect is currently active.")
    
    hit_count = models.IntegerField(default=0, help_text="Number of times this redirect was used.")
    last_hit = models.DateTimeField(null=True, blank=True, help_text="Timestamp of the last usage.")
    
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_redirects')
    notes = models.TextField(blank=True, help_text="Reason for redirect.")
    
    class Meta:
        ordering = ['-hit_count', '-created_at']
        indexes = [
            models.Index(fields=['old_path']),
            models.Index(fields=['is_active']),
            models.Index(fields=['hit_count']),
        ]
    
    def __str__(self):
        return f"{self.old_path} -> {self.new_path} ({self.get_redirect_type_display()})"
    
    def record_hit(self):
        """Atomically increment hit count and update last_hit timestamp."""
        self.hit_count = models.F('hit_count') + 1
        self.last_hit = timezone.now()
        self.save(update_fields=['hit_count', 'last_hit'])


class MediaReference(models.Model):
    """
    Model for tracking media files usage across the page management system.
    Helps in identifying orphaned files and managing storage.
    """
    FILE_TYPE_CHOICES = (
        ('image', 'Image'),
        ('video', 'Video'),
        ('document', 'Document'),
    )

    file_path = models.CharField(max_length=512, db_index=True, help_text="Relative or absolute path to the media file.")
    file_type = models.CharField(max_length=20, choices=FILE_TYPE_CHOICES, help_text="Type of media file.")
    file_size = models.IntegerField(help_text="Size in bytes.", null=True, blank=True)
    reference_count = models.IntegerField(default=0, help_text="Number of pages using this media.")
    first_used = models.DateTimeField(auto_now_add=True, help_text="Timestamp when media was first referenced.")
    last_used = models.DateTimeField(auto_now=True, help_text="Timestamp when media was last referenced.")
    last_scanned = models.DateTimeField(null=True, blank=True, help_text="Last time the reference count was verified.")
    orphaned_since = models.DateTimeField(null=True, blank=True, help_text="When reference count hit zero.")

    class Meta:
        verbose_name = "Media Reference"
        verbose_name_plural = "Media References"
        ordering = ['-first_used']
        indexes = [
            models.Index(fields=['file_path']),
            models.Index(fields=['reference_count']),
            models.Index(fields=['orphaned_since']),
        ]

    def __str__(self):
        return f"{self.file_path} ({self.get_file_type_display()})"


class NavigationLocation(models.Model):
    """
    Defines a region where navigation menus can be placed (e.g., 'header', 'footer').
    """
    name = models.CharField(max_length=50, unique=True, help_text="Display name of the location.")
    key = models.CharField(max_length=50, unique=True, help_text="Programmatic identifier like 'header', 'footer'.")
    description = models.TextField(blank=True, help_text="Description of where this menu appears.")
    max_depth = models.IntegerField(default=0, help_text="Maximum allowed nesting depth. 0 for unlimited.")
    is_active = models.BooleanField(default=True, help_text="Whether this navigation location is currently active.")
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Navigation Location"
        verbose_name_plural = "Navigation Locations"
        ordering = ['name']

    def __str__(self):
        return self.name


class NavigationItem(models.Model):
    """
    Represents a single link or structural item within a navigation menu.
    Uses a materialized path approach for efficient tree querying.
    """
    LINK_TYPE_CHOICES = (
        ('internal', 'Internal Page'),
        ('external', 'External URL'),
        ('anchor', 'Page Anchor'),
    )

    location = models.ForeignKey(NavigationLocation, on_delete=models.CASCADE, related_name='items', help_text="The navigation region this item belongs to.")
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children', help_text="Parent navigation item for nested menus.")
    title = models.CharField(max_length=255, help_text="Display text for the navigation link.")
    materialized_path = models.CharField(max_length=255, db_index=True, blank=True, help_text="Auto-generated like '001.003.002' for ordering.")
    link_type = models.CharField(max_length=20, choices=LINK_TYPE_CHOICES, help_text="Type of link to render.")
    
    # Target resolution
    page = models.ForeignKey(Page, on_delete=models.SET_NULL, null=True, blank=True, limit_choices_to={'status': 'published'}, help_text="Linked internal page.")
    external_url = models.CharField(max_length=512, blank=True, help_text="Complete external URL (e.g., https://example.com).")
    anchor = models.CharField(max_length=100, blank=True, help_text="For same-page links like #section.")
    
    # Display configuration
    open_in_new_window = models.BooleanField(default=False, help_text="Whether to open the link in a new tab/window.")
    css_class = models.CharField(max_length=255, blank=True, help_text="Custom CSS classes for this item.")
    is_active = models.BooleanField(default=True, help_text="Whether this item is currently visible.")
    order = models.IntegerField(default=0, help_text="Order relative to siblings.")
    
    # Access control
    requires_authentication = models.BooleanField(default=False, help_text="If true, item is only accessible to authenticated users.")
    show_when_authenticated_only = models.BooleanField(default=False, help_text="Hide from non-logged-in users.")
    
    icon = models.CharField(max_length=50, blank=True, help_text="Icon class name (e.g., 'fas fa-home').")
    
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Navigation Item"
        verbose_name_plural = "Navigation Items"
        ordering = ['location', 'materialized_path']
        unique_together = ['location', 'materialized_path']
        indexes = [
            models.Index(fields=['location']),
            models.Index(fields=['parent']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        indent = '--' * self.get_depth()
        return f"{indent} {self.title}"

    def save(self, *args, **kwargs):
        """
        Override save to generate/update materialized path based on parent and order.
        """
        if self.order is None:
            self.order = 0
            
        # Temporarily save without materialized_path if it's a new object to get an ID if needed, 
        # though materialized path is based on order here.
        super().save(*args, **kwargs)
        
        # Format order as 3-digit zero-padded string
        current_node_path = f"{self.order:03d}"
        
        if self.parent:
            new_path = f"{self.parent.materialized_path}.{current_node_path}"
        else:
            new_path = current_node_path
            
        if self.materialized_path != new_path:
            # We use update to avoid recursive save calls
            NavigationItem.objects.filter(pk=self.pk).update(materialized_path=new_path)
            self.materialized_path = new_path
            
            # If path changed, rebuild children paths
            for child in self.children.all():
                child.save()

    def get_path_segments(self):
        """Return list of path components."""
        if not self.materialized_path:
            return []
        return self.materialized_path.split('.')

    def get_depth(self):
        """Calculate nesting depth based on materialized path."""
        segments = self.get_path_segments()
        return len(segments) - 1 if segments else 0

    def get_url(self):
        """Return the actual URL based on link type."""
        if self.link_type == 'internal' and self.page:
            url = self.page.full_path
            if self.anchor:
                url = f"{url}#{self.anchor.lstrip('#')}"
            return url
        elif self.link_type == 'external':
            return self.external_url
        elif self.link_type == 'anchor':
            return f"#{self.anchor.lstrip('#')}"
        return "#"

    def has_children(self):
        """Check if item has active children."""
        return self.children.filter(is_active=True).exists()

    def get_tree(self):
        """Get full active tree under this item."""
        if not self.materialized_path:
            return NavigationItem.objects.none()
            
        return NavigationItem.objects.filter(
            location=self.location,
            materialized_path__startswith=f"{self.materialized_path}.",
            is_active=True
        ).order_by('materialized_path')


def rebuild_all_paths(location):
    """
    Rebuild materialized paths for all items in a location after reordering.
    This ensures the tree hierarchy remains consistent.
    """
    def _rebuild_recursive(parent=None, current_path=""):
        items = NavigationItem.objects.filter(location=location, parent=parent).order_by('order')
        for index, item in enumerate(items):
            # Ensure order matches actual sequential position
            if item.order != index:
                item.order = index
                
            node_path = f"{index:03d}"
            new_path = f"{current_path}.{node_path}" if current_path else node_path
            
            # Update path directly to avoid recursive saves
            NavigationItem.objects.filter(pk=item.pk).update(
                materialized_path=new_path,
                order=index
            )
            
            # Recurse for children
            _rebuild_recursive(parent=item, current_path=new_path)
            
    _rebuild_recursive()


from django.core.cache import cache
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

def get_navigation_tree(location_key, user=None, timeout=3600):
    """
    Return tree structure for rendering, respecting authentication rules, with caching.
    """
    is_authenticated = user and user.is_authenticated
    cache_key = f'navigation_tree_{location_key}_{is_authenticated}'
    tree = cache.get(cache_key)

    if tree is not None:
        return tree

    try:
        location = NavigationLocation.objects.get(key=location_key, is_active=True)
    except NavigationLocation.DoesNotExist:
        return []

    # Get all active items for this location, ordered by path
    items = NavigationItem.objects.filter(
        location=location,
        is_active=True
    ).select_related('page').order_by('materialized_path')

    filtered_items = []
    
    for item in items:
        if item.requires_authentication and not is_authenticated:
            continue
        if item.show_when_authenticated_only and not is_authenticated:
            continue
        filtered_items.append(item)

    # Build nested tree structure
    tree = []
    item_map = {}

    for item in filtered_items:
        node = {
            'item': item,
            'url': item.get_url(),
            'title': item.title,
            'children': []
        }
        item_map[item.id] = node
        
        if item.parent_id and item.parent_id in item_map:
            item_map[item.parent_id]['children'].append(node)
        else:
            tree.append(node)

    cache.set(cache_key, tree, timeout)
    return tree

@receiver(post_save, sender=NavigationItem)
@receiver(post_delete, sender=NavigationItem)
@receiver(post_save, sender=NavigationLocation)
@receiver(post_delete, sender=NavigationLocation)
def invalidate_navigation_cache(sender, **kwargs):
    """Clear navigation cache when items or locations change."""
    # Delete pattern is not supported by all cache backends natively, 
    # so we clear all explicitly known variations or rely on cache clear if needed.
    # For a robust production setup, a custom cache clear utility might be needed.
    cache.clear() # Simple fallback for local memory cache


def guess_file_type(path):
    import os
    ext = os.path.splitext(path)[1].lower()
    if ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg']:
        return 'image'
    elif ext in ['.mp4', '.webm', '.mov']:
        return 'video'
    return 'document'

def generate_breadcrumbs(page):
    """Generate breadcrumbs for a given page traversing up the parent tree."""
    breadcrumbs = []
    current = page
    while current:
        breadcrumbs.insert(0, {
            'title': current.navigation_title or current.title,
            'path': current.full_path
        })
        current = current.parent
    return breadcrumbs

def validate_navigation_cycle(item, new_parent):
    """
    Check for circular references before saving an item's new parent.
    Returns True if safe, False if a cycle is detected.
    """
    if not new_parent:
        return True


# -----------------------------------------------------------------------------
# Component Registry
# -----------------------------------------------------------------------------

COMPONENT_REGISTRY = {}

def register_component(component_type):
    """
    Decorator to register a component model with the system.
    """
    def decorator(cls):
        COMPONENT_REGISTRY[component_type] = cls
        return cls
    return decorator


# -----------------------------------------------------------------------------
# Component Base Models
# -----------------------------------------------------------------------------

COMPONENT_TYPES = [
    ('hero', 'Hero Banner'),
    ('text', 'Rich Text'),
    ('gallery', 'Image Gallery'),
    ('video', 'Video'),
    ('specs', 'Technical Specifications'),
    ('related_products', 'Related Products'),
    ('call_to_action', 'Call to Action'),
    ('accordion', 'Accordion/FAQ'),
    ('cards', 'Card Grid'),
    ('quote', 'Testimonial/Quote'),
    ('media_text', 'Media & Text'),
    ('form', 'Dynamic Form'),
]

class Component(models.Model):
    """
    Abstract base model for all page components.
    Provides standard fields and methods required for the rendering engine.
    """
    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name='%(class)ss', help_text="The page this component belongs to.")
    component_type = models.CharField(max_length=50, choices=COMPONENT_TYPES, help_text="The type of this component.")
    order = models.IntegerField(default=0, help_text="Order in which this component appears on the page.")
    is_active = models.BooleanField(default=True, help_text="Whether this component should be rendered.")
    
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='%(class)s_created')
    modified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='%(class)s_modified')

    class Meta:
        abstract = True
        ordering = ['order', 'created_at']

    def __str__(self):
        return f"{self.get_component_type_display()} (Order: {self.order})"

    def get_template_name(self):
        """Return the path to the component's template."""
        return f"components/{self.component_type}.html"

    def get_context_data(self, **kwargs):
        """Prepare context dictionary for the template."""
        context = {'component': self}
        context.update(kwargs)
        return context

    def render(self, **kwargs):
        """Render the component to HTML."""
        if not self.is_active:
            return ""
        context = self.get_context_data(**kwargs)
        return render_to_string(self.get_template_name(), context)


# -----------------------------------------------------------------------------
# Specific Component Models
# -----------------------------------------------------------------------------

@register_component('hero')
class HeroComponent(Component):
    background_image = models.ImageField(upload_to='components/hero/', help_text="High resolution background image.")
    background_video = models.FileField(upload_to='components/hero/', blank=True, help_text="Optional background video (mp4).")
    headline = models.CharField(max_length=255)
    subheadline = models.TextField(max_length=500, blank=True)
    
    cta_text = models.CharField(max_length=50, blank=True, verbose_name="Primary CTA Text")
    cta_link = models.CharField(max_length=255, blank=True, verbose_name="Primary CTA Link")
    secondary_cta_text = models.CharField(max_length=50, blank=True)
    secondary_cta_link = models.CharField(max_length=255, blank=True)
    
    text_color = models.CharField(max_length=20, choices=[('light', 'Light'), ('dark', 'Dark')], default='light')
    overlay_opacity = models.IntegerField(default=50, help_text="0-100 percentage for image darkening overlay.")
    height = models.CharField(max_length=20, choices=[('small', 'Small'), ('medium', 'Medium'), ('large', 'Large'), ('full', 'Full Screen')], default='medium')

    def clean(self):
        if self.overlay_opacity < 0 or self.overlay_opacity > 100:
            raise ValidationError({'overlay_opacity': 'Opacity must be between 0 and 100.'})
        if self.cta_text and not self.cta_link:
            raise ValidationError({'cta_link': 'Link is required if CTA text is provided.'})
            
    def save(self, *args, **kwargs):
        self.component_type = 'hero'
        super().save(*args, **kwargs)

    def extract_media_paths(self):
        paths = []
        if self.background_image:
            paths.append(self.background_image.name)
        if self.background_video:
            paths.append(self.background_video.name)
        return paths


@register_component('text')
class TextComponent(Component):
    content = models.TextField(help_text="Rich text content - use CKEditor 5.")
    allow_html = models.BooleanField(default=False, help_text="Allow raw HTML rendering (use with caution).")
    text_alignment = models.CharField(max_length=20, choices=[('left', 'Left'), ('center', 'Center'), ('right', 'Right')], default='left')
    max_width = models.CharField(max_length=20, choices=[('full', 'Full Width'), ('wide', 'Wide'), ('narrow', 'Narrow')], default='wide')

    def save(self, *args, **kwargs):
        self.component_type = 'text'
        super().save(*args, **kwargs)


@register_component('gallery')
class GalleryComponent(Component):
    layout = models.CharField(max_length=20, choices=[('grid', 'Grid'), ('masonry', 'Masonry'), ('carousel', 'Carousel'), ('slideshow', 'Slideshow')], default='grid')
    columns = models.IntegerField(default=3, choices=[(2, '2'), (3, '3'), (4, '4'), (6, '6')])
    lightbox_enabled = models.BooleanField(default=True)
    thumbnail_size = models.CharField(max_length=20, choices=[('small', 'Small'), ('medium', 'Medium'), ('large', 'Large')], default='medium')
    images = models.JSONField(default=list, help_text="Array of {image: path, caption: string, alt: string, order: integer}")

    def clean(self):
        if not isinstance(self.images, list):
            raise ValidationError({'images': 'Images must be a list of dictionaries.'})
        for img in self.images:
            if not isinstance(img, dict) or 'image' not in img:
                raise ValidationError({'images': 'Each image entry must be a dictionary containing an "image" key.'})

    def save(self, *args, **kwargs):
        self.component_type = 'gallery'
        super().save(*args, **kwargs)

    def extract_media_paths(self):
        paths = []
        if isinstance(self.images, list):
            for img in self.images:
                if isinstance(img, dict) and 'image' in img:
                    # Depending on how it's stored, this might be a relative path or full URL
                    # We assume it's relative to the storage root
                    paths.append(img['image'])
        return paths


@register_component('specs')
class SpecsComponent(Component):
    specifications = models.JSONField(default=list, help_text="Array of {label: string, value: string, unit: string, order: integer}")
    layout_style = models.CharField(max_length=20, choices=[('table', 'Table'), ('list', 'List'), ('cards', 'Cards')], default='table')
    show_units = models.BooleanField(default=True)

    def clean(self):
        if not isinstance(self.specifications, list):
            raise ValidationError({'specifications': 'Specifications must be a list of dictionaries.'})
        for spec in self.specifications:
            if not isinstance(spec, dict) or 'label' not in spec or 'value' not in spec:
                raise ValidationError({'specifications': 'Each specification must contain "label" and "value" keys.'})

    def save(self, *args, **kwargs):
        self.component_type = 'specs'
        super().save(*args, **kwargs)


@register_component('related_products')
class RelatedProductsComponent(Component):
    # Using string reference to avoid circular imports if Product model is in another app
    # Changed to 'parts.Part' assuming that is the correct app based on typical structure
    products = models.ManyToManyField('parts.Part', blank=True)
    title = models.CharField(max_length=255, blank=True)
    layout = models.CharField(max_length=20, choices=[('grid', 'Grid'), ('carousel', 'Carousel')], default='grid')
    max_items = models.IntegerField(default=6)
    show_prices = models.BooleanField(default=True)
    show_add_to_cart = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        self.component_type = 'related_products'
        super().save(*args, **kwargs)


@register_component('call_to_action')
class CallToActionComponent(Component):
    headline = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    button_text = models.CharField(max_length=50)
    button_link = models.CharField(max_length=255)
    button_style = models.CharField(max_length=20, choices=[('primary', 'Primary'), ('secondary', 'Secondary'), ('outline', 'Outline')], default='primary')
    background_color = models.CharField(max_length=20, choices=[('none', 'None'), ('light', 'Light'), ('dark', 'Dark'), ('brand', 'Brand')], default='none')
    background_image = models.ImageField(upload_to='components/cta/', blank=True)

    def save(self, *args, **kwargs):
        self.component_type = 'call_to_action'
        super().save(*args, **kwargs)

    def extract_media_paths(self):
        paths = []
        if self.background_image:
            paths.append(self.background_image.name)
        return paths


@register_component('media_text')
class MediaTextComponent(Component):
    image = models.ImageField(upload_to='components/media_text/', help_text="Image to display alongside text.")
    headline = models.CharField(max_length=255)
    content = models.TextField(blank=True, help_text="Rich text content to display next to the image.")
    image_alignment = models.CharField(max_length=10, choices=[('left', 'Left'), ('right', 'Right')], default='left', help_text="Which side the image should appear on desktop.")
    background_color = models.CharField(max_length=20, choices=[('white', 'White'), ('light', 'Light Gray'), ('dark', 'Dark')], default='white')
    button_text = models.CharField(max_length=50, blank=True, help_text="Optional button text.")
    button_link = models.CharField(max_length=255, blank=True, help_text="Optional button link URL.")

    def save(self, *args, **kwargs):
        self.component_type = 'media_text'
        super().save(*args, **kwargs)

    def extract_media_paths(self):
        if self.image:
            return [self.image.name]
        return []


@register_component('form')
class FormComponent(Component):
    FORM_TYPES = [
        ('contact', 'Contact Us Form'),
        ('demo', 'Schedule Demo Form'),
        ('inquiry', 'General Inquiry Form'),
    ]
    headline = models.CharField(max_length=255, help_text="Headline above the form.")
    description = models.TextField(blank=True, help_text="Optional text explaining what the form is for.")
    form_type = models.CharField(max_length=50, choices=FORM_TYPES, default='contact', help_text="Which type of form to display.")
    submit_button_text = models.CharField(max_length=50, default="Submit", help_text="Text to display on the submit button.")
    success_message = models.CharField(max_length=255, default="Thank you! We have received your submission.", help_text="Message to show after successful submission.")

    def save(self, *args, **kwargs):
        self.component_type = 'form'
        super().save(*args, **kwargs)


class FormSubmission(models.Model):
    """Stores submissions from dynamic FormComponents."""
    form_type = models.CharField(max_length=50, choices=FormComponent.FORM_TYPES)
    source_page_url = models.CharField(max_length=512, help_text="The URL of the page where the form was submitted.")
    
    # Common fields
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    email = models.EmailField()
    message = models.TextField()
    
    # Type-specific dynamic data stored as JSON
    # E.g., {'company_name': 'Acme', 'inquiry_type': 'sales'}
    extra_data = models.JSONField(default=dict, blank=True)
    
    # Metadata
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = "Form Submission"
        verbose_name_plural = "Form Submissions"

    def __str__(self):
        return f"{self.get_form_type_display()} from {self.first_name} ({self.email})"


@receiver(post_save, sender=HeroComponent)
@receiver(post_save, sender=GalleryComponent)
@receiver(post_save, sender=CallToActionComponent)
@receiver(post_save, sender=MediaTextComponent)
def track_component_media(sender, instance, **kwargs):
    """Track media additions."""
    if hasattr(instance, 'extract_media_paths'):
        media_paths = instance.extract_media_paths()
        for path in media_paths:
            if path:
                ref, created = MediaReference.objects.get_or_create(
                    file_path=path,
                    defaults={'file_type': guess_file_type(path)}
                )
                if not created:
                    ref.reference_count = models.F('reference_count') + 1
                    ref.last_used = timezone.now()
                    ref.orphaned_since = None
                    ref.save()

@receiver(post_delete, sender=HeroComponent)
@receiver(post_delete, sender=GalleryComponent)
@receiver(post_delete, sender=CallToActionComponent)
@receiver(post_delete, sender=MediaTextComponent)
def untrack_component_media(sender, instance, **kwargs):
    """Untrack media deletions."""
    if hasattr(instance, 'extract_media_paths'):
        media_paths = instance.extract_media_paths()
        for path in media_paths:
            if path:
                MediaReference.objects.filter(file_path=path).update(
                    reference_count=models.F('reference_count') - 1
                )
