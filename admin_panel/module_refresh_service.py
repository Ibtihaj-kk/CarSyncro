from django.apps import apps as django_apps
from django.conf import settings
from django.core.cache import cache
from django.db import models, transaction
from django.utils import timezone

from vehicles.models import VehicleListing as VendorVehicleListing
from users.models import User, UserRole

from .models import AdminSetting, ModuleRefreshOperation
from .page_models import FormSubmission, MediaReference, NavigationItem, NavigationLocation, Page, PageVersion, Redirect

MODULE_DEFINITIONS = [
    {
        'key': ModuleRefreshOperation.Module.PLATFORM,
        'label': 'Platform',
        'description': 'Pages, components, media, redirects and navigation layer.',
        'app_labels': ['admin_panel', 'content'],
    },
    {
        'key': ModuleRefreshOperation.Module.VEHICLE,
        'label': 'Vehicle',
        'description': 'Vehicle listings domain lifecycle and catalog access.',
        'app_labels': ['vehicles', 'listings'],
    },
    {
        'key': ModuleRefreshOperation.Module.USERS,
        'label': 'Users',
        'description': 'User account and authentication related runtime module.',
        'app_labels': ['users'],
    },
    {
        'key': ModuleRefreshOperation.Module.BUSINESS_PARTNERS,
        'label': 'Business Partners',
        'description': 'Vendor onboarding, profiles, approvals and partner workflows.',
        'app_labels': ['business_partners'],
    },
    {
        'key': ModuleRefreshOperation.Module.FINANCE,
        'label': 'Finance',
        'description': 'Wallets, ledger, settlements, commissions and financial events.',
        'app_labels': ['finance'],
    },
    {
        'key': ModuleRefreshOperation.Module.PARTS,
        'label': 'Parts',
        'description': 'Parts catalog, stock records and parts workflow.',
        'app_labels': ['parts'],
    },
    {
        'key': ModuleRefreshOperation.Module.PROCUREMENT,
        'label': 'Procurement',
        'description': 'Procurement requests, purchase orders and sourcing flow.',
        'app_labels': ['procurement'],
    },
    {
        'key': ModuleRefreshOperation.Module.RETURNS,
        'label': 'Returns',
        'description': 'Returns and reverse logistics operations.',
        'app_labels': ['returns'],
    },
    {
        'key': ModuleRefreshOperation.Module.VENDOR_EMPLOYEES,
        'label': 'Vendor Employees',
        'description': 'Vendor employee management, access and location scoping.',
        'app_labels': ['vendor_employees'],
    },
    {
        'key': ModuleRefreshOperation.Module.INVENTORY,
        'label': 'Inventory',
        'description': 'Inventory state across listings and parts stock.',
        'app_labels': ['parts', 'listings'],
    },
    {
        'key': ModuleRefreshOperation.Module.ORDERS,
        'label': 'Orders',
        'description': 'Order processing and fulfillment lifecycle.',
        'app_labels': ['parts', 'business_partners'],
    },
    {
        'key': ModuleRefreshOperation.Module.INQUIRIES,
        'label': 'Inquiries',
        'description': 'Customer inquiry and communication workflows.',
        'app_labels': ['inquiries'],
    },
    {
        'key': ModuleRefreshOperation.Module.ANALYTICS,
        'label': 'Analytics',
        'description': 'Analytics module data and aggregations.',
        'app_labels': ['analytics'],
    },
    {
        'key': ModuleRefreshOperation.Module.NOTIFICATIONS,
        'label': 'Notifications',
        'description': 'Notification templates, queues and delivery states.',
        'app_labels': ['notifications'],
    },
]

MODULE_DEFINITION_MAP = {item['key']: item for item in MODULE_DEFINITIONS}

MODULE_MODEL_EXCLUSIONS = {
    ModuleRefreshOperation.Module.PARTS: {
        'parts.Country',
        'parts.City',
        'parts.CityArea',
    },
    ModuleRefreshOperation.Module.INVENTORY: {
        'parts.Country',
        'parts.City',
        'parts.CityArea',
    },
    ModuleRefreshOperation.Module.ORDERS: {
        'parts.Country',
        'parts.City',
        'parts.CityArea',
    },
}


def _setting_key_for_module(module):
    return f"module_refresh_version_{module}"


def _get_module_version(module):
    setting = AdminSetting.objects.filter(key=_setting_key_for_module(module)).first()
    if not setting:
        return 1
    try:
        return int(setting.value)
    except (TypeError, ValueError):
        return 1


def _set_module_version(module, version, user):
    AdminSetting.objects.update_or_create(
        key=_setting_key_for_module(module),
        defaults={
            'value': str(version),
            'value_type': 'integer',
            'description': f'Active refresh version for {module} module',
            'updated_by': user,
        },
    )


