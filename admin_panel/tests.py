from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from business_partners.catalog_models import CatalogItem
from business_partners.models import BusinessPartner, BusinessPartnerRole
from parts.models import BulkUploadLog, Category
from users.models import User, UserRole


class VehicleBulkUploadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='admin@example.com',
            password='AdminPass123!',
            is_staff=True,
            role=UserRole.STAFF,
        )
        self.vendor = BusinessPartner.objects.create(
            name='Default Vendor',
            type='company',
            status='active',
            created_by=self.user,
        )
        BusinessPartnerRole.objects.create(
            business_partner=self.vendor,
            role_type='vendor',
        )
        self.client.force_login(self.user)

    def test_vehicle_bulk_upload_creates_catalog_item_with_optional_fields(self):
        csv_content = "\n".join([
            "Vehicle Type,Make,Model,Year,Trim,Engine,Primary Status,Procurement Type,Transmission Type,Group",
            ",Toyota,Corolla,2024,XLI,1.8L,New,External procurement,Automatic,Passenger Vehicles",
        ])
        upload_file = SimpleUploadedFile(
            "vehicle_catalog.csv",
            csv_content.encode("utf-8"),
            content_type="text/csv",
        )

        response = self.client.post(
            reverse("admin_panel:process_vehicle_bulk_upload"),
            data={
                "file": upload_file,
                "processing_mode": "sync",
            },
        )

        self.assertRedirects(response, reverse("admin_panel:vehicle_bulk_upload"))
        self.assertEqual(CatalogItem.objects.count(), 1)

        catalog_item = CatalogItem.objects.get()
        self.assertIsNone(catalog_item.category)
        self.assertIsNone(catalog_item.vehicle_type)
        self.assertEqual(catalog_item.make, "Toyota")
        self.assertEqual(catalog_item.model, "Corolla")
        self.assertEqual(catalog_item.year, 2024)
        self.assertEqual(catalog_item.attribute_options.get("primary_status"), "New")
        self.assertEqual(catalog_item.attribute_options.get("procurement_type"), "External procurement")
        self.assertEqual(catalog_item.attribute_options.get("transmission_type"), "Automatic")
        self.assertEqual(catalog_item.attribute_options.get("part_group"), "Passenger Vehicles")

        upload_log = BulkUploadLog.objects.get()
        self.assertEqual(upload_log.status, "completed")
        self.assertEqual(upload_log.successful_records, 1)
        self.assertEqual(upload_log.failed_records, 0)

    def test_vehicle_bulk_upload_template_contains_dynamic_columns(self):
        response = self.client.get(reverse("admin_panel:vehicle_bulk_upload_template"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Vehicle Type", content)
        self.assertIn("Primary Status", content)
        self.assertIn("Procurement Type", content)
        self.assertIn("Transmission Type", content)
        self.assertIn("Group", content)

    def test_vehicle_catalog_create_keeps_vehicle_type_separate_from_parts_categories(self):
        Category.objects.create(name="Brake Pads")

        response = self.client.post(
            reverse("admin_panel:vehicle_catalog_create"),
            data={
                "category": "SUV",
                "make": "Toyota",
                "model": "Land Cruiser",
                "year": "2024",
                "trim": "VX",
                "engine": "3.5L",
            },
        )

        self.assertRedirects(response, reverse("admin_panel:vehicle_catalog_management"))
        catalog_item = CatalogItem.objects.latest("id")
        self.assertEqual(catalog_item.vehicle_type, "SUV")
        self.assertIsNone(catalog_item.category)
        self.assertEqual(Category.objects.filter(name="SUV").count(), 0)
        self.assertEqual(Category.objects.filter(name="Brake Pads").count(), 1)

    def test_vehicle_catalog_create_allows_empty_vehicle_type(self):
        response = self.client.post(
            reverse("admin_panel:vehicle_catalog_create"),
            data={
                "category": "",
                "make": "Toyota",
                "model": "Camry",
                "year": "2024",
                "trim": "GLE",
                "engine": "2.5L",
            },
        )

        self.assertRedirects(response, reverse("admin_panel:vehicle_catalog_management"))
        catalog_item = CatalogItem.objects.latest("id")
        self.assertIsNone(catalog_item.vehicle_type)
        self.assertEqual(catalog_item.make, "Toyota")

        management_response = self.client.get(reverse("admin_panel:vehicle_catalog_management"))
        self.assertEqual(management_response.status_code, 200)
        self.assertContains(management_response, "Camry")

    def test_vehicle_catalog_management_hides_parts_catalog_rows(self):
        parts_category = Category.objects.create(name="Brake Pads")
        CatalogItem.objects.create(
            vendor=self.vendor,
            category=parts_category,
            vehicle_type=None,
            make="PartsMake",
            model="PartsModel",
            part_number="PART-001",
            description="Parts catalog item",
        )
        CatalogItem.objects.create(
            vendor=self.vendor,
            category=None,
            vehicle_type=None,
            make="Toyota",
            model="Camry",
            part_number="VEH-001",
            description="Vehicle catalog item",
        )

        response = self.client.get(reverse("admin_panel:vehicle_catalog_management"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Camry")
        self.assertNotContains(response, "PartsModel")
