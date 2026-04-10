from django import template
from django.contrib.humanize.templatetags.humanize import intcomma
from business_partners.utils import get_user_currency

register = template.Library()

CURRENCY_SYMBOLS = {
    'USD': '$',
    'EUR': '€',
    'GBP': '£',
    'PKR': '₨',
    'AED': 'د.إ',
    'SAR': '﷼',
    'CAD': 'C$',
    'AUD': 'A$',
    'JPY': '¥',
    'CNY': '¥',
    'INR': '₹',
}

def _format_amount_without_symbol(currency, amount):
    if amount is None:
        return ""
    try:
        rounded_amount = round(float(amount), currency.decimal_places)
    except (ValueError, TypeError):
        return str(amount) if amount is not None else ""

    if currency.decimal_places > 0:
        formatted_amount = f"{rounded_amount:,.{currency.decimal_places}f}"
    else:
        formatted_amount = f"{int(rounded_amount):,}"

    if currency.thousands_separator != ',':
        formatted_amount = formatted_amount.replace(',', '|TEMP|')
        formatted_amount = formatted_amount.replace('.', currency.decimal_separator)
        formatted_amount = formatted_amount.replace('|TEMP|', currency.thousands_separator)
    elif currency.decimal_separator != '.':
        formatted_amount = formatted_amount.replace('.', currency.decimal_separator)

    return formatted_amount

def _compact_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value

    sign = '-' if number < 0 else ''
    number = abs(number)

    if number < 1000:
        if number.is_integer():
            return f"{sign}{intcomma(int(number))}"
        return f"{sign}{number:g}"

    unit = 1_000
    suffix = 'K'
    if number >= 1_000_000_000:
        unit = 1_000_000_000
        suffix = 'B'
    elif number >= 1_000_000:
        unit = 1_000_000
        suffix = 'M'

    scaled = number / unit

    if scaled >= 100:
        decimals = 0
    elif scaled >= 10:
        decimals = 1
    else:
        decimals = 2

    rounded = round(scaled, decimals)

    if rounded >= 1000 and suffix == 'K':
        suffix = 'M'
        unit = 1_000_000
        scaled = number / unit
        decimals = 0 if scaled >= 100 else (1 if scaled >= 10 else 2)
        rounded = round(scaled, decimals)
    elif rounded >= 1000 and suffix == 'M':
        suffix = 'B'
        unit = 1_000_000_000
        scaled = number / unit
        decimals = 0 if scaled >= 100 else (1 if scaled >= 10 else 2)
        rounded = round(scaled, decimals)

    text = f"{rounded:.{decimals}f}"
    if '.' in text:
        text = text.rstrip('0').rstrip('.')

    return f"{sign}{text}{suffix}"

@register.filter
def compact_number(value):
    return _compact_number(value)

@register.filter
def replace(value, args):
    """
    Replaces a string with another string.
    Usage: {{ value|replace:"old,new" }}
    """
    try:
        old, new = args.split(',')
        return str(value).replace(old, new)
    except (ValueError, AttributeError):
        return value

@register.filter
def abs_val(value):
    """Returns the absolute value of the input."""
    try:
        return abs(float(value))
    except (ValueError, TypeError):
        return value

@register.filter(name='vendor_currency_filter')
def vendor_currency_filter(amount, request=None):
    """
    Filter version of vendor_currency.
    Usage: {{ amount|vendor_currency:request }}
    """
    # Create a dummy context with request if provided
    context = {'request': request} if request else {}
    return vendor_currency(context, amount)

def get_effective_currency(request):
    """
    Get the effective currency code for a request.
    Prioritizes authenticated user profile (Vendor/Customer),
    then session, then request.currency, then default 'SAR'.
    """
    if request and hasattr(request, 'user'):
        return get_user_currency(request.user, request)
    
    if request:
        currency_code = request.session.get('currency_code') if hasattr(request, 'session') else None
        if not currency_code and getattr(request, 'currency', None):
            currency_code = request.currency.code
        if currency_code:
            return currency_code.upper()
            
    return 'SAR'

