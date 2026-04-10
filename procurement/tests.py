from django.test import TestCase
from django.contrib.auth import get_user_model
from business_partners.models import BusinessPartner
from procurement.models import RFQ, PurchaseOrder, VendorQuotation
from core.email_service.models import EmailQueue
from datetime import date

User = get_user_model()

class NotificationSignalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='vendor@example.com',
            password='password123'
        )
        self.vendor = BusinessPartner.objects.create(
            name='Test Vendor',
            bp_number='BP001',
            user=self.user,
            status='active'
        )
        self.buyer_user = User.objects.create_user(
            email='buyer@example.com',
            password='password123'
        )
        self.buyer = BusinessPartner.objects.create(
            name='Test Buyer',
            bp_number='BP002',
            user=self.buyer_user,
            status='active'
        )

    def test_rfq_invitation_email(self):
        # Create RFQ
        rfq = RFQ.objects.create(
            rfq_number='RFQ001',
            title='Test RFQ',
            closing_date=date.today(),
            status='draft',
            buyer=self.buyer
        )
        
        # Add vendor
        rfq.invited_vendors.add(self.vendor)
        
        # Publish RFQ
        rfq.status = 'published'
        rfq.save()
        
        # Check email queue
        email = EmailQueue.objects.filter(email_type='rfq_invitation').first()
        self.assertIsNotNone(email)
        self.assertEqual(email.to_email, 'vendor@example.com')
        self.assertIn('RFQ001', email.subject)

    def test_rfq_invitation_m2m_add(self):
        # Create RFQ as published
        rfq = RFQ.objects.create(
            rfq_number='RFQ002',
            title='Test RFQ 2',
            closing_date=date.today(),
            status='published',
            buyer=self.buyer
        )
        
        # Add vendor after publish
        rfq.invited_vendors.add(self.vendor)
        
        # Check email queue
        email = EmailQueue.objects.filter(email_type='rfq_invitation', subject__contains='RFQ002').first()
        self.assertIsNotNone(email)
        self.assertEqual(email.to_email, 'vendor@example.com')

    def test_po_issued_email(self):
        # Create RFQ and Quote
        rfq = RFQ.objects.create(
            rfq_number='RFQ003',
            title='Test RFQ 3',
            closing_date=date.today(),
            status='awarded',
            buyer=self.buyer
        )
        
        quote = VendorQuotation.objects.create(
            rfq=rfq,
            vendor=self.vendor,
            quotation_reference='Q001',
            valid_until=date.today(),
            total_amount=100.00,
            status='accepted'
        )
        
        # Create PO
        po = PurchaseOrder.objects.create(
            po_number='PO001',
            quotation=quote,
            vendor=self.vendor,
            total_amount=100.00,
            status='draft',
            buyer=self.buyer
        )
        
        # Issue PO
        po.status = 'issued'
        po.save()
        
        # Check email queue
        email = EmailQueue.objects.filter(email_type='po_issued').first()
        self.assertIsNotNone(email)
        self.assertEqual(email.to_email, 'vendor@example.com')
        self.assertIn('PO001', email.subject)
