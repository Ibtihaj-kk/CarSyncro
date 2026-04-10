from django.core.management.base import BaseCommand
from admin_panel.page_models import Page, NavigationLocation, NavigationItem, Redirect, MediaReference
from django.contrib.auth import get_user_model
from django.utils import timezone
import random

User = get_user_model()

class Command(BaseCommand):
    help = 'Generates demo data for the platform CMS (Pages, Navigation, Redirects, Media)'

    def handle(self, *args, **kwargs):
        # 1. Get or create a superuser for tracking
        user = User.objects.filter(is_superuser=True).first()
        if not user:
            user = User.objects.create_superuser('admin_demo', 'admin@example.com', 'password')
            self.stdout.write(self.style.SUCCESS('Created superuser "admin_demo" for demo data ownership.'))

        # 2. Pages
        self.stdout.write('Generating Pages...')
        pages_data = [
            {'title': 'Home', 'full_path': '/home-demo', 'template_type': 'landing_page', 'status': 'published'},
            {'title': 'About Us', 'full_path': '/about-demo', 'template_type': 'support_article', 'status': 'published'},
            {'title': 'Products', 'full_path': '/products-demo', 'template_type': 'product_overview', 'status': 'published'},
            {'title': 'Brakes', 'full_path': '/products-demo/brakes', 'template_type': 'product_overview', 'status': 'draft'},
            {'title': 'Contact', 'full_path': '/contact-demo', 'template_type': 'landing_page', 'status': 'published'},
            {'title': 'FAQ', 'full_path': '/faq-demo', 'template_type': 'support_article', 'status': 'ready_for_review'},
        ]
        
        pages = {}
        for p_data in pages_data:
            page, created = Page.objects.get_or_create(
                full_path=p_data['full_path'],
                defaults={
                    'title': p_data['title'],
                    'template_type': p_data['template_type'],
                    'status': p_data['status'],
                    'created_by': user,
                    'modified_by': user,
                    'published_at': timezone.now() if p_data['status'] == 'published' else None
                }
            )
            pages[p_data['full_path']] = page
        
        # 3. Navigation
        self.stdout.write('Generating Navigation...')
        header_loc, _ = NavigationLocation.objects.get_or_create(
            name='Header Menu', 
            key='header_menu',
            defaults={'description': 'Main top navigation'}
        )
        footer_loc, _ = NavigationLocation.objects.get_or_create(
            name='Footer Menu', 
            key='footer_menu',
            defaults={'description': 'Bottom links'}
        )

        nav_items = [
            {'location': header_loc, 'title': 'Home', 'page': pages['/home-demo'], 'order': 1},
            {'location': header_loc, 'title': 'Products', 'page': pages['/products-demo'], 'order': 2},
            {'location': header_loc, 'title': 'About', 'page': pages['/about-demo'], 'order': 3},
            {'location': footer_loc, 'title': 'Contact Us', 'page': pages['/contact-demo'], 'order': 1},
            {'location': footer_loc, 'title': 'FAQ', 'page': pages['/faq-demo'], 'order': 2},
        ]
        
        for item in nav_items:
            NavigationItem.objects.get_or_create(
                location=item['location'],
                title=item['title'],
                defaults={
                    'page': item['page'],
                    'link_type': 'internal',
                    'order': item['order']
                }
            )

        # 4. Redirects
        self.stdout.write('Generating Redirects...')
        redirects = [
            ('/old-home', '/home-demo', 301),
            ('/about-us-old', '/about-demo', 301),
            ('/products/old-brakes', '/products-demo/brakes', 302),
            ('/faq-2022', '/faq-demo', 301),
        ]
        for old_path, new_path, r_type in redirects:
            Redirect.objects.get_or_create(
                old_path=old_path,
                defaults={
                    'new_path': new_path,
                    'redirect_type': r_type,
                    'created_by': user,
                    'hit_count': random.randint(0, 100)
                }
            )

        # 5. Media Library (Dummy References)
        self.stdout.write('Generating Media References...')
        media_data = [
            {'file_path': 'uploads/hero-banner.jpg', 'file_type': 'image', 'size': 1024 * 150, 'refs': 3},
            {'file_path': 'uploads/about-team.jpg', 'file_type': 'image', 'size': 1024 * 300, 'refs': 1},
            {'file_path': 'uploads/promo-video.mp4', 'file_type': 'video', 'size': 1024 * 1024 * 5, 'refs': 2},
            {'file_path': 'uploads/old-banner.jpg', 'file_type': 'image', 'size': 1024 * 200, 'refs': 0},
            {'file_path': 'uploads/brakes-spec.pdf', 'file_type': 'document', 'size': 1024 * 50, 'refs': 0},
        ]
        
        for m in media_data:
            ref, created = MediaReference.objects.get_or_create(
                file_path=m['file_path'],
                defaults={
                    'file_type': m['file_type'],
                    'file_size': m['size'],
                    'reference_count': m['refs'],
                    'orphaned_since': timezone.now() if m['refs'] == 0 else None
                }
            )

        self.stdout.write(self.style.SUCCESS('Successfully generated platform demo data!'))