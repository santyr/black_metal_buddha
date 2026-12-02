# PayPal Integration — approved target, 2026-10-04

## Decision and scope

Replace Square with PayPal for new customer checkouts. Use the same PayPal
Business account already configured for Printful billing. Keep the self-hosted
BMB storefront, catalog, order database and direct Printful integration.

The source implements the unified PayPal checkout, with Square retained for
historical refunds and reconciliation. See the
[migration checklist](superpowers/plans/2026-10-04-paypal-migration.md) for
implementation, staging and live evidence.

## Checkout contract

- USD checkout; approved shipping destinations remain United States and Canada.
- BMB collects and validates recipient details and live Printful shipping first.
- Calculate merchandise, shipping and approved tax server-side; freeze the order
  snapshot for each attempt. Use integer cents, converting exactly to PayPal's
  decimal amount strings. Do not treat processing fees as a reduction in the
  gross amount that must match the customer order.
- Replace Square-derived taxes explicitly. PayPal order amounts are not a tax
  calculation service. Missing approved tax configuration blocks production;
  zero tax is allowed only when the approved rules produce zero.
- Create a single-purchase-unit Orders v2 order with CAPTURE intent for ordinary
  PayPal/card checkout. Bind it to the BMB reference, expected merchant and shipping
  snapshot. Persist the provider order ID and operation keys.
- Render one section beneath the final USD total using PayPal JavaScript SDK
  v6. Check wallet and `advanced_cards` eligibility independently. Guest entry
  uses hosted card fields and the SDK's issuer-authentication flow. A durable
  card attempt requests SCA always in sandbox and when required in production.
  PayPal
  Account Optional alone does not establish eligibility.
- Buyer approval/return is not payment. Capture through the server, using the stored
  PayPal order ID and a persistent request ID. An authenticated return may initiate
  capture, but only PayPal's verified completed capture establishes payment.
- Enforce one active attempt per local order. Shipping/address changes require
  requoting and a new attempt; never fulfill an address different from the paid
  snapshot without an explicit reviewed correction process.

## Capture, webhooks and reconciliation

Create/capture/refund each have their own durable `PayPal-Request-Id`. Retry an
uncertain operation with its original key; never generate a new key just because
of a timeout. Observe documented retention limits and reconcile before retrying
an operation whose outcome is unknown.

Use `/api/v1/webhooks/paypal` as the listener. Verify real app webhooks
with PayPal's official verification API and configured environment-specific
webhook ID. Verification outages are retryable; unverified events cannot mutate
payment state. Do not reuse Square signature code. Sandbox simulator delivery
alone does not prove actual app webhook verification.

Handle approved orders by scheduling an idempotent capture attempt, so a buyer
closing the browser cannot strand an approved payment. Capture completion,
pending, denial, refund and reversal events must be reconciled to authoritative
provider records. Subscribe to the exact supported event names when implementing.

Before marking paid, verify the completed capture's identity, related PayPal
order, BMB reference, expected payee, USD currency and full gross amount. Deduplicate
by provider/event and capture ID. Atomically record payment and enqueue one
Printful submission. Pending or approved states cannot trigger production.
Late events must not regress a refunded/reversed order to paid.

Reconciliation repairs missed webhooks and lost capture responses, including
approved-but-not-captured orders, pending captures, refunds and paid orders
missing fulfillment work. Alerts expose capture failures and payment reversals.

## Printful billing and cash availability

Customer payment and supplier billing remain separate transactions. Available
PayPal USD receipts may cover Printful through its automatic-payment agreement;
verify that agreement's funding preference. Funds can be held or unavailable.
Maintain a suitable backup source or funded Printful Wallet. A completed capture
does not prove funds are spendable or that Printful billing succeeded.

Preserve existing Printful external-ID deduplication, cost checks and confirmation
gates. A paid order with failed supplier billing enters an actionable hold/failure
workflow: reconcile the supplier order before retrying and never charge the buyer
again to retry fulfillment.

## Refunds and history

Refund PayPal captures through the Payments API, with durable request IDs and
local pending/completed/failed tracking. Preserve partial-refund limits and prevent
concurrent over-refunds. Customer refunds and Printful cancellations/refunds are
separate operations; do not promise cancellation once production has started.

Keep Square order/payment/refund identifiers for historical records. Route legacy
refunds and reconciliation to Square only for those records, if any exist. Stop
creating new Square checkouts at cutover; retire legacy credentials/listeners only
after outstanding records are settled and the retention requirements are met.

## Later payments

[ADR-001](10_ADR_LIGHTNING_DEFERRED.md) records the Phase 2 Lightning and
treasury settlement roadmap. Phase 1 adds no separate wallet or crypto integration.

## Sources

Reviewed 2026-10-04; recheck exact API fields and eligibility during implementation.

- [Orders v2](https://developer.paypal.com/docs/api/orders/v2/)
- [Payments v2](https://developer.paypal.com/docs/api/payments/v2/)
- [Webhook verification](https://developer.paypal.com/api/rest/webhooks/rest/)
- [Idempotency](https://developer.paypal.com/api/rest/reference/idempotency/)
- [SDK v6 wallet](https://developer.paypal.com/checkout/integrate)
- [SDK v6 hosted card fields](https://developer.paypal.com/expanded/card-fields)
- [Automatic-payment funding](https://www.paypal.com/webapps/mpp/popup/about-payment-methods)
- [Payment holds](https://www.paypal.com/us/cshelp/article/why-is-my-payment-on-hold-or-unavailable-help126)
- [Printful billing](https://help.printful.com/hc/en-us/articles/50264607936785-How-does-the-Printful-billing-system-work)
