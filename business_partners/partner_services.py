"""Shared write-side helpers for BusinessPartner provisioning and related upserts."""

from django.db import transaction
from django.db.models import Q

from .models import BusinessPartner, ContactInfo, Address, BusinessPartnerRole, VendorProfile, CustomerProfile


def find_unassigned_business_partner(*, legal_identifier=None, email=None):
    """Return the first reusable partner record that is not yet linked to a user."""
    queryset = BusinessPartner.objects.filter(user__isnull=True)
    filters = Q()

    if legal_identifier:
        filters |= Q(legal_identifier=legal_identifier)
    if email:
        filters |= Q(contacts__contact_type='email', contacts__value__iexact=email)
    if not filters:
        return None

    return queryset.filter(filters).distinct().first()


def ensure_partner_role(business_partner, role_type):
    """Ensure the partner has the requested role and return that role row."""
    role, _ = BusinessPartnerRole.objects.get_or_create(
        business_partner=business_partner,
        role_type=role_type,
    )
    return role


def upsert_primary_contact(business_partner, contact_type, value):
    """Upsert the canonical primary contact of a given type for a partner."""
    normalized_value = str(value or '').strip()
    if not normalized_value:
        return None

    contact = ContactInfo.objects.filter(
        business_partner=business_partner,
        contact_type=contact_type,
    ).order_by('id').first()

    if contact:
        contact.value = normalized_value
        contact.is_primary = True
        contact.save(update_fields=['value', 'is_primary'])
        return contact

    return ContactInfo.objects.create(
        business_partner=business_partner,
        contact_type=contact_type,
        value=normalized_value,
        is_primary=True,
    )


def upsert_primary_address(
    business_partner,
    *,
    address_type='office',
    street='',
    city='',
    state_province=None,
    postal_code=None,
    country=None,
):
    """Upsert the canonical primary address for a partner."""
    normalized_street = str(street or '').strip()
    normalized_city = str(city or '').strip()
    normalized_country = str(country or '').strip()
    if not (normalized_street or normalized_city or normalized_country):
        return None

    address = Address.objects.filter(
        business_partner=business_partner,
        address_type=address_type,
    ).order_by('id').first()

    address_fields = {
        'street': normalized_street or '-',
        'city': normalized_city or '-',
        'state_province': state_province or None,
        'postal_code': postal_code or None,
        'country': normalized_country or '-',
        'is_primary': True,
    }

    if address:
        for field_name, field_value in address_fields.items():
            setattr(address, field_name, field_value)
        address.save(update_fields=list(address_fields.keys()))
        return address

    return Address.objects.create(
        business_partner=business_partner,
        address_type=address_type,
        **address_fields,
    )


def upsert_vendor_profile(business_partner, defaults=None):
    """Create or update the vendor profile attached to a partner."""
    defaults = defaults or {}
    vendor_profile, _ = VendorProfile.objects.update_or_create(
        business_partner=business_partner,
        defaults=defaults,
    )
    return vendor_profile


def upsert_customer_profile(business_partner, defaults=None):
    """Create or update the customer profile attached to a partner."""
    defaults = defaults or {}
    customer_profile, _ = CustomerProfile.objects.update_or_create(
        business_partner=business_partner,
        defaults=defaults,
    )
    return customer_profile


@transaction.atomic
def provision_vendor_partner(
    *,
    name,
    user=None,
    created_by=None,
    legal_identifier=None,
    partner_type='company',
    status='pending',
    email=None,
    phone=None,
    street=None,
    city=None,
    state_province=None,
    postal_code=None,
    country=None,
    vendor_profile_defaults=None,
    reuse_unassigned=False,
    preserve_existing_status=False,
):
    """Provision a vendor-facing partner record and its core related records."""
    business_partner = None
    if user is not None:
        business_partner = BusinessPartner.objects.filter(user=user).first()
    if business_partner is None and reuse_unassigned:
        business_partner = find_unassigned_business_partner(
            legal_identifier=legal_identifier,
            email=email,
        )

    if business_partner is None:
        business_partner = BusinessPartner(
            name=name,
            type=partner_type,
            status=status,
            legal_identifier=legal_identifier,
            user=user,
            created_by=created_by,
        )
    else:
        business_partner.name = name
        business_partner.type = partner_type
        business_partner.legal_identifier = legal_identifier
        business_partner.user = user
        if preserve_existing_status:
            business_partner.status = business_partner.status or status
        else:
            business_partner.status = status
        if not business_partner.created_by:
            business_partner.created_by = created_by

    business_partner.save()
    ensure_partner_role(business_partner, 'vendor')

    upsert_primary_contact(business_partner, 'email', email)
    upsert_primary_contact(business_partner, 'phone', phone)
    upsert_primary_address(
        business_partner,
        address_type='office',
        street=street,
        city=city,
        state_province=state_province,
        postal_code=postal_code,
        country=country,
    )

    vendor_profile = None
    if vendor_profile_defaults is not None:
        vendor_profile = upsert_vendor_profile(business_partner, vendor_profile_defaults)

    return business_partner, vendor_profile


@transaction.atomic
def provision_customer_partner(
    *,
    user,
    name,
    created_by=None,
    partner_type='individual',
    status='active',
    email=None,
    phone=None,
    customer_profile_defaults=None,
):
    """Provision a customer-facing partner record and its core related records."""
    business_partner = BusinessPartner.objects.filter(user=user).first()
    if business_partner is None:
        business_partner = BusinessPartner(
            user=user,
            name=name,
            type=partner_type,
            status=status,
            created_by=created_by,
        )
    else:
        business_partner.name = name
        business_partner.type = partner_type
        business_partner.status = status
        if not business_partner.created_by:
            business_partner.created_by = created_by

    business_partner.save()
    ensure_partner_role(business_partner, 'customer')
    upsert_primary_contact(business_partner, 'email', email)
    upsert_primary_contact(business_partner, 'phone', phone)

    customer_profile = None
    if customer_profile_defaults is not None:
        customer_profile = upsert_customer_profile(business_partner, customer_profile_defaults)

    return business_partner, customer_profile
