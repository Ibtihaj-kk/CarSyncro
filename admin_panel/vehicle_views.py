import csv
import io

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Count, Sum
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods
from urllib.parse import urlencode

from business_partners.catalog_models import CatalogItem
from business_partners.models import BusinessPartner
from parts.models import Brand, BulkUploadLog, Category
from vehicles.models import VehicleListing
from .decorators import staff_required

CATALOG_ATTRIBUTE_TABS = [
    {
        "id": "basic-info",
        "title": "Basic Info",
        "fields": [
            ("primary_status", "Primary Status"),
            ("secondary_status", "Secondary Status"),
            ("availability_status", "Availability Status"),
            ("body_style", "Body Style"),
            ("doors", "Doors"),
            ("vehicle_category", "Vehicle Category"),
        ],
    },
    {
        "id": "planning-mrp",
        "title": "Planning (MRP)",
        "fields": [
            ("procurement_type", "Procurement Type"),
        ],
    },
    {
        "id": "engine-spec",
        "title": "Engine & Specification",
        "fields": [
            ("induction_type", "Induction Type"),
            ("fuel_type", "Fuel Type"),
            ("fuel_delivery", "Fuel Delivery"),
            ("engine_layout", "Engine Layout"),
            ("emission_standard_spec", "Emission Standard"),
        ],
    },
    {
        "id": "transmission-drivetrain",
        "title": "Transmission & Drivetrain",
        "fields": [
            ("transmission_type", "Transmission Type"),
            ("drivetrain_td", "Drivetrain"),
        ],
    },
    {
        "id": "wheels-exterior",
        "title": "Wheels & Exterior",
        "fields": [
            ("rim_material", "Rim Material"),
            ("headlamp_type", "Headlamp Type"),
            ("fog_lights", "Fog Lights"),
            ("mirror_type", "Mirror Type"),
            ("door_handles", "Door Handles"),
        ],
    },
    {
        "id": "interior-safety",
        "title": "Interior & Safety",
        "fields": [
            ("seat_material", "Seat Material"),
            ("navigation_availability", "Navigation Availability"),
            ("ac_type", "A/C Type"),
            ("seat_configuration", "Seat Configuration"),
            ("cruise_control", "Cruise Control"),
            ("parking_sensors", "Parking Sensors"),
            ("rear_camera", "Rear Camera"),
        ],
    },
    {
        "id": "parts-commercial",
        "title": "Parts & Commercial",
        "fields": [
            ("position", "Position"),
            ("part_group", "Group"),
        ],
    },
]

CATALOG_ATTRIBUTE_FIELDS = [
    (field_name, field_label)
    for tab in CATALOG_ATTRIBUTE_TABS
    for field_name, field_label in tab["fields"]
]

CATALOG_BASE_FIELDS = [
    ("vehicle_type", "Vehicle Type"),
    ("make", "Make"),
    ("model", "Model"),
    ("year", "Year"),
    ("trim", "Trim"),
    ("engine", "Engine"),
]

CATALOG_BULK_COLUMNS = CATALOG_BASE_FIELDS + CATALOG_ATTRIBUTE_FIELDS

CATALOG_BULK_COLUMN_ALIASES = {
    "vehicle_type": "vehicle_type",
    "category": "vehicle_type",
    "make": "make",
    "model": "model",
    "year": "year",
    "trim": "trim",
    "engine": "engine",
    "group": "part_group",
    "part_group": "part_group",
    "drivetrain": "drivetrain_td",
    "emission_standard": "emission_standard_spec",
}


def _normalize_bulk_column_name(value):
    return "".join(ch.lower() if ch.isalnum() else "_" for ch in str(value or "")).strip("_")


for column_key, column_label in CATALOG_BULK_COLUMNS:
    CATALOG_BULK_COLUMN_ALIASES.setdefault(_normalize_bulk_column_name(column_key), column_key)
    CATALOG_BULK_COLUMN_ALIASES.setdefault(_normalize_bulk_column_name(column_label), column_key)


def _extract_catalog_attribute_options(post_data):
    attribute_options = {}
    for tab in CATALOG_ATTRIBUTE_TABS:
        for field_name, _field_label in tab["fields"]:
            value = (post_data.get(field_name) or "").strip()
            if value:
                attribute_options[field_name] = value
    return attribute_options