def _set_module_refresh_timestamp(module, user):
    AdminSetting.objects.update_or_create(
        key=f"module_refresh_last_run_{module}",
        defaults={
            'value': timezone.now().isoformat(),
            'value_type': 'string',
            'description': f'Last refresh timestamp for {module} module',
            'updated_by': user,
        },
    )


def _get_protected_users():
    protected_emails = getattr(settings, 'PROTECTED_ADMIN_EMAILS', []) or []
    return User.objects.filter(
        models.Q(is_superuser=True)
        | models.Q(role=UserRole.ADMIN)
        | models.Q(role=UserRole.STAFF)
        | models.Q(is_staff=True)
        | models.Q(email__in=protected_emails)
    ).distinct()


def _platform_snapshot():
    return {
        'page_count': Page.all_objects.count(),
        'page_version_count': PageVersion.objects.count(),
        'redirect_count': Redirect.objects.count(),
        'navigation_locations_count': NavigationLocation.objects.count(),
        'navigation_items_count': NavigationItem.objects.count(),
        'media_count': MediaReference.objects.count(),
        'form_submission_count': FormSubmission.objects.count(),
    }


def _vehicle_snapshot():
    status_counts = dict(
        VendorVehicleListing.objects.values_list('status').order_by().annotate(count=models.Count('id'))
    )
    return {
        'vehicle_listing_count': VendorVehicleListing.objects.count(),
        'active_vehicle_listing_count': VendorVehicleListing.objects.filter(is_active=True).count(),
        'vehicle_status_counts': status_counts,
        'records': list(VendorVehicleListing.objects.values('id', 'status', 'is_active')),
    }


def _users_snapshot(protect_privileged_accounts):
    total_users = User.objects.count()
    protected_users = _get_protected_users() if protect_privileged_accounts else User.objects.none()
    protected_ids = list(protected_users.values_list('id', flat=True))
    return {
        'total_users': total_users,
        'protected_user_count': len(protected_ids),
        'protected_user_ids': protected_ids,
        'active_user_count': User.objects.filter(is_active=True).count(),
        'deleted_user_count': User.objects.filter(is_deleted=True).count(),
    }


def _status_target_for_model(model_class):
    try:
        status_field = model_class._meta.get_field('status')
    except Exception:
        return None

    choices = getattr(status_field, 'choices', None) or []
    allowed_values = {str(choice[0]) for choice in choices}
    for candidate in ('archived', 'inactive', 'disabled', 'draft'):
        if candidate in allowed_values:
            return candidate
    return None


def _build_update_fields_for_model(model_class):
    updates = {}
    field_names = {field.name for field in model_class._meta.fields}
    if 'is_active' in field_names:
        updates['is_active'] = False
    if 'status' in field_names:
        status_target = _status_target_for_model(model_class)
        if status_target is not None:
            updates['status'] = status_target
    return updates


def _model_identifier(model_class):
    return f"{model_class._meta.app_label}.{model_class.__name__}"


def _models_for_module(module):
    if module == ModuleRefreshOperation.Module.VEHICLE:
        return [VendorVehicleListing]

    definition = MODULE_DEFINITION_MAP.get(module, {})
    app_labels = definition.get('app_labels', [])
    discovered_models = []
    seen = set()
    for app_label in app_labels:
        if not django_apps.is_installed(app_label):
            continue
        app_config = django_apps.get_app_config(app_label)
        for model_class in app_config.get_models():
            model_key = _model_identifier(model_class)
            if model_key in seen:
                continue
            if model_key in MODULE_MODEL_EXCLUSIONS.get(module, set()):
                continue
            seen.add(model_key)
            discovered_models.append(model_class)
    return discovered_models


def _prepare_queryset(model_class, protect_privileged_accounts):
    queryset = model_class._default_manager.all()
    if model_class is User and protect_privileged_accounts:
        protected_ids = _get_protected_users().values_list('id', flat=True)
        queryset = queryset.exclude(id__in=protected_ids)
    return queryset


