from django import forms
from .page_models import Page, NavigationLocation, NavigationItem, Redirect, COMPONENT_REGISTRY

class PageForm(forms.ModelForm):
    class Meta:
        model = Page
        fields = [
            'title', 'full_path', 'parent', 'template_type', 'status',
            'meta_title', 'meta_description', 'canonical_url',
            'robots_index', 'robots_follow', 'sitemap_priority',
            'navigation_title', 'auto_redirect'
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'full_path': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'parent': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'template_type': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'status': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'meta_title': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'meta_description': forms.Textarea(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black', 'rows': 3}),
            'canonical_url': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'sitemap_priority': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'navigation_title': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'robots_index': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
            'robots_follow': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
            'auto_redirect': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
        }

class NavigationLocationForm(forms.ModelForm):
    class Meta:
        model = NavigationLocation
        fields = ['name', 'key', 'description', 'max_depth', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'key': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'description': forms.Textarea(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black', 'rows': 3}),
            'max_depth': forms.NumberInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
        }

class NavigationItemForm(forms.ModelForm):
    class Meta:
        model = NavigationItem
        fields = [
            'location', 'parent', 'title', 'link_type', 'page', 'external_url', 'anchor',
            'open_in_new_window', 'css_class', 'icon', 'order', 'is_active',
            'requires_authentication', 'show_when_authenticated_only'
        ]
        widgets = {
            'location': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'parent': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'title': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'link_type': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'page': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'external_url': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'anchor': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'css_class': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'icon': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'order': forms.NumberInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'open_in_new_window': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
            'requires_authentication': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
            'show_when_authenticated_only': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
        }

class RedirectForm(forms.ModelForm):
    class Meta:
        model = Redirect
        fields = ['old_path', 'new_path', 'redirect_type', 'is_internal', 'is_active', 'notes']
        widgets = {
            'old_path': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'new_path': forms.TextInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'redirect_type': forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}),
            'notes': forms.Textarea(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black', 'rows': 3}),
            'is_internal': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}),
        }

class RedirectImportForm(forms.Form):
    csv_file = forms.FileField(widget=forms.FileInput(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}))
    redirect_type = forms.ChoiceField(choices=Redirect.REDIRECT_TYPES, initial=301, widget=forms.Select(attrs={'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'}))
    overwrite = forms.BooleanField(required=False, help_text="Overwrite existing redirects", widget=forms.CheckboxInput(attrs={'class': 'w-4 h-4 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'}))

# Component Forms dynamically generated based on registry
def get_component_form_class(component_type):
    model_class = COMPONENT_REGISTRY.get(component_type)
    if not model_class:
        return None
        
    class ComponentForm(forms.ModelForm):
        class Meta:
            model = model_class
            exclude = ['page', 'component_type', 'created_at', 'modified_at', 'created_by', 'modified_by']
            
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            # Add Tailwind classes to all fields
            for field_name, field in self.fields.items():
                if isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs.update({'class': 'w-5 h-5 text-black bg-gray-100 border-gray-300 rounded focus:ring-black focus:ring-2'})
                elif isinstance(field.widget, (forms.TextInput, forms.NumberInput, forms.EmailInput, forms.URLInput)):
                    field.widget.attrs.update({'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'})
                elif isinstance(field.widget, forms.Select):
                    field.widget.attrs.update({'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black'})
                elif isinstance(field.widget, forms.Textarea):
                    field.widget.attrs.update({'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black', 'rows': 4})
                elif isinstance(field.widget, forms.ClearableFileInput) or isinstance(field.widget, forms.FileInput):
                    field.widget.attrs.update({'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-black focus:border-black bg-white'})
    
    return ComponentForm