def _extract_catalog_attribute_options_from_row(row_data):
    attribute_options = {}
    for field_name, _field_label in CATALOG_ATTRIBUTE_FIELDS:
        value = (row_data.get(field_name) or "").strip()
        if value:
            attribute_options[field_name] = value
    return attribute_options


def _read_vehicle_bulk_upload_rows(uploaded_file):
    file_name = (uploaded_file.name or "").lower()

    if file_name.endswith(".csv"):
        uploaded_file.seek(0)
        decoded = uploaded_file.read().decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(decoded))
        return [row for row in reader]

    if file_name.endswith(".xlsx"):
        uploaded_file.seek(0)
        workbook = openpyxl.load_workbook(uploaded_file, read_only=True, data_only=True)
        worksheet = workbook.active
        rows = list(worksheet.iter_rows(values_only=True))
        if not rows:
            return []

        headers = [str(cell).strip() if cell is not None else "" for cell in rows[0]]
        parsed_rows = []
        for data_row in rows[1:]:
            parsed_rows.append(
                {
                    headers[index]: ("" if index >= len(data_row) or data_row[index] is None else str(data_row[index]).strip())
                    for index in range(len(headers))
                    if headers[index]
                }
            )
        return parsed_rows

    raise ValueError("Unsupported file format. Please upload a CSV or XLSX file.")


def _normalize_vehicle_bulk_row(raw_row):
    normalized_row = {}
    for header, value in (raw_row or {}).items():
        normalized_header = _normalize_bulk_column_name(header)
        field_name = CATALOG_BULK_COLUMN_ALIASES.get(normalized_header)
        if field_name:
            normalized_row[field_name] = str(value or "").strip()
    return normalized_row


def _vehicle_bulk_row_has_data(row_data):
    return any(str(value or "").strip() for value in row_data.values())


def _save_vehicle_catalog_item_from_row(row_data, vendor):
    vehicle_type_value = (row_data.get("vehicle_type") or "").strip()
    make_value = (row_data.get("make") or "").strip()
    model_value = (row_data.get("model") or "").strip() or None
    year_value_raw = (row_data.get("year") or "").strip()
    trim_value = (row_data.get("trim") or "").strip() or None
    engine_value = (row_data.get("engine") or "").strip() or None
    attribute_options = _extract_catalog_attribute_options_from_row(row_data)

    if make_value:
        make_obj = Brand.objects.filter(name__iexact=make_value).first()
        if make_obj:
            make_value = make_obj.name
    else:
        make_value = "Unknown"

    year_value = None
    if year_value_raw:
        try:
            year_value = int(year_value_raw)
        except (TypeError, ValueError):
            raise ValueError("Year must be a valid number.")
        if year_value < 1900 or year_value > 2100:
            raise ValueError("Year must be between 1900 and 2100.")

    catalog_item = CatalogItem.objects.filter(
        vendor=vendor,
        vehicle_type__iexact=vehicle_type_value,
        make=make_value,
        model=model_value,
        year=year_value,
        trim=trim_value,
        engine=engine_value,
    ).first()

    created = False
    if not catalog_item:
        catalog_item = CatalogItem(vendor=vendor)
        created = True

    catalog_item.category = None
    catalog_item.vehicle_type = vehicle_type_value or None
    catalog_item.make = make_value
    catalog_item.model = model_value
    catalog_item.year = year_value
    catalog_item.trim = trim_value
    catalog_item.engine = engine_value
    catalog_item.attribute_options = attribute_options
    catalog_item.part_number = _build_catalog_part_number(vehicle_type_value, make_value, model_value, year_value)
    catalog_item.description = _build_catalog_description(vehicle_type_value, make_value, model_value, year_value, trim_value, engine_value)
    catalog_item.save()

    return catalog_item, created

