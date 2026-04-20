from django.db import models
from django.urls import reverse
from django.utils.text import slugify


class Category(models.Model):
    """Model for automotive parts categories."""

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Category"
        verbose_name_plural = "Categories"
        ordering = ['name']
        indexes = [
            models.Index(fields=['slug'], name='parts_category_slug_idx'),
            models.Index(fields=['name'], name='parts_category_name_idx'),
            models.Index(fields=['created_at'], name='parts_category_created_idx'),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('parts:parts_by_category', kwargs={'category': self.slug})


class Brand(models.Model):
    """Model for automotive parts brands."""

    name = models.CharField(max_length=100, unique=True)
    logo = models.ImageField(upload_to='parts/brands/', blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    website = models.URLField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Brand"
        verbose_name_plural = "Brands"
        ordering = ['name']
        indexes = [
            models.Index(fields=['name'], name='parts_brand_name_idx'),
            models.Index(fields=['is_active'], name='parts_brand_is_active_idx'),
            models.Index(fields=['is_active', 'name'], name='parts_brand_active_name_idx'),
            models.Index(fields=['created_at'], name='parts_brand_created_idx'),
        ]

    def __str__(self):
        return self.name
