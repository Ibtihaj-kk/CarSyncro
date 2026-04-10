from unittest.mock import patch
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.contrib.contenttypes.models import ContentType

from business_partners import vendor_views
from business_partners.models import BusinessPartner, BusinessPartnerRole, ContactInfo, VendorProfile
from finance.models import Transaction, Wallet
from finance.services import FinanceService
from parts.models import Brand, Category, Order, OrderItem, Part
from users.models import User


class VendorRegistrationEmailTriggerTests(TestCase):
    def _build_payload(self, **overrides):
        payload = {
            'business_email': 'vendor@example.com',
            'business_name': 'Vendor Example LLC',
            'address': '123 Test Street',
            'city': 'Dubai',
            'country': 'AE',
            'phone_type': 'mobile',
            'business_phone': '+971 501234567',
            'commercial_register_no': 'CR123456',
            'tax_id_no': 'TAX123456',
            'password': 'VendorPass123!',
            'confirm_password': 'VendorPass123!',
            'currency': 'AED',
            'subscription_plan': 'starter',
            'selected_services': '["standard"]',
            'commercial_register_file': SimpleUploadedFile('cr.pdf', b'cr-file', content_type='application/pdf'),
            'tax_certificate_file': SimpleUploadedFile('tax.pdf', b'tax-file', content_type='application/pdf'),
        }
        payload.update(overrides)
        return payload

    def test_vendor_registration_triggers_verification_email(self):
        url = reverse('business_partners:vendor_registration_submit_htmx')
        payload = self._build_payload()

        with patch('users.utils.send_verification_email', return_value=True) as mocked_send:
            response = self.client.post(url, data=payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Registration successful.')
        self.assertTrue(User.objects.filter(email='vendor@example.com').exists())

        user = User.objects.get(email='vendor@example.com')
        self.assertIsNotNone(user.email_verification_token)
        self.assertIsNotNone(user.email_verification_sent_at)
        self.assertTrue(BusinessPartner.objects.filter(user=user).exists())
        self.assertTrue(VendorProfile.objects.filter(user=user).exists())
        mocked_send.assert_called_once_with(user)

    def test_vendor_registration_reuses_orphaned_business_partner(self):
        orphan_partner = BusinessPartner.objects.create(
            name='Vendor Example LLC',
            type='company',
            status='pending',
            legal_identifier='TAX123456',
            slug='vendor-example-legacy',
        )
        BusinessPartnerRole.objects.create(business_partner=orphan_partner, role_type='vendor')
        ContactInfo.objects.create(
            business_partner=orphan_partner,
            contact_type='email',
            value='vendor@example.com',
            is_primary=True,
        )
        VendorProfile.objects.create(
            business_partner=orphan_partner,
            user=None,
            tax_id='TAX123456',
            preferred_currency='USD',
        )

        url = reverse('business_partners:vendor_registration_submit_htmx')
        payload = self._build_payload()

        with patch('users.utils.send_verification_email', return_value=True):
            response = self.client.post(url, data=payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Registration successful.')
        user = User.objects.get(email='vendor@example.com')
        orphan_partner.refresh_from_db()

        self.assertEqual(orphan_partner.user, user)
        self.assertEqual(BusinessPartner.objects.filter(legal_identifier='TAX123456').count(), 1)
        self.assertTrue(VendorProfile.objects.filter(business_partner=orphan_partner, user=user).exists())


class PendingVendorAccessRestrictionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='pendingvendor@example.com',
            password='VendorPass123!',
            first_name='Pending',
            last_name='Vendor',
        )
        self.business_partner = BusinessPartner.objects.create(
            name='Pending Vendor LLC',
            type='company',
            status='pending',
            user=self.user,
            created_by=self.user,
        )
        BusinessPartnerRole.objects.create(
            business_partner=self.business_partner,
            role_type='vendor',
        )
        VendorProfile.objects.create(
            business_partner=self.business_partner,
            user=self.user,
            tax_id='PENDING123',
            is_approved=False,
            preferred_currency='AED',
        )
        self.client.force_login(self.user)

    def test_pending_vendor_cannot_access_inventory_page(self):
        response = self.client.get(reverse('business_partners:vendor_inventory_list'))
        self.assertRedirects(response, reverse('business_partners:vendor_registration_status'))

    def test_pending_vendor_can_access_settings_page(self):
        response = self.client.get(reverse('business_partners:vendor_settings'))
        self.assertEqual(response.status_code, 200)


class VendorFinanceGroupingTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.admin = User.objects.create_superuser(
            email='admin@example.com',
            password='AdminPass123!',
        )
        self.user = User.objects.create_user(
            email='vendorfinance@example.com',
            password='VendorPass123!',
            first_name='Finance',
            last_name='Vendor',
        )
        self.business_partner = BusinessPartner.objects.create(
            name='Finance Vendor LLC',
            type='company',
            status='active',
            user=self.user,
            created_by=self.admin,
        )
        BusinessPartnerRole.objects.create(
            business_partner=self.business_partner,
            role_type='vendor',
        )
        VendorProfile.objects.create(
            business_partner=self.business_partner,
            user=self.user,
            tax_id='FIN123',
            is_approved=True,
            preferred_currency='USD',
            two_factor_enabled=False,
        )
        self.category = Category.objects.create(name='Filters')
        self.brand = Brand.objects.create(name='Toyota')
        self.part_one = Part.objects.create(
            material_description='Oil Filter',
            category=self.category,
            brand=self.brand,
            vendor=self.business_partner,
            name='Oil Filter',
            price=Decimal('100.00'),
            standard_price=Decimal('100.00'),
            sku='OF-001',
            quantity=10,
        )
        self.part_two = Part.objects.create(
            material_description='Air Filter',
            category=self.category,
            brand=self.brand,
            vendor=self.business_partner,
            name='Air Filter',
            price=Decimal('50.00'),
            standard_price=Decimal('50.00'),
            sku='AF-001',
            quantity=10,
        )
        self.client.force_login(self.user)

    def _call_unwrapped_view(self, view_func, request, *args, **kwargs):
        base_view = view_func
        while hasattr(base_view, '__wrapped__'):
            base_view = base_view.__wrapped__
        return base_view(request, *args, **kwargs)

    def test_vendor_finance_dashboard_groups_multi_item_manual_sale_into_single_order_row(self):
        order = Order.objects.create(
            order_number='ORD-MANUAL-0001',
            total_price=Decimal('172.50'),
            tax_amount=Decimal('22.50'),
            payment_method='cash_on_delivery',
            payment_status='completed',
            status='confirmed',
            is_manual_sale=True,
        )
        OrderItem.objects.create(
            order=order,
            part=self.part_one,
            quantity=1,
            price=Decimal('100.00'),
            tax_amount=Decimal('15.00'),
        )
        OrderItem.objects.create(
            order=order,
            part=self.part_two,
            quantity=1,
            price=Decimal('50.00'),
            tax_amount=Decimal('7.50'),
        )
        FinanceService.record_order_payment(order, payment_method='cod')

        session = self.client.session
        session['2fa_verified'] = True
        session.save()

        request = self.factory.get(reverse('business_partners:vendor_finance_dashboard'))
        request.user = self.user
        response = self._call_unwrapped_view(vendor_views.vendor_finance_dashboard, request)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertEqual(content.count('ORD-MANUAL-0001'), 1)

    def test_vendor_transaction_detail_does_not_crash_when_order_link_is_missing(self):
        wallet = FinanceService.get_or_create_wallet(self.business_partner)
        transaction = Transaction.objects.create(
            destination_wallet=wallet,
            amount_base=Decimal('100.00'),
            amount_display=Decimal('100.00'),
            exchange_rate=Decimal('1.000000'),
            currency='USD',
            transaction_type='PAYMENT',
            reference_content_type=ContentType.objects.get_for_model(OrderItem),
            reference_id=999999,
            metadata={
                'order_id': '',
                'order_number': 'ORD-MISSING-LINK',
            },
        )

        session = self.client.session
        session['2fa_verified'] = True
        session.save()

        request = self.factory.get(reverse('finance:vendor_transaction_detail', args=[transaction.id]))
        request.user = self.user
        rendered = render_to_string(
            'user/finance/vendor/transaction_detail.html',
            {
                'transaction': transaction,
                'wallet': wallet,
                'vendor': self.business_partner,
                'consolidated_data': {
                    'order_number': 'ORD-MISSING-LINK',
                    'order_amount': Decimal('100.00'),
                    'tax': Decimal('0.00'),
                    'commission': Decimal('0.00'),
                    'amount_settled': Decimal('100.00'),
                    'is_settlement': True,
                },
                'linked_order_id': None,
            },
            request=request,
        )

        self.assertIn('ORD-MISSING-LINK', rendered)
