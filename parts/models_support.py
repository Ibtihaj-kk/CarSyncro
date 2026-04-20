from django.contrib.auth import get_user_model
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

User = get_user_model()


class PartFieldConfiguration(models.Model):
    """
    Configuration for dynamic field requirements and visibility in the Part form.
    """

    field_name = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=100)
    is_required = models.BooleanField(default=False)
    is_visible = models.BooleanField(default=True)
    group_name = models.CharField(max_length=50, default='General')
    is_locked = models.BooleanField(default=False)

    class Meta:
        ordering = ['group_name', 'field_name']
        verbose_name = "Part Field Configuration"
        verbose_name_plural = "Part Field Configurations"

    def __str__(self):
        return f"{self.label} ({self.field_name})"


class Review(models.Model):
    """Model for part reviews and ratings."""

    part = models.ForeignKey(
        'parts.Part',
        on_delete=models.CASCADE,
        related_name='reviews'
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='part_reviews'
    )
    rating = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True, null=True)
    is_verified_purchase = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Review"
        verbose_name_plural = "Reviews"
        unique_together = ['part', 'user']
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.part.name} - {self.rating}/5 by {self.user.email}"


class BulkUploadLog(models.Model):
    """Model for tracking bulk upload operations."""

    STATUS_CHOICES = [
        ('queued', 'Queued'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('partial', 'Partially Completed'),
    ]

    PROCESSING_MODE_CHOICES = [
        ('sync', 'Synchronous'),
        ('async_celery', 'Async (Celery)'),
        ('async_db', 'Async (Database Queue)'),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='upload_logs'
    )
    file_name = models.CharField(max_length=255)
    file_size = models.PositiveIntegerField(help_text="File size in bytes")
    total_records = models.PositiveIntegerField(default=0)
    successful_records = models.PositiveIntegerField(default=0)
    failed_records = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='queued')
    processing_mode = models.CharField(max_length=20, choices=PROCESSING_MODE_CHOICES, default='async_celery')
    error_log = models.TextField(blank=True, null=True)
    success_message = models.TextField(blank=True, null=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        verbose_name = "Bulk Upload Log"
        verbose_name_plural = "Bulk Upload Logs"
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.file_name} - {self.status} ({self.uploaded_at})"

    @property
    def success_rate(self):
        if self.total_records > 0:
            return (self.successful_records / self.total_records) * 100
        return 0


class IntegrationSource(models.Model):
    """Model for external API integrations."""

    dealer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='integrations'
    )
    name = models.CharField(max_length=100)
    api_url = models.URLField()
    api_key = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    sync_frequency = models.PositiveIntegerField(
        default=60,
        help_text="Sync frequency in minutes"
    )
    last_sync = models.DateTimeField(blank=True, null=True)
    auth_type = models.CharField(
        max_length=20,
        choices=[
            ('api_key', 'API Key'),
            ('oauth', 'OAuth'),
            ('basic', 'Basic Auth'),
        ],
        default='api_key'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Integration Source"
        verbose_name_plural = "Integration Sources"
        unique_together = ['dealer', 'name']

    def __str__(self):
        return f"{self.name} - {self.dealer.email}"
