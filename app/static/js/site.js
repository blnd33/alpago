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
})();
