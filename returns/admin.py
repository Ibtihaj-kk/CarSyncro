
from django.contrib import admin
from .models import ReturnRequest, ReturnItem, ReturnLog
from .services import ReturnService

class ReturnItemInline(admin.TabularInline):
    model = ReturnItem
    extra = 0
    readonly_fields = ('refund_amount', 'created_at')

class ReturnLogInline(admin.TabularInline):
    model = ReturnLog
    extra = 0
    readonly_fields = ('timestamp', 'user', 'action', 'notes')
    can_delete = False

@admin.register(ReturnRequest)
class ReturnRequestAdmin(admin.ModelAdmin):
    list_display = ('rma_number', 'status', 'requested_by', 'vendor', 'total_refund_amount', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('rma_number', 'reason', 'requested_by__email')
    inlines = [ReturnItemInline, ReturnLogInline]
    
    actions = ['mark_received', 'mark_inspected', 'complete_return']

    def mark_received(self, request, queryset):
        queryset.update(status='received')
    mark_received.short_description = "Mark selected returns as Received"

    def mark_inspected(self, request, queryset):
        # This is a bulk action, so we can't capture inspection details per item easily here.
        # Just update status.
        queryset.update(status='inspected')
    mark_inspected.short_description = "Mark selected returns as Inspected"

    def complete_return(self, request, queryset):
        for rma in queryset:
            try:
                ReturnService.complete_return(request.user, rma)
            except Exception as e:
                self.message_user(request, f"Error completing RMA {rma.rma_number}: {str(e)}", level='error')
    complete_return.short_description = "Complete Return (Restock & Refund)"

@admin.register(ReturnItem)
class ReturnItemAdmin(admin.ModelAdmin):
    list_display = ('return_request', 'condition', 'resolution', 'is_restockable', 'quantity')
    list_filter = ('condition', 'resolution', 'is_restockable')
