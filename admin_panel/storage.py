from django.core.files.storage import FileSystemStorage
from admin_panel.page_models import MediaReference, guess_file_type

class TrackedFileSystemStorage(FileSystemStorage):
    """
    Custom storage backend that automatically registers uploaded files
    into the MediaReference tracking system.
    """
    def save(self, name, content, max_length=None):
        saved_name = super().save(name, content, max_length)
        
        # Create initial reference
        MediaReference.objects.get_or_create(
            file_path=saved_name,
            defaults={
                'file_type': guess_file_type(saved_name),
                'file_size': content.size,
                'reference_count': 0 # Will be updated by signals if actually used
            }
        )
        
        return saved_name
    
    def delete(self, name):
        # Don't actually delete if still referenced
        try:
            ref = MediaReference.objects.get(file_path=name)
            if ref.reference_count > 0:
                # File is currently in use, block deletion
                return False
            # Otherwise, allow deletion and remove tracking record
            ref.delete()
        except MediaReference.DoesNotExist:
            pass
        
        return super().delete(name)