def _transition_module_data(module, protect_privileged_accounts, apply_changes):
    changed_records = []
    affected_total = 0
    model_summaries = []

    for model_class in _models_for_module(module):
        if module == ModuleRefreshOperation.Module.USERS and model_class is User:
            queryset = _prepare_queryset(model_class, protect_privileged_accounts)
            if apply_changes:
                affected_count = queryset.count()
                if affected_count == 0:
                    continue
                user_ids = list(queryset.values_list('id', flat=True))
                if user_ids:
                    from business_partners.models import (
                        BusinessPartner,
                        VendorProfile,
                        VendorApplication,
                        SecureVendorApplication,
                    )
                    BusinessPartner.objects.filter(user_id__in=user_ids).update(user=None)
                    VendorProfile.objects.filter(user_id__in=user_ids).update(user=None)
                    VendorApplication.objects.filter(user_id__in=user_ids).update(user=None)
                    SecureVendorApplication.objects.filter(user_id__in=user_ids).update(user=None)
                queryset.delete()
            else:
                affected_count = queryset.count()
                if affected_count == 0:
                    continue

            affected_total += affected_count
            model_summaries.append({
                'model': _model_identifier(model_class),
                'affected': affected_count,
            })
            continue

        updates = _build_update_fields_for_model(model_class)
        if not updates:
            continue

        queryset = _prepare_queryset(model_class, protect_privileged_accounts)
        for field_name, target_value in updates.items():
            queryset = queryset.exclude(**{field_name: target_value})

        if apply_changes:
            rows = list(queryset.values('pk', *updates.keys()))
            affected_count = len(rows)
            if affected_count == 0:
                continue

            model_name = _model_identifier(model_class)
            for row in rows:
                changed_records.append({
                    'model': model_name,
                    'pk': str(row.get('pk')),
                    'fields': {field: row.get(field) for field in updates.keys()},
                })

            queryset.update(**updates)
        else:
            affected_count = queryset.count()
            if affected_count == 0:
                continue

        affected_total += affected_count
        model_summaries.append({
            'model': _model_identifier(model_class),
            'affected': affected_count,
        })

    return changed_records, affected_total, model_summaries


def _generic_module_snapshot(module):
    definition = MODULE_DEFINITION_MAP.get(module, {})
    app_labels = definition.get('app_labels', [])
    app_summaries = []
    total_rows = 0
    total_models = 0

    for app_label in app_labels:
        if not django_apps.is_installed(app_label):
            app_summaries.append({
                'app_label': app_label,
                'installed': False,
                'model_count': 0,
                'rows': 0,
                'models': {},
            })
            continue

        app_config = django_apps.get_app_config(app_label)
        model_counts = {}
        app_rows = 0
        app_model_count = 0
        for model_class in app_config.get_models():
            row_count = model_class._default_manager.count()
            model_counts[model_class._meta.model_name] = row_count
            app_rows += row_count
            app_model_count += 1

        total_rows += app_rows
        total_models += app_model_count
        app_summaries.append({
            'app_label': app_label,
            'installed': True,
            'model_count': app_model_count,
            'rows': app_rows,
            'models': model_counts,
        })

    return {
        'total_rows': total_rows,
        'total_models': total_models,
        'apps': app_summaries,
    }


def capture_module_snapshot(module, protect_privileged_accounts=True):
    snapshot = {
        'module': module,
        'module_version_before': _get_module_version(module),
        'captured_at': timezone.now().isoformat(),
    }
    if module == ModuleRefreshOperation.Module.PLATFORM:
        snapshot['data'] = _platform_snapshot()
    elif module == ModuleRefreshOperation.Module.VEHICLE:
        snapshot['data'] = _vehicle_snapshot()
    elif module == ModuleRefreshOperation.Module.USERS:
        snapshot['data'] = _users_snapshot(protect_privileged_accounts)
    else:
        snapshot['data'] = _generic_module_snapshot(module)
    return snapshot


def run_module_refresh(module, user, dry_run=False, protect_privileged_accounts=True):
    if module not in ModuleRefreshOperation.Module.values:
        raise ValueError('Invalid module selected.')

    operation = ModuleRefreshOperation.objects.create(
        module=module,
        action=ModuleRefreshOperation.Action.REFRESH,
        status=ModuleRefreshOperation.Status.PENDING,
        requested_by=user,
        dry_run=dry_run,
        protect_privileged_accounts=protect_privileged_accounts,
    )

    snapshot = capture_module_snapshot(module, protect_privileged_accounts=protect_privileged_accounts)
    operation.snapshot = snapshot
    operation.save(update_fields=['snapshot'])

    try:
        with transaction.atomic():
            current_version = snapshot.get('module_version_before', 1)
            target_version = current_version + 1
            result = {
                'module_version_before': current_version,
                'module_version_after': target_version,
                'cache_cleared': False,
            }

            if module == ModuleRefreshOperation.Module.USERS and protect_privileged_accounts:
                result['protected_user_count'] = snapshot.get('data', {}).get('protected_user_count', 0)

            changed_records, affected_records, model_summaries = _transition_module_data(
                module=module,
                protect_privileged_accounts=protect_privileged_accounts,
                apply_changes=not dry_run,
            )
            result['affected_records'] = affected_records
            result['affected_models'] = model_summaries

            if not dry_run:
                snapshot['recovery_records'] = changed_records
                operation.snapshot = snapshot
                operation.save(update_fields=['snapshot'])
                _set_module_version(module, target_version, user)
                _set_module_refresh_timestamp(module, user)
                cache.clear()
                result['cache_cleared'] = True
            else:
                result['cache_cleared'] = False

            operation.status = ModuleRefreshOperation.Status.SUCCESS
            operation.result = result
            operation.completed_at = timezone.now()
            operation.save(update_fields=['status', 'result', 'completed_at'])
            return operation
    except Exception as exc:
        operation.status = ModuleRefreshOperation.Status.FAILED
        operation.error_message = str(exc)
        operation.completed_at = timezone.now()
        operation.save(update_fields=['status', 'error_message', 'completed_at'])
        raise