@login_required
@staff_required
def vehicle_catalog_management_view(request):
    search_query = (request.GET.get("search") or "").strip()
    category_filter = (request.GET.get("category") or "").strip()
    make_filter = (request.GET.get("make") or "").strip()
    model_filter = (request.GET.get("model") or "").strip()
    year_filter = (request.GET.get("year") or "").strip()

    catalog_queryset = _vehicle_catalog_queryset()

    if search_query:
        catalog_queryset = catalog_queryset.filter(
            Q(part_number__icontains=search_query)
            | Q(description__icontains=search_query)
            | Q(vehicle_type__icontains=search_query)
            | Q(make__icontains=search_query)
            | Q(model__icontains=search_query)
            | Q(trim__icontains=search_query)
            | Q(engine__icontains=search_query)
            | Q(vendor__name__icontains=search_query)
        )

    if category_filter:
        catalog_queryset = catalog_queryset.filter(vehicle_type__iexact=category_filter)

    if make_filter:
        catalog_queryset = catalog_queryset.filter(make__iexact=make_filter)

    if model_filter:
        catalog_queryset = catalog_queryset.filter(model__iexact=model_filter)

    if year_filter:
        try:
            catalog_queryset = catalog_queryset.filter(year=int(year_filter))
        except ValueError:
            catalog_queryset = catalog_queryset.none()

    catalog_queryset = catalog_queryset.order_by("-created_at")
    paginator = Paginator(catalog_queryset, 25)
    page_number = request.GET.get("page")
    catalog_items = paginator.get_page(page_number)

    base_queryset = _vehicle_catalog_queryset()
    master_makes = list(Brand.objects.filter(is_active=True).values_list("name", flat=True).order_by("name"))
    catalog_makes = list(
        base_queryset.exclude(make__isnull=True).exclude(make__exact="").values_list("make", flat=True).distinct()
    )
    makes = sorted(set(master_makes) | set(catalog_makes), key=lambda s: s.lower())

    models = (
        base_queryset.filter(make__iexact=make_filter)
        .exclude(model__isnull=True)
        .exclude(model__exact="")
        .values_list("model", flat=True)
        .distinct()
        .order_by("model")
        if make_filter
        else base_queryset.exclude(model__isnull=True).exclude(model__exact="").values_list("model", flat=True).distinct().order_by("model")
    )

    years = (
        base_queryset.filter(make__iexact=make_filter, model__iexact=model_filter)
        .exclude(year__isnull=True)
        .values_list("year", flat=True)
        .distinct()
        .order_by("-year")
        if make_filter and model_filter
        else base_queryset.exclude(year__isnull=True).values_list("year", flat=True).distinct().order_by("-year")
    )

    total_items = catalog_queryset.count()
    categories = (
        base_queryset.exclude(vehicle_type__isnull=True).exclude(vehicle_type__exact="").values_list("vehicle_type", flat=True)
        .distinct()
        .order_by("vehicle_type")
    )
    make_count = base_queryset.exclude(make__isnull=True).exclude(make__exact="").values("make").distinct().count()
    model_count = base_queryset.exclude(model__isnull=True).exclude(model__exact="").values("model").distinct().count()
    year_count = base_queryset.exclude(year__isnull=True).values("year").distinct().count()

    context = {
        "catalog_items": catalog_items,
        "page_obj": catalog_items,
        "total_items": total_items,
        "categories": [value for value in categories if value],
        "make_count": make_count,
        "model_count": model_count,
        "year_count": year_count,
        "makes": makes,
        "models": models,
        "years": years,
        "search_query": search_query,
        "category_filter": category_filter,
        "make_filter": make_filter,
        "model_filter": model_filter,
        "year_filter": year_filter,
    }
    return render(request, "catalog/vehicle_catalog_management.html", context)


def _build_catalog_part_number(vehicle_type, make, model, year):
    category_token = (vehicle_type or "VEH").upper().replace(" ", "")[:8]
    make_token = (make or "MAKE").upper().replace(" ", "")[:8]
    model_token = (model or "MODEL").upper().replace(" ", "")[:8]
    year_token = str(year) if year else "0000"
    timestamp_token = timezone.now().strftime("%H%M%S")
    return f"{category_token}-{make_token}-{model_token}-{year_token}-{timestamp_token}"


def _build_catalog_description(vehicle_type, make, model, year, trim, engine):
    parts = [vehicle_type or "Vehicle", make, model]
    if year:
        parts.append(str(year))
    if trim:
        parts.append(trim)
    if engine:
        parts.append(engine)
    return " ".join(str(p).strip() for p in parts if p).strip()


def _get_default_catalog_vendor():
    vendor = BusinessPartner.objects.filter(roles__role_type="vendor").order_by("name").first()
    if vendor:
        return vendor
    return BusinessPartner.objects.order_by("name").first()


def _vehicle_catalog_queryset():
    return CatalogItem.objects.select_related("category", "vendor").prefetch_related("images").filter(
        Q(vehicle_type__isnull=False)
        | Q(category__isnull=True)
    )


