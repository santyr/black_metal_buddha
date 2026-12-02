from dataclasses import replace

import httpx
import pytest
from sqlalchemy import select

from app.models import Refund
from app.payments.paypal import PayPalClient, money
from app.refunds import RefundError, request_refund
from app.settings import settings
from test_printful_confirmation import make_order


def test_refund_recovers_lost_response_using_original_invoice():
    session, order, _ = make_order()
    order.paypal_order_id = "ORDER"
    order.paypal_capture_id = "CAPTURE"
    session.commit()

    class Provider(PayPalClient):
        invoice = None
        attempts = 0

        def get_order(self, order_id):
            return {"id": order_id, "intent": "CAPTURE", "purchase_units": [{
                "reference_id": order.order_number,
                "payee": {"merchant_id": self.config.paypal_merchant_id},
                "amount": money(order.total_cents),
                "payments": {"refunds": [{"id": "REFUND", "invoice_id": self.invoice}] if self.invoice else []},
            }]}

        def refund_capture(self, capture_id, *, amount_cents, request_id):
            assert capture_id == "CAPTURE" and amount_cents == 500
            self.attempts += 1
            self.invoice = request_id
            raise httpx.ReadTimeout("accepted but response lost")

        def get_refund(self, refund_id):
            return {"id": refund_id, "amount": money(500), "status": "COMPLETED",
                    "links": [{"rel": "up", "href": "https://api-m.sandbox.paypal.com/v2/payments/captures/CAPTURE"}]}

    client = Provider(replace(settings, paypal_merchant_id="MERCHANT"))
    with pytest.raises(httpx.ReadTimeout):
        request_refund(session, order, client=client, reason="test", amount_cents=500)
    session.rollback()
    stored = session.scalar(select(Refund))
    assert stored.idempotency_key == client.invoice
    assert stored.status == "REQUESTED"
    with pytest.raises(RefundError):
        request_refund(session, order, client=client, reason="test", amount_cents=501)
    session.rollback()
    result = request_refund(session, order, client=client, reason="test", amount_cents=500)
    assert result.paypal_refund_id == "REFUND"
    assert order.refunded_cents == 500
    assert order.refund_state == "PARTIAL"
    assert client.attempts == 1
