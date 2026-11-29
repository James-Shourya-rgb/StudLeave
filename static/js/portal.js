/* StudLeave front-end helpers. Progressive enhancement only: every form also
   works (and is fully validated on the server) without JavaScript. */
(function () {
  "use strict";

  // Mobile navigation
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-nav-toggle]");
    if (btn) { document.body.classList.toggle("nav-open"); return; }
    if (document.body.classList.contains("nav-open") && !e.target.closest(".sidebar")) {
      document.body.classList.remove("nav-open");
    }
  });

  // Confirmation dialogs for important actions: <form data-confirm="...">
  var dialog = document.getElementById("confirm-dialog");
  var pendingForm = null;
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.dataset.confirmed === "1") return;
    var message = form.getAttribute("data-confirm");
    if (form.dataset.confirmDynamic) {
      message = window[form.dataset.confirmDynamic](form);
      if (!message) { e.preventDefault(); return; }
    }
    if (!message || form.dataset.confirmed === "1" || !dialog || typeof dialog.showModal !== "function") return;
    e.preventDefault();
    pendingForm = form;
    dialog.querySelector("[data-confirm-text]").textContent = message;
    var ok = dialog.querySelector("[data-confirm-ok]");
    ok.className = "btn " + (form.dataset.confirmTone || "primary");
    ok.textContent = form.dataset.confirmLabel || "Confirm";
    dialog.showModal();
  });
  if (dialog) {
    dialog.addEventListener("close", function () {
      if (dialog.returnValue === "ok" && pendingForm) {
        pendingForm.dataset.confirmed = "1";
        if (pendingForm.requestSubmit) { pendingForm.requestSubmit(); } else { pendingForm.submit(); }
      }
      pendingForm = null;
    });
  }

  // Decision form: change button text/tone with the chosen action.
  window.decisionConfirm = function (form) {
    var choice = form.querySelector("input[name=action]:checked");
    if (!choice) return null;
    var comments = form.querySelector("textarea[name=comments]");
    var ref = form.dataset.reference;
    if (choice.value === "REJECT") {
      if (!comments.value.trim() || comments.value.trim().length < 5) {
        comments.focus();
        comments.setCustomValidity("Please give a reason for rejecting (at least 5 characters).");
        comments.reportValidity();
        setTimeout(function () { comments.setCustomValidity(""); }, 0);
        return null;
      }
      form.dataset.confirmTone = "danger solid"; form.dataset.confirmLabel = "Reject application";
      return "Reject " + ref + "? The workflow ends here and the scholar will see your reason.";
    }
    form.dataset.confirmTone = "success";
    if (choice.value === "APPROVE") {
      form.dataset.confirmLabel = "Give final approval";
      return "Give final approval to " + ref + "? Leave days will be deducted from the scholar's balance.";
    }
    form.dataset.confirmLabel = "Recommend";
    return "Recommend " + ref + " and send it to the next authority?";
  };
  document.addEventListener("change", function (e) {
    if (e.target.matches(".decision input[name=action]")) {
      var form = e.target.form;
      var submit = form.querySelector("[data-decision-submit]");
      var ta = form.querySelector("textarea[name=comments]");
      var label = form.querySelector("[data-comment-label]");
      submit.disabled = false;
      if (e.target.value === "REJECT") {
        submit.className = "btn danger solid lg"; submit.textContent = "Reject application";
        ta.required = true; label.textContent = "Reason for rejection (required — the scholar will see this)";
      } else {
        submit.className = "btn success lg";
        submit.textContent = e.target.value === "APPROVE" ? "Give final approval" : "Recommend & forward";
        ta.required = false; label.textContent = "Comments (optional)";
      }
    }
  });

  // Apply form: show category-specific sections and a live preview.
  var applyForm = document.getElementById("apply-form");
  if (applyForm) {
    var meta = JSON.parse(document.getElementById("category-meta").textContent);
    var subs = JSON.parse(document.getElementById("substitute-meta").textContent);
    var previewUrl = applyForm.dataset.previewUrl;
    var sections = applyForm.querySelectorAll("[data-show-when]");
    var startEl = applyForm.querySelector("[name=start_date]");
    var endEl = applyForm.querySelector("[name=end_date]");
    var assignEl = applyForm.querySelector("[name=ta_assignment]");
    var subEl = applyForm.querySelector("[name=substitute]");
    var box = document.getElementById("preview");

    function currentCategory() {
      var c = applyForm.querySelector("input[name=category]:checked");
      return c ? meta[c.value] : null;
    }
    function fillSubstitutes() {
      if (!assignEl || !subEl) return;
      var chosen = subEl.value;
      var list = subs[assignEl.value] || [];
      subEl.innerHTML = '<option value="">— Select a substitute —</option>';
      list.forEach(function (s) {
        var o = document.createElement("option"); o.value = s.id; o.textContent = s.name;
        if (String(s.id) === chosen) o.selected = true;
        subEl.appendChild(o);
      });
      var none = document.getElementById("no-substitutes");
      if (none) none.hidden = list.length > 0;
    }
    function toggleSections() {
      var cat = currentCategory();
      sections.forEach(function (s) {
        var key = s.dataset.showWhen;
        var show = !!cat && !!cat[key];
        s.hidden = !show;
        s.querySelectorAll("input, select, textarea").forEach(function (el) {
          if (el.dataset.requiredWhenShown) el.required = show;
        });
      });
      var docHint = document.getElementById("doc-hint");
      if (docHint && cat) {
        docHint.textContent = cat.requires_document ? (cat.document_label + " is required for " + cat.name + ".")
          : "Optional. Attach anything that supports your request.";
      }
      var note = document.getElementById("policy-note");
      if (note) note.textContent = cat ? cat.policy_note : "";
      if (startEl && cat) startEl.min = cat.allow_backdated ? "" : applyForm.dataset.today;
      refresh();
    }
    var timer = null;
    function refresh() {
      clearTimeout(timer);
      timer = setTimeout(load, 200);
    }
    function esc(s) { var d = document.createElement("div"); d.textContent = s; return d.innerHTML; }
    function load() {
      var c = applyForm.querySelector("input[name=category]:checked");
      if (!c || !box) return;
      if (endEl && startEl && startEl.value && (!endEl.value || endEl.value < startEl.value)) { endEl.min = startEl.value; }
      var params = new URLSearchParams({category: c.value, start: startEl.value || "", end: endEl.value || "",
                                        ta_assignment: assignEl ? assignEl.value : ""});
      fetch(previewUrl + "?" + params.toString(), {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var html = "";
          if (d.days) {
            html += '<div class="days">' + d.days + ' <small class="muted" style="font-size:.9rem;font-weight:600">calendar day' + (d.days === 1 ? "" : "s") + '</small></div>';
            html += '<p class="small muted" style="margin:4px 0 10px">Weekends and holidays inside the range are counted.</p>';
            if (d.tracks_balance && d.portions && d.portions.length) {
              html += '<table class="breakdown">';
              d.portions.forEach(function (p) {
                html += "<tr><td>" + esc(p.semester) + " — " + p.days + " day(s)<br><span class='small muted'>Available now: " + p.available_before + "</span></td><td>After: " + p.available_after + "</td></tr>";
              });
              html += "</table>";
            } else if (d.portions && d.portions.length > 1) {
              html += '<p class="small">Spans ' + d.portions.length + " semesters; days are recorded in each.</p>";
            } else if (!d.tracks_balance) {
              html += '<p class="small muted">This category does not use your Casual Leave balance.</p>';
            }
          } else {
            html += '<p class="muted small" style="margin:0">Choose your dates to see how many days are counted.</p>';
          }
          if (d.error) html += '<div class="alert error" style="margin-top:10px">' + esc(d.error) + "</div>";
          (d.warnings || []).forEach(function (w) { html += '<div class="alert warning" style="margin-top:10px">' + esc(w) + "</div>"; });
          if (d.route) {
            html += '<h3 style="margin-top:14px">Approval route</h3><ol class="route">';
            d.route.forEach(function (r, i) {
              html += '<li class="' + (r.name ? "" : "missing") + '"><span class="n">' + (i + 1) + "</span><span><b>" + esc(r.stage) + "</b><br><span class='small " + (r.name ? "muted" : "") + "'>" + (r.name ? esc(r.name) : "Not configured — contact the administrator") + "</span></span></li>";
            });
            html += "</ol>";
          }
          box.innerHTML = html;
        }).catch(function () {});
    }
    applyForm.addEventListener("change", function (e) {
      if (e.target.name === "category") toggleSections();
      else if (e.target.name === "ta_assignment") { fillSubstitutes(); refresh(); }
      else if (e.target.name === "start_date" || e.target.name === "end_date") refresh();
    });
    fillSubstitutes();
    toggleSections();
  }

  // Workflow route editor
  document.querySelectorAll("[data-route-editor]").forEach(function (ed) {
    var input = ed.querySelector("input[name=stages]");
    var list = ed.querySelector("[data-stages]");
    var labels = JSON.parse(ed.dataset.labels);
    function render() {
      var stages = input.value ? input.value.split(",") : [];
      list.innerHTML = "";
      stages.forEach(function (s, i) {
        if (i) { var a = document.createElement("span"); a.className = "arrow"; a.textContent = "→"; list.appendChild(a); }
        var el = document.createElement("span"); el.className = "stage";
        el.innerHTML = "<span>" + labels[s] + "</span>";
        [["←", -1], ["→", 1], ["✕", 0]].forEach(function (b) {
          var btn = document.createElement("button"); btn.type = "button"; btn.textContent = b[0];
          btn.title = b[1] === 0 ? "Remove" : "Move";
          btn.addEventListener("click", function () {
            var arr = input.value.split(",");
            if (b[1] === 0) arr.splice(i, 1);
            else { var j = i + b[1]; if (j < 0 || j >= arr.length) return; var t = arr[i]; arr[i] = arr[j]; arr[j] = t; }
            input.value = arr.join(","); render();
          });
          el.appendChild(btn);
        });
        list.appendChild(el);
      });
    }
    ed.querySelector("[data-add]").addEventListener("click", function () {
      var sel = ed.querySelector("select");
      var arr = input.value ? input.value.split(",") : [];
      if (sel.value && arr.indexOf(sel.value) === -1) { arr.push(sel.value); input.value = arr.join(","); render(); }
    });
    render();
  });

  // Login page: fill a demo username.
  document.querySelectorAll("[data-fill-user]").forEach(function (b) {
    b.addEventListener("click", function () {
      var u = document.getElementById("id_username"); var p = document.getElementById("id_password");
      u.value = b.dataset.fillUser; p.value = b.dataset.fillPass || ""; p.focus();
    });
  });
})();
