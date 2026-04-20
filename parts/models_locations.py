from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


class Country(models.Model):
    """Model for countries."""

    code = models.CharField(max_length=2, unique=True, primary_key=True)
    name = models.CharField(max_length=100)
    name_ar = models.CharField(max_length=100, blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Country"
        verbose_name_plural = "Countries"
        ordering = ['name']

    def __str__(self):
        return self.name


class City(models.Model):
    """Model for cities across all countries."""

    country = models.ForeignKey(
        Country,
        on_delete=models.CASCADE,
        related_name='cities'
    )
    name = models.CharField(max_length=100)
    name_ar = models.CharField(max_length=100, blank=True, null=True)
    region = models.CharField(max_length=100, blank=True, null=True)
    region_ar = models.CharField(max_length=100, blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "City"
        verbose_name_plural = "Cities"
        unique_together = ['country', 'name']
        ordering = ['name']

    def __str__(self):
        return f"{self.name}, {self.country.name}"


class CityArea(models.Model):
    """Model for city areas/districts."""

    city = models.ForeignKey(
        City,
        on_delete=models.CASCADE,
        related_name='areas'
    )
    name = models.CharField(max_length=100)
    name_ar = models.CharField(max_length=100, blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "City Area"
        verbose_name_plural = "City Areas"
        unique_together = ['city', 'name']
        ordering = ['name']

    def __str__(self):
        return f"{self.name}, {self.city.name}"


class ShippingRate(models.Model):
    """Model for shipping rates based on location."""

    city = models.ForeignKey(
        City,
        on_delete=models.CASCADE,
        related_name='shipping_rates'
    )
    base_rate = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))]
    )
    per_kg_rate = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal('0.00')
    )
    free_shipping_threshold = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True
    )
    estimated_delivery_days = models.PositiveIntegerField(default=3)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Shipping Rate"
        verbose_name_plural = "Shipping Rates"
        unique_together = ['city']

    def __str__(self):
        try:
            from business_partners.utils import get_currency_for_country
            currency = get_currency_for_country(self.city.country.name)
        except ImportError:
            currency = "SAR"
        return f"{self.city.name} - {self.base_rate} {currency}"

    def calculate_shipping_cost(self, order_amount, total_weight=None):
        """Calculate shipping cost for given order."""
        if self.free_shipping_threshold and order_amount >= self.free_shipping_threshold:
            return Decimal('0.00')

        cost = self.base_rate
        if total_weight and self.per_kg_rate:
            cost += total_weight * self.per_kg_rate

        return cost
