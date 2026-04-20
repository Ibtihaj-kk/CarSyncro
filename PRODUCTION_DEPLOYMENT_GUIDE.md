# CarSyncro Production Deployment Guide

## Pre-Deployment Checklist

### ✅ Critical Fixes Completed
- [x] Redis cache configured and tested
- [x] Email configuration typo fixed
- [x] Transaction safety added to vendor onboarding
- [x] Print statements replaced with logging
- [x] Race conditions improved with logging
- [x] Blocking API calls optimized

### 🔧 Production Configuration Required

#### 1. Environment Variables (.env)
```bash
# Security
SECRET_KEY=your-50-character-random-secret-key-here
DEBUG=False
ALLOWED_HOSTS=your-domain.com,www.your-domain.com

# Database
DB_ENGINE=django.db.backends.postgresql
DB_NAME=carsyncro_prod
DB_USER=carsyncro_user
DB_PASSWORD=strong-password-here
DB_HOST=localhost
DB_PORT=5432

# Redis (already configured, just verify)
REDIS_URL=redis://127.0.0.1:6379/1

# Email
EMAIL_HOST=smtp.gmail.com  # or your SMTP provider
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your-email@gmail.com
EMAIL_HOST_PASSWORD=your-app-password-here
DEFAULT_FROM_EMAIL=noreply@your-domain.com

# Site URLs
SITE_URL=https://your-domain.com
FRONTEND_URL=https://your-domain.com

# Security
CSRF_COOKIE_SECURE=True
SESSION_COOKIE_SECURE=True
```

#### 2. Generate Secure SECRET_KEY
```python
# Run this in Python shell
from django.core.management.utils import get_random_secret_key
print(get_random_secret_key())
```

#### 3. SSL/HTTPS Configuration
For production, you MUST use HTTPS. Options:

**Option A: Let's Encrypt (Free)**
```bash
# Install Certbot
sudo apt install certbot python3-certbot-nginx

# Get certificate
sudo certbot --nginx -d your-domain.com -d www.your-domain.com
```

**Option B: Cloudflare SSL**
- Enable "Full" SSL mode in Cloudflare
- Use Cloudflare's origin certificate

#### 4. Update Settings for Production
In `yallamotor_project/settings.py`, ensure these are set:

```python
# Security settings (already in your settings.py, just verify)
SECURE_SSL_REDIRECT = True  # Add this
SECURE_HSTS_SECONDS = 31536000  # 1 year
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# Already set correctly:
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SECURE = True
X_FRAME_OPTIONS = 'DENY'
```

### 📊 Database Setup

```bash
# Create PostgreSQL database
sudo -u postgres psql
CREATE DATABASE carsyncro_prod;
CREATE USER carsyncro_user WITH PASSWORD 'strong-password';
GRANT ALL PRIVILEGES ON DATABASE carsyncro_prod TO carsyncro_user;
\q

# Run migrations
python manage.py migrate

# Create superuser
python manage.py createsuperuser
```

### 🗄️ Media & Static Files

```bash
# Collect static files
python manage.py collectstatic --noinput

# Create media directory
sudo mkdir -p /var/www/carsyncro/media
sudo chown -R www-data:www-data /var/www/carsyncro/media
```

### 🚀 Deployment with Gunicorn & Nginx

#### 1. Install Gunicorn
```bash
pip install gunicorn
```

#### 2. Create Gunicorn Service
Create `/etc/systemd/system/carsyncro.service`:
```ini
[Unit]
Description=carsyncro daemon
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=/var/www/carsyncro
ExecStart=/var/www/carsyncro/venv/bin/gunicorn \
    --access-logfile - \
    --workers 3 \
    --bind unix:/var/www/carsyncro/carsyncro.sock \
    yallamotor_project.wsgi:application

[Install]
WantedBy=multi-user.target
```

#### 3. Configure Nginx
Create `/etc/nginx/sites-available/carsyncro`:
```nginx
upstream carsyncro_server {
    server unix:/var/www/carsyncro/carsyncro.sock fail_timeout=0;
}

server {
    listen 80;
    server_name your-domain.com www.your-domain.com;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name your-domain.com www.your-domain.com;

    ssl_certificate /etc/letsencrypt/live/your-domain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/your-domain.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;

    client_max_body_size 100M;

    location /static/ {
        alias /var/www/carsyncro/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    location /media/ {
        alias /var/www/carsyncro/media/;
        expires 7d;
    }

    location / {
        proxy_pass http://carsyncro_server;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        
        # Timeouts
        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }
}
```

