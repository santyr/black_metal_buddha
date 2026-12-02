"""Apply explicit, operator-approved destination rules to the taxable base."""
import json

from .orders import OrderError


def calculate_tax_cents(order, config):
    try:
        rules = json.loads(config.paypal_tax_rates or "{}")
        rule = rules[f"{order.ship_country}-{order.ship_state}"]
        basis_points = rule["basis_points"]
        shipping_taxable = rule["tax_shipping"]
        if type(basis_points) is not int or not 0 <= basis_points <= 10000:
            raise ValueError
        if type(shipping_taxable) is not bool:
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise OrderError("Tax configuration is unavailable for this destination") from exc
    base = order.subtotal_cents - order.discount_cents
    if shipping_taxable:
        base += order.shipping_cents
    return (base * basis_points + 5000) // 10000
