
from django.urls import path
from . import views

app_name = 'returns'

urlpatterns = [
    # Customer Views
    path('my-returns/', views.my_returns, name='my_returns'),
    path('create/', views.create_return_select_order, name='select_order'),
    path('create/<int:order_id>/', views.create_return_request, name='create_request'),
    path('detail/<str:rma_number>/', views.return_request_detail, name='return_detail'),
    
    # Vendor Views
    path('vendor/manage/', views.vendor_return_list, name='vendor_list'),
    path('vendor/manage/<str:rma_number>/', views.vendor_return_manage, name='vendor_manage'),
    
    # Vendor as Buyer Views
    path('vendor/my-returns/', views.vendor_my_returns, name='vendor_my_returns'),
    path('vendor/create/', views.vendor_create_return_select_order, name='vendor_select_order'),
    path('vendor/create/<int:order_id>/', views.vendor_create_return_request, name='vendor_create_request'),
    path('vendor/detail/<str:rma_number>/', views.vendor_return_request_detail, name='vendor_return_detail'),
]
