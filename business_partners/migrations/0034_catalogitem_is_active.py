from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("business_partners", "0033_catalogitem_vehicle_type_separation"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql="""
                        ALTER TABLE business_partners_catalogitem
                        ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true
                    """,
                    reverse_sql="""
                        ALTER TABLE business_partners_catalogitem
                        DROP COLUMN IF EXISTS is_active
                    """,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="catalogitem",
                    name="is_active",
                    field=models.BooleanField(default=True, help_text="Whether this catalog item is active"),
                ),
            ],
        ),
    ]
