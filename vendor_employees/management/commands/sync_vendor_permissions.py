from django.core.management.base import BaseCommand
from vendor_employees.permissions import ensure_default_permissions, ensure_default_roles
from business_partners.models import BusinessPartner

class Command(BaseCommand):
    help = 'Syncs vendor permissions and default roles for all vendors'

    def handle(self, *args, **options):
        self.stdout.write('Syncing global default permissions...')
        ensure_default_permissions()
        
        vendors = BusinessPartner.objects.filter(vendor_profile__isnull=False)
        self.stdout.write(f'Syncing roles and permissions for {vendors.count()} vendors...')
        
        for vendor in vendors:
            self.stdout.write(f'Syncing vendor: {vendor.name}')
            ensure_default_roles(vendor)
            
        self.stdout.write(self.style.SUCCESS('Successfully synced vendor permissions'))
