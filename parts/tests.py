from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from admin_panel.module_refresh_service import _models_for_module
from admin_panel.models import ModuleRefreshOperation
from parts.models import City, Country, Order


class CountryCityAjaxTests(TestCase):
    def setUp(self):
        self.country = Country.objects.create(code="AE", name="United Arab Emirates", is_active=True)
        City.objects.create(country=self.country, name="Dubai", is_active=True)

    def test_get_cities_by_country_returns_active_cities(self):
        response = self.client.get(reverse("parts:get_cities_by_country"), {"country_code": "AE"})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(len(payload["cities"]), 1)
        self.assertEqual(payload["cities"][0]["name"], "Dubai")


class ModuleRefreshProtectionTests(TestCase):
    def test_parts_related_refresh_modules_do_not_include_country_city_reference_data(self):
        excluded_models = {"parts.Country", "parts.City", "parts.CityArea"}

        for module in (
            ModuleRefreshOperation.Module.PARTS,
            ModuleRefreshOperation.Module.INVENTORY,
            ModuleRefreshOperation.Module.ORDERS,
        ):
            model_names = {f"{model._meta.app_label}.{model.__name__}" for model in _models_for_module(module)}
            self.assertTrue(excluded_models.isdisjoint(model_names))


class OrderNumberGenerationTests(TestCase):
    def test_order_save_retries_on_order_number_collision(self):
        Order.objects.create(order_number='ORD0000001', total_price=Decimal('10.00'))

        with patch.object(Order, 'generate_order_number', side_effect=['ORD0000001', 'ORD0000002']):
            order = Order.objects.create(total_price=Decimal('20.00'))

        self.assertEqual(order.order_number, 'ORD0000002')
