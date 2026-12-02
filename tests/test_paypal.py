from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.models import Job
from app.orders import OrderError
from app.payments import paypal
from app.paypal_checkout import reconcile_payment
from app.settings import settings
from test_printful_confirmation import make_order


def test_webhook_verifies_with_browser_token_kept_separate(monkeypatch):
    calls = []

    def oauth(url, **kwargs):
        calls.append((url, kwargs["data"]))
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"access_token": "browser" if kwargs["data"].get("intent") else "server"})

    def provider(method, url, **kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer server"
        assert kwargs["json"]["transmission_id"] == "transmission"
        assert kwargs["json"]["webhook_id"] == "hook"
        assert kwargs["json"]["webhook_event"] == {"id": "signed-event"}
        return httpx.Response(200, request=httpx.Request(method, url), json={"verification_status": "SUCCESS"})

    monkeypatch.setattr(paypal.httpx, "post", oauth)
    monkeypatch.setattr(paypal.httpx, "request", provider)
    client = paypal.PayPalClient(replace(settings, paypal_client_id="client",
                                         paypal_client_secret="test", paypal_webhook_id="hook"))
    assert client.browser_token() == "browser"
    assert not client.verify_webhook({}, {"id": "signed-event"})
    headers = {"paypal-auth-algo": "algorithm", "paypal-cert-url": "cert", "paypal-transmission-id": "transmission",
               "paypal-transmission-sig": "signed", "paypal-transmission-time": "time"}
    assert client.verify_webhook(headers, {"id": "signed-event"})
    assert calls == [
        ("https://api-m.sandbox.paypal.com/v1/oauth2/token",
         {"grant_type": "client_credentials", "response_type": "client_token", "intent": "sdk_init"}),
        ("https://api-m.sandbox.paypal.com/v1/oauth2/token", {"grant_type": "client_credentials"}),
    ]


@pytest.mark.parametrize("invalid", ["payee", "gross", "currency", "auth"])
def test_invalid_order_or_card_auth_cannot_capture(invalid):
    session, order, job = make_order()
    session.delete(job)
    order.paypal_order_id = "ORDER"
    order.paypal_capture_key = "capture-key"
    order.paypal_started_at = datetime.now(timezone.utc)
    order.payment_state = "PENDING"
    order.order_state = "PENDING_PAYMENT"
    session.commit()
    unit = {"reference_id": order.order_number, "amount": paypal.money(order.total_cents),
            "payee": {"merchant_id": "merchant"}}
    remote = {"id": "ORDER", "intent": "CAPTURE", "status": "APPROVED", "purchase_units": [unit]}
    if invalid == "payee":
        unit["payee"]["merchant_id"] = "wrong"
    elif invalid == "gross":
        unit["amount"]["value"] = "0.01"
    elif invalid == "currency":
        unit["amount"]["currency_code"] = "CAD"
    else:
        remote["payment_source"] = {"card": {"authentication_result": {"liability_shift": "NO"}}}

    def unexpected_capture(*args, **kwargs):
        pytest.fail("Invalid order must not be captured")

    client = SimpleNamespace(config=SimpleNamespace(paypal_merchant_id="merchant"),
                             get_order=lambda _: remote, capture_order=unexpected_capture)
    with pytest.raises(OrderError):
        reconcile_payment(session, order, client, capture_approved=True)
    session.rollback()
    assert order.payment_state == "PENDING"
    assert list(session.scalars(select(Job))) == []


@pytest.mark.parametrize(("environment", "verification"), [
    ("sandbox", "SCA_ALWAYS"),
    ("production", "SCA_WHEN_REQUIRED"),
])
def test_card_order_uses_documented_sca_and_fixed_address(monkeypatch, environment, verification):
    session, order, _ = make_order()
    order.paypal_flow = "card"
    session.commit()
    client = paypal.PayPalClient(replace(settings, paypal_environment=environment, paypal_merchant_id="merchant"))

    def request(method, path, *, request_id, body):
        assert (method, path, request_id) == ("POST", "/v2/checkout/orders", "create-key")
        assert body["payment_source"]["card"]["attributes"]["verification"]["method"] == verification
        assert body["payment_source"]["card"]["experience_context"]["return_url"].endswith(order.order_number)
        assert body["application_context"]["shipping_preference"] == "SET_PROVIDED_ADDRESS"
        unit, = body["purchase_units"]
        assert unit["reference_id"] == order.order_number
        assert unit["payee"] == {"merchant_id": "merchant"}
        assert unit["amount"]["value"] == "37.00"
        assert unit["shipping"]["address"]["country_code"] == "US"
        return {"id": "PAYPAL"}

    monkeypatch.setattr(client, "_request", request)
    assert client.create_order(order, request_id="create-key") == {"id": "PAYPAL"}


def test_approved_order_job_captures_without_buyer_return(monkeypatch):
    from app import jobs

    session, order, job = make_order()
    order.paypal_order_id = "ORDER"
    order.paypal_capture_key = "capture-key"
    order.paypal_started_at = datetime.now(timezone.utc)
    order.payment_state = "PENDING"
    order.order_state = "PENDING_PAYMENT"
    job.job_type = "CAPTURE_PAYPAL_ORDER"
    session.commit()

    class Provider:
        config = SimpleNamespace(paypal_merchant_id="merchant")
        captured = False

        def get_order(self, order_id):
            return {
                "id": order_id, "intent": "CAPTURE", "status": "COMPLETED" if self.captured else "APPROVED",
                "purchase_units": [{
                    "reference_id": order.order_number, "payee": {"merchant_id": "merchant"},
                    "amount": paypal.money(order.total_cents),
                    "payments": {"captures": [] if not self.captured else [{
                        "id": "CAPTURE", "status": "COMPLETED", "amount": paypal.money(order.total_cents),
                    }]},
                }],
            }

        def capture_order(self, order_id, *, request_id):
            assert order_id == "ORDER" and request_id == "capture-key"
            assert not self.captured
            self.captured = True

    provider = Provider()
    monkeypatch.setattr(jobs, "PayPalClient", lambda _: provider)
    assert jobs.process_pending_jobs(session) == 1
    assert order.payment_state == "COMPLETED"
    assert order.paypal_capture_id == "CAPTURE"
    assert job.state == "COMPLETED"
    assert session.query(Job).filter_by(job_type="SUBMIT_PRINTFUL_ORDER").count() == 1
