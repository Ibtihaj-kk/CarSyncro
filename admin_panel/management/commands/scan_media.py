import os
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.core.files.storage import default_storage
from django.utils import timezone
from admin_panel.page_models import MediaReference, COMPONENT_REGISTRY, Page

class Command(BaseCommand):
    help = 'Scan all pages and components for media references and update MediaReference counts'
    
    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would be done without doing it')
        parser.add_argument('--clean-orphaned', action='store_true', help='Clean up orphaned files')
        parser.add_argument('--days', type=int, default=30, help='Orphaned for X days threshold')
    
    def handle(self, *args, **options):
        dry_run = options['dry_run']
        self.stdout.write(f"Running in {'DRY RUN' if dry_run else 'LIVE'} mode")
        
        if not dry_run:
            MediaReference.objects.update(reference_count=0)
        
        media_references = self.scan_components()
        
        for path, count in media_references.items():
            if not path:
                continue
                
            file_type = self.get_file_type(path)
            ref, created = MediaReference.objects.get_or_create(
                file_path=path,
                defaults={
                    'file_type': file_type,
                    'reference_count': count,
                    'file_size': self.get_file_size(path)
                }
            )
            
            if not created and not dry_run:
                ref.reference_count = count
                ref.last_scanned = timezone.now()
                # If it was orphaned but now has references, clear orphaned_since
                if count > 0 and ref.orphaned_since:
                    ref.orphaned_since = None
                ref.save()
            
            self.stdout.write(f"{path}: {count} references")
        
        if options['clean_orphaned']:
            self.clean_orphaned_files(dry_run, options['days'])
            
    def get_file_type(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg']:
            return 'image'
        elif ext in ['.mp4', '.webm', '.mov']:
            return 'video'
        return 'document'
        
    def get_file_size(self, path):
        try:
            if default_storage.exists(path):
                return default_storage.size(path)
        except Exception:
            pass
        return 0

    def scan_components(self):
        """Scans all active components for their media paths."""
        media_counts = {}
        
        # Iterate over all registered component models
        for comp_name, model_class in COMPONENT_REGISTRY.items():
            # Only scan active components
            for instance in model_class.objects.filter(is_active=True):
                # We expect components to have a method `extract_media_paths`
                if hasattr(instance, 'extract_media_paths'):
                    paths = instance.extract_media_paths()
                    for path in paths:
                        if path:
                            media_counts[path] = media_counts.get(path, 0) + 1
                            
        return media_counts

    def clean_orphaned_files(self, dry_run, days_threshold):
        cutoff_date = timezone.now() - timedelta(days=days_threshold)
        
        orphaned = MediaReference.objects.filter(
            reference_count=0,
            last_scanned__lt=cutoff_date
        )
        
        self.stdout.write(f"Found {orphaned.count()} orphaned files exceeding {days_threshold} days.")
        
        for ref in orphaned:
            if not dry_run:
                if default_storage.exists(ref.file_path):
                    # Move to archive folder
                    archive_path = f"archive/{ref.file_path}"
                    
                    try:
                        # Copy to archive
                        default_storage.save(archive_path, default_storage.open(ref.file_path))
                        # Delete original
                        default_storage.delete(ref.file_path)
                        
                        ref.orphaned_since = timezone.now()
                        ref.save()
                        self.stdout.write(f"Archived: {ref.file_path}")
                    except Exception as e:
                        self.stdout.write(self.style.ERROR(f"Failed to archive {ref.file_path}: {e}"))
            else:
                self.stdout.write(f"Would archive: {ref.file_path}")