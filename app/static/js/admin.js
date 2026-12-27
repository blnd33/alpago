/* Alpago admin shell: mobile nav, live badges, notifications, PWA install, web push. */
(function () {
  'use strict';
  var doc = document, body = doc.body;
  var $ = function (id) { return doc.getElementById(id); };

  /* ---------- Customer notification fallback (after approve / reject) ---------- */
  // The API pushes to the customer when they subscribed; otherwise offer a prefilled WhatsApp message.
  window.Alp = window.Alp || {};
  Alp.afterBookingDecision = function (data) {
    if (!data || !data.success) return Promise.resolve();
    if (data.customer_pushed) { Alp.toast('Customer notified on their phone.', 'success'); return Promise.resolve(); }
    if (!data.whatsapp_url) return Promise.resolve();
    return Alp.confirm('The guest has no push notifications. Send them a WhatsApp message?',
      { ok: 'Open WhatsApp', cancel: 'Skip', href: data.whatsapp_url });
  };

  /* ---------- Whole table rows open their page ---------- */
  // A <tr data-href> opens on a click anywhere in it. Links, buttons and fields inside keep their own job,
  // selecting text does not navigate, and Ctrl/Cmd or middle click opens a new tab. The row's own link
  // stays for keyboard and screen-reader users.
  function rowTarget(e) {
    var row = e.target.closest && e.target.closest('tr[data-href]');
    if (!row || e.target.closest('a, button, input, select, textarea, label, summary, [role="button"], form')) return null;
    var sel = window.getSelection && window.getSelection();
    if (sel && String(sel).length && row.contains(sel.anchorNode)) return null;
    return row;
  }
  doc.addEventListener('click', function (e) {
    var row = rowTarget(e); if (!row || e.button !== 0) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey) window.open(row.dataset.href, '_blank', 'noopener');
    else window.location.href = row.dataset.href;
  });
  doc.addEventListener('auxclick', function (e) {
    var row = rowTarget(e); if (row && e.button === 1) { e.preventDefault(); window.open(row.dataset.href, '_blank', 'noopener'); }
  });

  /* ---------- Mobile sidebar ---------- */
  function openNav() { body.classList.add('alp-nav-open'); var c = doc.querySelector('.alp-sidebar__close'); if (c) c.focus(); }
  function closeNav() { body.classList.remove('alp-nav-open'); }
  doc.addEventListener('click', function (e) {
    if (e.target.closest('[data-alp-nav-open]')) openNav();
    else if (e.target.closest('[data-alp-nav-close]')) closeNav();
  });
  doc.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeNav(); });

  /* ---------- Live badges + dashboard stats ---------- */
  function setBadge(id, value) {
    var el = $(id); if (!el) return;
    el.textContent = value;
    el.hidden = !(value > 0);
  }
  function setText(id, value) { var el = $(id); if (el) el.textContent = value; }
  var fmt = function (n) { return (Math.round(Number(n) || 0)).toLocaleString('en-US'); };

  function refreshLive() {
    if (doc.hidden) return;
    fetch('/admin/api/live-dashboard', { alpSilent: true })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !data.success) return;
        var c = data.counts, s = data.stats;
        setBadge('pendingBookingsBadge', c.pending_bookings);
        setBadge('pendingOrdersBadge', c.pending_orders);
        setBadge('lessonsBadge', c.pending_lessons);
        setBadge('notifBadge', c.unread_notifications);
        setText('statTotalBookings', fmt(s.total_bookings));
        setText('statTodayBookings', fmt(s.today_bookings));
        setText('statTodayRevenue', fmt(s.today_revenue));
        setText('statPending', fmt(c.pending_bookings));
        setText('statTotalOrders', fmt(s.total_orders));
        setText('statStoreRevenue', fmt(s.store_revenue));
        setText('statTotalProducts', fmt(s.total_products));
        doc.dispatchEvent(new CustomEvent('alp:live', { detail: data }));
      })
      .catch(function () {});
  }
  refreshLive();
  setInterval(refreshLive, 10000);
  doc.addEventListener('visibilitychange', function () { if (!doc.hidden) refreshLive(); });

  /* ---------- Notifications dropdown ---------- */
  var notifBtn = $('notifBtn'), notifList = $('notifList');
  function timeAgo(iso) {
    if (!iso) return '';
    var d = new Date(iso + (iso.endsWith('Z') ? '' : 'Z')), s = (Date.now() - d.getTime()) / 1000;
    if (s < 60) return 'just now';
    if (s < 3600) return Math.floor(s / 60) + ' min ago';
    if (s < 86400) return Math.floor(s / 3600) + ' h ago';
    return d.toLocaleDateString();
  }
  function esc(s) { var d = doc.createElement('div'); d.textContent = s == null ? '' : s; return d.innerHTML; }
  function loadNotifications() {
    notifList.innerHTML = '<div style="padding:14px 18px">' +
      '<span class="alp-skel alp-skel--text"></span><span class="alp-skel alp-skel--text" style="width:70%"></span>' +
      '<span class="alp-skel alp-skel--text" style="width:85%;margin-top:18px"></span></div>';
    fetch('/admin/api/notifications', { alpSilent: true })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var items = (data && data.items) || [];
        if (!items.length) {
          notifList.innerHTML = '<div class="alp-notif-empty">' + esc(notifList.dataset.empty || 'No notifications yet') + '</div>';
          return;
        }
        notifList.innerHTML = items.map(function (n) {
          return '<a class="alp-notif-item ' + (n.is_read ? '' : 'is-unread') + '" href="' + esc(n.url || '#') +
            '" data-id="' + n.id + '"><strong>' + esc(n.title) + '</strong>' +
            (n.message ? '<span>' + esc(n.message) + '</span>' : '') +
            '<time>' + esc(timeAgo(n.created_at)) + '</time></a>';
        }).join('');
      })
      .catch(function () {});
  }
  if (notifBtn && notifList) {
    notifList.dataset.empty = notifList.textContent.trim();
    notifBtn.addEventListener('show.bs.dropdown', loadNotifications);
    notifList.addEventListener('click', function (e) {
      var a = e.target.closest('.alp-notif-item'); if (!a) return;
      if (a.classList.contains('is-unread')) {
        fetch('/admin/api/notifications/' + a.dataset.id + '/read', { method: 'POST', alpSilent: true, keepalive: true });
      }
    });
  }

  /* PWA install button: handled by alp.js ([data-pwa-install]). */

  /* ---------- Service worker + web push ---------- */
  var swReg = null, pushBtn = $('pushSubBtn');
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js', { scope: '/' })
      .then(function (reg) { swReg = reg; updatePushUI(); })
      .catch(function () { if (pushBtn) pushBtn.hidden = true; });
  } else if (pushBtn) { pushBtn.hidden = true; }

  function b64ToUint8(b64) {
    var pad = '='.repeat((4 - b64.length % 4) % 4);
    var raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function setPushState(on) {
    if (!pushBtn) return;
    pushBtn.classList.toggle('is-on', on);
    $('pushBellIcon').className = on ? 'icon-bell-ring' : 'icon-bell-off';
    var label = $('pushBtnLabel');
    if (label) label.textContent = on ? (pushBtn.dataset.on || 'Alerts on') : (pushBtn.dataset.off || label.textContent);
  }
  function updatePushUI() {
    if (!pushBtn) return;
    if (!('PushManager' in window) || !swReg) { pushBtn.hidden = true; return; }
    swReg.pushManager.getSubscription().then(function (sub) { setPushState(!!sub); });
  }
  if (pushBtn) {
    pushBtn.dataset.off = ($('pushBtnLabel') || {}).textContent;
    pushBtn.addEventListener('click', function () {
      if (!swReg || !('PushManager' in window)) { Alp.toast('Push notifications are not supported in this browser.', 'warning'); return; }
      swReg.pushManager.getSubscription().then(function (existing) {
        if (existing) {
          return existing.unsubscribe().then(function () {
            return fetch('/admin/push/unsubscribe', { method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ endpoint: existing.endpoint }) });
          }).then(function () { setPushState(false); Alp.toast('Alerts turned off on this device.'); });
        }
        return Notification.requestPermission().then(function (perm) {
          if (perm !== 'granted') { Alp.toast('Notifications are blocked for this site.', 'warning'); return; }
          return fetch('/admin/push/vapid-key').then(function (r) { return r.json(); }).then(function (d) {
            if (!d.success) throw new Error(d.error || 'No key');
            return swReg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToUint8(d.key) });
          }).then(function (sub) {
            var j = sub.toJSON();
            return fetch('/admin/push/subscribe', { method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth }) });
          }).then(function () { setPushState(true); Alp.toast('Alerts on. New bookings will reach this device.', 'success'); });
        });
      }).catch(function (err) { Alp.toast('Push error: ' + err.message, 'danger'); });
    });
  }
})();