@login_required
@staff_required
@require_http_methods(["GET", "POST"])
def vehicle_catalog_create_view(request):
    if request.method == "POST":
        vehicle_type_value = (request.POST.get("category") or "").strip()
        make_value = (request.POST.get("make") or "").strip()
        model_value = (request.POST.get("model") or "").strip() or None
        year_value_raw = (request.POST.get("year") or "").strip()
        trim_value = (request.POST.get("trim") or "").strip() or None
        engine_value = (request.POST.get("engine") or "").strip() or None
        attribute_options = _extract_catalog_attribute_options(request.POST)

        errors = []
        vendor = _get_default_catalog_vendor()

        if not vendor:
            errors.append("No business partner found. Create a vendor/business partner first.")

        if make_value:
            make_obj = Brand.objects.filter(name__iexact=make_value).first()
            if make_obj:
                make_value = make_obj.name
        else:
            make_value = "Unknown"

        year_value = None
        if year_value_raw:
            try:
                year_value = int(year_value_raw)
                if year_value < 1900 or year_value > 2100:
                    errors.append("Year must be between 1900 and 2100.")
            except ValueError:
                errors.append("Year must be a valid number.")

        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            catalog_item = CatalogItem.objects.create(
                vendor=vendor,
                category=None,
                vehicle_type=vehicle_type_value or None,
                make=make_value,
                model=model_value,
                year=year_value,
                trim=trim_value,
                engine=engine_value,
                attribute_options=attribute_options,
                part_number=_build_catalog_part_number(vehicle_type_value, make_value, model_value, year_value),
                description=_build_catalog_description(vehicle_type_value, make_value, model_value, year_value, trim_value, engine_value),
            )
            messages.success(request, f'Catalog item "{catalog_item.part_number}" created successfully.')
            return redirect("admin_panel:vehicle_catalog_management")

    context = {
        "makes": Brand.objects.filter(is_active=True).values_list("name", flat=True).order_by("name"),
        "current_year": timezone.now().year,
        "year_range": range(timezone.now().year, 1979, -1),
        "page_mode": "create",
        "catalog_attribute_tabs": CATALOG_ATTRIBUTE_TABS,
        "catalog_attribute_values": _extract_catalog_attribute_options(request.POST) if request.method == "POST" else {},
    }
    return render(request, "catalog/vehicle_catalog_form.html", context)


@login_required
@staff_required
def vehicle_catalog_detail_view(request, pk):
    catalog_item = get_object_or_404(
        _vehicle_catalog_queryset(),
        pk=pk
    )
    return render(request, "catalog/vehicle_catalog_detail.html", {"catalog_item": catalog_item})


@login_required
@staff_required
@require_http_methods(["GET", "POST"])
def vehicle_catalog_edit_view(request, pk):
    catalog_item = get_object_or_404(
        _vehicle_catalog_queryset(),
        pk=pk
    )

    if request.method == "POST":
        vehicle_type_value = (request.POST.get("category") or "").strip()
        make_value = (request.POST.get("make") or "").strip()
        model_value = (request.POST.get("model") or "").strip() or None
        year_value_raw = (request.POST.get("year") or "").strip()
        trim_value = (request.POST.get("trim") or "").strip() or None
        engine_value = (request.POST.get("engine") or "").strip() or None
        attribute_options = _extract_catalog_attribute_options(request.POST)

        errors = []

        if make_value:
            make_obj = Brand.objects.filter(name__iexact=make_value).first()
            if make_obj:
                make_value = make_obj.name
        else:
            make_value = "Unknown"

        year_value = None
        if year_value_raw:
            try:
                year_value = int(year_value_raw)
                if year_value < 1900 or year_value > 2100:
                    errors.append("Year must be between 1900 and 2100.")
            except ValueError:
                errors.append("Year must be a valid number.")

        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            catalog_item.category = None
            catalog_item.vehicle_type = vehicle_type_value or None
            catalog_item.make = make_value
            catalog_item.model = model_value
            catalog_item.year = year_value
            catalog_item.trim = trim_value
            catalog_item.engine = engine_value
            catalog_item.attribute_options = attribute_options
            catalog_item.part_number = _build_catalog_part_number(vehicle_type_value, make_value, model_value, year_value)
            catalog_item.description = _build_catalog_description(vehicle_type_value, make_value, model_value, year_value, trim_value, engine_value)
            catalog_item.save()
            messages.success(request, "Catalog item updated successfully.")
            return redirect("admin_panel:vehicle_catalog_management")

    context = {
        "catalog_item": catalog_item,
        "makes": Brand.objects.filter(is_active=True).values_list("name", flat=True).order_by("name"),
        "current_year": timezone.now().year,
        "year_range": range(timezone.now().year, 1979, -1),
        "page_mode": "edit",
        "catalog_attribute_tabs": CATALOG_ATTRIBUTE_TABS,
        "catalog_attribute_values": _extract_catalog_attribute_options(request.POST) if request.method == "POST" else (catalog_item.attribute_options or {}),
    }
    return render(request, "catalog/vehicle_catalog_form.html", context)


