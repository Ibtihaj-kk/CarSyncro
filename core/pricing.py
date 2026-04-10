from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import logging

logger = logging.getLogger(__name__)

def to_decimal(value, default=Decimal('0.00')):
    """
    Safely convert any value (float, string, int) to a precise Decimal.
    Handles None and invalid formats gracefully.
    """
    if value is None:
        return default
    
    if isinstance(value, Decimal):
        return value
        
    try:
        # Always convert floats to string first to avoid IEEE 754 artifacts
        # e.g., str(19.99) -> '19.99' -> Decimal('19.99')
        # instead of Decimal(19.99) -> Decimal('19.98999999...')
        return Decimal(str(value))
    except (ValueError, TypeError, InvalidOperation):
        logger.error(f"Failed to convert {value} to Decimal. Using default {default}")
        return default

def quantize_price(value):
    """
    Standardize rounding for currency (2 decimal places, Banker's Rounding).
    Usage: Use this for FINAL price display or storage.
    """
    if value is None:
        return Decimal('0.00')
    
    d_val = to_decimal(value)
    return d_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

def calculate_item_total(price, quantity):
    """
    Calculate line item total with immediate quantization.
    Ensures that 3 * 19.99 = 59.97, not 59.969999...
    """
    d_price = to_decimal(price)
    d_qty = to_decimal(quantity)
    
    # We generally do NOT round unit prices before multiplication if they are fractional (like gas),
    # but for retail parts, the unit price is usually already 2 decimals.
    # However, to be safe against float-infected inputs, we clean the input first.
    return (d_price * d_qty).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

def convert_currency(amount, rate):
    """
    Convert amount using exchange rate with proper precision handling.
    
    Args:
        amount: The monetary amount (in source currency)
        rate: The exchange rate (source -> target)
        
    Returns:
        Decimal: Converted amount rounded to 2 decimal places
    """
    d_amount = to_decimal(amount)
    d_rate = to_decimal(rate)
    
    # Perform multiplication with full precision, then round
    converted = d_amount * d_rate
    return quantize_price(converted)
