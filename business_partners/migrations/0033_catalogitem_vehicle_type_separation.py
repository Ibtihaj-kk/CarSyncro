from django.db import migrations, models


COMMON_VEHICLE_TYPE_NAMES = {
    "sedan",
    "suv",
    "hatchback",
    "coupe",
    "convertible",
    "wagon",
    "van",
    "truck",
    "pickup",
    "crossover",
    "minivan",
    "bus",
    "mpv",
    "commercial vehicle",
    "passenger vehicle",
    "passenger car",
    "sports car",
    "off road",
    "other",
}


def separate_vehicle_types_from_parts_categories(apps, schema_editor):
    CatalogItem = apps.get_model("business_partners", "CatalogItem")
    Category = apps.get_model("parts", "Category")
    Part = apps.get_model("parts", "Part")

    used_part_category_ids = set(
        Part.objects.exclude(category_id__isnull=True).values_list("category_id", flat=True).distinct()
    )

    categories_by_id = {
        category.id: category.name
        for category in Category.objects.all().only("id", "name")
    }

    for item in CatalogItem.objects.exclude(category_id__isnull=True):
        category_name = (categories_by_id.get(item.category_id) or "").strip()
        if not category_name:
            continue

        normalized_name = category_name.lower()
        attribute_options = item.attribute_options or {}
        has_vehicle_attributes = bool(attribute_options)

        should_migrate = (
            normalized_name in COMMON_VEHICLE_TYPE_NAMES
            or (has_vehicle_attributes and item.category_id not in used_part_category_ids)
        )

        if not should_migrate:
            continue

        item.vehicle_type = category_name
        item.category_id = None
        item.save(update_fields=["vehicle_type", "category"])

    remaining_catalog_category_ids = set(
        CatalogItem.objects.exclude(category_id__isnull=True).values_list("category_id", flat=True).distinct()
    )

    removable_category_ids = {
        category_id
        for category_id, category_name in categories_by_id.items()
        if category_id not in used_part_category_ids
        and category_id not in remaining_catalog_category_ids
        and (category_name or "").strip().lower() in COMMON_VEHICLE_TYPE_NAMES
    }

    if removable_category_ids:
        Category.objects.filter(id__in=removable_category_ids).delete()


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("business_partners", "0032_catalogitem_attribute_options"),
    ]

    operations = [
        migrations.AddField(
            model_name="catalogitem",
            name="vehicle_type",
            field=models.CharField(blank=True, help_text="Vehicle type for vehicle catalog items", max_length=100, null=True),
        ),
        migrations.RunPython(separate_vehicle_types_from_parts_categories, noop_reverse),
    ]
