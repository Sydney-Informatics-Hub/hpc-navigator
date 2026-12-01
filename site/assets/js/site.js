/* HPC Navigator website: theme, menu, reveal, the hero illustration, the chart, tabs and copy.
   Everything here is progressive: without JavaScript the pages show their final state. */
(function () {
  "use strict";

  var root = document.documentElement;
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var $ = function (sel, ctx) { return (ctx || document).querySelector(sel); };
  var $$ = function (sel, ctx) { return Array.prototype.slice.call((ctx || document).querySelectorAll(sel)); };

  /* ---------- Theme ---------- */
  function isDark() {
    if (root.dataset.theme) return root.dataset.theme === "dark";
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  }
  $$(".theme-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var next = isDark() ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("hpcnav-theme", next); } catch (e) {}
    });
  });

  /* ---------- Mobile menu ---------- */
  var head = $(".site-head");
  var menuBtn = $(".menu-btn");
  if (head && menuBtn) {
    menuBtn.addEventListener("click", function () {
      var open = head.classList.toggle("open");
      menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    $$(".nav a").forEach(function (a) {
      a.addEventListener("click", function () {
        head.classList.remove("open");
        menuBtn.setAttribute("aria-expanded", "false");
      });
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && head.classList.contains("open")) {
        head.classList.remove("open");
        menuBtn.setAttribute("aria-expanded", "false");
        menuBtn.focus();
      }
    });
  }

  /* ---------- Course line (scroll progress) ---------- */
  var course = $(".course");
  if (course) {
    var ticking = false;
    var update = function () {
      var max = document.documentElement.scrollHeight - window.innerHeight;
      course.style.width = (max > 0 ? Math.min(100, (window.scrollY / max) * 100) : 0) + "%";
      ticking = false;
    };
    window.addEventListener("scroll", function () {
      if (!ticking) { window.requestAnimationFrame(update); ticking = true; }
    }, { passive: true });
    update();
  }

  /* ---------- Reveal on scroll ---------- */
  var reveals = $$(".reveal");
  if ("IntersectionObserver" in window && !reduceMotion) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); }
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.06 });
    reveals.forEach(function (el) { io.observe(el); });
  } else {
    reveals.forEach(function (el) { el.classList.add("in"); });
  }

  /* ---------- Copy buttons ---------- */
  $$("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var src = $(btn.getAttribute("data-copy"));
      if (!src) return;
      var text = src.innerText.trim();
      var label = btn.lastChild;
      var original = label && label.nodeType === 3 ? label.nodeValue : null;
      var done = function (ok) {
        if (original !== null) {
          label.nodeValue = ok ? "Copied" : "Press Ctrl+C";
          setTimeout(function () { label.nodeValue = original; }, 1600);
        }
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
      } else {
        try {
          var ta = document.createElement("textarea");
          ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "absolute"; ta.style.left = "-9999px";
          document.body.appendChild(ta); ta.select();
          done(document.execCommand("copy"));
          document.body.removeChild(ta);
        } catch (e) { done(false); }
      }
    });
  });

  /* ---------- Tabs ---------- */
  $$('[role="tablist"]').forEach(function (list) {
    var tabs = $$('[role="tab"]', list);
    function select(tab, focus) {
      tabs.forEach(function (t) {
        var on = t === tab;
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
        var panel = document.getElementById(t.getAttribute("aria-controls"));
        if (panel) {
          panel.hidden = !on;
          if (on) panel.classList.add("in");
        }
      });
      if (focus) tab.focus();
    }
    tabs.forEach(function (tab, i) {
      tab.addEventListener("click", function () { select(tab, false); });
      tab.addEventListener("keydown", function (e) {
        var n = null;
        if (e.key === "ArrowRight") n = tabs[(i + 1) % tabs.length];
        if (e.key === "ArrowLeft") n = tabs[(i - 1 + tabs.length) % tabs.length];
        if (e.key === "Home") n = tabs[0];
        if (e.key === "End") n = tabs[tabs.length - 1];
        if (n) { e.preventDefault(); select(n, true); }
      });
    });
  });

  /* ---------- BibTeX toggle ---------- */
  var bibBtn = $("#bib-toggle");
  var bib = $("#bib");
  if (bibBtn && bib) {
    bibBtn.addEventListener("click", function () {
      var show = bib.classList.toggle("show");
      bibBtn.setAttribute("aria-expanded", show ? "true" : "false");
    });
  }

  /* ---------- Apollo GPU grid (decorative) ---------- */
  $$(".gpus").forEach(function (g) {
    var cells = $$("i", g);
    if (reduceMotion || cells.length === 0) return;
    setInterval(function () {
      var c = cells[Math.floor(Math.random() * cells.length)];
      if (c.classList.contains("fr")) return;
      c.classList.toggle("on");
    }, 1400 + Math.random() * 600);
  });

  /* ---------- Hero illustration ---------- */
  var demo = $("#demo");
  if (!demo) return;
  var msgs = $$(".msg", demo);
  var byStep = function (n) { return $$('.msg[data-step="' + n + '"]', demo); };
  var approval = $("#d-approval");
  var jobNew = $("#d-job-new");
  var jobMeter = $("#d-job-meter");
  var jobState = $("#d-job-state");
  var acts = [$("#d-act-1"), $("#d-act-2"), $("#d-act-3")];
  var dialog = $("#d-dialog");
  var replay = $("#replay");
  var timers = [];
  var played = false;

  function clearTimers() { timers.forEach(clearTimeout); timers = []; }
  function at(ms, fn) { timers.push(setTimeout(fn, ms)); }
  function show(el) { if (el) el.classList.remove("hidden"); }
  function hide(el) { if (el) el.classList.add("hidden"); }

  function reset() {
    clearTimers();
    msgs.forEach(hide);
    hide(approval); approval.classList.remove("done");
    hide(jobNew); jobNew.classList.remove("new");
    jobMeter.style.width = "0";
    jobState.textContent = "Starting on 2 H200s";
    acts.forEach(hide);
    dialog.classList.remove("show", "scan", "ok");
  }

  function play() {
    reset();
    played = true;
    at(500, function () { byStep(1).forEach(show); });
    at(1700, function () { byStep(2).forEach(show); });
    at(2500, function () { show(approval); show(acts[0]); });
    at(4100, function () { byStep(3).forEach(show); });
    at(5500, function () { byStep(4).forEach(show); });
    at(6400, function () { byStep(5).forEach(show); });
    at(7100, function () { dialog.classList.add("show"); });
    at(7900, function () { dialog.classList.add("scan"); });
    at(9100, function () { dialog.classList.add("ok"); });
    at(10000, function () { dialog.classList.remove("show"); approval.classList.add("done"); show(acts[1]); });
    at(10700, function () { hide(approval); show(jobNew); jobNew.classList.add("new"); byStep(7).forEach(show); });
    at(11300, function () { jobMeter.style.width = "12%"; show(acts[2]); });
    at(12600, function () { jobState.textContent = "Running on 2 H200s · epoch 1 of 10"; jobNew.classList.remove("new"); });
  }

  if (replay) replay.addEventListener("click", play);

  if (reduceMotion) return; // keep the final state, as written in the page

  if ("IntersectionObserver" in window) {
    var hio = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting && !played) { play(); hio.disconnect(); }
      });
    }, { threshold: 0.35 });
    reset();
    hio.observe(demo);
  } else {
    play();
  }
})();
