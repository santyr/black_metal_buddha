from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import SessionLocal
from .fulfillment.printful import PrintfulClient, verify_printful_webhook
from .models import FulfillmentEvent, Order, PaymentEvent, Refund
from .orders import (
    OrderError,
    create_order,
    enqueue_job,
    get_order,
    get_order_by_square_order_id,
    mark_paid_and_enqueue,
    set_shipping_rate,
)
from .paypal_checkout import lock_order, price_order, reconcile_payment, start_order
from .payments.paypal import PayPalClient
from .payments.square import SquareClient, verify_square_webhook
from .rate_limit import limiter
from .refunds import apply_paypal_refund, apply_refund_status, get_refund_by_square_id, refund_capture_id
from .schemas import CatalogVariantOut, CreateOrderIn, OrderOut, SelectShippingIn, ShippingRateOut
from .settings import settings
from .storefront import sellable_catalog
from .shipments import upsert_printful_shipment

router = APIRouter(prefix="/api/v1", tags=["phase1"])


def _object(value, name: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail=f"Invalid {name} object")
    return value


def _webhook_event(body: bytes) -> dict:
    try:
        event = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON") from exc
    if not isinstance(event, dict) or not isinstance(event.get("type", ""), str):
        raise HTTPException(status_code=400, detail="Invalid webhook event")
    return event


def _store_event(session: Session, event: PaymentEvent | FulfillmentEvent) -> bool:
    model = type(event)
    provider, event_id = event.provider, event.provider_event_id
    session.add(event)
    try:
        session.commit()
        return False
    except IntegrityError:
        session.rollback()
        if session.scalar(select(model).where(model.provider == provider,
                                               model.provider_event_id == event_id)) is not None:
            return True
        raise


def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _require_phase1() -> None:
    if not settings.phase1_api_enabled:
        raise HTTPException(status_code=503, detail="Phase 1 API is disabled")