#### 4. Enable and Start Services
```bash
# Enable Nginx site
sudo ln -s /etc/nginx/sites-available/carsyncro /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx

# Start Gunicorn
sudo systemctl daemon-reload
sudo systemctl start carsyncro
sudo systemctl enable carsyncro
```

### 🔍 Monitoring & Logging

#### 1. Set Up Log Rotation
Create `/etc/logrotate.d/carsyncro`:
```
/var/www/carsyncro/logs/*.log {
    daily
    missingok
    rotate 14
    compress
    delaycompress
    notifempty
    create 0640 www-data www-data
    sharedscripts
    postrotate
        sudo systemctl reload carsyncro > /dev/null 2>&1 || true
    endscript
}
```

#### 2. Set Up Monitoring (Optional but Recommended)
```bash
# Install Sentry SDK
pip install sentry-sdk

# Add to settings.py
import sentry_sdk
from sentry_sdk.integrations.django import DjangoIntegration

sentry_sdk.init(
    dsn="your-sentry-dsn",
    integrations=[DjangoIntegration()],
    traces_sample_rate=0.1,
    send_default_pii=True
)
```

### 🧪 Final Testing Checklist

```bash
# 1. Test Redis connection
python manage.py shell -c "from django.core.cache import cache; cache.set('test', 'ok'); print(cache.get('test'))"

# 2. Test database connection
python manage.py dbshell <<< "SELECT 1;"

# 3. Test email (dry run)
python manage.py shell -c "from django.core.mail import send_mail; send_mail('Test', 'Test message', 'test@your-domain.com', ['your-email@test.com'])"

# 4. Test vendor registration flow
# - Complete registration at /business-partners/registration/
# - Verify email is received
# - Check logs for errors

# 5. Load test (optional)
pip install locust
# Create locustfile.py and run load tests
```

### 🚨 Rollback Plan

Keep these ready:
```bash
# Database backup
pg_dump carsyncro_prod > backup_$(date +%Y%m%d).sql

# Restore from backup
psql carsyncro_prod < backup_20260420.sql

# Rollback code
cd /var/www/carsyncro
git revert HEAD
sudo systemctl restart carsyncro
```

### 📈 Performance Optimization (Post-Launch)

1. **Database Optimization**
   ```sql
   -- Add indexes for frequently queried fields
   CREATE INDEX idx_business_partner_status ON business_partners_businesspartner(status);
   CREATE INDEX idx_vendor_application_status ON business_partners_vendorapplication(status);
   ```

2. **Query Optimization**
   - Use `select_related()` and `prefetch_related()` in views
   - Add database indexes for search fields
   - Monitor slow queries with Django Debug Toolbar (dev only)

3. **Caching Strategy**
   - Cache expensive queries (vendor profiles, product catalogs)
   - Use Redis for session storage
   - Set appropriate cache timeouts

### 🆘 Troubleshooting

#### Issue: Redis Connection Refused
```bash
# Check if Redis is running
docker ps | grep redis

# Restart Redis
docker restart redis-carsyncro

# Check logs
docker logs redis-carsyncro
```

#### Issue: Static Files Not Loading
```bash
# Re-collect static files
python manage.py collectstatic --noinput --clear

# Check permissions
sudo chown -R www-data:www-data /var/www/carsyncro/staticfiles
```

#### Issue: Email Not Sending
```bash
# Test SMTP connection
python manage.py shell -c "
from django.core.mail import get_connection
connection = get_connection()
print('Connection:', connection.open())
"
```

#### Issue: 502 Bad Gateway
```bash
# Check Gunicorn status
sudo systemctl status carsyncro

# Check Gunicorn logs
sudo journalctl -u carsyncro -f

# Check Nginx logs
sudo tail -f /var/log/nginx/error.log
```

### 📞 Support & Maintenance

- **Daily**: Check error logs
- **Weekly**: Review performance metrics
- **Monthly**: Database optimization, backup verification
- **Quarterly**: Security updates, dependency updates

---

## Summary

Your CarSyncro platform is now ready for production deployment! Follow this guide step-by-step, and you'll have a stable, secure, and performant application.

**Key Points:**
- ✅ Redis is configured and working
- ✅ Critical bugs are fixed
- ✅ Logging is in place
- ⚠️ SSL/HTTPS is required
- ⚠️ Environment variables must be set
- ⚠️ Regular backups are essential

**Next Steps:**
1. Set up SSL certificate
2. Configure production environment variables
3. Deploy to production server
4. Test all critical flows
5. Monitor and maintain

Good luck with your launch! 🚀