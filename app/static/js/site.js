/* Alpago public website: header states, menu drawer, reveal on scroll. */
(function () {
  'use strict';
  document.documentElement.classList.remove('no-js');

  // Home video: none at all for reduced motion; paused while scrolled out of view.
  var video = document.querySelector('[data-ws-video]');
  if (video) {
    var conn = navigator.connection || {};
    var slow = conn.saveData || /(^|-)2g$/.test(conn.effectiveType || '');
    if (slow || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      video.remove();
    } else {
      // Loop only the chosen part (Admin > Website > Photos & video): jump back to the start at the end.
      var start = parseFloat(video.getAttribute('data-start')) || 0;
      var end = parseFloat(video.getAttribute('data-end')) || 0;
      if (start || end) {
        var back = function () { video.currentTime = start; };
        video.addEventListener('loadedmetadata', function () { if (start) back(); });
        if (video.readyState >= 1 && start) back();
        if (end) {
          var watch = function () {
            if (video.currentTime >= end - 0.04 || video.ended) back();
          };
          if ('requestVideoFrameCallback' in video) {
            var frame = function () { watch(); video.requestVideoFrameCallback(frame); };
            video.requestVideoFrameCallback(frame);
          } else {
            video.addEventListener('timeupdate', watch);
          }
        }
        video.addEventListener('ended', function () { back(); video.play(); });
      }
    }
    if (video.isConnected && 'IntersectionObserver' in window) {
      new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (e.isIntersecting) { var p = video.play(); if (p && p.catch) p.catch(function () {}); } else { video.pause(); }
        });
      }).observe(video);
    }
  }

  var head = document.querySelector('.ws-head');
  var hasHero = !!document.querySelector('[data-ws-hero]');
  var lastY = window.scrollY, ticking = false;

  function onScroll() {
    var y = window.scrollY;
    if (head) {
      var heroEnd = hasHero ? Math.max(40, window.innerHeight * 0.12) : -1;
      head.classList.toggle('is-over', hasHero && y < heroEnd && !document.body.classList.contains('ws-locked'));
      head.classList.toggle('is-compact', y > 120);
      // Slide away while reading down, come back as soon as the visitor scrolls up.
      head.classList.toggle('is-hidden', y > 480 && y > lastY + 4);
      if (y < lastY - 4 || y < 480) head.classList.remove('is-hidden');
    }
    lastY = y; ticking = false;
  }
  window.addEventListener('scroll', function () { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
  onScroll();

  // ---- menu drawer ----
  var drawer = document.getElementById('wsDrawer');
  var opener = null;
  function focusables() { return drawer.querySelectorAll('a[href], button:not([disabled])'); }
  function openDrawer(btn) {
    opener = btn; drawer.hidden = false;
    requestAnimationFrame(function () { drawer.classList.add('is-open'); });
    document.body.classList.add('ws-locked');
    document.querySelectorAll('[data-ws-menu]').forEach(function (b) { b.setAttribute('aria-expanded', 'true'); });
    setTimeout(function () { var f = drawer.querySelector('[data-ws-close]'); if (f) f.focus(); }, 60);
  }
  function closeDrawer() {
    drawer.classList.remove('is-open');
    document.body.classList.remove('ws-locked');
    document.querySelectorAll('[data-ws-menu]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
    setTimeout(function () { if (!drawer.classList.contains('is-open')) drawer.hidden = true; }, 700);
    if (opener) opener.focus();
    onScroll();
  }
  if (drawer) {
    document.querySelectorAll('[data-ws-menu]').forEach(function (b) { b.addEventListener('click', function () { openDrawer(b); }); });
    drawer.addEventListener('click', function (e) { if (e.target.closest('[data-ws-close]') || e.target.classList.contains('ws-drawer__scrim')) closeDrawer(); });
    document.addEventListener('keydown', function (e) {
      if (!drawer.classList.contains('is-open')) return;
      if (e.key === 'Escape') { closeDrawer(); return; }
      if (e.key === 'Tab') {  // keep focus inside the open menu
        var f = focusables(), first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
  }

  // ---- reveal on scroll ----
  var items = document.querySelectorAll('.ws-reveal');
  if ('IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { if (en.isIntersecting) { en.target.classList.add('is-in'); io.unobserve(en.target); } });
    }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
    items.forEach(function (el) { io.observe(el); });
  } else {
    items.forEach(function (el) { el.classList.add('is-in'); });
  }

  // ---- happy-hour countdown: the server sends the seconds left (venue time); we only count down ----
  var clocks = document.querySelectorAll('[data-ws-countdown]');
  if (clocks.length) {
    var t0 = Date.now();
    var tick = function () {
      var gone = Math.floor((Date.now() - t0) / 1000), done = true;
      clocks.forEach(function (el) {
        var left = Math.max(0, (+el.dataset.wsCountdown) - gone);
        if (left > 0) done = false;
        var h = Math.floor(left / 3600), m = Math.floor(left % 3600 / 60), s = left % 60;
        el.textContent = h + ':' + (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
        if (!left) { var pill = el.closest('.ws-pill'); if (pill) pill.hidden = true; }
      });
      if (!done) setTimeout(tick, 1000);
    };
    tick();
  }

  // ---- sound on hover: a soft "pop" made with WebAudio (no sound file), always on when the site
  //      has it switched on (Admin > Website > Extras). Browsers only allow sound once the visitor
  //      has clicked, tapped or pressed a key on the page, so the first pops come after that. ----
  var AC = window.AudioContext || window.webkitAudioContext;
  if (document.body.hasAttribute('data-ws-sound-on') && AC) {
    var ctx = null, last = 0;
    var wake = function () {
      try { ctx = ctx || new AC(); if (ctx.state === 'suspended') ctx.resume(); } catch (e) {}
    };
    ['pointerdown', 'keydown', 'touchstart'].forEach(function (ev) { document.addEventListener(ev, wake, { passive: true }); });
    var pop = function (low) {
      if (!ctx || ctx.state !== 'running') return;
      var now = Date.now(); if (now - last < 120) return; last = now;
      try {
        var o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime;
        o.type = 'sine'; o.frequency.setValueAtTime(low ? 520 : 880, t); o.frequency.exponentialRampToValueAtTime(low ? 220 : 320, t + 0.09);
        g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(low ? 0.1 : 0.18, t + 0.008); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.12);
        o.connect(g); g.connect(ctx.destination); o.start(t); o.stop(t + 0.14);
      } catch (e) {}
    };
    window.wsPop = pop;
    document.addEventListener('pointerover', function (e) {
      if (e.pointerType && e.pointerType !== 'mouse') return;
      var b = e.target.closest && e.target.closest('.ws-btn, .ws-pill--happy, .bk-chip, .bk-court');
      if (b && !b.contains(e.relatedTarget)) pop();
    });
  }
})();

// ---- live court status: ask the server again every minute while the page is open ----
(function () {
  var pill = document.querySelector('[data-ws-live]');
  if (!pill || !window.fetch) return;
  var url = pill.getAttribute('data-ws-live');
  setInterval(function () {
    if (document.hidden) return;
    fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) {
        var now = document.querySelector('[data-ws-live]');
        if (html == null || !now) return;
        var box = document.createElement('div'); box.innerHTML = html.trim();
        var fresh = box.firstElementChild;
        if (fresh) now.replaceWith(fresh); else now.hidden = true;
      }).catch(function () {});
  }, 60000);
})();

// ===========================================================================
// UI touches: ball page transitions, court-line dividers, scoreboard headings,
// magnetic buttons, glass reflections.
// All of it stays still for visitors who ask for reduced motion.
// ===========================================================================
(function () {
  'use strict';
  var html = document.documentElement;
  var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var finePointer = window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  var rtl = document.dir === 'rtl' || html.dir === 'rtl';
  var IO = 'IntersectionObserver' in window;
  function onView(els, fn, margin) {
    if (!IO) { els.forEach(fn); return; }
    var io = new IntersectionObserver(function (en) {
      en.forEach(function (x) { if (x.isIntersecting) { io.unobserve(x.target); fn(x.target); } });
    }, { rootMargin: margin || '0px 0px -10% 0px', threshold: 0.15 });
    els.forEach(function (el) { io.observe(el); });
  }

  // ---- 1. a black ball bounces across the top while the next page loads ----
  var bar = document.createElement('div');
  bar.className = 'ws-ballbar'; bar.setAttribute('aria-hidden', 'true');
  bar.innerHTML = '<span class="ws-ballbar__x"><span class="ws-ballbar__ball"></span></span>';
  document.body.appendChild(bar);
  function leaving() { html.classList.add('ws-leaving'); setTimeout(function () { html.classList.remove('ws-leaving'); }, 9000); }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (a.target && a.target !== '_self' || a.hasAttribute('download') || a.closest('[data-ws-lang]')) return;
    var url; try { url = new URL(a.href, location.href); } catch (err) { return; }
    if (url.origin !== location.origin || !/^https?:$/.test(url.protocol)) return;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return;   // same-page anchor
    leaving();
  });
  document.addEventListener('submit', function (e) { setTimeout(function () { if (!e.defaultPrevented) leaving(); }, 0); });
  window.addEventListener('pageshow', function () { html.classList.remove('ws-leaving'); });

  // ---- 2. dividers between sections draw themselves as white court lines ----
  var lines = [];
  document.querySelectorAll('main .ws-section').forEach(function (sec) {
    var prev = sec.previousElementSibling;
    if (!prev || !prev.matches('.ws-section, .ws-doors')) return;
    var l = document.createElement('span');
    l.className = 'ws-courtline'; l.setAttribute('aria-hidden', 'true');
    sec.classList.add('has-courtline');
    sec.insertBefore(l, sec.firstChild);
    lines.push(l);
  });
  if (still) lines.forEach(function (l) { l.classList.add('is-drawn'); });
  else onView(lines, function (l) { l.classList.add('is-drawn'); }, '0px 0px -15% 0px');

  // ---- 4. big headings flip in letter by letter, like a scoreboard (whole words in Arabic and Kurdish,
  //         whose letters join up) ----
  if (!still) {
    var heads = [];
    document.querySelectorAll('.ws-hero .ws-h1, .ws-pagehead .ws-h1, main h2.ws-display.ws-h2').forEach(function (h) {
      if (h.children.length || !h.textContent.trim() || h.closest('.ws-ticket')) return;
      var text = h.textContent.replace(/\s+/g, ' ').trim();
      var joined = rtl || /[؀-ۿ]/.test(text);
      var words = text.split(' '), i = 0, n = joined ? words.length : text.replace(/ /g, '').length;
      var step = Math.max(14, Math.min(42, Math.round(900 / Math.max(1, n))));
      var out = words.map(function (w) {
        if (joined) return '<span class="ws-fl" style="--d:' + (i++ * step * 2) + 'ms">' + esc(w) + '</span>';
        return '<span class="ws-fw">' + w.split('').map(function (c) {
          return '<span class="ws-fl" style="--d:' + (i++ * step) + 'ms">' + esc(c) + '</span>';
        }).join('') + '</span>';
      }).join(' ');
      h.innerHTML = '<span class="ws-sr">' + esc(text) + '</span><span aria-hidden="true">' + out + '</span>';
      h.classList.add('ws-flip-h');
      heads.push(h);
    });
    onView(heads, function (h) { h.classList.add('is-flipped'); }, '0px 0px -5% 0px');
  }
  function esc(s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

  if (!finePointer || still) return;   // the rest follows the mouse

  // ---- 3. magnetic buttons: they lean toward the mouse and snap back with a lower pop ----
  document.querySelectorAll('.ws-btn').forEach(function (b) {
    b.classList.add('ws-magnet');
    b.addEventListener('pointermove', function (e) {
      var r = b.getBoundingClientRect();
      var x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      b.style.setProperty('--mx', (x * 12).toFixed(1) + 'px');
      b.style.setProperty('--my', (y * 8).toFixed(1) + 'px');
      b.classList.add('is-pulled');
    });
    b.addEventListener('pointerleave', function () {
      b.classList.remove('is-pulled');
      b.style.setProperty('--mx', '0px'); b.style.setProperty('--my', '0px');
      if (window.wsPop) setTimeout(function () { window.wsPop(true); }, 140);
    });
  });

  // ---- 5. glass reflection on court cards and photos, following the mouse ----
  document.querySelectorAll('.ws-door .ws-ratio, .ws-split__media, .bk-court .ws-ratio, .ws-plan__card, .gc').forEach(function (el) {
    var shine = document.createElement('span');
    shine.className = 'ws-shine'; shine.setAttribute('aria-hidden', 'true');
    el.classList.add('ws-glass');
    el.appendChild(shine);
    el.addEventListener('pointermove', function (e) {
      var r = el.getBoundingClientRect();
      el.style.setProperty('--gx', ((e.clientX - r.left) / r.width * 100).toFixed(1) + '%');
      el.style.setProperty('--gy', ((e.clientY - r.top) / r.height * 100).toFixed(1) + '%');
      el.classList.add('is-lit');
    });
    el.addEventListener('pointerleave', function () { el.classList.remove('is-lit'); });
  });
})();
