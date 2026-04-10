import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('admin_panel', '0017_formsubmission'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ModuleRefreshOperation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('module', models.CharField(choices=[('platform', 'Platform'), ('vehicle', 'Vehicle'), ('users', 'Users')], max_length=30)),
                ('action', models.CharField(choices=[('refresh', 'Refresh'), ('rollback', 'Rollback')], default='refresh', max_length=20)),
                ('status', models.CharField(choices=[('pending', 'Pending'), ('success', 'Success'), ('failed', 'Failed')], default='pending', max_length=20)),
                ('protect_privileged_accounts', models.BooleanField(default=True)),
                ('dry_run', models.BooleanField(default=False)),
                ('snapshot', models.JSONField(blank=True, default=dict)),
                ('result', models.JSONField(blank=True, default=dict)),
                ('error_message', models.TextField(blank=True)),
                ('started_at', models.DateTimeField(auto_now_add=True)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
                ('is_reverted', models.BooleanField(default=False)),
                ('rolled_back_at', models.DateTimeField(blank=True, null=True)),
                ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='module_refresh_requests', to=settings.AUTH_USER_MODEL)),
                ('rollback_of', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rollback_entries', to='admin_panel.modulerefreshoperation')),
                ('rolled_back_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='module_refresh_rollbacks', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-started_at'],
            },
        ),
        migrations.AddIndex(
            model_name='modulerefreshoperation',
            index=models.Index(fields=['module', 'status'], name='admin_panel_module_8b09c5_idx'),
        ),
        migrations.AddIndex(
            model_name='modulerefreshoperation',
            index=models.Index(fields=['action', 'status'], name='admin_panel_action_d72b8d_idx'),
        ),
        migrations.AddIndex(
            model_name='modulerefreshoperation',
            index=models.Index(fields=['started_at'], name='admin_panel_started_4a893f_idx'),
        ),
    ]
