import sys
from finance.models import Transaction
from parts.models import Order

try:
    order = Order.objects.latest('created_at')
    print(f'Order: {order.order_number}, total_price: {order.total_price}')
    print('Items:')
    for item in order.items.all():
        print(f' - {item.part.name} Qty: {item.quantity} Unit Price: {item.price}')
    print('Transactions for this order:')
    txns = Transaction.objects.filter(metadata__order_id=order.id).order_by('id')
    for t in txns:
        ref = getattr(t, 'reference', None)
        print(f' - ID: {t.id} Type: {t.transaction_type} Base: {t.amount_base} Display: {t.amount_display} Ref: {ref}')
except Exception as e:
    print(f'Error: {e}')