/* Back button in the top bar.
   Keeps a short trail of the admin pages visited in this tab, so Back goes to the
   page you actually came from - even after saving a form that reloads the same page.
   With nothing to go back to, it goes to the dashboard. Hidden on the dashboard itself. */
(function () {
  var btn = document.querySelector('[data-alp-back]');
  if (!btn) return;
  var KEY = 'alp_trail', here = location.pathname + location.search;
  var home = new URL(btn.href, location.href);
  var isHome = location.pathname === home.pathname || location.pathname.replace(/\/$/, '') === '/admin';
  var trail = [];
  try { trail = JSON.parse(sessionStorage.getItem(KEY) || '[]'); } catch (e) { trail = []; }
  if (!Array.isArray(trail)) trail = [];
  if (trail.length >= 2 && trail[trail.length - 2] === here) {
    trail.pop();                                   // came back one step
  } else if (trail.length && trail[trail.length - 1].split('?')[0] === location.pathname) {
    trail[trail.length - 1] = here;                // same page again (saved a form, changed a filter)
  } else {
    trail.push(here);
  }
  if (isHome) trail = [here];                      // the dashboard starts a fresh trail
  trail = trail.slice(-30);
  try { sessionStorage.setItem(KEY, JSON.stringify(trail)); } catch (e) {}

  var target = trail.length >= 2 ? trail[trail.length - 2] : (isHome ? null : home.pathname + home.search);
  if (!target) return;
  btn.href = target;
  btn.hidden = false;
  var go = function (ev) {
    if (ev) ev.preventDefault();
    var ref = '';
    try { var r = new URL(document.referrer); if (r.origin === location.origin) ref = r.pathname + r.search; } catch (e) {}
    if (ref === target && history.length > 1) history.back();   // keeps scroll position and filters
    else location.href = target;
  };
  btn.addEventListener('click', function (ev) {
    if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button === 1) return;   // open in a new tab as usual
    go(ev);
  });
})();
