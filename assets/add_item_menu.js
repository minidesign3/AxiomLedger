/*
 * Pins a "➕ Add new item…" row at the top of the data-editor Item dropdown.
 *
 * The SelectboxColumn editor is a react-select (`.glide-select`) whose menu
 * (`.click-outside-ignore`) filters options by what the user types, so the
 * sentinel option disappears as soon as they type e.g. "bank". This script
 * watches for that menu and, when the select's options contain the sentinel
 * (read from the React props on the select element), keeps a pinned row at the
 * top that selects the sentinel via react-select's own onChange. The native
 * sentinel option is hidden so it never shows twice. Installed once per page.
 */
(function () {
  "use strict";
  var SENTINEL = window.__AXIOM_ADD_ITEM_SENTINEL__;
  var SEP = window.__AXIOM_ADD_ITEM_SEP__ || "␟";
  if (!SENTINEL || window.__axiomAddItemHookInstalled) {
    return;
  }
  window.__axiomAddItemHookInstalled = true;
  var ROW_CLASS = "axiom-add-item-row";

  function findSelectProps(el) {
    var key = Object.keys(el).find(function (k) {
      return k.indexOf("__reactFiber$") === 0;
    });
    var fiber = key ? el[key] : null;
    for (var i = 0; fiber && i < 30; i += 1, fiber = fiber.return) {
      var p = fiber.memoizedProps;
      if (p && Array.isArray(p.options) && typeof p.onChange === "function") {
        return p;
      }
    }
    return null;
  }

  function sentinelOption(props) {
    return props.options.find(function (o) {
      return o && (o === SENTINEL || o.value === SENTINEL);
    });
  }

  function buildRow(selectEl) {
    var row = document.createElement("div");
    row.className = ROW_CLASS;
    row.textContent = SENTINEL;
    row.title = "Not in the list? Add a new Item";
    row.addEventListener("mousedown", function (ev) {
      // Keep focus in the editor so glide does not treat this as an outside click
      ev.preventDefault();
      ev.stopPropagation();
    });
    row.addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      var props = findSelectProps(selectEl);
      var opt = props && sentinelOption(props);
      if (!opt) {
        return;
      }
      var input = selectEl.querySelector("input");
      var typed = input ? input.value.trim() : "";
      if (typed) {
        sendTyped(typed);
      }
      props.onChange(opt, { action: "select-option", option: opt });
    });
    return row;
  }

  // Hand the typed filter text to Python through the hidden Streamlit text
  // input(s) rendered by render_add_item_prompt, so the pop-up is pre-filled.
  function sendTyped(text) {
    var setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    var payload = text + SEP + Date.now();
    document.querySelectorAll('[class*="st-key-axiom_item_channel_"] input').forEach(function (el) {
      setter.call(el, payload);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
    });
  }

  function updateRowLabel(row, selectEl) {
    var input = selectEl.querySelector("input");
    var typed = input ? input.value.trim() : "";
    var label = typed ? '➕ Add "' + typed + '" as a new item' : SENTINEL;
    if (row.textContent !== label) {
      row.textContent = label;
    }
  }

  function refresh() {
    var selectEl = document.querySelector(".glide-select");
    var menu = document.querySelector("div.click-outside-ignore");
    if (!selectEl || !menu) {
      return;
    }
    var props = findSelectProps(selectEl);
    if (!props || !sentinelOption(props)) {
      return;
    }
    menu.querySelectorAll('[id*="-option-"]').forEach(function (opt) {
      if (opt.textContent.trim() === SENTINEL) {
        opt.style.display = "none";
      }
    });
    var row = menu.querySelector("." + ROW_CLASS);
    if (!row) {
      row = buildRow(selectEl);
      menu.insertBefore(row, menu.firstChild);
    }
    updateRowLabel(row, selectEl);
  }

  var scheduled = false;
  function schedule() {
    if (scheduled) {
      return;
    }
    scheduled = true;
    window.requestAnimationFrame(function () {
      scheduled = false;
      refresh();
    });
  }
  new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
  document.addEventListener("input", schedule, true);
})();
