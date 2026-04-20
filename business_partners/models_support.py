from django.conf import settings
from django.db import models


class BusinessPartnerRole(models.Model):
    """Business Partner Role mapping."""

    ROLE_TYPES = [
        ('customer', 'Customer'),
        ('vendor', 'Vendor'),
        ('prospect', 'Prospect'),
    ]

    business_partner = models.ForeignKey(
        'business_partners.BusinessPartner',
        on_delete=models.CASCADE,
        related_name='roles'
    )
    role_type = models.CharField(max_length=20, choices=ROLE_TYPES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['business_partner', 'role_type']
        verbose_name = 'Business Partner Role'
        verbose_name_plural = 'Business Partner Roles'

    def __str__(self):
        return f"{self.business_partner.name} - {self.get_role_type_display()}"


class ContactInfo(models.Model):
    """Contact information for business partners."""

    CONTACT_TYPES = [
        ('email', 'Email'),
        ('phone', 'Phone'),
        ('mobile', 'Mobile'),
        ('fax', 'Fax'),
        ('website', 'Website'),
    ]

    business_partner = models.ForeignKey(
        'business_partners.BusinessPartner',
        on_delete=models.CASCADE,
        related_name='contacts'
    )
    contact_type = models.CharField(max_length=20, choices=CONTACT_TYPES)
    value = models.CharField(max_length=255, help_text="Contact value (email, phone, etc.)")
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Contact Information'
        verbose_name_plural = 'Contact Information'

    def __str__(self):
        return f"{self.business_partner.name} - {self.get_contact_type_display()}: {self.value}"

    def save(self, *args, **kwargs):
        if self.is_primary:
            self.__class__.objects.filter(
                business_partner=self.business_partner,
                contact_type=self.contact_type,
                is_primary=True
            ).exclude(pk=self.pk).update(is_primary=False)
        super().save(*args, **kwargs)


class Address(models.Model):
    """Address information for business partners."""

    ADDRESS_TYPES = [
        ('billing', 'Billing Address'),
        ('shipping', 'Shipping Address'),
        ('office', 'Office Address'),
        ('warehouse', 'Warehouse Address'),
    ]

    business_partner = models.ForeignKey(
        'business_partners.BusinessPartner',
        on_delete=models.CASCADE,
        related_name='addresses'
    )
    address_type = models.CharField(max_length=20, choices=ADDRESS_TYPES)
    street = models.TextField(help_text="Street address")
    city = models.CharField(max_length=100)
    state_province = models.CharField(max_length=100, blank=True, null=True)
    postal_code = models.CharField(max_length=20, blank=True, null=True)
    country = models.CharField(max_length=100)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Address'
        verbose_name_plural = 'Addresses'

    def __str__(self):
        return f"{self.business_partner.name} - {self.get_address_type_display()}"

    def get_full_address(self):
        parts = [self.street, self.city]
        if self.state_province:
            parts.append(self.state_province)
        if self.postal_code:
            parts.append(self.postal_code)
        parts.append(self.country)
        return ", ".join(parts)

    def save(self, *args, **kwargs):
        if self.is_primary:
            self.__class__.objects.filter(
                business_partner=self.business_partner,
                address_type=self.address_type,
                is_primary=True
            ).exclude(pk=self.pk).update(is_primary=False)
        super().save(*args, **kwargs)


class VendorAuditLog(models.Model):
    """Audit log for vendor-related security events."""

    ACTION_TYPES = [
        ('login_success', 'Login Success'),
        ('login_failed', 'Login Failed'),
        ('bank_details_updated', 'Bank Details Updated'),
        ('bank_details_accessed', 'Bank Details Accessed'),
        ('file_uploaded', 'File Uploaded'),
        ('security_suspicious_activity', 'Suspicious Activity'),
        ('security_rate_limit_exceeded', 'Rate Limit Exceeded'),
        ('security_invalid_file_upload', 'Invalid File Upload'),
        ('security_password_changed', 'Password Changed'),
        ('security_2fa_enabled', '2FA Enabled'),
        ('security_2fa_disabled', '2FA Disabled'),
        ('security_2fa_verification_failed', '2FA Verification Failed'),
    ]

    SEVERITY_LEVELS = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]

    action_type = models.CharField(max_length=50, choices=ACTION_TYPES)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vendor_audit_logs'
    )
    vendor = models.ForeignKey(
        'business_partners.BusinessPartner',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
        limit_choices_to={'type': 'vendor'}
    )
    details = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional details about the action"
    )
    severity = models.CharField(
        max_length=10,
        choices=SEVERITY_LEVELS,
        default='medium'
    )
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="IP address of the user who performed the action"
    )
    user_agent = models.TextField(
        blank=True,
        null=True,
        help_text="User agent string from the request"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Vendor Audit Log'
        verbose_name_plural = 'Vendor Audit Logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['vendor', '-created_at']),
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['action_type', '-created_at']),
            models.Index(fields=['severity', '-created_at']),
            models.Index(fields=['ip_address', '-created_at']),
        ]

    def __str__(self):
        return f"{self.get_action_type_display()} - {self.vendor.name if self.vendor else 'No Vendor'} - {self.created_at}"


class PasswordHistory(models.Model):
    """Store password history to prevent password reuse."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='password_history'
    )
    password_hash = models.CharField(
        max_length=128,
        help_text="Hashed password for comparison"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Password History'
        verbose_name_plural = 'Password Histories'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'created_at'], name='bp_pwd_hist_user_created_idx'),
        ]

    def __str__(self):
        return f"Password history for {self.user.email} - {self.created_at}"
