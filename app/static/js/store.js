/* Alpago store: add to bag, change quantities, remove. Needs window.ST (store/_card.html). */
(function () {
  'use strict';
  var ST = window.ST;
  if (!ST) return;

  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': ST.csrf, 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return { success: false }; });
    });
  }

  function say(el, text, link) {
    if (!el) { if (text) window.alert(text); return; }
    el.textContent = text || '';
    if (link) {
      el.appendChild(document.createTextNode(' · '));
      var a = document.createElement('a');
      a.href = ST.urls.cart; a.textContent = ST.t.view;
      el.appendChild(a);
    }
  }

  // Quantity steppers on the product page
  document.querySelectorAll('[data-st-step]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var input = document.getElementById(btn.getAttribute('aria-controls'));
      var max = parseInt(input.max || '999', 10);
      var v = Math.min(max, Math.max(1, (parseInt(input.value, 10) || 1) + parseInt(btn.getAttribute('data-st-step'), 10)));
      input.value = v;
    });
  });

  // 'Order on WhatsApp' on the product page sends the quantity picked (steppers above run first)
  document.querySelectorAll('[data-st-wa-qty]').forEach(function (link) {
    var input = document.getElementById(link.getAttribute('data-st-wa-qty'));
    if (!input) return;
    var base = link.getAttribute('href');
    function sync() { link.href = base + '?qty=' + Math.max(1, parseInt(input.value, 10) || 1); }
    input.addEventListener('input', sync);
    input.addEventListener('change', sync);
    document.querySelectorAll('[data-st-step][aria-controls="' + input.id + '"]').forEach(function (b) {
      b.addEventListener('click', sync);
    });
    sync();
  });

  // Add to bag (cards and product page)
  document.querySelectorAll('[data-st-add]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var qtyInput = btn.getAttribute('data-st-qty') ? document.getElementById(btn.getAttribute('data-st-qty')) : null;
      var status = document.getElementById(btn.getAttribute('data-st-status') || 'stStatus');
      btn.disabled = true;
      post(ST.urls.add, { product_id: parseInt(btn.getAttribute('data-st-add'), 10), quantity: qtyInput ? parseInt(qtyInput.value, 10) || 1 : 1 })
        .then(function (d) {
          if (d.success) {
            say(status, ST.t.added, true);
            document.querySelectorAll('[data-st-count]').forEach(function (c) { c.textContent = d.total_items; c.hidden = !d.total_items; });
          } else {
            say(status, d.message || ST.t.error);
          }
        })
        .catch(function () { say(status, ST.t.error); })
        .then(function () { btn.disabled = false; });
    });
  });

  // Bag page: +/- and remove reload the page so totals always come from the server
  document.querySelectorAll('[data-st-change]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      btn.disabled = true;
      post(ST.urls.update, { product_id: parseInt(btn.getAttribute('data-st-id'), 10), change: parseInt(btn.getAttribute('data-st-change'), 10) })
        .then(function (d) { if (!d.success) say(document.getElementById('stStatus'), d.message || ST.t.error); else location.reload(); })
        .catch(function () { say(document.getElementById('stStatus'), ST.t.error); })
        .then(function () { btn.disabled = false; });
    });
  });
  document.querySelectorAll('[data-st-remove]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      btn.disabled = true;
      post(ST.urls.remove, { product_id: parseInt(btn.getAttribute('data-st-remove'), 10) })
        .then(function () { location.reload(); });
    });
  });
})();
