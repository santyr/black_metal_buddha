"""PayPal Orders v2 and app-scoped webhook verification."""
from urllib.parse import quote

import httpx

from ..settings import settings


def money(cents: int) -> dict:
    return {"currency_code": "USD", "value": f"{cents // 100}.{cents % 100:02d}"}


class PayPalClient:
    def __init__(self, config=settings):
        self.config = config
        self.base = {
            "sandbox": "https://api-m.sandbox.paypal.com",
            "production": "https://api-m.paypal.com",
        }[config.paypal_environment]
        self.token = None

    def _oauth(self, **params):
        if not self.config.paypal_client_id or not self.config.paypal_client_secret:
            raise ValueError("PayPal credentials are missing")
        response = httpx.post(
            self.base + "/v1/oauth2/token", timeout=10,
            auth=(self.config.paypal_client_id, self.config.paypal_client_secret),
            data={"grant_type": "client_credentials", **params},
        )
        response.raise_for_status()
        return response.json()["access_token"]

    def browser_token(self):
        return self._oauth(response_type="client_token", intent="sdk_init")

    def _request(self, method, path, *, body=None, request_id=None):
        for attempt in range(2):
            self.token = self.token or self._oauth()
            headers = {"Authorization": f"Bearer {self.token}", "Prefer": "return=representation"}
            if request_id:
                headers["PayPal-Request-Id"] = request_id
            response = httpx.request(method, self.base + path, json=body, headers=headers, timeout=10)
            if response.status_code == 401 and attempt == 0:
                self.token = None
                continue
            response.raise_for_status()
            return response.json()

    def create_order(self, order, *, request_id):
        address = {
            "address_line_1": order.ship_address1,
            "admin_area_2": order.ship_city,
            "admin_area_1": order.ship_state,
            "postal_code": order.ship_postal_code,
            "country_code": order.ship_country,
        }
        if order.ship_address2:
            address["address_line_2"] = order.ship_address2
        breakdown = {
            "item_total": money(order.subtotal_cents),
            "shipping": money(order.shipping_cents),
            "tax_total": money(order.tax_cents),
            "discount": money(order.discount_cents),
        }
        payload = {
            "intent": "CAPTURE",
            "purchase_units": [{
                "reference_id": order.order_number,
                "invoice_id": order.order_number,
                "payee": {"merchant_id": self.config.paypal_merchant_id},
                "amount": {**money(order.total_cents), "breakdown": breakdown},
                "shipping": {"name": {"full_name": order.customer_name}, "address": address},
            }],
            "application_context": {"shipping_preference": "SET_PROVIDED_ADDRESS"},
        }
        if order.paypal_flow == "card":
            status_url = f"{self.config.public_base_url}/orders/{order.order_number}"
            payload["payment_source"] = {"card": {
                "attributes": {"verification": {"method": (
                    "SCA_ALWAYS" if self.config.paypal_environment == "sandbox" else "SCA_WHEN_REQUIRED"
                )}},
                "experience_context": {
                    "return_url": status_url, "cancel_url": status_url,
                },
            }}
        return self._request("POST", "/v2/checkout/orders", request_id=request_id, body=payload)

    def get_order(self, order_id):
        return self._request("GET", "/v2/checkout/orders/" + quote(order_id, safe="") + "?fields=payment_source")

    def capture_order(self, order_id, *, request_id):
        return self._request("POST", "/v2/checkout/orders/" + quote(order_id, safe="") + "/capture",
                             body={}, request_id=request_id)

    def refund_capture(self, capture_id, *, amount_cents, request_id):
        return self._request("POST", "/v2/payments/captures/" + quote(capture_id, safe="") + "/refund",
                             body={"amount": money(amount_cents), "invoice_id": request_id},
                             request_id=request_id)

    def get_refund(self, refund_id):
        return self._request("GET", "/v2/payments/refunds/" + quote(refund_id, safe=""))

    def verify_webhook(self, headers, event):
        names = ("auth_algo", "cert_url", "transmission_id", "transmission_sig", "transmission_time")
        payload = {name: headers.get("paypal-" + name.replace("_", "-")) for name in names}
        if not self.config.paypal_webhook_id:
            raise ValueError("PayPal webhook ID is missing")
        if not all(payload.values()):
            return False
        result = self._request("POST", "/v1/notifications/verify-webhook-signature", body={
            **payload, "webhook_id": self.config.paypal_webhook_id, "webhook_event": event,
        })
        return result.get("verification_status") == "SUCCESS"
