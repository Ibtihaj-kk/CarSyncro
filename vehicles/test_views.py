from django.shortcuts import render
from django.http import HttpResponse
from django.urls import reverse

def test_vehicle_dashboard(request):
    """Test view for vehicle dashboard template"""
    context = {
        'stats': {
            'vehicle_inventory_value': 1250000,
            'active_vehicles_count': 24,
            'total_vehicles_in_stock': 32,
            'available_vehicles': 28,
            'monthly_vehicle_sales': 450000,
            'sales_growth': 12.5,
            'avg_days_on_market': 18
        }
    }
    # Add URL context to avoid template errors
    context.update({
        'vendor_vehicle_list_url': '/vehicles/test/list/',
        'vendor_vehicle_create_url': '/vehicles/test/add/'
    })
    return render(request, 'vendors/vehicle_dashboard.html', context)

def test_vehicle_list(request):
    """Test view for vehicle list template"""
    # Sample vehicle data for testing
    vehicles = [
        {
            'id': 1,
            'make': 'Toyota',
            'model': 'Camry',
            'year': 2023,
            'trim': 'LE',
            'price': 25000,
            'mileage': 15000,
            'fuel_type': 'Petrol',
            'transmission': 'Automatic',
            'engine_size': '2.5L',
            'color': 'White',
            'stock_number': 'TOY12345',
            'status': 'published',
            'main_image': None,
            'created_at': '2026-01-15'
        },
        {
            'id': 2,
            'make': 'Honda',
            'model': 'Civic',
            'year': 2022,
            'trim': 'EX',
            'price': 22000,
            'mileage': 22000,
            'fuel_type': 'Petrol',
            'transmission': 'CVT',
            'engine_size': '1.8L',
            'color': 'Blue',
            'stock_number': 'HON67890',
            'status': 'draft',
            'main_image': None,
            'created_at': '2026-01-20'
        },
        {
            'id': 3,
            'make': 'Ford',
            'model': 'F-150',
            'year': 2024,
            'trim': 'XLT',
            'price': 42000,
            'mileage': 5000,
            'fuel_type': 'Petrol',
            'transmission': 'Automatic',
            'engine_size': '3.5L V6',
            'color': 'Black',
            'stock_number': 'FOR11223',
            'status': 'published',
            'main_image': None,
            'created_at': '2026-02-01'
        }
    ]
    
    context = {
        'vehicles': vehicles,
        'has_other_pages': False
    }
    return render(request, 'vendors/vehicle_list.html', context)

def test_vehicle_detail(request, vehicle_id=1):
    """Test view for vehicle detail template"""
    vehicle = {
        'id': vehicle_id,
        'make': 'Toyota',
        'model': 'Camry',
        'year': 2023,
        'trim': 'LE',
        'vin': '4T1BF1FKXJU123456',
        'stock_number': 'TOY12345',
        'description': 'Well-maintained Toyota Camry with low mileage. One owner, no accidents, full service history. Features include leather seats, navigation, and premium audio system.',
        'price': 25000,
        'mileage': 15000,
        'currency': 'USD',
        'condition': 'used',
        'fuel_type': 'Petrol',
        'transmission': 'Automatic',
        'engine_size': '2.5L',
        'horsepower': 203,
        'color': 'White',
        'status': 'published',
        'features': ['Air Conditioning', 'Power Windows', 'Navigation', 'Backup Camera', 'Leather Seats', 'Sunroof'],
        'main_image': None,
        'gallery_images': [],
        'vendor': {'name': 'Premium Auto Sales'},
        'created_at': '2026-01-15',
        'updated_at': '2026-02-05'
    }
    
    context = {'vehicle': vehicle}
    return render(request, 'vendors/vehicle_detail.html', context)

def test_add_vehicle(request):
    """Test view for add vehicle form"""
    return render(request, 'vendors/add_vehicle.html')

def test_vehicle_manual_sale(request):
    """Test view for vehicle manual sale"""
    return render(request, 'vendors/vehicle_manual_sale.html')

def test_vehicle_orders(request):
    """Test view for vehicle orders"""
    return render(request, 'vendors/vehicle_orders.html')

def test_vehicle_order_detail(request, order_id=1):
    """Test view for vehicle order detail"""
    return render(request, 'vendors/vehicle_order_details.html')