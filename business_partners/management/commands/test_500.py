import traceback
from django.core.management.base import BaseCommand
from parts.models import Order
from business_partners.models import BusinessPartner
from django.test import RequestFactory
from business_partners.vendor_order_views import vendor_update_order_status
from django.contrib.auth import get_user_model

class Command(BaseCommand):
    def handle(self, *args, **kwargs):
        User = get_user_model()
        try:
            # Find an order to test with, id 15 or another one
            order = Order.objects.get(id=15)
            print(f"Testing with Order: {order.order_number}")
            
            # Find vendor user
            # order item vendor
            vendor_partner = order.items.first().part.vendor
            user = vendor_partner.user if vendor_partner.user else User.objects.first()
            
            print(f"Testing with User: {user.email}")
            
            # Setup request
            factory = RequestFactory()
            request = factory.post('/fake-url/', {
                'status': 'delivered',
                'payment_collected': 'true',
            }, HTTP_HX_REQUEST='true')
            request.user = user
            
            response = vendor_update_order_status(request, order.id)
            print(f"Response status: {response.status_code}")
            if response.status_code == 500:
                print(response.content.decode())
            
        except Exception as e:
            traceback.print_exc()
