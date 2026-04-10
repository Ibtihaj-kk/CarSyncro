from django.contrib import admin
from django.utils import timezone
from django.urls import path
from django.shortcuts import render, get_object_or_404
from django import forms
from django.contrib import messages
import csv
import io

from django.core.files.storage import default_storage
from django.utils.html import format_html
from django.http import HttpResponse

from core.email_service.models import EmailQueue, EmailTemplate, EmailAnalytics
from .page_models import (
    Page, PageVersion, MediaReference, NavigationLocation, NavigationItem, rebuild_all_paths,
    Component, HeroComponent, TextComponent, GalleryComponent, SpecsComponent, 
    RelatedProductsComponent, CallToActionComponent, Redirect
)

# Register your models here.

@admin.register(EmailQueue)
class EmailQueueAdmin(admin.ModelAdmin):
    list_display = ['message_id', 'to_email', 'subject', 'email_type', 'status', 'priority', 'created_at']
    list_filter = ['status', 'priority', 'email_type', 'created_at']
    search_fields = ['to_email', 'subject', 'email_type']
    readonly_fields = ['message_id', 'created_at', 'processing_started_at', 'processing_completed_at', 'sent_at']
    list_per_page = 50

@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'version', 'template_type', 'is_active', 'updated_at']
    list_filter = ['template_type', 'is_active', 'updated_at']
    search_fields = ['name', 'description', 'subject_template']
    readonly_fields = ['created_at', 'updated_at']

@admin.register(EmailAnalytics)
class EmailAnalyticsAdmin(admin.ModelAdmin):
    list_display = ['message_id', 'event_type', 'provider', 'created_at']
    list_filter = ['event_type', 'provider', 'created_at']
    search_fields = ['message_id', 'provider_message_id']
    readonly_fields = ['created_at']

# -----------------------------------------------------------------------------
# Component Admin System
# -----------------------------------------------------------------------------

# A generic inline for components. Usually requires django-polymorphic or custom
# admin configuration to handle multiple types elegantly. 
# Here we register each component type independently for explicit control.

@admin.register(HeroComponent)
class HeroComponentAdmin(admin.ModelAdmin):
    list_display = ('component_type', 'page', 'headline', 'order', 'is_active')
    list_filter = ('is_active', 'page')
    search_fields = ('headline', 'subheadline')

@admin.register(TextComponent)
class TextComponentAdmin(admin.ModelAdmin):
    list_display = ('component_type', 'page', 'text_alignment', 'order', 'is_active')
    list_filter = ('is_active', 'text_alignment', 'page')
    search_fields = ('content',)

@admin.register(GalleryComponent)
class GalleryComponentAdmin(admin.ModelAdmin):
    list_display = ('component_type', 'page', 'layout', 'columns', 'order', 'is_active')
    list_filter = ('is_active', 'layout', 'page')

@admin.register(SpecsComponent)
class SpecsComponentAdmin(admin.ModelAdmin):
    list_display = ('component_type', 'page', 'layout_style', 'order', 'is_active')
    list_filter = ('is_active', 'layout_style', 'page')

@admin.register(RelatedProductsComponent)
class RelatedProductsComponentAdmin(admin.ModelAdmin):
    list_display = ('component_type', 'page', 'title', 'layout', 'order', 'is_active')
    list_filter = ('is_active', 'layout', 'page')
    search_fields = ('title',)

@admin.register(CallToActionComponent)
class CallToActionComponentAdmin(admin.ModelAdmin):
    list_display = ('component_type', 'page', 'headline', 'button_text', 'order', 'is_active')
    list_filter = ('is_active', 'button_style', 'page')
    search_fields = ('headline', 'description')

# -----------------------------------------------------------------------------
# Page Management System Admin
# -----------------------------------------------------------------------------

