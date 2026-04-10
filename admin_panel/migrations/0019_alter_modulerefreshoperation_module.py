from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('admin_panel', '0018_modulerefreshoperation'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='modulerefreshoperation',
            name='module',
            field=models.CharField(
                choices=[
                    ('platform', 'Platform'),
                    ('vehicle', 'Vehicle'),
                    ('users', 'Users'),
                    ('business_partners', 'Business Partners'),
                    ('finance', 'Finance'),
                    ('parts', 'Parts'),
                    ('procurement', 'Procurement'),
                    ('returns', 'Returns'),
                    ('vendor_employees', 'Vendor Employees'),
                    ('inventory', 'Inventory'),
                    ('orders', 'Orders'),
                    ('inquiries', 'Inquiries'),
                    ('analytics', 'Analytics'),
                    ('notifications', 'Notifications'),
                ],
                max_length=30,
            ),
        ),
    ]