def _client_identity(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _limit_customer_mutation(
    request: Request,
    *,
    bucket: str,
    limit: int = 30,
    window_seconds: int = 600,
) -> None:
    if not limiter.allow(
        bucket=bucket,
        identity=_client_identity(request),
        limit=limit,
        window_seconds=window_seconds,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many checkout requests. Please wait and try again.",
            headers={"Retry-After": str(window_seconds)},
        )

    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings.public_base_url:
        raise HTTPException(status_code=403, detail="Cross-origin checkout request rejected")


def _get_order_or_404(session: Session, order_number: str) -> Order:
    order = get_order(session, order_number)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _order_out(order: Order, checkout_url: str | None = None) -> OrderOut:
    return OrderOut(
        order_number=order.order_number,
        order_state=order.order_state,
        payment_state=order.payment_state,
        fulfillment_state=order.fulfillment_state,
        currency=order.currency,
        subtotal_cents=order.subtotal_cents,
        discount_cents=order.discount_cents,
        shipping_cents=order.shipping_cents,
        shipping_method=order.shipping_method,
        tax_cents=order.tax_cents,
        total_cents=order.total_cents,
        refunded_cents=order.refunded_cents,
        refund_state=order.refund_state,
        square_checkout_url=checkout_url or order.square_checkout_url,
    )


@router.get("/catalog", response_model=list[CatalogVariantOut])
def api_catalog(session: Session = Depends(db_session)):
    _require_phase1()
    return [
        CatalogVariantOut(
            sku=item.sku,
            product_slug=item.product_slug,
            product_name=item.product_name,
            size=item.size,
            color=item.color,
            currency=item.currency,
            retail_price_cents=item.retail_price_cents,
        )
        for item in sellable_catalog(session)
    ]


@router.post("/orders", response_model=OrderOut)
def api_create_order(
    data: CreateOrderIn,
    request: Request,
    response: Response,
    session: Session = Depends(db_session),
):
    _require_phase1()
    _limit_customer_mutation(request, bucket="create-order", limit=15)
    try:
        order = create_order(session, data)
    except OrderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.set_cookie("bmb-checkout-order", order.id, httponly=True,
                        secure=request.url.scheme == "https" or settings.app_env != "development",
                        samesite="lax", max_age=3600, path="/api/v1/orders")
    return _order_out(order)


@router.get("/orders/{order_number}", response_model=OrderOut)
def api_get_order(order_number: str, session: Session = Depends(db_session)):
    _require_phase1()
    return _order_out(_get_order_or_404(session, order_number))


@router.get(
    "/orders/{order_number}/shipping-rates",
    response_model=list[ShippingRateOut],
)
def api_shipping_rates(
    order_number: str,
    request: Request,
    session: Session = Depends(db_session),
):
    _require_phase1()
    _limit_customer_mutation(request, bucket="shipping-rates", limit=60)
    order = _get_order_or_404(session, order_number)
    if settings.paypal_configured and request.cookies.get("bmb-checkout-order") != order.id:
        raise HTTPException(404, "Order not found")
    if order.square_payment_link_id or order.paypal_create_key:
        raise HTTPException(status_code=409, detail="Checkout already created")

    try:
        rates = PrintfulClient().get_shipping_rates(order)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to quote shipping") from exc

    return [ShippingRateOut(**rate) for rate in rates]


@router.post("/orders/{order_number}/shipping", response_model=OrderOut)
def api_select_shipping(
    order_number: str,
    data: SelectShippingIn,
    request: Request,
    session: Session = Depends(db_session),
):
    _require_phase1()
    _limit_customer_mutation(request, bucket="select-shipping", limit=30)
    order = _get_order_or_404(session, order_number)
    if settings.paypal_configured and request.cookies.get("bmb-checkout-order") != order.id:
        raise HTTPException(404, "Order not found")
    if order.square_payment_link_id or order.paypal_create_key:
        raise HTTPException(status_code=409, detail="Checkout already created")

    try:
        rates = PrintfulClient().get_shipping_rates(order)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to quote shipping") from exc

    selected = next((rate for rate in rates if rate["shipping"] == data.shipping), None)
    if selected is None:
        raise HTTPException(status_code=400, detail="Shipping method is not currently available")

    try:
        lock_order(session, order)
        set_shipping_rate(
            session,
            order,
            shipping_method=selected["shipping"],
            shipping_cents=selected["rate_cents"],
            currency=selected["currency"],
        )
    except OrderError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _order_out(order)


@router.post("/orders/{order_number}/square-checkout", response_model=OrderOut)
def api_square_checkout(
    order_number: str,
    request: Request,
    session: Session = Depends(db_session),
):
    _require_phase1()
    _limit_customer_mutation(request, bucket="square-checkout", limit=20)
    raise HTTPException(status_code=410, detail="Square checkout has retired")


def _paypal_guest_order(session, request, order_number, *, allow_in_flight=False):
    order = _get_order_or_404(session, order_number)
    canary = (order.is_canary and settings.app_env == "production" and settings.production_canary_mode
              and not settings.production_checkout_enabled)
    if not canary and not (allow_in_flight and order.paypal_order_id):
        _require_phase1()
    if not settings.paypal_configured:
        raise HTTPException(status_code=503, detail="PayPal checkout is unavailable")
    if request.cookies.get("bmb-checkout-order") != order.id:
        raise HTTPException(status_code=404, detail="Order not found")
    _limit_customer_mutation(request, bucket="paypal-checkout", limit=30)
    return order


@router.post("/orders/{order_number}/paypal-price", response_model=OrderOut)
def paypal_price(order_number: str, request: Request, session: Session = Depends(db_session)):
    order = _paypal_guest_order(session, request, order_number)
    try:
        price_order(session, order, settings)
    except OrderError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _order_out(order)


@router.post("/orders/{order_number}/paypal-token")
def paypal_token(order_number: str, request: Request, session: Session = Depends(db_session)):
    _paypal_guest_order(session, request, order_number)
    try:
        return {"clientToken": PayPalClient(settings).browser_token()}
    except httpx.HTTPError as exc:
        raise HTTPException(502, "PayPal is temporarily unavailable") from exc


@router.post("/orders/{order_number}/paypal-checkout")
def paypal_checkout(order_number: str, total_cents: int, request: Request,
                    flow: Literal["wallet", "card"] = "wallet", session: Session = Depends(db_session)):
    order = _paypal_guest_order(session, request, order_number)
    try:
        return {"orderId": start_order(session, order, PayPalClient(settings), total_cents, flow=flow)}
    except OrderError as exc:
        raise HTTPException(409, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Unable to start PayPal checkout. Please try again.") from exc


@router.post("/orders/{order_number}/paypal-capture", response_model=OrderOut)
def paypal_capture(order_number: str, paypal_order_id: str, request: Request,
                   session: Session = Depends(db_session)):
    order = _paypal_guest_order(session, request, order_number, allow_in_flight=True)
    if order.paypal_order_id != paypal_order_id:
        raise HTTPException(409, "PayPal order mismatch")
    try:
        reconcile_payment(session, order, PayPalClient(settings), capture_approved=True)
        session.commit()
    except (OrderError, httpx.HTTPError) as exc:
        raise HTTPException(502, "Payment outcome is being checked. Check order status before retrying.") from exc
    return _order_out(order)


@router.post("/paypal-canary/session")
def paypal_canary_session(request: Request, response: Response, data: dict,
                          session: Session = Depends(db_session)):
    if (settings.app_env != "production" or not settings.production_canary_mode
            or settings.phase1_api_enabled or settings.production_checkout_enabled):
        raise HTTPException(404, "Canary checkout unavailable")
    _limit_customer_mutation(request, bucket="paypal-canary", limit=15)
    token = data.get("token")
    if not isinstance(token, str) or len(token) != 36:
        raise HTTPException(404, "Canary checkout unavailable")
    order = session.get(Order, token)
    if (not order or not order.is_canary or not order.shipping_method
            or order.order_state != "PENDING_PAYMENT"):
        raise HTTPException(404, "Canary checkout unavailable")
    response.set_cookie("bmb-checkout-order", order.id, httponly=True, secure=True,
                        samesite="lax", max_age=3600, path="/api/v1/orders")
    return _order_out(order)


PAYPAL_EVENTS = {
    "CHECKOUT.ORDER.APPROVED", "CHECKOUT.PAYMENT-APPROVAL.REVERSED",
    "PAYMENT.CAPTURE.COMPLETED", "PAYMENT.CAPTURE.PENDING", "PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.DECLINED",
    "PAYMENT.CAPTURE.REFUNDED", "PAYMENT.CAPTURE.REVERSED", "PAYMENT.REFUND.PENDING",
    "PAYMENT.REFUND.FAILED",
}


@router.post("/webhooks/paypal", include_in_schema=False)
def paypal_webhook(request: Request, event: dict, session: Session = Depends(db_session)):
    event_id = event.get("id")
    kind = event.get("event_type")
    if not isinstance(event_id, str) or not 0 < len(event_id) <= 128 or not isinstance(kind, str):
        raise HTTPException(400, "Invalid PayPal event")
    client = PayPalClient(settings)
    try:
        valid = client.verify_webhook(request.headers, event)
    except (ValueError, httpx.HTTPError) as exc:
        raise HTTPException(503, "PayPal verification unavailable") from exc
    if not valid:
        raise HTTPException(401, "Invalid PayPal signature")
    duplicate = select(PaymentEvent).where(PaymentEvent.provider == "paypal",
                                           PaymentEvent.provider_event_id == event_id)
    if session.scalar(duplicate):
        return {"ok": True, "duplicate": True}
    resource = _object(event.get("resource"), "resource")
    related = (resource.get("supplementary_data") or {}).get("related_ids") or {}
    paypal_id = resource.get("order_id") or related.get("order_id")
    if kind == "CHECKOUT.ORDER.APPROVED":
        paypal_id = resource.get("id")
    capture_id = related.get("capture_id") or refund_capture_id(resource)
    if not capture_id and kind in PAYPAL_EVENTS and kind.startswith("PAYMENT.CAPTURE.") and kind != "PAYMENT.CAPTURE.REFUNDED":
        capture_id = resource.get("id")
    order = None
    if paypal_id:
        order = session.scalar(select(Order).where(Order.paypal_order_id == paypal_id))
    if not order and capture_id:
        order = session.scalar(select(Order).where(Order.paypal_capture_id == capture_id))
    if order and kind in PAYPAL_EVENTS:
        try:
            if kind == "CHECKOUT.ORDER.APPROVED":
                lock_order(session, order)
                if order.payment_state == "PENDING":
                    enqueue_job(session, order, "CAPTURE_PAYPAL_ORDER")
            else:
                reconcile_payment(session, order, client)
            if kind in {"PAYMENT.CAPTURE.REFUNDED", "PAYMENT.REFUND.PENDING", "PAYMENT.REFUND.FAILED"}:
                apply_paypal_refund(session, order, client.get_refund(resource["id"]), commit=False)
            if kind == "CHECKOUT.PAYMENT-APPROVAL.REVERSED" and order.payment_state == "PENDING":
                order.payment_state = "FAILED"
                order.order_state = "PAYMENT_FAILED"
            if kind == "PAYMENT.CAPTURE.REVERSED":
                if not capture_id or order.paypal_capture_id != capture_id:
                    raise OrderError("PayPal reversal capture mismatch")
                order.payment_state = "REVERSED"
                order.order_state = "PAYMENT_REVERSED"
        except (ValueError, httpx.HTTPError) as exc:
            raise HTTPException(503, "PayPal payment reconciliation pending") from exc
    if not order and kind in PAYPAL_EVENTS and (paypal_id or capture_id):
        # A delivery can race the transaction that first attaches the provider ID.
        raise HTTPException(503, "PayPal order correlation pending")
    session.add(PaymentEvent(provider="paypal", provider_event_id=event_id,
                             provider_payment_id=order.paypal_capture_id if order else None,
                             event_type=kind[:128], processing_result="RECONCILED" if order else "IGNORED",
                             payload_hash=hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        if not session.scalar(duplicate):
            raise
    return {"ok": True}


@router.post("/webhooks/square", include_in_schema=False)
async def square_webhook(request: Request, session: Session = Depends(db_session)):
    body = await request.body()
    signature = request.headers.get("x-square-hmacsha256-signature")
    if not verify_square_webhook(body, signature):
        raise HTTPException(status_code=401, detail="Invalid Square signature")

    event = _webhook_event(body)
    event_id = event.get("event_id") or event.get("id")
    event_type = event.get("type") or ""
    if not isinstance(event_id, str) or not event_id or len(event_id) > 128:
        raise HTTPException(status_code=400, detail="Square event ID missing")

    existing = session.scalar(
        select(PaymentEvent).where(
            PaymentEvent.provider == "square",
            PaymentEvent.provider_event_id == event_id,
        )
    )
    if existing:
        return {"ok": True, "duplicate": True}

    obj = _object(_object(event.get("data"), "data").get("object"), "data.object")
    payment = _object(obj.get("payment"), "payment")
    refund_data = _object(obj.get("refund"), "refund")
    provider_payment_id = payment.get("id") or refund_data.get("payment_id")
    result = "IGNORED"

    if event_type in {"payment.created", "payment.updated"}:
        payment_id = payment.get("id")
        square_order_id = payment.get("order_id")
        status = str(payment.get("status") or "").upper()
        amount_money = _object(payment.get("amount_money"), "amount_money")

        if square_order_id:
            order = get_order_by_square_order_id(session, square_order_id)
            if order is not None:
                try:
                    square_order = SquareClient().get_order(square_order_id)
                    sync_square_pricing(session, order, square_order)
                except OrderError as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc

                if amount_money.get("currency") != order.currency:
                    raise HTTPException(status_code=409, detail="Square currency mismatch")
                if type(amount_money.get("amount")) is not int:
                    raise HTTPException(status_code=400, detail="Invalid Square payment amount")
                if amount_money["amount"] != order.total_cents:
                    raise HTTPException(status_code=409, detail="Square amount mismatch")

                if status == "COMPLETED" and payment_id:
                    mark_paid_and_enqueue(session, order, square_payment_id=payment_id)
                    result = "PAID"
                elif status in {"FAILED", "CANCELED"} and order.payment_state != "COMPLETED":
                    order.payment_state = status
                    order.order_state = "PAYMENT_FAILED"
                    session.commit()
                    result = status
                else:
                    result = status or "PENDING"

    elif event_type in {"refund.created", "refund.updated"}:
        refund_id = refund_data.get("id")
        if not isinstance(refund_id, str) or not refund_id or len(refund_id) > 255:
            raise HTTPException(status_code=400, detail="Invalid Square refund ID")
        refund_status = refund_data.get("status")
        if not isinstance(refund_status, str) or refund_status not in {"PENDING", "COMPLETED", "REJECTED", "FAILED"}:
            raise HTTPException(status_code=400, detail="Invalid Square refund status")
        if refund_id:
            refund = get_refund_by_square_id(session, str(refund_id))
            if refund is None and refund_data.get("payment_id"):
                order = session.scalar(select(Order).where(
                    Order.square_payment_id == refund_data["payment_id"]))
                if order is not None:
                    unresolved = session.scalar(select(Refund.id).where(
                        Refund.order_id == order.id, Refund.status == "REQUESTED",
                        Refund.square_refund_id.is_(None)))
                    if unresolved is not None:
                        # A webhook can outrun the refund HTTP response. Do not
                        # guess which request it belongs to using only its amount.
                        raise HTTPException(status_code=503, detail="Refund request is still being resolved")
                    money = _object(refund_data.get("amount_money"), "refund amount_money")
                    if (type(money.get("amount")) is not int
                            or not 0 < money["amount"] <= order.total_cents
                            or money.get("currency") != order.currency):
                        raise HTTPException(status_code=409, detail="Square refund amount or currency mismatch")
                    refund = Refund(order_id=order.id, square_refund_id=str(refund_id),
                                    amount_cents=money["amount"], currency=order.currency,
                                    status="PENDING", reason=refund_data.get("reason"))
                    session.add(refund)
                    session.flush()
            if refund is not None:
                order = session.get(Order, refund.order_id)
                if order is not None:
                    if refund_data.get("payment_id") not in (None, order.square_payment_id):
                        raise HTTPException(status_code=409, detail="Square refund payment mismatch")
                    if refund_data.get("amount_money") is not None:
                        money = _object(refund_data["amount_money"], "refund amount_money")
                        if money.get("amount") != refund.amount_cents or money.get("currency") != refund.currency:
                            raise HTTPException(status_code=409, detail="Square refund amount or currency mismatch")
                    apply_refund_status(
                        session,
                        refund,
                        order,
                        status=str(refund_data.get("status") or refund.status),
                    )
                    result = refund.status

    event_time = None
    if isinstance(event.get("created_at"), str):
        try:
            event_time = datetime.fromisoformat(event["created_at"].replace("Z", "+00:00"))
        except ValueError:
            event_time = None

    duplicate = _store_event(session,
        PaymentEvent(
            provider="square",
            provider_event_id=event_id,
            provider_payment_id=provider_payment_id,
            event_type=event_type,
            event_time=event_time,
            payload_hash=hashlib.sha256(body).hexdigest(),
            processing_result=result,
        )
    )
    return {"ok": True, "result": result, "duplicate": duplicate}


@router.post("/webhooks/printful", include_in_schema=False)
async def printful_webhook(request: Request, session: Session = Depends(db_session)):
    body = await request.body()
    signature = request.headers.get("x-pf-webhook-signature")
    public_key = request.headers.get("x-pf-webhook-public-key")

    if settings.printful_webhook_public_key and public_key != settings.printful_webhook_public_key:
        raise HTTPException(status_code=401, detail="Unexpected Printful public key")
    if not verify_printful_webhook(body, signature):
        raise HTTPException(status_code=401, detail="Invalid Printful signature")

    event = _webhook_event(body)
    event_type = event.get("type") or ""
    event_hash = hashlib.sha256(body).hexdigest()

    existing = session.scalar(
        select(FulfillmentEvent).where(
            FulfillmentEvent.provider == "printful",
            FulfillmentEvent.provider_event_id == event_hash,
        )
    )
    if existing:
        return {"ok": True, "duplicate": True}

    data = _object(event.get("data"), "data")
    pf_order = _object(data.get("order"), "order")
    external_id = pf_order.get("external_id")
    order = None
    if external_id:
        order = session.scalar(select(Order).where(Order.order_number == external_id))

    result = "IGNORED"
    if order is not None:
        pf_status = str(pf_order.get("status") or "").upper()
        if pf_order.get("id") is not None:
            order.printful_order_id = str(pf_order["id"])

        if event_type in {"order_created", "order_updated"}:
            order.fulfillment_state = pf_status or "DRAFT"
            if pf_status == "FULFILLED":
                order.order_state = "SHIPPED"
            elif pf_status == "PARTIAL":
                order.order_state = "PARTIALLY_SHIPPED"
            elif pf_status == "INPROCESS":
                order.order_state = "IN_PRODUCTION"
            elif order.order_state == "PAID":
                order.order_state = "FULFILLMENT_SUBMITTED"
            result = order.fulfillment_state
        elif event_type == "order_put_hold":
            order.fulfillment_state = "HOLD"
            order.order_state = "FULFILLMENT_HOLD"
            result = "HOLD"
        elif event_type == "order_failed":
            order.fulfillment_state = "FAILED"
            order.order_state = "FULFILLMENT_FAILED"
            result = "FAILED"
        elif event_type == "order_canceled":
            order.fulfillment_state = "CANCELED"
            result = "CANCELED"
        elif event_type in {"shipment_sent", "shipment_delivered", "shipment_returned"}:
            shipment = upsert_printful_shipment(
                session,
                order,
                _object(data.get("shipment"), "shipment"),
                event_type=event_type,
                printful_order_status=pf_order.get("status"),
            )
            if shipment is not None and event_type == "shipment_sent":
                order.shipped_at = order.shipped_at or shipment.shipped_at or datetime.now(timezone.utc)
            result = shipment.status if shipment is not None else "SHIPMENT_MISSING"

    duplicate = _store_event(session,
        FulfillmentEvent(
            provider="printful",
            provider_event_id=event_hash,
            provider_order_id=str(pf_order.get("id")) if pf_order.get("id") is not None else None,
            event_type=event_type,
            payload_hash=event_hash,
            processing_result=result,
        )
    )
    return {"ok": True, "result": result, "duplicate": duplicate}