@login_required
@staff_required
@require_http_methods(["POST"])
def vehicle_catalog_delete_view(request, pk):
    catalog_item = get_object_or_404(CatalogItem, pk=pk)
    deleted_label = catalog_item.part_number
    catalog_item.delete()
    messages.success(request, f'Catalog item "{deleted_label}" deleted successfully.')
    return redirect("admin_panel:vehicle_catalog_management")

@login_required
@staff_required
def vehicle_catalog_inventory_view(request):
    inventory_queryset = (
        VehicleListing.objects.filter(vendor__isnull=False)
        .select_related("vendor", "brand", "model")
    )

    vendor_filter = (request.GET.get("vendor") or "").strip()
    if vendor_filter:
        try:
            inventory_queryset = inventory_queryset.filter(vendor_id=int(vendor_filter))
        except ValueError:
            inventory_queryset = inventory_queryset.none()

    search_query = (request.GET.get("search") or "").strip()
    if search_query:
        inventory_queryset = inventory_queryset.filter(
            Q(vin_number__icontains=search_query)
            | Q(sku__icontains=search_query)
            | Q(name__icontains=search_query)
            | Q(material_description__icontains=search_query)
            | Q(vehicle_type__icontains=search_query)
            | Q(brand__name__icontains=search_query)
            | Q(model__name__icontains=search_query)
            | Q(vendor__name__icontains=search_query)
        )

    vendor_queryset = (
        BusinessPartner.objects.filter(vehicle_listings__isnull=False)
        .annotate(
            inventory_count=Count("vehicle_listings", distinct=True),
            stock_units=Coalesce(Sum("vehicle_listings__quantity"), 0),
        )
        .order_by("name")
    )

    total_vendors = vendor_queryset.count()
    total_inventory_items = VehicleListing.objects.filter(vendor__isnull=False).count()
    total_stock_units = VehicleListing.objects.filter(vendor__isnull=False).aggregate(total=Sum("quantity"))["total"] or 0
    filtered_stock_units = inventory_queryset.aggregate(total=Sum("quantity"))["total"] or 0

    inventory_queryset = inventory_queryset.order_by("-created_at")

    per_page_options = [10, 25, 50, 100]
    per_page_raw = request.GET.get("per_page")
    try:
        per_page = int(per_page_raw) if per_page_raw else 25
    except (TypeError, ValueError):
        per_page = 25
    if per_page not in per_page_options:
        per_page = 25

    paginator = Paginator(inventory_queryset, per_page)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    preserved_query_params = [(k, v) for k, v in request.GET.items() if k not in {"page", "per_page"}]
    query_string = urlencode(preserved_query_params)

    context = {
        "inventory_items": page_obj,
        "search_query": search_query,
        "page_obj": page_obj,
        "per_page": per_page,
        "per_page_options": per_page_options,
        "query_string": query_string,
        "preserved_query_params": preserved_query_params,
        "total_inventory_items": inventory_queryset.count(),
        "filtered_stock_units": filtered_stock_units,
        "vendors": vendor_queryset,
        "vendor_filter": vendor_filter,
        "cards": {
            "total_vendors": total_vendors,
            "total_inventory_items": total_inventory_items,
            "total_stock_units": total_stock_units,
        },
    }
    return render(request, "catalog/vehicle_inventory.html", context)

@login_required
@staff_required
def vehicle_bulk_upload_view(request):
    recent_uploads = BulkUploadLog.objects.filter(user=request.user).order_by("-uploaded_at")[:10]
    context = {
        "recent_uploads": recent_uploads,
        "bulk_base_fields": CATALOG_BASE_FIELDS,
        "catalog_attribute_tabs": CATALOG_ATTRIBUTE_TABS,
    }
    return render(request, "catalog/vehicle_bulk_upload.html", context)


