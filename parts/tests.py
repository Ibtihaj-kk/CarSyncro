from django.test import TestCase
from django.urls import reverse

from admin_panel.module_refresh_service import _models_for_module
from admin_panel.models import ModuleRefreshOperation
from parts.models import City, Country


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
