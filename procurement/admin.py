from django.contrib import admin
from .models import (
    PurchaseRequisition, PurchaseRequisitionItem,
    RFQ, VendorQuotation, QuotationItem,
    PurchaseOrder, PurchaseOrderItem,
    GoodsReceipt, GoodsReceiptItem,
    VendorInvoice
)

class PurchaseRequisitionItemInline(admin.TabularInline):
    model = PurchaseRequisitionItem
    extra = 1

@admin.register(PurchaseRequisition)
class PurchaseRequisitionAdmin(admin.ModelAdmin):
    list_display = ('pr_number', 'buyer', 'requested_by', 'required_date', 'status', 'priority')
    list_filter = ('buyer', 'status', 'priority', 'department')
    search_fields = ('pr_number', 'buyer__name', 'requested_by__email')
    inlines = [PurchaseRequisitionItemInline]

class QuotationItemInline(admin.TabularInline):
    model = QuotationItem
    extra = 0

@admin.register(VendorQuotation)
class VendorQuotationAdmin(admin.ModelAdmin):
    list_display = ('quotation_reference', 'vendor', 'rfq', 'total_amount', 'status')
    list_filter = ('status', 'vendor')
    inlines = [QuotationItemInline]

@admin.register(RFQ)
class RFQAdmin(admin.ModelAdmin):
    list_display = ('rfq_number', 'title', 'closing_date', 'status')
    filter_horizontal = ('invited_vendors',)

class PurchaseOrderItemInline(admin.TabularInline):
    model = PurchaseOrderItem
    extra = 0

@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = ('po_number', 'buyer', 'vendor', 'total_amount', 'status', 'created_at')
    list_filter = ('buyer', 'status', 'vendor')
    inlines = [PurchaseOrderItemInline]
    actions = ['generate_grn']

    def generate_grn(self, request, queryset):
        # Placeholder action
        self.message_user(request, "GRN Generation logic would go here.")
    generate_grn.short_description = "Generate Goods Receipt"

class GoodsReceiptItemInline(admin.TabularInline):
    model = GoodsReceiptItem
    extra = 0

@admin.register(GoodsReceipt)
class GoodsReceiptAdmin(admin.ModelAdmin):
    list_display = ('grn_number', 'po', 'received_date')
    inlines = [GoodsReceiptItemInline]

@admin.register(VendorInvoice)
class VendorInvoiceAdmin(admin.ModelAdmin):
    list_display = ('invoice_number', 'po', 'total_amount', 'status', 'due_date')
    list_filter = ('status',)
