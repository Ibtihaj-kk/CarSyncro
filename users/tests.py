from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from business_partners.catalog_models import CatalogItem
from business_partners.models import BusinessPartner
from parts.models import City, Country
from users.forms import UserSellCarForm
from users.models import User
from parts.models import Brand as MasterBrand
from vehicles.models import Brand, FuelType, TransmissionType, VehicleCategory


class RegistrationPhoneCountryCodeTests(TestCase):
    def setUp(self):
        self.country = Country.objects.create(code="AE", name="United Arab Emirates", is_active=True)
        self.city = City.objects.create(country=self.country, name="Dubai", is_active=True)

    def test_registration_combines_country_code_with_phone_number(self):
        response = self.client.post(
            reverse("users:register_page"),
            data={
                "email": "customer@example.com",
                "password": "CustomerPass123!",
                "confirm_password": "CustomerPass123!",
                "first_name": "John",
                "last_name": "Doe",
                "address": "123 Test Street",
                "country": "AE",
                "city_id": str(self.city.id),
                "postal_code": "00000",
                "phone_country_code": "+971",
                "phone": "555 000 0000",
                "terms_accepted": "on",
                "role": "client",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        user = User.objects.get(email="customer@example.com")
        self.assertEqual(user.phone_number, "+971 555 000 0000")


class SellMyCarCatalogDependencyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="seller@example.com",
            password="SellerPass123!",
            first_name="Seller",
            last_name="User",
        )
        self.vendor = BusinessPartner.objects.create(
            name="Vehicle Catalog Vendor",
            type="organization",
            status="active",
            user=self.user,
            created_by=self.user,
        )
        CatalogItem.objects.create(
            vendor=self.vendor,
            category=None,
            vehicle_type="Sedan",
            make="Toyota",
            model="Corolla",
            year=2024,
            trim="XLI",
            engine="1.8L",
            part_number="TOY-COR-2024",
            description="Toyota Corolla catalog item",
            attribute_options={
                "vehicle_category": "Passenger Vehicles",
                "doors": "4",
                "fuel_type": "Petrol",
                "transmission_type": "Automatic",
                "drivetrain_td": "FWD",
            },
        )
        CatalogItem.objects.create(
            vendor=self.vendor,
            category=None,
            vehicle_type="Sedan",
            make="Honda",
            model="Civic",
            year=2023,
            trim="EX",
            engine="2.0L",
            part_number="HON-CIV-2023",
            description="Honda Civic catalog item",
            attribute_options={
                "vehicle_category": "Passenger Vehicles",
                "doors": "4",
                "fuel_type": "Petrol",
                "transmission_type": "Automatic",
                "drivetrain_td": "FWD",
            },
        )
        Brand.objects.create(name="Old Brand", is_active=False)
        MasterBrand.objects.create(name="Legacy Make", is_active=False)
        self.client.force_login(self.user)

    def test_sell_my_car_form_exposes_make_specific_catalog_options(self):
        response = self.client.get(reverse("users:sell-my-car-create"))

        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        toyota_brand = Brand.objects.get(name="Toyota")
        honda_brand = Brand.objects.get(name="Honda")

        toyota_models = form.catalog_model_options_by_make_id[str(toyota_brand.id)]
        honda_models = form.catalog_model_options_by_make_id[str(honda_brand.id)]

        self.assertEqual(toyota_models, [{"id": str(form.fields["model"].queryset.get(name="Corolla").id), "name": "Corolla"}])
        self.assertEqual(honda_models, [{"id": str(form.fields["model"].queryset.get(name="Civic").id), "name": "Civic"}])

        toyota_model_id = toyota_models[0]["id"]
        toyota_details = form.catalog_model_details_by_make_id[str(toyota_brand.id)][toyota_model_id]
        self.assertEqual(toyota_details["years"], ["2024"])
        self.assertEqual(toyota_details["trims"], ["XLI"])
        self.assertEqual(toyota_details["engines"], ["1.8L"])
        self.assertEqual([choice[0] for choice in form.fields["condition"].choices], ["", "Sedan"])
        self.assertEqual(list(form.fields["body_type"].queryset.values_list("name", flat=True)), ["Passenger Vehicles"])
        self.assertEqual([choice[0] for choice in form.fields["doors"].choices], ["", "4"])
        self.assertEqual(list(form.fields["fuel_type"].queryset.values_list("name", flat=True)), ["Petrol"])
        self.assertEqual(list(form.fields["transmission"].queryset.values_list("name", flat=True)), ["Automatic"])
        self.assertEqual(form.fields["drivetrain"].choices, [("", "Select Drivetrain"), ("fwd", "Front-Wheel Drive")])
        self.assertEqual(list(form.fields["make"].queryset.values_list("name", flat=True)), ["Honda", "Toyota"])

        self.assertTrue(FuelType.objects.filter(name="Petrol", is_active=True).exists())
        self.assertTrue(TransmissionType.objects.filter(name="Automatic", is_active=True).exists())
        self.assertTrue(VehicleCategory.objects.filter(name="Passenger Vehicles", is_active=True).exists())

    def test_sell_my_car_form_accepts_vehicle_type_case_insensitively(self):
        CatalogItem.objects.create(
            vendor=self.vendor,
            category=None,
            vehicle_type="sedan",
            make="Toyota",
            model="Corolla",
            year=2024,
            trim="XLI",
            engine="1.8L",
            part_number="TOY-COR-2024-LOWER",
            description="Toyota Corolla lowercase vehicle type catalog item",
            attribute_options={
                "vehicle_category": "Passenger Vehicles",
                "doors": "4",
                "fuel_type": "Petrol",
                "transmission_type": "Automatic",
                "drivetrain_td": "FWD",
            },
        )
        initial_form = UserSellCarForm()
        toyota_brand = Brand.objects.get(name="Toyota")
        corolla_model = initial_form.fields["model"].queryset.get(name="Corolla")
        fuel_type = initial_form.fields["fuel_type"].queryset.get(name="Petrol")
        transmission_type = initial_form.fields["transmission"].queryset.get(name="Automatic")
        form = UserSellCarForm(
            data={
                "title": "2024 Toyota Corolla XLI",
                "make": str(toyota_brand.id),
                "model": str(corolla_model.id),
                "trim": "XLI",
                "year": "2024",
                "condition": "sedan",
                "body_type": str(initial_form.fields["body_type"].queryset.get(name="Passenger Vehicles").id),
                "doors": "4",
                "exterior_color": "White",
                "interior_color": "Black",
                "kilometers": "1500",
                "fuel_type": str(fuel_type.id),
                "transmission": str(transmission_type.id),
                "engine_type": "1.8L",
                "drivetrain": "fwd",
                "price": "95000",
                "location_city": "Dubai",
                "location_country": "AE",
                "description": "Single owner vehicle in excellent condition.",
                "status": "draft",
            }
        )

        self.assertEqual(list(form.fields["condition"].choices), [("", "Select Vehicle Type"), ("Sedan", "Sedan")])
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["condition"], "Sedan")


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="reset@example.com",
            password="ResetPass123!",
            first_name="Reset",
            last_name="User",
            is_active=True,
        )

    def test_password_reset_request_sends_email(self):
        response = self.client.post(
            reverse("password_reset"),
            data={"email": self.user.email},
        )

        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertEqual(mail.outbox[0].subject, "Reset your CarSyncro password")
        self.assertIn("/accounts/reset/", mail.outbox[0].body)
