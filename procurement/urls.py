from django.urls import path
from . import views
from . import buyer_views

app_name = 'procurement'

urlpatterns = [
    # --- BUYER (TENANT) VIEWS ---
    path('buyer/dashboard/', buyer_views.BuyerDashboardView.as_view(), name='buyer_dashboard'),
    path('buyer/requisitions/', buyer_views.PRListView.as_view(), name='buyer_pr_list'),
    path('buyer/requisitions/create/', buyer_views.PRCreateView.as_view(), name='buyer_pr_create'),
    path('buyer/requisitions/<int:pk>/', buyer_views.PRDetailView.as_view(), name='buyer_pr_detail'),
    path('buyer/requisitions/<int:pk>/approve/', buyer_views.PRApprovalView.as_view(), name='buyer_pr_approve'),
    path('buyer/rfqs/', buyer_views.RFQListView.as_view(), name='buyer_rfq_list'),
    path('buyer/rfqs/create/', buyer_views.RFQCreateView.as_view(), name='buyer_rfq_create'),
    path('buyer/rfqs/<int:pk>/', buyer_views.RFQDetailView.as_view(), name='buyer_rfq_detail'),
    path('buyer/rfqs/<int:pk>/edit/', buyer_views.RFQUpdateView.as_view(), name='buyer_rfq_update'),
    path('buyer/quotations/<int:pk>/award/', buyer_views.AwardPOView.as_view(), name='buyer_award_po'),
    
    path('buyer/orders/', buyer_views.BuyerPOListView.as_view(), name='buyer_po_list'),
    path('buyer/orders/<int:pk>/', buyer_views.BuyerPODetailView.as_view(), name='buyer_po_detail'),
    path('buyer/orders/<int:po_id>/receive/', buyer_views.GRNCreateView.as_view(), name='buyer_grn_create'),
    
    path('buyer/vendors/', buyer_views.ManualVendorListView.as_view(), name='buyer_vendor_list'),
    path('buyer/vendors/create/', buyer_views.ManualVendorCreateView.as_view(), name='buyer_vendor_create'),
    path('buyer/invoices/', buyer_views.BuyerInvoiceListView.as_view(), name='buyer_invoice_list'),
    path('buyer/invoices/<int:pk>/', buyer_views.BuyerInvoiceDetailView.as_view(), name='buyer_invoice_detail'),
    path('buyer/invoices/<int:pk>/action/', buyer_views.BuyerInvoiceActionView.as_view(), name='buyer_invoice_action'),
    path('buyer/ledger/', buyer_views.BuyerProcurementLedgerView.as_view(), name='buyer_ledger'),

    # --- VENDOR (SELLER) VIEWS ---
    path('vendor/dashboard/', views.VendorProcurementDashboardView.as_view(), name='vendor_dashboard'),
    path('vendor/rfqs/', views.VendorRFQListView.as_view(), name='vendor_rfq_list'),
    path('vendor/rfqs/<int:pk>/', views.VendorRFQDetailView.as_view(), name='vendor_rfq_detail'),
    path('vendor/rfqs/<int:rfq_id>/quote/', views.VendorQuotationCreateView.as_view(), name='vendor_quote_create'),
    
    # Manual Quotations
    path('vendor/quotations/', views.VendorQuotationListView.as_view(), name='vendor_quotation_list'),
    path('vendor/quotations/create/', views.VendorManualQuotationCreateView.as_view(), name='vendor_manual_quote_create'),
    path('vendor/quotations/<int:pk>/', views.VendorQuotationDetailView.as_view(), name='vendor_quotation_detail'),
    path('vendor/quotations/<int:pk>/update/', views.VendorManualQuotationUpdateView.as_view(), name='vendor_quotation_update'),
    path('vendor/quotations/<int:pk>/delete/', views.VendorManualQuotationDeleteView.as_view(), name='vendor_quotation_delete'),
    
    path('vendor/orders/', views.VendorPOListView.as_view(), name='vendor_po_list'),
    path('vendor/orders/<int:pk>/', views.VendorPODetailView.as_view(), name='vendor_po_detail'),
    path('vendor/orders/<int:pk>/acknowledge/', views.VendorPOAcknowledgeView.as_view(), name='vendor_po_acknowledge'),
    path('vendor/orders/<int:po_id>/invoice/', views.VendorInvoiceCreateView.as_view(), name='vendor_invoice_create'),
    path('vendor/invoices/', views.VendorInvoiceListView.as_view(), name='vendor_invoice_list'),

    # Manual Purchase Orders
    path('vendor/manual-orders/', views.VendorManualPurchaseListView.as_view(), name='vendor_manual_purchase_list'),
    path('vendor/manual-orders/create/', views.VendorManualPurchaseCreateView.as_view(), name='vendor_manual_purchase_create'),
    path('vendor/manual-orders/<int:pk>/', views.VendorManualPurchaseDetailView.as_view(), name='vendor_manual_purchase_detail'),
    path('vendor/manual-orders/<int:pk>/update/', views.VendorManualPurchaseUpdateView.as_view(), name='vendor_manual_purchase_update'),
    path('vendor/manual-orders/<int:pk>/delete/', views.VendorManualPurchaseDeleteView.as_view(), name='vendor_manual_purchase_delete'),
    path('vendor/manual-orders/<int:pk>/payment/', views.VendorManualPurchaseUpdatePaymentView.as_view(), name='vendor_manual_purchase_payment'),
    
    # Vendor as Buyer (Procurement from Platform)
    path('vendor/buyer-orders/', views.VendorBuyerOrderListView.as_view(), name='vendor_buyer_orders'),
    path('vendor/buyer-orders/<int:pk>/', views.VendorBuyerOrderDetailView.as_view(), name='vendor_buyer_order_detail'),
]