@register.simple_tag(takes_context=True)
def vendor_currency(context, amount, convert=True):
    """
    Formats the amount with the vendor's preferred currency symbol.
    Usage: {% vendor_currency amount %}
    """
    if amount is None:
        return ""

    request = context.get('request')
    currency_code = get_effective_currency(request)

    if hasattr(amount, 'get_display_price') and callable(getattr(amount, 'get_display_price', None)):
        try:
            return amount.get_display_price(currency_code)
        except Exception:
            pass
    
    # If it's a model instance but doesn't have get_display_price, try to get price field
    if hasattr(amount, 'standard_price'):
        amount = amount.standard_price
    elif hasattr(amount, 'price'):
        amount = amount.price
    
    if amount is None:
        return ""

    try:
        amount = float(amount)
    except (ValueError, TypeError):
        return amount

    try:
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D

        display_currency = Currency.objects.get(code=currency_code, is_active=True)
        base_amount = D(str(amount))

        if convert:
            if display_currency.code != 'USD':
                rate_from_usd = ExchangeRate.get_current_rate('USD', display_currency.code)
                base_amount = base_amount * D(str(rate_from_usd))

        return display_currency.format_price(base_amount)
    except Exception:
        symbol = CURRENCY_SYMBOLS.get(currency_code, currency_code)
        formatted_amount = intcomma(f"{float(amount):.2f}")
        return f"{symbol} {formatted_amount}"

@register.simple_tag(takes_context=True)
def vendor_currency_value(context, amount, from_currency='USD', convert=True):
    if amount is None:
        return ""

    request = context.get('request')
    currency_code = get_effective_currency(request)

    if hasattr(amount, 'get_display_price') and callable(getattr(amount, 'get_display_price', None)):
        try:
            displayed = amount.get_display_price(currency_code)
            if isinstance(displayed, str):
                return displayed
        except Exception:
            pass

    # If it's a model instance but doesn't have get_display_price, try to get price field
    if hasattr(amount, 'standard_price'):
        amount = amount.standard_price
    elif hasattr(amount, 'price'):
        amount = amount.price
        
    if amount is None:
        return ""

    try:
        amount = float(amount)
    except (ValueError, TypeError):
        return amount

    try:
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D

        display_currency = Currency.objects.get(code=currency_code, is_active=True)
        base_amount = D(str(amount))

        if convert:
            # Convert from source currency to USD (base) first if not already USD
            if from_currency != 'USD':
                rate_to_usd = ExchangeRate.get_current_rate(from_currency, 'USD')
                base_amount = base_amount * D(str(rate_to_usd))

            # Convert from USD to display currency
            if display_currency.code != 'USD':
                rate_from_usd = ExchangeRate.get_current_rate('USD', display_currency.code)
                base_amount = base_amount * D(str(rate_from_usd))

        return _format_amount_without_symbol(display_currency, base_amount)
    except Exception:
        return intcomma(f"{float(amount):.2f}")

@register.simple_tag(takes_context=True)
def vendor_currency_input_value(context, amount, from_currency='USD'):
    if amount is None:
        return ""

    request = context.get('request')
    currency_code = get_effective_currency(request)

    try:
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D, ROUND_HALF_UP

        display_currency = Currency.objects.get(code=currency_code, is_active=True)
        base_amount = D(str(amount))

        if from_currency != 'USD':
            rate_to_usd = ExchangeRate.get_current_rate(from_currency, 'USD')
            base_amount = base_amount * D(str(rate_to_usd))

        if display_currency.code != 'USD':
            rate_from_usd = ExchangeRate.get_current_rate('USD', display_currency.code)
            base_amount = base_amount * D(str(rate_from_usd))

        places = int(getattr(display_currency, 'decimal_places', 2) or 2)
        quant = D('1').scaleb(-places)
        normalized = base_amount.quantize(quant, rounding=ROUND_HALF_UP)
        return f"{normalized:.{places}f}"
    except Exception:
        try:
            return f"{float(amount):.2f}"
        except Exception:
            return ""

