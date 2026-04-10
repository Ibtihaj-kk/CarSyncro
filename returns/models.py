
from django.db import models
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.validators import MinValueValidator
from django.utils.translation import gettext_lazy as _
from decimal import Decimal
import uuid

class ReturnRequest(models.Model):
    """
    Centralized Return Merchandise Authorization (RMA) Request.
    Handles returns for any order type (Order, PurchaseOrder, etc.).
    """
    
    # Status Workflow
    STATUS_CHOICES = (
        ('draft', _('Draft')),
        ('requested', _('Return Requested')),
        ('approved', _('Approved (RMA Issued)')),
        ('rejected', _('Rejected')),
        ('shipped', _('Shipped by Customer')),
        ('received', _('Received at Warehouse')),
        ('inspected', _('Inspected')),
        ('completed', _('Completed (Refunded/Restocked)')),
        ('cancelled', _('Cancelled')),
    )

    # RMA Identification
    rma_number = models.CharField(max_length=50, unique=True, editable=False)
    
    # Who is returning? (Customer/Buyer)
    # Can be a User (B2C) or a BusinessPartner (B2B)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='return_requests'
    )
    
    # Who is receiving? (Vendor/Platform)
    vendor = models.ForeignKey(
        'business_partners.BusinessPartner',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inbound_returns'
    )

    # Source Order (Polymorphic)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    order = GenericForeignKey('content_type', 'object_id')
    
    # Metadata
    reason = models.TextField(help_text=_("Reason for return"))
    admin_notes = models.TextField(blank=True, help_text=_("Internal notes"))
    
    # Financial Impact
    total_refund_amount = models.DecimalField(
        max_digits=12, 
        decimal_places=2, 
        default=Decimal('0.00'),
        help_text=_("Total amount to be refunded")
    )
    currency = models.CharField(max_length=3, default='USD')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['rma_number']),
            models.Index(fields=['status']),
            models.Index(fields=['content_type', 'object_id']),
        ]
        verbose_name = _("Return Request (RMA)")
        verbose_name_plural = _("Return Requests (RMAs)")

    def save(self, *args, **kwargs):
        if not self.rma_number:
            self.rma_number = f"RMA-{uuid.uuid4().hex[:8].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.rma_number} - {self.get_status_display()}"
    
    # Status Field needs to be defined after STATUS_CHOICES
    status = models.CharField(
        max_length=20, 
        choices=STATUS_CHOICES, 
        default='draft'
    )


class ReturnItem(models.Model):
    """
    Individual line items being returned.
    """
    CONDITION_CHOICES = (
        ('new', _('New / Unopened')),
        ('open_box', _('Open Box')),
        ('damaged', _('Damaged / Defective')),
        ('wrong_item', _('Wrong Item Sent')),
    )
    
    RESOLUTION_CHOICES = (
        ('refund', _('Refund')),
        ('replacement', _('Replacement')),
        ('repair', _('Repair')),
    )

    return_request = models.ForeignKey(
        ReturnRequest, 
        on_delete=models.CASCADE, 
        related_name='items'
    )
    
    # Link to the original Order Item (Polymorphic)
    # Can link to parts.OrderItem or procurement.PurchaseOrderItem
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    order_item = GenericForeignKey('content_type', 'object_id')
    
    # Item Details
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    
    # Financials per item
    refund_amount = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        help_text=_("Refund amount for this specific item")
    )
    
    # Return Logic
    condition = models.CharField(
        max_length=20, 
        choices=CONDITION_CHOICES,
        default='new'
    )
    resolution = models.CharField(
        max_length=20, 
        choices=RESOLUTION_CHOICES,
        default='refund'
    )
    
    # Inspection Result (Filled by Warehouse/Admin)
    inspection_notes = models.TextField(blank=True)
    is_restockable = models.BooleanField(
        default=False,
        help_text=_("If true, item will be added back to inventory upon completion")
    )
    
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Return Item")
        verbose_name_plural = _("Return Items")

    def __str__(self):
        return f"RMA Item {self.id} for {self.return_request.rma_number}"


class ReturnLog(models.Model):
    """
    Audit trail for return request changes.
    """
    return_request = models.ForeignKey(
        ReturnRequest,
        on_delete=models.CASCADE,
        related_name='logs'
    )
    action = models.CharField(max_length=50)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )
    notes = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']
