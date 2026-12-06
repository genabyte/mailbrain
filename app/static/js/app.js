/* MailBrain — JavaScript mínimo (HTMX hace el resto). */

(function () {
  "use strict";

  function newRequestId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return "req-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  function updateSelectedCount() {
    var counter = document.getElementById("selected-count");
    var boxes = document.querySelectorAll(".js-select");
    var total = document.querySelectorAll(".js-select:checked").length;

    if (counter) {
      var template = counter.dataset.selectedLabel || "{count} seleccionados";
      counter.textContent = template.replace("__N__", String(total));
    }

    var analyzeSelected = document.querySelector("[data-analyze-selected]");
    if (analyzeSelected) {
      var quotaExhausted = analyzeSelected.dataset.quotaExhausted === "true";
      analyzeSelected.disabled = quotaExhausted || total === 0;
    }

    var selectAll = document.querySelector(".js-select-all");
    if (selectAll) {
      selectAll.checked = boxes.length > 0 && total === boxes.length;
      selectAll.indeterminate = total > 0 && total < boxes.length;
    }
  }

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : "";
  }

  document.body.addEventListener("htmx:configRequest", function (event) {
    var detail = event.detail || {};
    var path = detail.path || "";

    detail.headers = detail.headers || {};
    detail.headers["X-CSRF-Token"] = csrfToken();

    if (path.indexOf("/analyze") !== -1) {
      detail.parameters = detail.parameters || {};
      detail.parameters.request_id = newRequestId();
    }
  });

  document.body.addEventListener("change", function (event) {
    if (!event.target || !event.target.matches) return;
    if (event.target.matches(".js-select-all")) {
      var checked = event.target.checked;
      document.querySelectorAll(".js-select").forEach(function (box) {
        box.checked = checked;
      });
      updateSelectedCount();
      return;
    }
    if (event.target.matches(".js-select")) {
      updateSelectedCount();
    }
  });

  document.body.addEventListener("htmx:afterSwap", function (event) {
    if (event.target && event.target.id === "inbox-results") {
      updateSelectedCount();
    }
  });

  document.body.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.closest) return;

    var selectAll = target.closest("[data-select-all]");
    if (selectAll) {
      document.querySelectorAll(".js-select").forEach(function (box) {
        box.checked = true;
      });
      updateSelectedCount();
      return;
    }

    var link = target.closest(".side-nav a");
    var toggle = document.getElementById("nav-toggle");
    if (link && toggle) toggle.checked = false;
  });

  updateSelectedCount();
})();
