# ADR-001 — Phase 2 Lightning checkout after fiat launch

**Status:** Accepted roadmap. Implementation deferred.

## Entry criteria

Start only after public PayPal checkout is live, production wallet and signed-out
guest cards work, a paid shirt has reached Printful with supplier billing and
tracking reconciled, and routine orders run automatically.

## Customer payment and fulfillment

Show the same authoritative USD total, an expiring sats quote, a mobile **Open
wallet** action, a desktop QR code and a copyable invoice. Use a dedicated BMB
Cashu wallet on the existing Breez/Spark-backed mint. A verified paid mint quote
and durable claim of BMB's proofs release the order through the same fulfillment
workflow with the same duplicate and cost protections. Persist quote expiration
and reconcile late payments and interrupted proof claims.

## Treasury settlement

Use only BMB's own proofs to pay a Breez bridge invoice for native USDC on Base
delivered to the store's Coinbase Business deposit address. Coinbase converts to
USD and sends ACH to the business bank linked to PayPal. PayPal funds Printful.
Keep a fulfillment reserve to cover settlement delays and reconcile the bridge,
refunds, Coinbase credit, conversion, and USD payout separately from order payment.

Verify merchant and service eligibility, quote economics and a controlled test
transfer in Phase 2 before relying on this path. Phase 1 changes this roadmap only.
