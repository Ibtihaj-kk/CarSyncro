from django import forms
from django.db.models import Q
from django.utils import timezone

from business_partners.catalog_models import CatalogItem
from listings.models import ConditionType, ListingStatus, VehicleListing
from parts.models import Brand as MasterMakeBrand
from vehicles.models import Brand, FuelType, TransmissionType, VehicleCategory, VehicleMake, VehicleModel


class UserSellCarForm(forms.ModelForm):
    DEFAULT_FUEL_TYPES = ['Petrol', 'Diesel', 'Hybrid', 'Electric']
    DEFAULT_TRANSMISSION_TYPES = ['Automatic', 'Manual', 'CVT']
    VEHICLE_TYPE_CHOICES = [
        ('new', 'New'),
        ('used', 'Used'),
        ('certified_pre_owned', 'Certified Pre-Owned'),
        ('demo', 'Demo'),
    ]
    DEFAULT_DOOR_CHOICES = ['2', '3', '4', '5', '6']
    DRIVETRAIN_VALUE_MAP = {
        'fwd': ('fwd', 'Front-Wheel Drive'),
        'front wheel drive': ('fwd', 'Front-Wheel Drive'),
        'front-wheel drive': ('fwd', 'Front-Wheel Drive'),
        'rwd': ('rwd', 'Rear-Wheel Drive'),
        'rear wheel drive': ('rwd', 'Rear-Wheel Drive'),
        'rear-wheel drive': ('rwd', 'Rear-Wheel Drive'),
        'awd': ('awd', 'All-Wheel Drive'),
        'all wheel drive': ('awd', 'All-Wheel Drive'),
        'all-wheel drive': ('awd', 'All-Wheel Drive'),
        '4wd': ('4wd', '4-Wheel Drive'),
        '4 wheel drive': ('4wd', '4-Wheel Drive'),
        '4-wheel drive': ('4wd', '4-Wheel Drive'),
    }

    @staticmethod
    def _preferred_catalog_choice_value(values):
        normalized_values = sorted(
            {
                str(value).strip()
                for value in values
                if value and str(value).strip()
            },
            key=lambda value: (value.lower(), value)
        )
        if not normalized_values:
            return ''
        for value in normalized_values:
            if value == value.title():
                return value
        for value in normalized_values:
            if value.isupper():
                return value
        return normalized_values[0]

    @staticmethod
    def _build_choice_value_map(choices):
        return {
            str(choice_value).strip().casefold(): choice_value
            for choice_value, _ in choices
            if str(choice_value).strip()
        }

    def _normalize_choice_input(self, field_name, value):
        normalized_value = str(value or '').strip()
        if not normalized_value:
            return normalized_value
        choice_map = getattr(self, f'{field_name}_choice_value_map', {})
        return choice_map.get(normalized_value.casefold(), normalized_value)

    class Meta:
        model = VehicleListing
        fields = [
            'title',
            'make',
            'model',
            'trim',
            'year',
            'condition',
            'body_type',
            'doors',
            'exterior_color',
            'interior_color',
            'kilometers',
            'fuel_type',
            'transmission',
            'engine_type',
            'engine_size',
            'horsepower',
            'torque',
            'drivetrain',
            'fuel_economy_city',
            'fuel_economy_highway',
            'top_speed',
            'acceleration_0_60',
            'price',
            'location_city',
            'location_state',
            'location_country',
            'vin',
            'description',
            'status',
            'number_plate',
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-input', 'placeholder': 'e.g., 2022 Toyota Corolla XLI'}),
            'make': forms.Select(attrs={'class': 'form-input'}),
            'model': forms.Select(attrs={'class': 'form-input'}),
            'trim': forms.Select(attrs={'class': 'form-input'}),
            'year': forms.Select(attrs={'class': 'form-input'}),
            'condition': forms.Select(attrs={'class': 'form-input'}),
            'body_type': forms.Select(attrs={'class': 'form-input'}),
            'doors': forms.NumberInput(attrs={'class': 'form-input', 'min': 2, 'max': 6}),
            'exterior_color': forms.TextInput(attrs={'class': 'form-input'}),
            'interior_color': forms.TextInput(attrs={'class': 'form-input'}),
            'kilometers': forms.NumberInput(attrs={'class': 'form-input', 'min': 0}),
            'fuel_type': forms.Select(attrs={'class': 'form-input'}),
            'transmission': forms.Select(attrs={'class': 'form-input'}),
            'engine_type': forms.Select(attrs={'class': 'form-input'}),
            'engine_size': forms.NumberInput(attrs={'class': 'form-input', 'step': '0.1', 'min': 0}),
            'horsepower': forms.NumberInput(attrs={'class': 'form-input', 'min': 0}),
            'torque': forms.NumberInput(attrs={'class': 'form-input', 'min': 0}),
            'drivetrain': forms.Select(attrs={'class': 'form-input'}),
            'fuel_economy_city': forms.NumberInput(attrs={'class': 'form-input', 'min': 0}),
            'fuel_economy_highway': forms.NumberInput(attrs={'class': 'form-input', 'min': 0}),
            'top_speed': forms.NumberInput(attrs={'class': 'form-input', 'min': 0}),
            'acceleration_0_60': forms.NumberInput(attrs={'class': 'form-input', 'step': '0.1', 'min': 0}),
            'price': forms.NumberInput(attrs={'class': 'form-input', 'step': '0.01', 'min': 0}),
            'location_city': forms.TextInput(attrs={'class': 'form-input'}),
            'location_state': forms.TextInput(attrs={'class': 'form-input'}),
            'location_country': forms.TextInput(attrs={'class': 'form-input'}),
            'vin': forms.TextInput(attrs={'class': 'form-input'}),
            'description': forms.Textarea(attrs={'class': 'form-input', 'rows': 5}),
            'status': forms.Select(attrs={'class': 'form-input'}),
            'number_plate': forms.TextInput(attrs={'class': 'form-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        catalog_queryset = CatalogItem.objects.select_related('category').filter(
            Q(vehicle_type__isnull=False) | Q(category__isnull=True)
        )
        catalog_items = list(catalog_queryset)
        catalog_make_names = sorted(
            {
                item.make.strip()
                for item in catalog_items
                if item.make and item.make.strip()
            },
            key=lambda value: value.lower()
        )

        master_make_names = sorted(
            {
                value.strip()
                for value in MasterMakeBrand.objects.filter(is_active=True).exclude(name__isnull=True).exclude(name__exact='').values_list('name', flat=True)
                if value and str(value).strip()
            },
            key=lambda value: value.lower()
        )

        all_make_names = sorted(set(catalog_make_names) | set(master_make_names), key=lambda value: value.lower())
        if all_make_names:
            for make_name in all_make_names:
                brand_obj, created = Brand.objects.get_or_create(
                    name=make_name,
                    defaults={'is_active': True},
                )
                if not created and not brand_obj.is_active:
                    brand_obj.is_active = True
                    brand_obj.save(update_fields=['is_active'])

        self.catalog_model_names = sorted(
            {
                item.model.strip()
                for item in catalog_items
                if item.model and item.model.strip()
            },
            key=lambda value: value.lower()
        )
        catalog_make_model_pairs = [
            (item.make.strip(), item.model.strip())
            for item in catalog_items
            if item.make and item.make.strip() and item.model and item.model.strip()
        ]
        self.catalog_make_model_pairs = catalog_make_model_pairs
        dynamic_attribute_fields = [
            'vehicle_category',
            'doors',
            'fuel_type',
            'transmission_type',
            'drivetrain_td',
        ]
        catalog_dynamic_options = {field_name: set() for field_name in dynamic_attribute_fields}
        for item in catalog_items:
            attribute_options = item.attribute_options or {}
            for field_name in dynamic_attribute_fields:
                raw_value = attribute_options.get(field_name)
                if raw_value in (None, ''):
                    continue
                if isinstance(raw_value, list):
                    values = raw_value
                else:
                    values = str(raw_value).split(',')
                for value in values:
                    normalized = str(value).strip()
                    if normalized:
                        catalog_dynamic_options[field_name].add(normalized)

        self.catalog_dynamic_options = {
            field_name: sorted(values, key=lambda value: value.lower())
            for field_name, values in catalog_dynamic_options.items()
        }
        self.catalog_year_values = sorted(
            {
                int(item.year)
                for item in catalog_items
                if item.year is not None
            },
            reverse=True
        )
        catalog_vehicle_type_values_by_key = {}
        for item in catalog_items:
            raw_vehicle_type = item.vehicle_type
            if not raw_vehicle_type:
                continue
            normalized_vehicle_type = str(raw_vehicle_type).strip()
            if not normalized_vehicle_type:
                continue
            catalog_vehicle_type_values_by_key.setdefault(normalized_vehicle_type.casefold(), []).append(normalized_vehicle_type)

        self.catalog_vehicle_type_values = sorted(
            filter(
                None,
                (
                    self._preferred_catalog_choice_value(values)
                    for values in catalog_vehicle_type_values_by_key.values()
                ),
            ),
            key=lambda value: value.lower()
        )
        self.catalog_trim_values = sorted(
            {
                item.trim.strip()
                for item in catalog_items
                if item.trim and item.trim.strip()
            },
            key=lambda value: value.lower()
        )
        self.catalog_engine_values = sorted(
            {
                item.engine.strip()
                for item in catalog_items
                if item.engine and item.engine.strip()
            },
            key=lambda value: value.lower()
        )
        self.catalog_category_names = self.catalog_dynamic_options.get('vehicle_category', [])

        make_queryset = Brand.objects.filter(is_active=True)
        if all_make_names:
            make_queryset = make_queryset.filter(name__in=all_make_names)
        make_queryset = make_queryset.order_by('name')
        self.fields['make'].queryset = make_queryset
        selected_make_id = None
        selected_make_name = None
        if self.data.get('make'):
            selected_make_id = self.data.get('make')
        elif getattr(self.instance, 'make_id', None):
            selected_make_id = self.instance.make_id
        if selected_make_id:
            selected_make_obj = Brand.objects.filter(pk=selected_make_id).first()
            if selected_make_obj:
                selected_make_name = selected_make_obj.name

        for catalog_make, catalog_model in catalog_make_model_pairs:
            vehicle_make_obj, _ = VehicleMake.objects.get_or_create(
                name=catalog_make,
                defaults={'is_active': True},
            )
            if vehicle_make_obj and not vehicle_make_obj.is_active:
                vehicle_make_obj.is_active = True
                vehicle_make_obj.save(update_fields=['is_active'])

            if not vehicle_make_obj:
                continue
            model_obj, _ = VehicleModel.objects.get_or_create(
                brand=vehicle_make_obj,
                name=catalog_model,
                defaults={'is_active': True},
            )
            if model_obj and not model_obj.is_active:
                model_obj.is_active = True
                model_obj.save(update_fields=['is_active'])

        model_queryset = VehicleModel.objects.filter(is_active=True)
        if self.catalog_model_names:
            model_filter = Q()
            for model_name in self.catalog_model_names:
                model_filter |= Q(name__iexact=model_name)
            model_queryset = model_queryset.filter(model_filter)
        else:
            model_queryset = model_queryset.none()
        if selected_make_name:
            make_filtered_queryset = model_queryset.filter(brand__name__iexact=selected_make_name)
            if make_filtered_queryset.exists():
                model_queryset = make_filtered_queryset
        self.fields['model'].queryset = model_queryset.order_by('name')

        catalog_items_by_make_model = {}
        for item in catalog_items:
            make_name = (item.make or '').strip()
            model_name = (item.model or '').strip()
            if not make_name or not model_name:
                continue
            key = (make_name.lower(), model_name.lower())
            bucket = catalog_items_by_make_model.setdefault(
                key,
                {'years': set(), 'trims': set(), 'engines': set()}
            )
            if item.year is not None:
                bucket['years'].add(str(item.year))
            if item.trim and item.trim.strip():
                bucket['trims'].add(item.trim.strip())
            if item.engine and item.engine.strip():
                bucket['engines'].add(item.engine.strip())

        self.catalog_model_options_by_make_id = {}
        self.catalog_model_details_by_make_id = {}

        for make_obj in make_queryset:
            make_models = list(
                VehicleModel.objects.filter(
                    is_active=True,
                    brand__name__iexact=make_obj.name
                ).order_by('name')
            )
            self.catalog_model_options_by_make_id[str(make_obj.id)] = [
                {'id': str(model.id), 'name': model.name}
                for model in make_models
            ]

            make_model_details = {}
            for model in make_models:
                detail_key = (make_obj.name.lower(), model.name.lower())
                detail = catalog_items_by_make_model.get(detail_key, {})
                make_model_details[str(model.id)] = {
                    'years': sorted(detail.get('years', set()), key=lambda value: int(value), reverse=True),
                    'trims': sorted(detail.get('trims', set()), key=lambda value: value.lower()),
                    'engines': sorted(detail.get('engines', set()), key=lambda value: value.lower()),
                }
            self.catalog_model_details_by_make_id[str(make_obj.id)] = make_model_details

        if self.catalog_trim_values:
            self.fields['trim'].choices = [('', 'Select Trim')] + [(value, value) for value in self.catalog_trim_values]
        else:
            self.fields['trim'].choices = [('', 'Select Trim')]

        if self.catalog_year_values:
            self.fields['year'].choices = [('', 'Select Year')] + [(value, value) for value in self.catalog_year_values]
        else:
            self.fields['year'].choices = [('', 'Select Year')]

        fuel_seed_values = self.catalog_dynamic_options.get('fuel_type') or self.DEFAULT_FUEL_TYPES
        for fuel_name in fuel_seed_values:
            fuel_obj, created = FuelType.objects.get_or_create(name=fuel_name, defaults={'is_active': True})
            if not created and not fuel_obj.is_active:
                fuel_obj.is_active = True
                fuel_obj.save(update_fields=['is_active'])
        if not TransmissionType.objects.exists():
            for transmission_name in self.DEFAULT_TRANSMISSION_TYPES:
                TransmissionType.objects.get_or_create(name=transmission_name, defaults={'is_active': True})

        transmission_seed_values = self.catalog_dynamic_options.get('transmission_type') or self.DEFAULT_TRANSMISSION_TYPES
        for transmission_name in transmission_seed_values:
            transmission_obj, created = TransmissionType.objects.get_or_create(name=transmission_name, defaults={'is_active': True})
            if not created and not transmission_obj.is_active:
                transmission_obj.is_active = True
                transmission_obj.save(update_fields=['is_active'])

        fuel_queryset = FuelType.objects.filter(is_active=True)
        if self.catalog_dynamic_options.get('fuel_type'):
            fuel_queryset = fuel_queryset.filter(name__in=self.catalog_dynamic_options['fuel_type'])
        if not fuel_queryset.exists():
            fuel_queryset = FuelType.objects.all()
        fuel_queryset = fuel_queryset.order_by('name')
        self.fields['fuel_type'].queryset = fuel_queryset

        transmission_queryset = TransmissionType.objects.filter(is_active=True)
        if self.catalog_dynamic_options.get('transmission_type'):
            transmission_queryset = transmission_queryset.filter(name__in=self.catalog_dynamic_options['transmission_type'])
        if not transmission_queryset.exists():
            transmission_queryset = TransmissionType.objects.all()
        transmission_queryset = transmission_queryset.order_by('name')
        self.fields['transmission'].queryset = transmission_queryset
        body_type_queryset = VehicleCategory.objects.filter(is_active=True)
        if self.catalog_category_names:
            existing_category_names = set(body_type_queryset.values_list('name', flat=True))
            for catalog_category_name in self.catalog_category_names:
                if catalog_category_name not in existing_category_names:
                    VehicleCategory.objects.create(
                        name=catalog_category_name,
                        is_active=True,
                    )
                    existing_category_names.add(catalog_category_name)
            body_type_queryset = VehicleCategory.objects.filter(
                is_active=True,
                name__in=self.catalog_category_names
            )
        else:
            body_type_queryset = body_type_queryset.none()
        self.fields['body_type'].queryset = body_type_queryset.order_by('name')
        if self.catalog_dynamic_options.get('doors'):
            door_choices = self.catalog_dynamic_options['doors']
        else:
            door_choices = self.DEFAULT_DOOR_CHOICES
        self.fields['doors'].widget = forms.Select(attrs={'class': 'form-input'})
        self.fields['doors'].choices = [('', 'Select Doors')] + [(value, value) for value in door_choices]
        if self.catalog_engine_values:
            self.fields['engine_type'].choices = [('', 'Select Engine')] + [(value, value) for value in self.catalog_engine_values]
        else:
            self.fields['engine_type'].choices = [('', 'Select Engine')]
        if self.catalog_dynamic_options.get('drivetrain_td'):
            drivetrain_choices = []
            seen_drivetrains = set()
            for value in self.catalog_dynamic_options['drivetrain_td']:
                mapped = self.DRIVETRAIN_VALUE_MAP.get(value.strip().lower())
                if not mapped:
                    continue
                if mapped[0] in seen_drivetrains:
                    continue
                seen_drivetrains.add(mapped[0])
                drivetrain_choices.append(mapped)
            if drivetrain_choices:
                self.fields['drivetrain'].choices = [('', 'Select Drivetrain')] + drivetrain_choices
        if self.catalog_vehicle_type_values:
            self.fields['condition'].choices = [('', 'Select Vehicle Type')] + [
                (value, value) for value in self.catalog_vehicle_type_values
            ]
        else:
            self.fields['condition'].choices = self.VEHICLE_TYPE_CHOICES
        self.condition_choice_value_map = self._build_choice_value_map(self.fields['condition'].choices)
        normalized_initial_condition = self._normalize_choice_input(
            'condition',
            self.initial.get('condition') or getattr(self.instance, 'condition', ''),
        )
        if normalized_initial_condition:
            self.initial['condition'] = normalized_initial_condition
        if self.is_bound:
            raw_condition = self.data.get('condition', '')
            normalized_condition = self._normalize_choice_input('condition', raw_condition)
            if normalized_condition != raw_condition:
                mutable_data = self.data.copy()
                mutable_data['condition'] = normalized_condition
                self.data = mutable_data
        self.fields['status'].choices = [
            (ListingStatus.DRAFT, 'Save'),
            (ListingStatus.PUBLISHED, 'Published'),
        ]
        self.fields['status'].initial = ListingStatus.DRAFT
        self.fields['location_country'].initial = 'UAE'
        self.fields['title'].error_messages['required'] = 'Please enter a listing title.'
        self.fields['make'].error_messages['required'] = 'Please select a make.'
        self.fields['model'].error_messages['required'] = 'Please select a model.'
        self.fields['year'].error_messages['required'] = 'Please provide the vehicle year.'
        self.fields['trim'].error_messages['required'] = 'Please select a trim.'
        self.fields['condition'].error_messages['required'] = 'Please select vehicle condition.'
        self.fields['fuel_type'].error_messages['required'] = 'Please select fuel type.'
        self.fields['transmission'].error_messages['required'] = 'Please select transmission type.'
        self.fields['price'].error_messages['required'] = 'Please enter the sale price.'
        self.fields['location_city'].error_messages['required'] = 'Please enter the city.'
        self.fields['location_country'].error_messages['required'] = 'Please enter the country.'
        self.fields['description'].error_messages['required'] = 'Please enter listing description.'
        self.fields['year'].help_text = 'Allowed range: 1900 to next year.'
        self.fields['kilometers'].help_text = 'Mileage should be a realistic value.'
        self.fields['vin'].help_text = 'VIN must be exactly 17 characters.'
        self.fields['price'].help_text = 'Price must be greater than zero.'
        self.fields['engine_size'].help_text = 'Engine displacement in liters (e.g., 2.0).'

    def clean_title(self):
        title = (self.cleaned_data.get('title') or '').strip()
        if len(title) < 5:
            raise forms.ValidationError('Title must be at least 5 characters long.')
        return title

    def clean_year(self):
        year = self.cleaned_data.get('year')
        if year is None:
            return year
        if self.catalog_year_values and year not in self.catalog_year_values:
            raise forms.ValidationError('Selected year is not allowed by catalog master data.')
        if self.catalog_year_values:
            return year
        current_year = timezone.now().year
        if year < 1900 or year > current_year + 1:
            raise forms.ValidationError(f'Year must be between 1900 and {current_year + 1}.')
        return year

    def clean_price(self):
        price = self.cleaned_data.get('price')
        if price is None:
            return price
        if price <= 0:
            raise forms.ValidationError('Price must be greater than zero.')
        return price

    def clean_kilometers(self):
        kilometers = self.cleaned_data.get('kilometers')
        if kilometers is None:
            return kilometers
        if kilometers < 0:
            raise forms.ValidationError('Mileage cannot be negative.')
        if kilometers > 3000000:
            raise forms.ValidationError('Mileage looks too high. Please verify and try again.')
        return kilometers

    def clean_vin(self):
        vin = (self.cleaned_data.get('vin') or '').strip().upper()
        if not vin:
            return vin
        if len(vin) != 17:
            raise forms.ValidationError('VIN must be exactly 17 characters.')
        if any(char in vin for char in ['I', 'O', 'Q']):
            raise forms.ValidationError('VIN cannot contain I, O, or Q.')
        if not vin.isalnum():
            raise forms.ValidationError('VIN must be alphanumeric.')
        return vin

    def clean_engine_size(self):
        engine_size = self.cleaned_data.get('engine_size')
        if engine_size is None:
            return engine_size
        if engine_size <= 0 or engine_size > 10:
            raise forms.ValidationError('Engine displacement must be between 0.1 and 10.0 liters.')
        return engine_size

    def clean_engine_type(self):
        engine_type = (self.cleaned_data.get('engine_type') or '').strip()
        if not engine_type:
            return engine_type
        if self.catalog_engine_values and engine_type not in self.catalog_engine_values:
            raise forms.ValidationError('Selected engine is not allowed by catalog master data.')
        return engine_type

    def clean_trim(self):
        trim = (self.cleaned_data.get('trim') or '').strip()
        if not trim:
            return trim
        if self.catalog_trim_values and trim not in self.catalog_trim_values:
            raise forms.ValidationError('Selected trim is not allowed by catalog master data.')
        return trim

    def clean_acceleration_0_60(self):
        acceleration = self.cleaned_data.get('acceleration_0_60')
        if acceleration is None:
            return acceleration
        if acceleration <= 0 or acceleration > 30:
            raise forms.ValidationError('Acceleration must be between 0.1 and 30 seconds.')
        return acceleration

    def _post_clean(self):
        super()._post_clean()
        normalized_condition = self._normalize_choice_input('condition', self.data.get('condition', ''))
        if not normalized_condition:
            return
        if self.fields['condition'].valid_value(normalized_condition) and 'condition' in self._errors:
            del self._errors['condition']
            self.cleaned_data['condition'] = normalized_condition
            self.instance.condition = normalized_condition

    def clean(self):
        cleaned_data = super().clean()
        make = cleaned_data.get('make')
        model = cleaned_data.get('model')
        horsepower = cleaned_data.get('horsepower')
        torque = cleaned_data.get('torque')
        fuel_economy_city = cleaned_data.get('fuel_economy_city')
        fuel_economy_highway = cleaned_data.get('fuel_economy_highway')
        top_speed = cleaned_data.get('top_speed')
        doors = cleaned_data.get('doors')

        if model and self.catalog_model_names and model.name not in self.catalog_model_names:
            self.add_error('model', 'Selected model is not allowed by catalog master data.')
        body_type = cleaned_data.get('body_type')
        if body_type and self.catalog_category_names and body_type.name not in self.catalog_category_names:
            self.add_error('body_type', 'Selected category is not allowed by catalog master data.')

        if doors is not None and (doors < 2 or doors > 6):
            self.add_error('doors', 'Doors must be between 2 and 6.')

        if horsepower is not None and horsepower < 0:
            self.add_error('horsepower', 'Horsepower cannot be negative.')

        if torque is not None and torque < 0:
            self.add_error('torque', 'Torque cannot be negative.')

        if top_speed is not None and top_speed < 0:
            self.add_error('top_speed', 'Top speed cannot be negative.')

        if fuel_economy_city is not None and fuel_economy_city < 0:
            self.add_error('fuel_economy_city', 'Fuel economy city cannot be negative.')

        if fuel_economy_highway is not None and fuel_economy_highway < 0:
            self.add_error('fuel_economy_highway', 'Fuel economy highway cannot be negative.')

        if (
            fuel_economy_city is not None
            and fuel_economy_highway is not None
            and fuel_economy_highway < fuel_economy_city
        ):
            self.add_error('fuel_economy_highway', 'Highway fuel economy should be greater than or equal to city fuel economy.')

        return cleaned_data
