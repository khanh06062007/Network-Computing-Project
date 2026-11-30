/* Vi tương tác OGK: chủ đề Sáng/Tối, Spotlight, 3D Tilt, Parallax, Pháo hoa hạt & Tooltip biểu đồ */
(function () {
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  window.ogkToggleTheme = function () {
    var dark = document.documentElement.getAttribute("data-theme") === "dark";
    if (dark) {
      document.documentElement.removeAttribute("data-theme");
      try { localStorage.setItem("ogk_theme", "light"); } catch (e) {}
    } else {
      document.documentElement.setAttribute("data-theme", "dark");
      try { localStorage.setItem("ogk_theme", "dark"); } catch (e) {}
    }
  };

  window.ogkTogglePw = function (btn) {
    var inp = btn.parentElement.querySelector("input");
    if (!inp) return;
    var show = inp.type === "password";
    inp.type = show ? "text" : "password";
    btn.setAttribute("aria-pressed", show ? "true" : "false");
  };

  window.ogkBurst = function (el) {
    if (reduced || !el || !el.getBoundingClientRect) return;
    var r = el.getBoundingClientRect();
    var cx = r.left + r.width / 2;
    var cy = r.top + r.height / 2;
    var colors = ["#10b981", "#06b6d4", "#6366f1", "#f59e0b", "#34d399"];
    for (var i = 0; i < 10; i++) {
      var dot = document.createElement("span");
      dot.className = "sparkle-dot";
      var ang = (Math.PI * 2 * i) / 10;
      var dist = 28 + (i % 3) * 14;
      dot.style.left = cx + "px";
      dot.style.top = cy + "px";
      dot.style.background = colors[i % colors.length];
      dot.style.setProperty("--dx", Math.cos(ang) * dist + "px");
      dot.style.setProperty("--dy", Math.sin(ang) * dist + "px");
      document.body.appendChild(dot);
      setTimeout(function (d) { return function () { d.remove(); }; }(dot), 650);
    }
  };

  window.ogkCopyText = function (btn, text) {
    var done = function () {
      var orig = btn.getAttribute("data-orig") || btn.textContent;
      btn.setAttribute("data-orig", orig);
      btn.textContent = "Đã sao chép ✓";
      window.ogkBurst(btn);
      setTimeout(function () { btn.textContent = orig; }, 1800);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function () {});
    }
  };

  window.ogkPickMinutes = function (btn, mins) {
    var form = btn.form;
    if (!form) return;
    var inp = form.querySelector('input[name="minutes"]');
    if (inp) inp.value = String(mins);
    form.querySelectorAll(".chip").forEach(function (el) {
      el.classList.toggle("chip-active", el === btn);
    });
  };

  /* Spotlight + nghiêng 3D tinh tế theo con trỏ chuột */
  var activeTilt = null;
  document.addEventListener("pointermove", function (e) {
    if (reduced || e.pointerType === "touch") return;
    var card = e.target.closest(".card, .hero-banner, .auth-side");
    if (card) {
      var r = card.getBoundingClientRect();
      card.style.setProperty("--mx", (e.clientX - r.left).toFixed(1) + "px");
      card.style.setProperty("--my", (e.clientY - r.top).toFixed(1) + "px");
    }

    var tilt = e.target.closest(".tilt-card");
    if (activeTilt && activeTilt !== tilt) {
      activeTilt.style.setProperty("--rx", "0deg");
      activeTilt.style.setProperty("--ry", "0deg");
    }
    activeTilt = tilt;
    if (tilt) {
      var tr = tilt.getBoundingClientRect();
      var nx = (e.clientX - tr.left) / Math.max(1, tr.width) - 0.5;
      var ny = (e.clientY - tr.top) / Math.max(1, tr.height) - 0.5;
      tilt.style.setProperty("--rx", (-ny * 6.5).toFixed(2) + "deg");
      tilt.style.setProperty("--ry", (nx * 6.5).toFixed(2) + "deg");
    }

    var scene = e.target.closest(".parallax-scene");
    if (scene) {
      var sr = scene.getBoundingClientRect();
      var px = ((e.clientX - sr.left) / Math.max(1, sr.width) - 0.5) * 14;
      var py = ((e.clientY - sr.top) / Math.max(1, sr.height) - 0.5) * 14;
      scene.style.setProperty("--px", px.toFixed(1) + "px");
      scene.style.setProperty("--py", py.toFixed(1) + "px");
    }
  });

  document.addEventListener("pointerleave", function () {
    if (activeTilt) {
      activeTilt.style.setProperty("--rx", "0deg");
      activeTilt.style.setProperty("--ry", "0deg");
      activeTilt = null;
    }
  });

  /* Tooltip kính tối cho biểu đồ cột SVG */
  var tip = document.getElementById("ogk-tip");
  if (tip) {
    document.addEventListener("pointermove", function (e) {
      var bar = e.target.closest("rect[data-tip]");
      if (!bar) {
        if (!tip.hidden) tip.hidden = true;
        return;
      }
      tip.textContent = bar.getAttribute("data-tip") || "";
      tip.style.left = e.clientX + "px";
      tip.style.top = e.clientY + "px";
      tip.hidden = false;
    });
    document.addEventListener("pointerdown", function () { tip.hidden = true; });
  }

  /* Đếm số mượt khi mở trang */
  function runCountUps() {
    if (reduced || !window.requestAnimationFrame) return;
    document.querySelectorAll("[data-countup]").forEach(function (el) {
      var target = parseInt(el.getAttribute("data-countup"), 10);
      var suffix = el.getAttribute("data-suffix") || "";
      if (!target || target <= 0 || isNaN(target)) return;
      var t0 = performance.now();
      var dur = 520;
      function frame(now) {
        var p = Math.min(1, (now - t0) / dur);
        var eased = 1 - Math.pow(1 - p, 3);
        el.textContent = String(Math.round(target * eased)) + suffix;
        if (p < 1) requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    });
  }

  /* Lóe sáng nhẹ sau mỗi cập nhật HTMX */
  document.body.addEventListener("htmx:afterSwap", function (e) {
    var tgt = e.detail && e.detail.target;
    if (!tgt) return;
    tgt.classList.remove("ogk-flash");
    void tgt.offsetWidth;
    tgt.classList.add("ogk-flash");
    setTimeout(function () { tgt.classList.remove("ogk-flash"); }, 800);
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", runCountUps);
  } else {
    runCountUps();
  }
})();