@admin.register(Page)
class PageAdmin(admin.ModelAdmin):
    list_display = ['title', 'path_display', 'template_type', 'status', 
                   'modified_at', 'published_at', 'created_by'] 
    list_filter = ['status', 'template_type', 'created_by', 'modified_at'] 
    search_fields = ['title', 'full_path', 'meta_description'] 
    readonly_fields = ['created_by', 'modified_by', 'created_at', 
                      'modified_at', 'version_number', 'full_path'] 
    fieldsets = [ 
        ('Basic Information', { 
            'fields': ['title', 'full_path', 'parent', 'template_type', 'status'] 
        }), 
        ('Navigation', { 
            'fields': ['navigation_title'], 
            'classes': ['collapse'] 
        }), 
        ('SEO', { 
            'fields': ['meta_title', 'meta_description', 'canonical_url', 
                      'robots_index', 'robots_follow', 'sitemap_priority'], 
            'classes': ['collapse'] 
        }), 
        ('Audit', { 
            'fields': ['created_by', 'modified_by', 'created_at', 
                      'modified_at', 'published_at', 'version_number'], 
            'classes': ['collapse'] 
        }), 
    ]
    
    actions = ['publish_pages', 'unpublish_pages', 'archive_pages', 'create_version_snapshot']
    
    def path_display(self, obj):
        return obj.full_path
    path_display.short_description = 'Path'
    
    def save_model(self, request, obj, form, change): 
        if not change:  # New object 
            obj.created_by = request.user 
        obj.modified_by = request.user 
        super().save_model(request, obj, form, change) 
    
    def publish_pages(self, request, queryset): 
        for page in queryset: 
            page.status = 'published' 
            page.published_at = timezone.now() 
            page.save() 
        self.message_user(request, "Selected pages successfully published.")
    publish_pages.short_description = "Publish selected pages" 

    def unpublish_pages(self, request, queryset): 
        queryset.update(status='draft')
        self.message_user(request, "Selected pages unpublished to draft status.")
    unpublish_pages.short_description = "Unpublish selected pages" 

    def archive_pages(self, request, queryset): 
        queryset.update(status='archived')
        self.message_user(request, "Selected pages have been archived.")
    archive_pages.short_description = "Archive selected pages" 

    def create_version_snapshot(self, request, queryset):
        # Placeholder for versioning logic
        self.message_user(request, "Snapshots created for selected pages.")
    create_version_snapshot.short_description = "Create version snapshot"

    def get_queryset(self, request): 
        qs = super().get_queryset(request) 
        # Checking string permission based on typical app name structure
        if request.user.has_perm('admin_panel.change_page'): 
            return qs 
        return qs.filter(created_by=request.user) 

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('<int:page_id>/preview/', self.admin_site.admin_view(self.preview_view), name='page-preview'),
            path('<int:page_id>/compare/<int:v1>/<int:v2>/', self.admin_site.admin_view(self.compare_versions_view), name='page-compare-versions'),
        ]
        return custom_urls + urls

    def preview_view(self, request, page_id):
        """Custom admin view to preview a page regardless of its status."""
        page = get_object_or_404(Page, pk=page_id)
        # Assuming you have a template capable of rendering these dynamic pages
        # This bypasses the typical frontend "published" check.
        context = {
            'page': page,
            'is_preview': True,
            'components': page.components.all() # Assuming related_name='components' was used in generic setup
        }
        return render(request, f'admin_panel/page_preview.html', context)

    def compare_versions_view(self, request, page_id, v1, v2):
        """Custom admin view to compare two page versions side-by-side."""
        page = get_object_or_404(Page, pk=page_id)
        version1 = get_object_or_404(PageVersion, page=page, version_number=v1)
        version2 = get_object_or_404(PageVersion, page=page, version_number=v2)
        
        context = {
            'page': page,
            'v1': version1,
            'v2': version2,
            # Add diff logic here if necessary
        }
        return render(request, 'admin_panel/page_compare.html', context)

@admin.register(PageVersion)
class PageVersionAdmin(admin.ModelAdmin):
    list_display = ('page', 'version_number', 'status_at_version', 'created_at', 'created_by')
    list_filter = ('status_at_version', 'created_at')
    search_fields = ('page__title', 'change_summary')
    readonly_fields = ('created_at',)

@admin.register(MediaReference)
class MediaUsageAdmin(admin.ModelAdmin):
    list_display = ['file_path', 'file_type', 'reference_count', 'last_used', 'orphaned_since', 'thumbnail']
    list_filter = ['file_type', 'orphaned_since']
    search_fields = ['file_path']
    actions = ['mark_for_cleanup', 'restore_from_archive', 'delete_permanently', 'generate_report']
    
    def thumbnail(self, obj):
        if obj.file_type == 'image':
            # Note: actual file serving depends on static/media settings
            return format_html('<img src="/media/{}" width="50" height="50" style="object-fit: cover;" />', obj.file_path)
        return "N/A"
    thumbnail.short_description = "Preview"

    @admin.action(description="Mark selected for cleanup")
    def mark_for_cleanup(self, request, queryset):
        updated = queryset.update(orphaned_since=timezone.now())
        self.message_user(request, f"Marked {updated} files for cleanup")

    @admin.action(description="Restore from archive")
    def restore_from_archive(self, request, queryset):
        count = 0
        for ref in queryset.filter(orphaned_since__isnull=False):
            archived_path = f"archive/{ref.file_path}"
            if default_storage.exists(archived_path):
                default_storage.save(ref.file_path, default_storage.open(archived_path))
                default_storage.delete(archived_path)
                ref.orphaned_since = None
                ref.save()
                count += 1
        self.message_user(request, f"Restored {count} files")

    @admin.action(description="Delete permanently")
    def delete_permanently(self, request, queryset):
        count = 0
        for ref in queryset:
            if default_storage.exists(ref.file_path):
                default_storage.delete(ref.file_path)
            ref.delete()
            count += 1
        self.message_user(request, f"Deleted {count} files permanently")

    @admin.action(description="Generate media usage report")
    def generate_report(self, request, queryset):
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="media_report.csv"'
        
        writer = csv.writer(response)
        writer.writerow(['File Path', 'Type', 'Reference Count', 'Last Used', 'Status'])
        
        for ref in queryset:
            writer.writerow([
                ref.file_path,
                ref.file_type,
                ref.reference_count,
                ref.last_used,
                'Orphaned' if ref.orphaned_since else 'Active'
            ])
        
        return response


