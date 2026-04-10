
from django import forms
from .models import ReturnRequest, ReturnItem

class ReturnRequestForm(forms.ModelForm):
    class Meta:
        model = ReturnRequest
        fields = ['reason']
        widgets = {
            'reason': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Please describe why you are returning items...'}),
        }

class ReturnItemForm(forms.ModelForm):
    class Meta:
        model = ReturnItem
        fields = ['condition', 'resolution', 'quantity']

ReturnItemFormSet = forms.formset_factory(ReturnItemForm, extra=0)