def rollback_module_refresh(refresh_operation, user):
    if refresh_operation.action != ModuleRefreshOperation.Action.REFRESH:
        raise ValueError('Only refresh operations can be rolled back.')
    if refresh_operation.status != ModuleRefreshOperation.Status.SUCCESS:
        raise ValueError('Only successful refresh operations can be rolled back.')
    if refresh_operation.is_reverted:
        raise ValueError('This refresh operation is already rolled back.')
    if refresh_operation.module == ModuleRefreshOperation.Module.USERS:
        raise ValueError('Users refresh permanently deletes non-privileged accounts and cannot be rolled back.')

    rollback_operation = ModuleRefreshOperation.objects.create(
        module=refresh_operation.module,
        action=ModuleRefreshOperation.Action.ROLLBACK,
        status=ModuleRefreshOperation.Status.PENDING,
        requested_by=user,
        protect_privileged_accounts=refresh_operation.protect_privileged_accounts,
        rollback_of=refresh_operation,
        dry_run=False,
    )

    try:
        with transaction.atomic():
            recovery_records = (refresh_operation.snapshot or {}).get('recovery_records', [])
            if recovery_records:
                restored = 0
                for record in recovery_records:
                    model_label = record.get('model')
                    record_id = record.get('pk')
                    fields = record.get('fields') or {}
                    if not model_label or not record_id or not fields:
                        continue
                    app_label, model_name = model_label.split('.', 1)
                    model_class = django_apps.get_model(app_label, model_name)
                    updated = model_class._default_manager.filter(pk=record_id).update(**fields)
                    restored += updated
            else:
                if refresh_operation.module == ModuleRefreshOperation.Module.VEHICLE:
                    records = (refresh_operation.snapshot or {}).get('data', {}).get('records', [])
                    restored = 0
                    for record in records:
                        record_id = record.get('id')
                        if not record_id:
                            continue
                        updated = VendorVehicleListing.objects.filter(id=record_id).update(
                            status=record.get('status', 'draft'),
                            is_active=record.get('is_active', True),
                        )
                        restored += updated
                else:
                    restored = 0

            previous_version = refresh_operation.snapshot.get('module_version_before', 1)
            _set_module_version(refresh_operation.module, previous_version, user)
            _set_module_refresh_timestamp(refresh_operation.module, user)
            cache.clear()

            rollback_operation.snapshot = {
                'rolled_back_refresh_id': refresh_operation.id,
                'from_version': refresh_operation.result.get('module_version_after'),
                'to_version': previous_version,
            }
            rollback_operation.result = {
                'module_version_after_rollback': previous_version,
                'cache_cleared': True,
                'restored_records': restored,
            }
            rollback_operation.status = ModuleRefreshOperation.Status.SUCCESS
            rollback_operation.completed_at = timezone.now()
            rollback_operation.save(update_fields=['snapshot', 'result', 'status', 'completed_at'])

            refresh_operation.is_reverted = True
            refresh_operation.rolled_back_at = timezone.now()
            refresh_operation.rolled_back_by = user
            refresh_operation.save(update_fields=['is_reverted', 'rolled_back_at', 'rolled_back_by'])
            return rollback_operation
    except Exception as exc:
        rollback_operation.status = ModuleRefreshOperation.Status.FAILED
        rollback_operation.error_message = str(exc)
        rollback_operation.completed_at = timezone.now()
        rollback_operation.save(update_fields=['status', 'error_message', 'completed_at'])
        raise


def get_module_versions():
    versions = {}
    for module in ModuleRefreshOperation.Module.values:
        versions[module] = _get_module_version(module)
    return versions


def get_available_modules():
    versions = get_module_versions()
    modules = []
    for definition in MODULE_DEFINITIONS:
        app_labels = definition.get('app_labels', [])
        installed = all(django_apps.is_installed(app_label) for app_label in app_labels) if app_labels else True
        modules.append({
            'key': definition['key'],
            'label': definition['label'],
            'description': definition['description'],
            'current_version': versions.get(definition['key'], 1),
            'installed': installed,
        })
    return modules