@register.simple_tag(takes_context=True)
def vendor_currency_part_field(context, part, field_name):
    if part is None or not field_name:
        return ""

    amount = getattr(part, field_name, None)
    if amount in (None, ""):
        return ""

    request = context.get('request')
    currency_code = get_effective_currency(request)

    try:
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D

        display_currency = Currency.objects.get(code=currency_code, is_active=True)
        original_curr_code = (getattr(part, 'original_currency', 'USD') or 'USD').upper()
        base_amount = D(str(amount))

        if original_curr_code != 'USD':
            rate_to_usd = ExchangeRate.get_current_rate(original_curr_code, 'USD')
            base_amount = base_amount * D(str(rate_to_usd))

        if display_currency.code != 'USD':
            rate_from_usd = ExchangeRate.get_current_rate('USD', display_currency.code)
            base_amount = base_amount * D(str(rate_from_usd))

        return display_currency.format_price(base_amount)
    except Exception:
        try:
            amount = float(amount)
        except (ValueError, TypeError):
            return amount
        symbol = CURRENCY_SYMBOLS.get(currency_code, currency_code)
        formatted_amount = intcomma(f"{float(amount):.2f}")
        return f"{symbol} {formatted_amount}"

@register.simple_tag(takes_context=True)
def vendor_currency_compact(context, amount):
    if amount is None:
        return ""

    request = context.get('request')
    currency_code = get_effective_currency(request)

    try:
        amount = float(amount)
    except (ValueError, TypeError):
        return amount

    try:
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D

        display_currency = Currency.objects.get(code=currency_code, is_active=True)
        base_amount = D(str(amount))

        if display_currency.code != 'USD':
            rate_from_usd = ExchangeRate.get_current_rate('USD', display_currency.code)
            base_amount = base_amount * D(str(rate_from_usd))

        compact = _compact_number(float(base_amount))
        if abs(float(base_amount)) < 1000:
            return display_currency.format_price(base_amount)

        if display_currency.symbol_position == 'left':
            return f"{display_currency.symbol}{compact}"
        return f"{compact} {display_currency.symbol}"
    except Exception:
        symbol = CURRENCY_SYMBOLS.get(currency_code, currency_code)
        compact = _compact_number(amount)
        if abs(amount) < 1000:
            formatted_amount = intcomma(f"{float(amount):.2f}")
            return f"{symbol} {formatted_amount}"
        return f"{symbol} {compact}"

@register.simple_tag(takes_context=True)
def vendor_currency_compact_value(context, amount, from_currency='USD', convert=False):
    if amount is None:
        return ""

    request = context.get('request')
    currency_code = get_effective_currency(request)

    try:
        amount = float(amount)
    except (ValueError, TypeError):
        return amount

    try:
        from core.models import Currency, ExchangeRate
        from decimal import Decimal as D

        display_currency = Currency.objects.get(code=currency_code, is_active=True)
        base_amount = D(str(amount))

        if convert:
            # Convert from source currency to USD (base) first if not already USD
            if from_currency != 'USD':
                rate_to_usd = ExchangeRate.get_current_rate(from_currency, 'USD')
                base_amount = base_amount * D(str(rate_to_usd))

            # Convert from USD to display currency
            if display_currency.code != 'USD':
                rate_from_usd = ExchangeRate.get_current_rate('USD', display_currency.code)
                base_amount = base_amount * D(str(rate_from_usd))

        if abs(float(base_amount)) < 1000:
            return _format_amount_without_symbol(display_currency, base_amount)

        return _compact_number(float(base_amount))
    except Exception:
        if abs(amount) < 1000:
            return intcomma(f"{float(amount):.2f}")
        return _compact_number(amount)

@register.simple_tag(takes_context=True)
def vendor_currency_symbol(context):
    """
    Returns just the vendor's preferred currency symbol.
    Usage: {% vendor_currency_symbol %}
    """
    request = context.get('request')
    currency_code = get_effective_currency(request)
    return CURRENCY_SYMBOLS.get(currency_code, currency_code)

@register.simple_tag(takes_context=True)
def vendor_currency_code(context):
    """
    Returns just the vendor's preferred currency code.
    Usage: {% vendor_currency_code %}
    """
    request = context.get('request')
    return get_effective_currency(request)