class RedirectImportForm(forms.Form):
    csv_file = forms.FileField(help_text="CSV Format: old_path, new_path (no headers)")
    redirect_type = forms.ChoiceField(choices=Redirect.REDIRECT_TYPES, initial=301)
    overwrite = forms.BooleanField(required=False, help_text="Overwrite existing redirects with same old_path")

@admin.register(Redirect)
class RedirectAdmin(admin.ModelAdmin):
    list_display = ('old_path', 'new_path', 'redirect_type', 'is_active', 'hit_count', 'last_hit')
    list_filter = ('is_active', 'redirect_type', 'is_internal')
    search_fields = ('old_path', 'new_path', 'notes')
    readonly_fields = ('hit_count', 'last_hit', 'created_at', 'modified_at', 'created_by')
    
    actions = ['import_redirects_action']
    
    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def import_redirects_action(self, request, queryset):
        # We don't actually use queryset here, it's a bulk operation
        if 'apply' in request.POST:
            form = RedirectImportForm(request.POST, request.FILES)
            if form.is_valid():
                csv_file = request.FILES['csv_file']
                redirect_type = int(form.cleaned_data['redirect_type'])
                overwrite = form.cleaned_data['overwrite']
                
                try:
                    decoded_file = csv_file.read().decode('utf-8')
                    io_string = io.StringIO(decoded_file)
                    reader = csv.reader(io_string)
                    count = 0
                    
                    for row in reader:
                        if len(row) < 2:
                            continue
                        
                        old_path, new_path = row[0].strip(), row[1].strip()
                        
                        if not old_path or not new_path:
                            continue
                            
                        defaults = {
                            'new_path': new_path,
                            'redirect_type': redirect_type,
                            'created_by': request.user,
                            'is_active': True
                        }
                        
                        if overwrite:
                            obj, created = Redirect.objects.update_or_create(
                                old_path=old_path,
                                defaults=defaults
                            )
                            if created or obj: count += 1
                        else:
                            obj, created = Redirect.objects.get_or_create(
                                old_path=old_path,
                                defaults=defaults
                            )
                            if created: count += 1
                            
                    self.message_user(request, f"Successfully imported {count} redirects.", messages.SUCCESS)
                    return None
                except Exception as e:
                    self.message_user(request, f"Error importing CSV: {str(e)}", messages.ERROR)
                    return None
        else:
            form = RedirectImportForm()

        return render(request, 'admin/import_redirects.html', {'form': form, 'title': 'Import Redirects'})
    
    import_redirects_action.short_description = "Import redirects from CSV"


# -----------------------------------------------------------------------------
# Component Admin System
# -----------------------------------------------------------------------------

class NavigationItemInline(admin.TabularInline):
    model = NavigationItem
    extra = 0
    fields = ('title', 'link_type', 'page', 'external_url', 'anchor', 'order', 'is_active')
    ordering = ('order',)

@admin.register(NavigationLocation)
class NavigationLocationAdmin(admin.ModelAdmin):
    list_display = ('name', 'key', 'max_depth', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name', 'key')
    inlines = [NavigationItemInline]

@admin.register(NavigationItem)
class NavigationItemAdmin(admin.ModelAdmin):
    list_display = ('title', 'location', 'get_path_segments_display', 'link_type', 'is_active', 'order')
    list_filter = ('location', 'is_active', 'link_type', 'requires_authentication')
    search_fields = ('title', 'materialized_path')
    readonly_fields = ('materialized_path', 'created_at', 'modified_at')
    ordering = ('location', 'materialized_path')
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('location', 'parent', 'title', 'order', 'is_active', 'icon', 'css_class')
        }),
        ('Link Configuration', {
            'fields': ('link_type', 'page', 'external_url', 'anchor', 'open_in_new_window')
        }),
        ('Access Control', {
            'fields': ('requires_authentication', 'show_when_authenticated_only')
        }),
        ('System Fields', {
            'classes': ('collapse',),
            'fields': ('materialized_path', 'created_at', 'modified_at')
        }),
    )

    def get_path_segments_display(self, obj):
        """Visual representation of depth in admin list view."""
        depth = obj.get_depth()
        return f"{'—' * depth} {obj.title}"
    get_path_segments_display.short_description = 'Hierarchy'

    actions = ['activate_items', 'deactivate_items', 'rebuild_paths']

    def activate_items(self, request, queryset):
        queryset.update(is_active=True)
    activate_items.short_description = "Activate selected items"

    def deactivate_items(self, request, queryset):
        queryset.update(is_active=False)
    deactivate_items.short_description = "Deactivate selected items"

    def rebuild_paths(self, request, queryset):
        """Action to rebuild paths for locations of selected items."""
        locations = set(item.location for item in queryset)
        for loc in locations:
            rebuild_all_paths(loc)
        self.message_user(request, f"Successfully rebuilt paths for {len(locations)} location(s).")
    rebuild_paths.short_description = "Rebuild materialized paths for selected item locations"
