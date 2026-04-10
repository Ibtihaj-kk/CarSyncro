from django.test import TestCase
from django.contrib.auth import get_user_model
from parts.models import Order, OrderItem, Part, Category, Brand
from business_partners.models import BusinessPartner, BusinessPartnerRole, VendorProfile
from finance.models import Transaction
from finance.services import FinanceService
from admin_panel.payment_models import CommissionRule
from decimal import Decimal
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from datetime import timedelta

User = get_user_model()

class TransactionMetadataTest(TestCase):
    def setUp(self):
        # Create Admin
        self.admin = User.objects.create_superuser(email='admin_test@test.com', password='password')
        
        # Create Vendor
        self.vendor_user = User.objects.create_user(email='vendor_test@test.com', password='password')
        self.vendor = BusinessPartner.objects.create(name='Test Vendor', bp_number='BP-TEST-001')
        self.vendor.user = self.vendor_user
        self.vendor.status = 'active'
        self.vendor.save()
        BusinessPartnerRole.objects.get_or_create(business_partner=self.vendor, role_type='vendor')
        self.vendor_profile = VendorProfile.objects.create(user=self.vendor_user, business_partner=self.vendor)
        
        # Create Category and Brand
        self.category = Category.objects.create(name='Test Category')
        self.brand = Brand.objects.create(name='Test Brand')

        # Create Part
        self.part = Part.objects.create(
            name='Test Part', 
            material_description='Test Part Description',
            category=self.category,
            brand=self.brand,
            vendor=self.vendor, 
            standard_price=Decimal('100.00'),
            sku='TEST-SKU-123',
            quantity=10
        )
        
        # Create Commission Rule (10%)
        self.rule = CommissionRule.objects.create(
            name='Global 10%',
            commission_type='percentage',
            commission_rate=Decimal('10.00'),
            is_active=True,
            applies_to_all_vendors=True,
            effective_from=timezone.now().date() - timedelta(days=1)
        )

        # Create Order
        self.order = Order.objects.create(
            order_number='ORD-TEST-META',
            total_price=Decimal('115.00'), # 100 + 15 tax
            tax_amount=Decimal('15.00'),
            payment_method='credit_card',
            status='pending',
            payment_status='pending'
        )
        self.order_item = OrderItem.objects.create(
            order=self.order,
            part=self.part,
            quantity=1,
            price=Decimal('100.00'),
            tax_amount=Decimal('15.00')
        )
        self.order.reserve_inventory()

    def test_transaction_metadata_includes_tax(self):
        # Deliver order to trigger finance
        self.order.status = 'delivered'
        self.order.save()
        
        # Trigger settlement (usually handled by signal, but explicit call for test robustness)
        FinanceService.trigger_delivery_settlement(self.order)
        
        item_ct = ContentType.objects.get_for_model(self.order_item)
        
        # Check PAYMENT transaction
        payment_tx = Transaction.objects.filter(
            reference_content_type=item_ct,
            reference_id=self.order_item.id,
            transaction_type='PAYMENT'
        ).first()
        
        self.assertIsNotNone(payment_tx, "Payment transaction should exist")
        self.assertIn('tax', payment_tx.metadata, "Payment metadata should contain 'tax'")
        self.assertEqual(payment_tx.metadata['tax'], '15.00', "Payment metadata tax should be 15.00")
        
        # Check COMMISSION transaction
        commission_tx = Transaction.objects.filter(
            reference_content_type=item_ct,
            reference_id=self.order_item.id,
            transaction_type='COMMISSION'
        ).first()
        
        self.assertIsNotNone(commission_tx, "Commission transaction should exist")
        self.assertIn('tax', commission_tx.metadata, "Commission metadata should contain 'tax'")
        self.assertEqual(commission_tx.metadata['tax'], '15.00', "Commission metadata tax should be 15.00")
