# Private PayPal staging

Use an isolated service account, database and settings. Enable checkout only
inside the private staging perimeter. Allow PayPal to reach exactly
`POST /api/v1/webhooks/paypal` over HTTPS without the human staging login. Apply
the staging TLS hostname to `PUBLIC_BASE_URL`. Keep public checkout closed.

## Secrets and simulation

Use `deploy/staging.env.example` as the base for
`/etc/blackmetalbuddha-staging/staging.env`. Create the separate mode-0600
credentials file with:

```bash
sudo ./tools/set-paypal-sandbox-secret.sh /etc/blackmetalbuddha-staging/paypal-sandbox.env
```

The staging service loads both environment files. The helper reads the secret
from the terminal without echoing it. Put the webhook ID in `staging.env`.
Create the staging settings directory as root with mode 0700 if it does not
already exist. Install the `blackmetalbuddha-staging*` systemd units from
`deploy/systemd`. Enable the staging web and worker services and the staging
reconciliation timer after populating the private settings.

Configure a store-scoped Printful token that permits catalog reads and live
shipping quotes. Keep `PRINTFUL_MODE=disabled`, `PRINTFUL_CONFIRM_ENABLED=false`,
`PRINTFUL_SIMULATE=true`, and `EMAIL_MODE=disabled`. Apply migration
`0009_paypal` to the staging database before enabling the API. Run the worker and
reconciliation with the same staging configuration and account as the web service.

The sample tax rules are synthetic checkout test data. Each configured
destination (for example `US-CO`) needs `basis_points` and a Boolean
`tax_shipping`. Missing rules block payment. Live configuration requires owner
approval of the rules and their applicability to the products and destinations.

## Webhook subscriptions

Listener path is `/api/v1/webhooks/paypal`. Register the URL only after the
operator confirms the HTTPS hostname and listener reachability. The existing
production base would yield `https://blackmetalbuddha.com/api/v1/webhooks/paypal`
for a future approved production deployment using that hostname.

- `CHECKOUT.ORDER.APPROVED`
- `CHECKOUT.PAYMENT-APPROVAL.REVERSED`
- `PAYMENT.CAPTURE.COMPLETED`
- `PAYMENT.CAPTURE.PENDING`
- `PAYMENT.CAPTURE.DECLINED`
- `PAYMENT.CAPTURE.DENIED` if the dashboard offers it for the configured app
- `PAYMENT.CAPTURE.REFUNDED`
- `PAYMENT.CAPTURE.REVERSED`
- `PAYMENT.REFUND.PENDING`
- `PAYMENT.REFUND.FAILED`

Confirm the app's webhook ID is used for verification. An unsigned callback
must be rejected and the actual app must send a successfully verified callback.

## Acceptance

1. At the ordinary storefront, pay with a sandbox wallet. Close the tab after
   approval during an additional run and check that the worker captures it.
2. In a fresh browser profile, pay with a supported sandbox card while signed
   out. Check guest visibility, labels, keyboard navigation and mobile layouts.
   Test a decline, failed or canceled issuer authentication and canceled wallet
   approval. Verify cart retention and capture/fulfillment state.
3. Re-send a verified webhook, submit twice and exercise loss of the capture
   response. Verify one capture, one fulfillment job and a simulated result.
4. Verify a sandbox refund and its app events using the gated admin or the
   sandbox refund command. Exercise supplier billing failure using the local
   mocked Printful adapter and verify the retry performs an external ID lookup.
5. Record date, source revision, sanitized event and order identifiers, test
   outcomes and failures. Keep customer data, secrets and raw payloads private.

The production handoff follows the
[controlled canary runbook](24_PHASE1_LAUNCH_RUNBOOK.md).
