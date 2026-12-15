/*!
 * Alpago core UI — shared by the public site, admin panel and POS.
 *  - Thin kummel progress bar for page navigation and every fetch()
 *  - CSRF token on every same-origin POST/PUT/DELETE (fetch + forms)
 *  - Toasts (Alp.toast) — also replaces window.alert with a quiet toast
 *  - Skeleton helpers (Alp.skeleton)
 */
(function () {
  'use strict';

  var doc = document;
  var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var csrfMeta = doc.querySelector('meta[name="csrf-token"]');
  var CSRF = csrfMeta ? csrfMeta.getAttribute('content') : null;

  var Alp = window.Alp = window.Alp || {};
  Alp.csrf = CSRF;
  // Background polling endpoints never show the progress bar.
  Alp.silent = [/\/api\/live-dashboard/, /\/notifications\/unread-count/, /\/api\/pending-count/,
                /\/dashboard\/live-data/, /\/api\/notifications$/];

  /* ------------------------------------------------------------------ */
  /* Progress bar                                                        */
  /* ------------------------------------------------------------------ */
  var bar, barInner, active = 0, value = 0, trickle = null, hideTimer = null;

  function ensureBar() {
    if (bar) return;
    bar = doc.createElement('div');
    bar.className = 'alp-progress';
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-hidden', 'true');
    barInner = doc.createElement('div');
    barInner.className = 'alp-progress__bar';
    bar.appendChild(barInner);
    (doc.body || doc.documentElement).appendChild(bar);
  }
  function setValue(v) {
    value = Math.max(0, Math.min(1, v));
    barInner.style.transform = 'scaleX(' + value + ')';
  }
  Alp.progressStart = function () {
    ensureBar();
    active++;
    if (active > 1) return;
    clearTimeout(hideTimer);
    bar.classList.add('is-active');
    setValue(0.08);
    clearInterval(trickle);
    trickle = setInterval(function () {
      if (value < 0.9) setValue(value + (0.9 - value) * 0.08);
    }, reduceMotion ? 800 : 220);
  };
  Alp.progressDone = function (force) {
    if (!bar) return;
    active = force ? 0 : Math.max(0, active - 1);
    if (active > 0) return;
    clearInterval(trickle);
    setValue(1);
    hideTimer = setTimeout(function () {
      bar.classList.remove('is-active');
      setTimeout(function () { if (!active) setValue(0); }, 320);
    }, 260);
  };

  function sameOrigin(url) {
    try { return new URL(url, location.href).origin === location.origin; } catch (e) { return false; }
  }
  function isSilent(url) {
    return Alp.silent.some(function (re) { return re.test(url); });
  }

  /* ------------------------------------------------------------------ */
  /* fetch(): CSRF header + progress bar                                 */
  /* ------------------------------------------------------------------ */
  if (window.fetch && !window.fetch.__alp) {
    var nativeFetch = window.fetch.bind(window);
    var wrapped = function (input, init) {
      init = init || {};
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var method = (init.method || (input && input.method) || 'GET').toUpperCase();
      var silent = init.alpSilent || isSilent(url);
      if (sameOrigin(url)) {
        var headers = new Headers(init.headers || (input && input.headers) || {});
        if (!headers.has('X-Requested-With')) headers.set('X-Requested-With', 'XMLHttpRequest');
        if (CSRF && !/^(GET|HEAD|OPTIONS)$/.test(method) && !headers.has('X-CSRFToken')) {
          headers.set('X-CSRFToken', CSRF);
        }
        init.headers = headers;
        if (!init.credentials) init.credentials = 'same-origin';
      }
      delete init.alpSilent;
      if (!silent) Alp.progressStart();
      return nativeFetch(input, init).then(function (res) {
        if (!silent) Alp.progressDone();
        return res;
      }, function (err) {
        if (!silent) Alp.progressDone();
        throw err;
      });
    };
    wrapped.__alp = true;
    window.fetch = wrapped;
  }

  /* XMLHttpRequest (legacy code paths): add CSRF header too */
  if (window.XMLHttpRequest && CSRF) {
    var open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (method, url) {
      this.__alpMethod = (method || 'GET').toUpperCase();
      this.__alpSame = sameOrigin(url);
      return open.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      if (this.__alpSame && !/^(GET|HEAD|OPTIONS)$/.test(this.__alpMethod)) {
        try { this.setRequestHeader('X-CSRFToken', CSRF); } catch (e) { /* already sent */ }
      }
      return send.apply(this, arguments);
    };
  }

  /* ------------------------------------------------------------------ */
  /* Forms: inject csrf_token into every POST form (incl. dynamic ones)  */
  /* ------------------------------------------------------------------ */
  function armForm(form) {
    if (!CSRF || !form || form.__alpArmed) return;
    var method = (form.getAttribute('method') || 'GET').toUpperCase();
    if (method !== 'POST') return;
    var action = form.getAttribute('action') || location.href;
    if (!sameOrigin(action)) return;
    if (!form.querySelector('input[name="csrf_token"]')) {
      var input = doc.createElement('input');
      input.type = 'hidden'; input.name = 'csrf_token'; input.value = CSRF;
      form.appendChild(input);
    }
    form.__alpArmed = true;
  }
  Alp.armForms = function (root) {
    (root || doc).querySelectorAll('form').forEach(armForm);
  };
  // Catch programmatic form.submit() too.
  var nativeSubmit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () {
    armForm(this);
    if ((this.getAttribute('target') || '') !== '_blank') Alp.progressStart();
    return nativeSubmit.apply(this, arguments);
  };
  doc.addEventListener('submit', function (e) {
    var form = e.target;
    armForm(form);
    if (!e.defaultPrevented && (form.getAttribute('target') || '') !== '_blank') {
      // Only show the bar if no handler cancels the submit.
      setTimeout(function () { if (!e.defaultPrevented) Alp.progressStart(); }, 0);
    }
  }, true);

  /* ------------------------------------------------------------------ */
  /* Navigation progress (link clicks)                                   */
  /* ------------------------------------------------------------------ */
  doc.addEventListener('click', function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    var href = a.getAttribute('href');
    if (!href || href.charAt(0) === '#' || /^(javascript|mailto|tel|sms|whatsapp):/i.test(href)) return;
    if (a.target && a.target !== '_self') return;
    if (a.hasAttribute('download') || a.dataset.bsToggle || !sameOrigin(a.href)) return;
    var u = new URL(a.href);
    if (u.pathname === location.pathname && u.search === location.search && u.hash) return;
    setTimeout(function () { if (!e.defaultPrevented) Alp.progressStart(); }, 0);
  });
  window.addEventListener('pageshow', function () { Alp.progressDone(true); });

  /* ------------------------------------------------------------------ */
  /* Toasts                                                              */
  /* ------------------------------------------------------------------ */
  var stack;
  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  Alp.toast = function (message, type, ms) {
    if (message == null || message === '') return;
    if (!stack) {
      stack = doc.createElement('div');
      stack.className = 'alp-toasts';
      stack.setAttribute('role', 'status');
      stack.setAttribute('aria-live', 'polite');
      doc.body.appendChild(stack);
    }
    var t = doc.createElement('div');
    t.className = 'alp-toast alp-toast--' + (type || 'info');
    t.innerHTML = '<div>' + escapeHtml(message).replace(/\n/g, '<br>') + '</div>' +
      '<button type="button" class="alp-toast__close" aria-label="Close">&times;</button>';
    stack.appendChild(t);
    requestAnimationFrame(function () { t.classList.add('is-in'); });
    var close = function () {
      t.classList.remove('is-in');
      setTimeout(function () { t.remove(); }, 450);
    };
    t.querySelector('button').addEventListener('click', close);
    setTimeout(close, ms || 5200);
    return t;
  };

  function guessType(msg) {
    var m = String(msg);
    if (/✅|success|saved|تم |بنجاح|سەرکەوتوو|سەرکەفتیانە|confirmed|created|updated|deleted/i.test(m)) return 'success';
    if (/❌|error|خطأ|failed|فشل|هەڵە|خەلەتی|سەرنەکەفت|invalid|denied|not /i.test(m)) return 'danger';
    if (/⚠|warning|تحذير/i.test(m)) return 'warning';
    return 'info';
  }
  // Quiet replacement for browser alert(); survives an immediate reload.
  window.alert = function (msg) {
    Alp.toast(msg, guessType(msg));
    try { sessionStorage.setItem('alp-toast', JSON.stringify({ m: String(msg), t: Date.now() })); } catch (e) {}
  };

  /* ------------------------------------------------------------------ */
  /* Confirm dialog: Alp.confirm(msg, {ok, cancel, danger}) -> Promise   */
  /* ------------------------------------------------------------------ */
  Alp.confirm = function (message, opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      var dlg = doc.createElement('dialog');
      dlg.className = 'alp-dialog';
      dlg.innerHTML = '<form method="dialog"><p class="alp-dialog__msg"></p>' +
        (opts.input ? '<textarea class="alp-dialog__input" rows="3"></textarea>' : '') +
        '<div class="alp-dialog__actions"><button value="cancel" class="alp-btn alp-btn--outline alp-btn--sm"></button>' +
        '<button value="ok" class="alp-btn alp-btn--sm"></button></div></form>';
      dlg.querySelector('.alp-dialog__msg').textContent = message;
      var btns = dlg.querySelectorAll('button');
      btns[0].textContent = opts.cancel || 'Cancel';
      btns[1].textContent = opts.ok || 'Confirm';
      if (opts.danger) btns[1].classList.add('alp-btn--danger');
      if (opts.href) {  // real link so popup blockers allow it
        var a = doc.createElement('a');
        a.className = btns[1].className; a.textContent = btns[1].textContent;
        a.href = opts.href; a.target = '_blank'; a.rel = 'noopener';
        a.addEventListener('click', function () { dlg.close('ok'); });
        btns[1].replaceWith(a); btns = [btns[0], a];
      }
      var input = dlg.querySelector('textarea');
      if (input && opts.placeholder) input.placeholder = opts.placeholder;
      doc.body.appendChild(dlg);
      dlg.addEventListener('close', function () {
        var ok = dlg.returnValue === 'ok';
        resolve(opts.input ? (ok ? input.value : null) : ok);
        dlg.remove();
      });
      if (dlg.showModal) dlg.showModal(); else resolve(window.confirm(message));
      (input || btns[1]).focus();
    });
  };

  /* Declarative confirm: data-alp-confirm="Message" on a <form>, a submit button or a link.
   * Links with data-alp-method="post" are sent as a CSRF-protected POST. data-alp-danger marks
   * the OK button as destructive; data-alp-ok sets its label. */
  function confirmOpts(el) {
    return { danger: el.hasAttribute('data-alp-danger'), ok: el.getAttribute('data-alp-ok') || undefined };
  }
  function postTo(url) {
    var f = doc.createElement('form');
    f.method = 'post'; f.action = url; f.hidden = true;
    doc.body.appendChild(f);
    f.submit();
  }
  doc.addEventListener('click', function (e) {
    var el = e.target.closest('[data-alp-confirm]');
    if (!el || el.tagName === 'FORM') return;
    if (el.dataset.alpConfirmed) { delete el.dataset.alpConfirmed; return; }
    e.preventDefault();
    e.stopImmediatePropagation();
    Alp.confirm(el.getAttribute('data-alp-confirm'), confirmOpts(el)).then(function (ok) {
      if (!ok) return;
      if (el.tagName === 'A') {
        if ((el.getAttribute('data-alp-method') || '').toLowerCase() === 'post') postTo(el.href);
        else location.href = el.href;
      } else {
        el.dataset.alpConfirmed = '1';
        el.click();
      }
    });
  }, true);
  doc.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f.hasAttribute || !f.hasAttribute('data-alp-confirm')) return;
    if (f.dataset.alpConfirmed) { delete f.dataset.alpConfirmed; return; }
    e.preventDefault();
    e.stopImmediatePropagation();
    Alp.confirm(f.getAttribute('data-alp-confirm'), confirmOpts(f)).then(function (ok) {
      if (!ok) return;
      f.dataset.alpConfirmed = '1';
      if (f.requestSubmit) f.requestSubmit(); else f.submit();
    });
  }, true);

  /* ------------------------------------------------------------------ */
  /* Skeletons                                                           */
  /* ------------------------------------------------------------------ */
  Alp.skeleton = {
    rows: function (n, cols) {
      var html = '';
      for (var i = 0; i < (n || 5); i++) {
        html += '<tr class="alp-skel-row">';
        for (var c = 0; c < (cols || 4); c++) {
          html += '<td><span class="alp-skel alp-skel--text" style="width:' + (55 + ((i * 7 + c * 13) % 40)) + '%"></span></td>';
        }
        html += '</tr>';
      }
      return html;
    },
    grid: function (n) {
      var html = '<div class="alp-skel-grid" aria-hidden="true">';
      for (var i = 0; i < (n || 12); i++) html += '<span class="alp-skel"></span>';
      return html + '</div>';
    },
    cards: function (n) {
      var html = '';
      for (var i = 0; i < (n || 3); i++) {
        html += '<div class="alp-card alp-card__body" aria-hidden="true"><span class="alp-skel alp-skel--block"></span>' +
          '<span class="alp-skel alp-skel--title" style="margin-top:16px"></span>' +
          '<span class="alp-skel alp-skel--text"></span><span class="alp-skel alp-skel--text" style="width:70%"></span></div>';
      }
      return html;
    }
  };

  /* ------------------------------------------------------------------ */
  /* Formatting                                                          */
  /* ------------------------------------------------------------------ */
  Alp.lang = doc.documentElement.getAttribute('lang') || 'en';
  Alp.iqd = function (n, unit) {
    var v = Math.round(Number(n) || 0).toLocaleString('en-US');
    if (unit === false) return v;
    return v + (Alp.lang === 'en' ? ' IQD' : ' د.ع');
  };
  // 12-hour clock, the one way a time is shown (mirrors format_clock in app/utils/formatting.py).
  // Alp.hour(20) -> '8:00 PM'; Alp.hour(20, true) -> '8 PM' (tight spots: chart axes, timeline).
  // Alp.clock(date) -> '8:05 PM'.
  function twelve(h, m, short) {
    h = ((Number(h) % 24) + 24) % 24;
    var ap = h < 12 ? 'AM' : 'PM', hh = h % 12 || 12;
    // Leading left-to-right mark keeps '8:00 PM' from showing as 'PM 8:00' on Arabic/Kurdish pages.
    return '\u200e' + (short ? hh + ' ' + ap : hh + ':' + (m < 10 ? '0' : '') + m + ' ' + ap);
  }
  Alp.hour = function (h, short) { return twelve(h, 0, short); };
  Alp.clock = function (d) { return twelve(d.getHours(), d.getMinutes()); };

  /* ------------------------------------------------------------------ */
  /* Installable app (PWA)                                               */
  /*  - registers the service worker on every page (offline + push)      */
  /*  - any [data-pwa-install] button appears when the app can be        */
  /*    installed; on iPhone/iPad it explains "Add to Home Screen"       */
  /* ------------------------------------------------------------------ */
  var installPrompt = null;
  var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;
  var isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) ||
              (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (standalone) doc.documentElement.classList.add('is-standalone');
  if ('serviceWorker' in navigator && location.protocol !== 'file:') {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
    });
  }
  function installButtons() { return doc.querySelectorAll('[data-pwa-install]'); }
  function showInstall(show) { installButtons().forEach(function (b) { b.hidden = !show; }); }
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault(); installPrompt = e; showInstall(true);
  });
  window.addEventListener('appinstalled', function () { installPrompt = null; showInstall(false); });
  Alp.install = function () {
    if (installPrompt) {
      installPrompt.prompt();
      installPrompt.userChoice.then(function () { installPrompt = null; showInstall(false); });
    } else if (isIOS) {
      var ar = Alp.lang === 'ar', ku = Alp.lang === 'ku';
      Alp.confirm(ar ? 'لتثبيت التطبيق: اضغط زر المشاركة في Safari ثم اختر «إضافة إلى الشاشة الرئيسية».'
                : ku ? 'بۆ دامەزراندنا ئەپێ: ل Safari دوگما هەڤپشکرنێ بکە پاشان «زێدەکرن بۆ شاشا سەرەکی» هەلبژێرە.'
                : 'To install: tap the Share button in Safari, then choose "Add to Home Screen".',
                { ok: 'OK', cancel: ar ? 'إغلاق' : ku ? 'گرتن' : 'Close' });
    }
  };

  /* ------------------------------------------------------------------ */
  /* Boot                                                                */
  /* ------------------------------------------------------------------ */
  function boot() {
    Alp.armForms();
    installButtons().forEach(function (b) {
      b.addEventListener('click', Alp.install);
      if (isIOS && !standalone) b.hidden = false;  // Safari has no install prompt: show the how-to
    });
    if (window.MutationObserver) {
      new MutationObserver(function (muts) {
        muts.forEach(function (m) {
          m.addedNodes.forEach(function (n) {
            if (n.nodeType !== 1) return;
            if (n.tagName === 'FORM') armForm(n); else if (n.querySelectorAll) Alp.armForms(n);
          });
        });
      }).observe(doc.body, { childList: true, subtree: true });
    }
    try {
      var pending = JSON.parse(sessionStorage.getItem('alp-toast') || 'null');
      sessionStorage.removeItem('alp-toast');
      if (pending && Date.now() - pending.t < 2500) Alp.toast(pending.m, guessType(pending.m));
    } catch (e) {}
    // Flash messages rendered by the server as toasts
    doc.querySelectorAll('[data-alp-flash]').forEach(function (el) {
      Alp.toast(el.textContent.trim(), el.getAttribute('data-alp-flash'));
      el.remove();
    });
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', boot); else boot();
})();
