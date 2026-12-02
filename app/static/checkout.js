(async () => {
  const app = document.querySelector('[data-checkout-app]');
  const canary = app?.hasAttribute('data-checkout-canary');
  if (!app || !window.BMBCart || (!canary && !window.BMBCart.phase1)) return;
  await window.BMBCart.ready;

  const cart = window.BMBCart.read();
  const form = app.querySelector('[data-checkout-form]');
  const itemsEl = app.querySelector('[data-checkout-items]');
  const subtotalEl = app.querySelector('[data-checkout-subtotal]');
  const shippingEl = app.querySelector('[data-checkout-shipping]');
  const shippingStep = app.querySelector('[data-shipping-step]');
  const shippingRatesEl = app.querySelector('[data-shipping-rates]');
  const priceButton = app.querySelector('[data-price-button]');
  const editAddress = app.querySelector('[data-edit-address]');
  const payment = app.querySelector('[data-payment]');
  const wallets = [...app.querySelectorAll('[data-wallet]')];
  const guestCard = app.querySelector('[data-guest-card]');
  const payCard = app.querySelector('[data-pay-card]');
  const availability = app.querySelector('[data-card-availability]');
  const billingPostal = app.querySelector('#billing-postal');
  const quoteButton = app.querySelector('[data-quote-button]');
  const statusEl = app.querySelector('[data-checkout-status]');

  let orderNumber = null;
  let selectedShipping = null;
  let frozenTotal = null;
  let paymentBusy = false;
  let attemptStarted = false;
  const walletSessions = new Map();
  let cardSession;

  function orderPath() {
    return '/api/v1/orders/' + encodeURIComponent(orderNumber);
  }

  function post(path, data = {}) {
    return api(orderPath() + path, {method: 'POST', body: JSON.stringify(data)});
  }

  function chooseShipping() {
    payment.hidden = true;
    frozenTotal = null;
    app.querySelector('[data-checkout-tax]').textContent = 'Calculated next';
    app.querySelector('[data-checkout-total]').textContent = '—';
  }

  function updateAddressLabels() {
    const canada = form.elements.country_code.value === 'CA';
    form.querySelector('label[for="checkout-state"]').textContent = canada ? 'Province' : 'State';
    form.querySelector('label[for="checkout-postal"]').textContent = canada ? 'Postal code' : 'ZIP code';
    form.elements.state.placeholder = canada ? 'ON' : 'CO';
  }

  form.elements.country_code.addEventListener('change', updateAddressLabels);
  updateAddressLabels();

  function setStatus(message, isError = false) {
    statusEl.textContent = message || '';
    statusEl.classList.toggle('is-error', Boolean(isError));
  }

  function errorMessage(error, fallback) {
    if (error && typeof error.detail === 'string') return error.detail;
    if (Array.isArray(error?.detail)) {
      return error.detail.map((item) => item.msg).filter(Boolean).join(' ') || fallback;
    }
    return fallback;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...(options.headers || {})
      }
    });
    let data = null;
    try { data = await response.json(); } catch (_) { data = null; }
    if (!response.ok) {
      const error = new Error(errorMessage(data, 'Request failed.'));
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function renderCartSummary() {
    itemsEl.innerHTML = '';
    if (!cart.length) {
      const message = document.createElement('p');
      message.textContent = 'Your cart is empty.';
      itemsEl.appendChild(message);
      form.querySelectorAll('input, select, button').forEach((control) => {
        control.disabled = true;
      });
      return;
    }

    let subtotal = 0;
    let currency = 'USD';
    cart.forEach((item) => {
      const row = document.createElement('div');
      row.className = 'checkout-item';

      const name = document.createElement('span');
      name.textContent = item.name + ' · ' + item.size + ' × ' + String(item.quantity || 1);

      const lineTotal = (Number(item.priceCents) || 0) * (Number(item.quantity) || 1);
      subtotal += lineTotal;
      currency = item.currency || currency;

      const price = document.createElement('strong');
      price.textContent = window.BMBCart.formatMoney(lineTotal, currency);

      row.append(name, price);
      itemsEl.appendChild(row);
    });

    subtotalEl.textContent = window.BMBCart.formatMoney(subtotal, currency);
  }

  function orderPayload() {
    const data = new FormData(form);
    const recipient = {
      name: String(data.get('name') || '').trim(),
      email: String(data.get('email') || '').trim(),
      phone: String(data.get('phone') || '').trim() || null,
      address1: String(data.get('address1') || '').trim(),
      address2: String(data.get('address2') || '').trim() || null,
      city: String(data.get('city') || '').trim(),
      state: String(data.get('state') || '').trim().toUpperCase(),
      postal_code: String(data.get('postal_code') || '').trim(),
      country_code: String(data.get('country_code') || 'US').trim().toUpperCase()
    };
    return {
      recipient,
      items: cart.map((item) => ({
        sku: item.sku,
        printful_variant_id: item.variantId || null,
        quantity: Math.max(1, Math.min(10, Number(item.quantity) || 1))
      }))
    };
  }

  function renderShippingRates(rates) {
    shippingRatesEl.innerHTML = '';
    selectedShipping = null;
    priceButton.disabled = true;

    if (!rates.length) {
      const message = document.createElement('p');
      message.textContent = 'No shipping methods are currently available for this address.';
      shippingRatesEl.appendChild(message);
      return;
    }

    rates.forEach((rate, index) => {
      const label = document.createElement('label');
      label.className = 'shipping-option';

      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'shipping_method';
      radio.value = rate.shipping;
      radio.required = true;

      const copy = document.createElement('span');
      const title = document.createElement('strong');
      title.textContent = rate.name || rate.shipping;
      const detail = document.createElement('small');
      let eta = '';
      if (rate.min_delivery_days != null && rate.max_delivery_days != null) {
        eta = ' · estimated ' + rate.min_delivery_days + '–' + rate.max_delivery_days + ' business days';
      }
      detail.textContent = window.BMBCart.formatMoney(rate.rate_cents, rate.currency) + eta;
      copy.append(title, detail);

      radio.addEventListener('change', () => {
        chooseShipping();
        selectedShipping = rate;
        priceButton.disabled = false;
        shippingEl.textContent = window.BMBCart.formatMoney(rate.rate_cents, rate.currency);
      });

      if (index === 0) {
        radio.checked = true;
        selectedShipping = rate;
        priceButton.disabled = false;
        shippingEl.textContent = window.BMBCart.formatMoney(rate.rate_cents, rate.currency);
      }

      label.append(radio, copy);
      shippingRatesEl.appendChild(label);
    });
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!cart.length) return;
    if (!form.reportValidity()) return;

    quoteButton.disabled = true;
    setStatus('Verifying cart and requesting current shipping rates…');

    try {
      const order = await api('/api/v1/orders', {
        method: 'POST',
        body: JSON.stringify(orderPayload())
      });
      orderNumber = order.order_number;
      subtotalEl.textContent = window.BMBCart.formatMoney(order.subtotal_cents, order.currency);

      const rates = await api('/api/v1/orders/' + encodeURIComponent(orderNumber) + '/shipping-rates');
      renderShippingRates(rates);
      shippingStep.hidden = false;
      form.querySelectorAll('input, select, button').forEach((control) => {
        control.disabled = true;
      });
      setStatus('Choose a shipping method and review your total.');
      shippingStep.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) {
      quoteButton.disabled = false;
      setStatus(error.message || 'Unable to prepare checkout.', true);
    }
  });

  function setPaymentBusy(busy) {
    paymentBusy = busy;
    payCard.disabled = busy;
    editAddress.disabled = busy || attemptStarted;
    shippingRatesEl.querySelectorAll('input').forEach((input) => {
      input.disabled = busy || attemptStarted;
    });
    priceButton.disabled = busy || attemptStarted;
  }

  async function createPayment(flow) {
    if (!canary && JSON.stringify(window.BMBCart.read()) !== JSON.stringify(cart)) {
      throw new Error('Your cart changed. Reload checkout for a fresh quote.');
    }
    attemptStarted = true;
    const checkout = await post('/paypal-checkout?total_cents=' + frozenTotal + '&flow=' + flow);
    return {orderId: checkout.orderId};
  }

  async function completePayment(orderId) {
    try { if (!canary) sessionStorage.setItem('bmb-active-order', orderNumber); } catch (_) { /* Storage is optional. */ }
    let order;
    try {
      order = await post('/paypal-capture?paypal_order_id=' + encodeURIComponent(orderId));
    } catch (error) {
      setStatus(error.message, true);
      window.location.assign('/orders/' + encodeURIComponent(orderNumber));
      return;
    }
    if (order.payment_state === 'FAILED') {
      setStatus('Payment was declined. Your cart is saved. Contact support with your order number if you need help.', true);
      return;
    }
    window.location.assign('/orders/' + encodeURIComponent(orderNumber));
  }

  async function showPayment() {
    if (!window.paypal) throw new Error('PayPal could not load. Your cart is saved.');
    const {clientToken} = await post('/paypal-token');
    const sdk = await window.paypal.createInstance({
      clientToken, components: ['paypal-payments', 'venmo-payments', 'card-fields'], pageType: 'checkout'
    });
    const methods = await sdk.findEligibleMethods({currencyCode: 'USD'});
    const callbacks = {
      onApprove: ({orderId}) => completePayment(orderId),
      onCancel: () => setStatus('Payment canceled. Your cart is saved.'),
      onError: () => setStatus('PayPal could not complete payment. Your cart is saved.', true)
    };
    const factories = {
      paypal: 'createPayPalOneTimePaymentSession',
      paylater: 'createPayLaterOneTimePaymentSession',
      venmo: 'createVenmoOneTimePaymentSession'
    };
    walletSessions.clear();
    for (const wallet of wallets) {
      const method = wallet.dataset.wallet;
      const factory = factories[method];
      wallet.hidden = true;
      if (!methods.isEligible(method) || typeof sdk[factory] !== 'function') continue;
      if (method === 'paylater') {
        const {productCode, countryCode} = methods.getDetails(method);
        wallet.productCode = productCode;
        wallet.countryCode = countryCode;
      }
      walletSessions.set(method, sdk[factory](callbacks));
      wallet.hidden = false;
    }
    guestCard.hidden = true;
    cardSession = null;
    if (methods.isEligible('advanced_cards')) {
      try {
        cardSession = sdk.createCardFieldsOneTimePaymentSession();
        app.querySelectorAll('[data-card-field]').forEach((container) => {
          const placeholder = {number: 'Card number', expiry: 'Expiry (MM/YY)', cvv: 'Security code'};
          container.replaceChildren(cardSession.createCardFieldsComponent({
            type: container.dataset.cardField,
            placeholder: placeholder[container.dataset.cardField]
          }));
        });
        guestCard.hidden = false;
      } catch (_) {
        cardSession = null;
      }
    }
    availability.textContent = cardSession ? '' : (walletSessions.size
      ? 'Guest card entry is unavailable for this checkout. You can still use an available option above.'
      : 'Payment is unavailable for this checkout. Your cart is saved.');
    payment.hidden = false;
  }

  editAddress.addEventListener('click', () => {
    if (attemptStarted || paymentBusy) return;
    orderNumber = null;
    shippingStep.hidden = true;
    shippingEl.textContent = 'Calculated next';
    chooseShipping();
    form.querySelectorAll('input, select, button').forEach((control) => { control.disabled = false; });
    form.elements.address1.focus();
  });

  priceButton.addEventListener('click', async () => {
    if (!orderNumber || !selectedShipping || paymentBusy || attemptStarted) return;
    setPaymentBusy(true);
    setStatus('Checking shipping and tax…');
    try {
      await post('/shipping', {shipping: selectedShipping.shipping});
      const priced = await post('/paypal-price');
      frozenTotal = priced.total_cents;
      for (const [label, field] of [['shipping', 'shipping_cents'], ['tax', 'tax_cents'], ['total', 'total_cents']]) {
        app.querySelector('[data-checkout-' + label + ']').textContent =
          window.BMBCart.formatMoney(priced[field], priced.currency);
      }
      billingPostal.value = form.elements.postal_code.value;
      await showPayment();
      setStatus('');
      payment.scrollIntoView({block: 'nearest'});
    } catch (error) {
      setStatus(error.message || 'Unable to prepare payment.', true);
    } finally {
      setPaymentBusy(false);
    }
  });

  for (const wallet of wallets) {
    wallet.addEventListener('click', async () => {
      const walletSession = walletSessions.get(wallet.dataset.wallet);
      if (!walletSession || paymentBusy || frozenTotal === null) return;
      setPaymentBusy(true);
      try {
        await walletSession.start({presentationMode: 'auto'}, createPayment('wallet'));
      } catch (error) {
        setStatus(error.message || 'PayPal could not complete checkout. Your cart is saved.', true);
      } finally {
        setPaymentBusy(false);
      }
    });
  }

  payCard.addEventListener('click', async () => {
    if (paymentBusy || frozenTotal === null) return;
    if (!billingPostal.value.trim()) {
      billingPostal.focus();
      setStatus('Enter the billing ZIP or postal code for your card.', true);
      return;
    }
    setPaymentBusy(true);
    try {
      const {orderId} = await createPayment('card');
      const {state, data} = await cardSession.submit(orderId, {
        billingAddress: {postalCode: billingPostal.value.trim()}
      });
      if (state === 'succeeded' && String(data.liabilityShift || '').toUpperCase() !== 'UNKNOWN') {
        await completePayment(data.orderId);
      } else if (state === 'canceled') {
        setStatus('Card authentication canceled. Your cart is saved.');
      } else if (state === 'pending') {
        window.location.assign('/orders/' + encodeURIComponent(orderNumber));
      } else {
        setStatus('Card payment did not complete. Check your card details and try again.', true);
      }
    } catch (error) {
      setStatus(error.message || 'Card checkout could not complete. Your cart is saved.', true);
    } finally {
      setPaymentBusy(false);
    }
  });

  if (!canary) {
    renderCartSummary();
    return;
  }
  const token = window.location.hash.slice(1);
  if (token) window.history.replaceState(null, '', window.location.pathname);
  try {
    const order = await api('/api/v1/paypal-canary/session', {
      method: 'POST', body: JSON.stringify({token})
    });
    orderNumber = order.order_number;
    frozenTotal = order.total_cents;
    for (const [label, field] of [['subtotal', 'subtotal_cents'], ['shipping', 'shipping_cents'],
                                  ['tax', 'tax_cents'], ['total', 'total_cents']]) {
      app.querySelector('[data-checkout-' + label + ']').textContent =
        window.BMBCart.formatMoney(order[field], order.currency);
    }
    await showPayment();
  } catch (error) {
    setStatus(error.message || 'Canary checkout unavailable.', true);
  }
})();
