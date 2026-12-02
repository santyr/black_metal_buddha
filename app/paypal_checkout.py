"""Durable PayPal checkout transitions shared by HTTP and reconciliation."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import update

from .models import Order
from .orders import OrderError, enqueue_job, recalculate_total, shipping_quote_is_fresh, validate_pending_catalog
from .payments.paypal import money
from .tax import calculate_tax_cents


def lock_order(session, order):
    session.execute(update(Order).where(Order.id == order.id)
                    .values(updated_at=Order.updated_at)
                    .execution_options(synchronize_session=False))
    session.refresh(order)


def validate_order(order, remote, merchant):
    units = remote.get("purchase_units") or []
    if (remote.get("intent") != "CAPTURE" or len(units) != 1
            or not remote.get("id") or order.paypal_order_id not in {None, remote["id"]}):
        raise OrderError("PayPal order identity mismatch")
    unit = units[0]
    amount = unit.get("amount") or {}
    if (unit.get("reference_id") != order.order_number
            or (unit.get("payee") or {}).get("merchant_id") != merchant
            or {key: amount.get(key) for key in money(order.total_cents)} != money(order.total_cents)):
        raise OrderError("PayPal merchant, reference or amount mismatch")
    return unit


def price_order(session, order, config):
    lock_order(session, order)
    if order.paypal_create_key or order.square_order_id or order.order_state != "PENDING_PAYMENT":
        raise OrderError("Payment attempt already started")
    if not shipping_quote_is_fresh(order) or order.currency != "USD":
        raise OrderError("Request a fresh USD shipping quote")
    validate_pending_catalog(session, order)
    order.tax_cents = calculate_tax_cents(order, config)
    recalculate_total(order)
    session.commit()


def start_order(session, order, client, expected_total, *, flow="wallet"):
    lock_order(session, order)
    if order.square_order_id or order.square_payment_link_id or order.order_state != "PENDING_PAYMENT":
        raise OrderError("Order cannot start payment")
    if expected_total != order.total_cents:
        raise OrderError("The order total changed. Review the current quote.")
    if order.paypal_flow and order.paypal_flow != flow:
        raise OrderError("This payment attempt already uses a different method. Return to your cart to start a new checkout.")
    if not order.paypal_create_key:
        if not shipping_quote_is_fresh(order) or order.currency != "USD":
            raise OrderError("Request a fresh USD shipping quote")
        validate_pending_catalog(session, order)
        if calculate_tax_cents(order, client.config) != order.tax_cents:
            raise OrderError("Tax changed. Review a fresh quote.")
        order.paypal_flow = flow
        order.paypal_create_key = str(uuid4())
        order.paypal_capture_key = str(uuid4())
        order.paypal_started_at = datetime.now(timezone.utc)
        session.commit()
        lock_order(session, order)
    if order.paypal_order_id:
        return order.paypal_order_id
    started = order.paypal_started_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - started >= timedelta(hours=5):
        raise OrderError("An earlier PayPal request needs reconciliation")
    result = client.create_order(order, request_id=order.paypal_create_key)
    if not result.get("id"):
        raise OrderError("PayPal did not return an order ID")
    remote = client.get_order(result["id"])
    if remote.get("id") != result["id"]:
        raise OrderError("PayPal returned a different order ID")
    validate_order(order, remote, client.config.paypal_merchant_id)
    order.paypal_order_id = result["id"]
    session.commit()
    return order.paypal_order_id


def reconcile_payment(session, order, client, *, capture_approved=False):
    lock_order(session, order)
    remote = client.get_order(order.paypal_order_id)
    unit = validate_order(order, remote, client.config.paypal_merchant_id)
    payments = unit.get("payments") or {}
    captures = payments.get("captures") or []
    if (not captures and remote.get("status") == "APPROVED" and capture_approved
            and order.payment_state == "PENDING"):
        if (not order.paypal_started_at
                or datetime.now(timezone.utc) - order.paypal_started_at.replace(tzinfo=timezone.utc) >= timedelta(hours=5)):
            raise OrderError("Uncaptured PayPal order requires owner reconciliation")
        if not order.paypal_capture_key:
            raise OrderError("PayPal capture request ID missing")
        card = (remote.get("payment_source") or {}).get("card") or {}
        if order.paypal_flow == "card" and not card:
            raise OrderError("PayPal did not return the approved card source")
        authentication = card.get("authentication_result") or {}
        liability_shift = authentication.get("liability_shift")
        three_ds = authentication.get("three_d_secure") or {}
        unenrolled = (three_ds.get("enrollment_status") in {"N", "U"}
                      and not three_ds.get("authentication_status"))
        if liability_shift == "UNKNOWN" or (liability_shift == "NO" and not unenrolled):
            raise OrderError("Card issuer authentication did not complete")
        client.capture_order(order.paypal_order_id, request_id=order.paypal_capture_key)
        remote = client.get_order(order.paypal_order_id)
        unit = validate_order(order, remote, client.config.paypal_merchant_id)
        payments = unit.get("payments") or {}
        captures = payments.get("captures") or []
    if not captures:
        return False
    if len(captures) != 1:
        raise OrderError("Unexpected PayPal capture count")
    capture = captures[0]
    if (capture.get("amount") != money(order.total_cents) or not capture.get("id")
            or order.paypal_capture_id not in {None, capture["id"]}):
        raise OrderError("PayPal capture amount or identity mismatch")
    order.paypal_capture_id = capture["id"]
    status = capture.get("status")
    if payments.get("refunds"):
        from .refunds import apply_paypal_refund
        session.flush()
        for refund in payments["refunds"]:
            apply_paypal_refund(session, order, client.get_refund(refund["id"]), commit=False)
        session.flush()
    if status in {"REFUNDED", "PARTIALLY_REFUNDED"}:
        if order.payment_state not in {"COMPLETED", "REVERSED"}:
            order.payment_state = "REVIEW"
        if status == "REFUNDED" and order.refund_state != "COMPLETED":
            order.refund_state = "PENDING"
        return False
    if order.payment_state in {"REVERSED", "REVIEW"}:
        return False
    if order.payment_state == "COMPLETED":
        if status == "COMPLETED" and order.order_state == "PAID" and order.refund_state != "COMPLETED":
            enqueue_job(session, order, "SUBMIT_PRINTFUL_ORDER")
            enqueue_job(session, order, "SEND_ORDER_CONFIRMATION")
        return True
    if status in {"DECLINED", "FAILED", "DENIED"}:
        order.payment_state = "FAILED"
        order.order_state = "PAYMENT_FAILED"
    if status != "COMPLETED":
        return False
    order.payment_state = "COMPLETED"
    order.order_state = "PAID"
    order.paid_at = datetime.now(timezone.utc)
    enqueue_job(session, order, "SUBMIT_PRINTFUL_ORDER")
    enqueue_job(session, order, "SEND_ORDER_CONFIRMATION")
    return True
