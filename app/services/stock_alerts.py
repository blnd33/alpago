"""Low-stock alerts.

`stock_dropped(product, before)` is called after a sale lowers a product's stock.
When the stock crosses the product's alert level (from above it to at/below it),
admins get one in-app notification and a web push. Selling further while already
low does not repeat the alert; restocking above the level re-arms it.
"""
from app.models.settings import Settings


def low_stock_products(settings=None, pos_only=False):
    from app.models.product import Product
    settings = settings or Settings.query.first()
    q = Product.query.filter(Product.is_active.is_(True), Product.stock.isnot(None))
    if pos_only:
        q = q.filter(Product.show_in_pos.is_(True))
    rows = [p for p in q.all() if p.is_low_stock(settings)]
    rows.sort(key=lambda p: (p.stock or 0, (p.name_en or p.name_ku or '').lower()))
    return rows


def warning_for(product, settings=None):
    """Short message for the cashier when a product is now low, else None."""
    if product is None or product.stock is None or not product.is_low_stock(settings):
        return None
    name = product.name_en or product.name_ku
    left = int(product.stock)
    if left <= 0:
        return f'{name} is now out of stock.'
    return f'Only {left} {name} left in stock.'


def stock_dropped(product, before, settings=None):
    """Notify admins once when a sale takes the product to its alert level. Returns the cashier warning."""
    if product is None or product.stock is None or before is None:
        return None
    settings = settings or Settings.query.first()
    level = product.stock_threshold(settings)
    if int(before) > level >= int(product.stock):
        name = product.name_en or product.name_ku
        left = max(0, int(product.stock))
        title = f'Out of stock: {name}' if left <= 0 else f'Low stock: {name}'
        body = f'{left} left (alert level {level}). Reorder soon.'
        try:
            from app.services.notify import notify_admins
            notify_admins(title=title, message=body, url='/admin/products', ntype='low_stock')
        except Exception as exc:
            print('Low-stock notify error:', exc)
        try:
            from app.services.push_service import send_push_to_admins
            send_push_to_admins(title=title, body=body, url='/admin/products')
        except Exception as exc:
            print('Low-stock push error:', exc)
    return warning_for(product, settings)
