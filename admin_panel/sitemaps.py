from django.contrib.sitemaps import Sitemap
from .page_models import Page

class PageSitemap(Sitemap):
    changefreq = 'weekly'
    protocol = 'https'

    def items(self):
        return Page.objects.filter(status='published', robots_index=True)

    def lastmod(self, obj):
        return obj.published_at or obj.modified_at

    def location(self, obj):
        return obj.full_path

    def priority(self, obj):
        return obj.sitemap_priority
