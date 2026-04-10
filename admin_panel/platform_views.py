from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib import messages
from django.utils import timezone
from django.core.files.storage import default_storage
import csv
import io
from django.http import HttpResponse

from .page_models import Page, NavigationLocation, NavigationItem, MediaReference, Redirect, COMPONENT_REGISTRY, COMPONENT_TYPES
from .forms import PageForm, NavigationLocationForm, NavigationItemForm, RedirectForm, RedirectImportForm, get_component_form_class

# =============================================================================
# PAGES MANAGEMENT
# =============================================================================

@staff_member_required
def page_list_view(request):
    """Custom view to list all pages."""
    pages = Page.objects.all().order_by('-created_at')
    
    context = {
        'pages': pages,
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/page_list.html', context)

@staff_member_required
def page_create_view(request):
    """Custom view to create a new page."""
    if request.method == 'POST':
        form = PageForm(request.POST)
        if form.is_valid():
            page = form.save(commit=False)
            page.created_by = request.user
            page.modified_by = request.user
            if page.status == 'published':
                page.published_at = timezone.now()
            page.save()
            messages.success(request, f"Page '{page.title}' created successfully.")
            return redirect('admin_panel:page_list')
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = PageForm()
        
    context = {
        'form': form,
        'title': 'Create New Page',
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/page_form.html', context)

@staff_member_required
def page_edit_view(request, page_id):
    """Custom view to edit an existing page."""
    page = get_object_or_404(Page, pk=page_id)
    
    if request.method == 'POST':
        form = PageForm(request.POST, instance=page)
        if form.is_valid():
            updated_page = form.save(commit=False)
            updated_page.modified_by = request.user
            if updated_page.status == 'published' and not updated_page.published_at:
                updated_page.published_at = timezone.now()
            updated_page.save()
            messages.success(request, f"Page '{updated_page.title}' updated successfully.")
            return redirect('admin_panel:page_list')
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = PageForm(instance=page)
        
    context = {
        'form': form,
        'page': page,
        'title': f'Edit Page: {page.title}',
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/page_form.html', context)

@staff_member_required
def page_delete_view(request, page_id):
    """Custom view to soft-delete a page."""
    page = get_object_or_404(Page, pk=page_id)
    if request.method == 'POST':
        page.soft_delete()
        messages.success(request, f"Page '{page.title}' has been deleted.")
        return redirect('admin_panel:page_list')
        
    context = {
        'page': page,
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/page_confirm_delete.html', context)

# =============================================================================
# COMPONENTS MANAGEMENT
# =============================================================================

@staff_member_required
def global_components_view(request):
    """List all components across all pages globally."""
    components = []
    
    for comp_type, model_class in COMPONENT_REGISTRY.items():
        comps = model_class.objects.select_related('page').all()
        components.extend(list(comps))
            
    # Sort by page, then order
    components.sort(key=lambda c: (c.page.full_path if c.page else '', c.order))
    
    # Only show component types that are actually registered
    registered_types = [(k, dict(COMPONENT_TYPES).get(k, k)) for k in COMPONENT_REGISTRY.keys()]
    
    context = {
        'components': components,
        'component_types': registered_types,
        'active_tab': 'platform_components'
    }
    return render(request, 'admin_panel/platform/global_component_list.html', context)

@staff_member_required
def global_component_create_view(request, component_type):
    """Create a new component globally and assign it to a page."""
    FormClass = get_component_form_class(component_type)
    if not FormClass:
        messages.error(request, f"Unknown component type: {component_type}")
        return redirect('admin_panel:global_components')
        
    model_class = COMPONENT_REGISTRY[component_type]
    
    # We need to allow selecting a page in the global create form
    from django import forms
    class GlobalComponentForm(FormClass):
        page = forms.ModelChoiceField(
            queryset=Page.objects.all(),
            required=True,
            widget=forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'})
        )
        class Meta(FormClass.Meta):
            exclude = ['component_type', 'created_at', 'modified_at', 'created_by', 'modified_by']

    if request.method == 'POST':
        form = GlobalComponentForm(request.POST, request.FILES)
        if form.is_valid():
            component = form.save(commit=False)
            component.component_type = component_type
            component.created_by = request.user
            component.modified_by = request.user
            component.save()
            form.save_m2m()
            messages.success(request, f"{model_class._meta.verbose_name} created successfully.")
            return redirect('admin_panel:global_components')
    else:
        form = GlobalComponentForm(initial={'order': 1})
        
    context = {
        'form': form,
        'title': f'Create Global {model_class._meta.verbose_name}',
        'active_tab': 'platform_components'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def page_components_view(request, page_id):
    """List components for a specific page."""
    page = get_object_or_404(Page, pk=page_id)
    components = page.get_components()
    
    # Only show component types that are actually registered
    registered_types = [(k, dict(COMPONENT_TYPES).get(k, k)) for k in COMPONENT_REGISTRY.keys()]
    
    context = {
        'page': page,
        'components': components,
        'component_types': registered_types,
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/component_list.html', context)

@staff_member_required
def component_create_view(request, page_id, component_type):
    """Create a new component of a specific type for a page."""
    page = get_object_or_404(Page, pk=page_id)
    
    FormClass = get_component_form_class(component_type)
    if not FormClass:
        messages.error(request, f"Unknown component type: {component_type}")
        return redirect('admin_panel:page_components', page_id=page.id)
        
    model_class = COMPONENT_REGISTRY[component_type]
    
    if request.method == 'POST':
        form = FormClass(request.POST, request.FILES)
        if form.is_valid():
            component = form.save(commit=False)
            component.page = page
            component.component_type = component_type
            component.created_by = request.user
            component.modified_by = request.user
            component.save()
            # Handle M2M relationships if any (e.g. RelatedProducts)
            form.save_m2m()
            
            messages.success(request, f"{model_class._meta.verbose_name} created successfully.")
            return redirect('admin_panel:page_components', page_id=page.id)
    else:
        # Auto-calculate next order
        next_order = len(page.get_components()) + 1
        form = FormClass(initial={'order': next_order})
        
    context = {
        'form': form,
        'page': page,
        'title': f'Add {model_class._meta.verbose_name}',
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def component_edit_view(request, page_id, component_type, component_id):
    """Edit an existing component."""
    page = get_object_or_404(Page, pk=page_id)
    model_class = COMPONENT_REGISTRY.get(component_type)
    
    if not model_class:
        messages.error(request, "Unknown component type.")
        return redirect('admin_panel:page_components', page_id=page.id)
        
    component = get_object_or_404(model_class, pk=component_id, page=page)
    FormClass = get_component_form_class(component_type)
    
    if request.method == 'POST':
        form = FormClass(request.POST, request.FILES, instance=component)
        if form.is_valid():
            comp = form.save(commit=False)
            comp.modified_by = request.user
            comp.save()
            form.save_m2m()
            messages.success(request, f"{model_class._meta.verbose_name} updated successfully.")
            return redirect('admin_panel:page_components', page_id=page.id)
    else:
        form = FormClass(instance=component)
        
    context = {
        'form': form,
        'page': page,
        'title': f'Edit {model_class._meta.verbose_name}',
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def component_delete_view(request, page_id, component_type, component_id):
    """Delete a component."""
    page = get_object_or_404(Page, pk=page_id)
    model_class = COMPONENT_REGISTRY.get(component_type)
    
    if not model_class:
        messages.error(request, "Unknown component type.")
        return redirect('admin_panel:page_components', page_id=page.id)
        
    component = get_object_or_404(model_class, pk=component_id, page=page)
    
    if request.method == 'POST':
        component.delete()
        messages.success(request, "Component deleted successfully.")
        return redirect('admin_panel:page_components', page_id=page.id)
        
    # Build a custom cancel URL manually or pass the full URL to the template
    # Since the generic delete template usually does `{% url cancel_url %}` which fails if it needs args
    from django.urls import reverse
    cancel_url = reverse('admin_panel:page_components', kwargs={'page_id': page.id})
    
    context = {
        'object_name': f"{model_class._meta.verbose_name} (Order: {component.order})",
        'cancel_url_resolved': cancel_url,  # Pass resolved URL to avoid generic template error
        'active_tab': 'platform_pages'
    }
    return render(request, 'admin_panel/platform/generic_confirm_delete.html', context)

# =============================================================================
# NAVIGATION MANAGEMENT
# =============================================================================

@staff_member_required
def navigation_list_view(request):
    """Custom view to list navigation locations and their items."""
    locations = NavigationLocation.objects.prefetch_related('items').all().order_by('name')
    
    context = {
        'locations': locations,
        'active_tab': 'platform_navigation'
    }
    return render(request, 'admin_panel/platform/navigation_list.html', context)

@staff_member_required
def navigation_location_create_view(request):
    if request.method == 'POST':
        form = NavigationLocationForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Navigation location created successfully.")
            return redirect('admin_panel:navigation_list')
    else:
        form = NavigationLocationForm()
        
    context = {
        'form': form,
        'title': 'Create Navigation Location',
        'active_tab': 'platform_navigation'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def navigation_location_edit_view(request, location_id):
    location = get_object_or_404(NavigationLocation, pk=location_id)
    if request.method == 'POST':
        form = NavigationLocationForm(request.POST, instance=location)
        if form.is_valid():
            form.save()
            messages.success(request, "Navigation location updated successfully.")
            return redirect('admin_panel:navigation_list')
    else:
        form = NavigationLocationForm(instance=location)
        
    context = {
        'form': form,
        'title': f'Edit Location: {location.name}',
        'active_tab': 'platform_navigation'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def navigation_item_create_view(request, location_id):
    location = get_object_or_404(NavigationLocation, pk=location_id)
    if request.method == 'POST':
        form = NavigationItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.location = location
            item.save()
            messages.success(request, "Navigation item created successfully.")
            return redirect('admin_panel:navigation_list')
    else:
        form = NavigationItemForm(initial={'location': location})
        # Restrict parent choices to the same location
        form.fields['parent'].queryset = NavigationItem.objects.filter(location=location)
        
    context = {
        'form': form,
        'title': f'Add Item to {location.name}',
        'active_tab': 'platform_navigation'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def navigation_item_edit_view(request, item_id):
    item = get_object_or_404(NavigationItem, pk=item_id)
    if request.method == 'POST':
        form = NavigationItemForm(request.POST, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, "Navigation item updated successfully.")
            return redirect('admin_panel:navigation_list')
    else:
        form = NavigationItemForm(instance=item)
        form.fields['parent'].queryset = NavigationItem.objects.filter(location=item.location).exclude(pk=item.pk)
        
    context = {
        'form': form,
        'title': f'Edit Item: {item.title}',
        'active_tab': 'platform_navigation'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def navigation_item_delete_view(request, item_id):
    item = get_object_or_404(NavigationItem, pk=item_id)
    if request.method == 'POST':
        item.delete()
        messages.success(request, "Navigation item deleted successfully.")
        return redirect('admin_panel:navigation_list')
        
    context = {
        'object_name': item.title,
        'cancel_url': 'admin_panel:navigation_list',
        'active_tab': 'platform_navigation'
    }
    return render(request, 'admin_panel/platform/generic_confirm_delete.html', context)


# =============================================================================
# MEDIA LIBRARY MANAGEMENT
# =============================================================================

@staff_member_required
def media_list_view(request):
    """Custom view to list media references."""
    media_files = MediaReference.objects.all().order_by('-last_used')
    
    context = {
        'media_files': media_files,
        'active_tab': 'platform_media'
    }
    return render(request, 'admin_panel/platform/media_list.html', context)

@staff_member_required
def media_cleanup_view(request):
    """View to handle bulk media cleanup."""
    if request.method == 'POST':
        orphaned = MediaReference.objects.filter(reference_count=0, orphaned_since__isnull=False)
        count = orphaned.count()
        
        for ref in orphaned:
            if default_storage.exists(ref.file_path):
                default_storage.delete(ref.file_path)
            ref.delete()
            
        messages.success(request, f"Successfully cleaned up {count} orphaned media files.")
        return redirect('admin_panel:media_list')
        
    orphaned_count = MediaReference.objects.filter(reference_count=0, orphaned_since__isnull=False).count()
    context = {
        'orphaned_count': orphaned_count,
        'active_tab': 'platform_media'
    }
    return render(request, 'admin_panel/platform/media_cleanup.html', context)


# =============================================================================
# REDIRECTS MANAGEMENT
# =============================================================================

@staff_member_required
def redirect_list_view(request):
    redirects = Redirect.objects.all().order_by('-hit_count', '-created_at')
    
    context = {
        'redirects': redirects,
        'active_tab': 'platform_redirects'
    }
    return render(request, 'admin_panel/platform/redirect_list.html', context)

@staff_member_required
def redirect_create_view(request):
    if request.method == 'POST':
        form = RedirectForm(request.POST)
        if form.is_valid():
            redirect_obj = form.save(commit=False)
            redirect_obj.created_by = request.user
            redirect_obj.save()
            messages.success(request, "Redirect created successfully.")
            return redirect('admin_panel:redirect_list')
    else:
        form = RedirectForm()
        
    context = {
        'form': form,
        'title': 'Create Redirect',
        'active_tab': 'platform_redirects'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def redirect_edit_view(request, redirect_id):
    redirect_obj = get_object_or_404(Redirect, pk=redirect_id)
    if request.method == 'POST':
        form = RedirectForm(request.POST, instance=redirect_obj)
        if form.is_valid():
            form.save()
            messages.success(request, "Redirect updated successfully.")
            return redirect('admin_panel:redirect_list')
    else:
        form = RedirectForm(instance=redirect_obj)
        
    context = {
        'form': form,
        'title': 'Edit Redirect',
        'active_tab': 'platform_redirects'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)

@staff_member_required
def redirect_delete_view(request, redirect_id):
    redirect_obj = get_object_or_404(Redirect, pk=redirect_id)
    if request.method == 'POST':
        redirect_obj.delete()
        messages.success(request, "Redirect deleted successfully.")
        return redirect('admin_panel:redirect_list')
        
    context = {
        'object_name': f"Redirect from {redirect_obj.old_path}",
        'cancel_url': 'admin_panel:redirect_list',
        'active_tab': 'platform_redirects'
    }
    return render(request, 'admin_panel/platform/generic_confirm_delete.html', context)

@staff_member_required
def redirect_import_view(request):
    if request.method == 'POST':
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
                    if len(row) < 2: continue
                    old_path, new_path = row[0].strip(), row[1].strip()
                    if not old_path or not new_path: continue
                        
                    defaults = {
                        'new_path': new_path,
                        'redirect_type': redirect_type,
                        'created_by': request.user,
                        'is_active': True
                    }
                    
                    if overwrite:
                        obj, created = Redirect.objects.update_or_create(old_path=old_path, defaults=defaults)
                        if created or obj: count += 1
                    else:
                        obj, created = Redirect.objects.get_or_create(old_path=old_path, defaults=defaults)
                        if created: count += 1
                        
                messages.success(request, f"Successfully imported {count} redirects.")
                return redirect('admin_panel:redirect_list')
            except Exception as e:
                messages.error(request, f"Error importing CSV: {str(e)}")
    else:
        form = RedirectImportForm()

    context = {
        'form': form,
        'title': 'Import Redirects via CSV',
        'active_tab': 'platform_redirects'
    }
    return render(request, 'admin_panel/platform/generic_form.html', context)


# =============================================================================
# FORM SUBMISSIONS MANAGEMENT
# =============================================================================

@staff_member_required
def form_submission_list_view(request):
    from admin_panel.page_models import FormSubmission
    submissions = FormSubmission.objects.all()
    
    context = {
        'submissions': submissions,
        'active_tab': 'platform_submissions'
    }
    return render(request, 'admin_panel/platform/form_submission_list.html', context)

@staff_member_required
def form_submission_detail_view(request, submission_id):
    from admin_panel.page_models import FormSubmission
    submission = get_object_or_404(FormSubmission, pk=submission_id)
    
    if not submission.is_read:
        submission.is_read = True
        submission.save(update_fields=['is_read'])
        
    context = {
        'submission': submission,
        'active_tab': 'platform_submissions'
    }
    return render(request, 'admin_panel/platform/form_submission_detail.html', context)

@staff_member_required
def form_submission_delete_view(request, submission_id):
    from admin_panel.page_models import FormSubmission
    submission = get_object_or_404(FormSubmission, pk=submission_id)
    if request.method == 'POST':
        submission.delete()
        messages.success(request, "Submission deleted successfully.")
        return redirect('admin_panel:form_submissions')
        
    context = {
        'object_name': f"Submission from {submission.first_name} ({submission.email})",
        'cancel_url': 'admin_panel:form_submissions',
        'active_tab': 'platform_submissions'
    }
    return render(request, 'admin_panel/platform/generic_confirm_delete.html', context)