@login_required
@staff_required
def vehicle_bulk_upload_template_view(request):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([column_label for _, column_label in CATALOG_BULK_COLUMNS])
    writer.writerow([
        "Sedan",
        "Toyota",
        "Corolla",
        "2024",
        "XLI",
        "1.8L",
        "New",
        "",
        "Available",
        "Sedan",
        "4",
        "Passenger",
        "External procurement",
        "Turbocharged",
        "Petrol",
        "Direct Injection",
        "Inline",
        "Euro 6",
        "Automatic",
        "FWD",
        "Alloy",
        "LED",
        "Yes",
        "Power Folding",
        "Body Color",
        "Leather",
        "Yes",
        "Automatic Climate Control",
        "5-Seater",
        "Adaptive",
        "Front and Rear",
        "360 Camera",
        "Front",
        "Passenger Vehicles",
    ])

    response = HttpResponse(output.getvalue(), content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="vehicle_catalog_bulk_upload_template.csv"'
    return response


@login_required
@staff_required
@require_POST
def process_vehicle_bulk_upload_view(request):
    if "file" not in request.FILES:
        messages.error(request, "No file provided.")
        return redirect("admin_panel:vehicle_bulk_upload")

    uploaded_file = request.FILES["file"]
    vendor = _get_default_catalog_vendor()
    if not vendor:
        messages.error(request, "No business partner found. Create a vendor/business partner first.")
        return redirect("admin_panel:vehicle_bulk_upload")

    processing_mode = (request.POST.get("processing_mode") or "sync").strip() or "sync"
    upload_log = BulkUploadLog.objects.create(
        user=request.user,
        file_name=uploaded_file.name,
        file_size=uploaded_file.size,
        status="processing",
        processing_mode="sync",
    )

    total_records = 0
    successful_records = 0
    failed_records = 0
    errors = []
    created_count = 0
    updated_count = 0

    try:
        raw_rows = _read_vehicle_bulk_upload_rows(uploaded_file)

        for index, raw_row in enumerate(raw_rows, start=2):
            row_data = _normalize_vehicle_bulk_row(raw_row)
            if not _vehicle_bulk_row_has_data(row_data):
                continue

            total_records += 1
            try:
                _catalog_item, created = _save_vehicle_catalog_item_from_row(row_data, vendor)
                successful_records += 1
                if created:
                    created_count += 1
                else:
                    updated_count += 1
            except Exception as exc:
                failed_records += 1
                errors.append(f"Row {index}: {exc}")

        upload_log.total_records = total_records
        upload_log.successful_records = successful_records
        upload_log.failed_records = failed_records
        upload_log.completed_at = timezone.now()
        upload_log.error_log = "\n".join(errors)

        if failed_records and successful_records:
            upload_log.status = "partial"
            upload_log.success_message = f"Created {created_count} items and updated {updated_count} items with {failed_records} errors."
            messages.warning(
                request,
                f"Vehicle bulk upload partially completed. Created {created_count}, updated {updated_count}, failed {failed_records}."
            )
        elif failed_records and not successful_records:
            upload_log.status = "failed"
            upload_log.success_message = ""
            messages.error(request, "Vehicle bulk upload failed. Please review the upload log.")
        else:
            upload_log.status = "completed"
            upload_log.success_message = f"Created {created_count} items and updated {updated_count} items."
            messages.success(
                request,
                f"Vehicle bulk upload completed successfully. Created {created_count}, updated {updated_count}."
            )

        if processing_mode == "async":
            messages.info(request, "Async mode is currently processed immediately for vehicle catalog uploads.")

        upload_log.save()
    except Exception as exc:
        upload_log.status = "failed"
        upload_log.completed_at = timezone.now()
        upload_log.error_log = str(exc)
        upload_log.save()
        messages.error(request, f"Vehicle bulk upload failed: {exc}")

    return redirect("admin_panel:vehicle_bulk_upload")

@login_required
@staff_required
def vehicle_field_config_view(request):
    """Test view for Vehicle Field Configuration."""
    context = {
        'grouped_configs': {},
    }
    return render(request, 'catalog/vehicle_field_config.html', context)
