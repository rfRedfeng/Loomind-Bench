(function () {
  var localeData = document.getElementById("loomind-i18n");
  var localeConfig = localeData ? JSON.parse(localeData.textContent) : { locale: "en-US", messages: {} };
  function uiText(key) { return localeConfig.messages[key] || localeConfig.messages.failed || "The operation failed."; }
  function localeHeaders(extra) { return Object.assign({ "Accept-Language": localeConfig.locale }, extra || {}); }
  var dirtyForms = new Set();
  var draftPrefix = "loomind:form-draft:";
  function draftKey(form) {
    var slug = form.querySelector('input[type="hidden"][name="slug"]');
    var actor = form.querySelector('input[type="hidden"][name="by"]');
    return draftPrefix + JSON.stringify([location.pathname, form.dataset.loomindApi,
      slug ? slug.value : "", actor ? actor.value : ""]);
  }
  function draftControls(form) {
    return Array.from(form.elements).filter(function (field) {
      return field.name && !field.disabled && /^(INPUT|TEXTAREA|SELECT)$/.test(field.tagName) &&
        !/^(hidden|password|file|submit|button|reset)$/.test(field.type);
    });
  }
  function readDraftFields(form) {
    return draftControls(form).map(function (field) {
      return { name: field.name, type: field.type, value: field.value,
        checked: field.type === "checkbox" || field.type === "radio" ? field.checked : undefined };
    });
  }
  function clearDraft(form) {
    dirtyForms.delete(form);
    try { sessionStorage.removeItem(draftKey(form)); } catch (error) {}
  }
  function saveDraft(form) {
    try {
      var fields = readDraftFields(form);
      if (JSON.stringify(fields) === form.dataset.draftDefaults) {
        clearDraft(form);
      } else {
        sessionStorage.setItem(draftKey(form), JSON.stringify(fields));
        dirtyForms.add(form);
      }
      return true;
    } catch (error) { return false; }
  }
  function restoreDraft(form) {
    if (form.dataset.draftReady) return;
    form.dataset.draftReady = "1";
    form.dataset.draftDefaults = JSON.stringify(readDraftFields(form));
    try {
      var fields = JSON.parse(sessionStorage.getItem(draftKey(form)) || "null");
      if (!Array.isArray(fields)) return;
      draftControls(form).forEach(function (control) {
        var item = fields.find(function (field) { return field.name === control.name && field.type === control.type && (control.type !== "radio" || field.value === control.value); });
        if (!item) return;
        if (control.type === "checkbox" || control.type === "radio") control.checked = !!item.checked;
        else if (control.tagName !== "SELECT" || Array.from(control.options).some(function (option) { return option.value === item.value; })) control.value = item.value;
      });
      dirtyForms.add(form);
      var details = form.closest("details");
      if (details) details.open = true;
    } catch (error) {}
  }
  function rememberInput(event) {
    var form = event.target.form;
    if (form && form.matches("[data-loomind-api]")) {
      dirtyForms.add(form);
      saveDraft(form);
    }
  }
  document.addEventListener("input", rememberInput);
  document.addEventListener("change", rememberInput);
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[href]");
    if (!link || !dirtyForms.size || new URL(link.href, location.href).pathname !== "/settings") return;
    var stored = true;
    dirtyForms.forEach(function (form) { if (!saveDraft(form)) stored = false; });
    if (!stored) { event.preventDefault(); showToast(uiText("draft_unavailable"), "error"); }
  });
  var root = document.documentElement;
  var tgl = document.getElementById("tgl");
  if (tgl) {
    tgl.onclick = function () {
      var cur = root.getAttribute("data-theme");
      if (cur === "auto") {
        cur = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
      }
      var next = cur === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try {
        localStorage.setItem("theme", next);
      } catch (e) {}
    };
  }

  function showToast(msg, kind) {
    var stack = document.getElementById("toast-stack");
    if (!stack || !msg) return;
    var el = document.createElement("div");
    el.className = "toast" + (kind === "error" ? " is-error" : (kind === "ok" ? " is-ok" : ""));
    el.textContent = msg;
    el.setAttribute("role", kind === "error" ? "alert" : "status");
    el.onclick = function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    };
    stack.appendChild(el);
    setTimeout(function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 4000);
  }

  var mb = document.getElementById("menuBtn");
  var sc = document.getElementById("sideClose");
  var sm = document.getElementById("scrim");
  function setNav(open, restoreFocus) {
    document.body.classList[open ? "add" : "remove"]("nav-open");
    if (mb) {
      mb.setAttribute("aria-expanded", open ? "true" : "false");
      if (!open && restoreFocus) mb.focus();
    }
    if (open && sc) sc.focus();
  }
  if (mb) mb.onclick = function () { setNav(!document.body.classList.contains("nav-open"), false); };
  if (sc) sc.onclick = function () { setNav(false, true); };
  if (sm) sm.onclick = function () { setNav(false, true); };

  // Global keyboard shortcuts: Escape closes drawer / cancels pending confirm; "/" focuses search
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (document.body.classList.contains("nav-open")) setNav(false, true);
      document.querySelectorAll(".btn-confirming").forEach(function (btn) {
        if (btn.dataset.origLabel) btn.textContent = btn.dataset.origLabel;
        btn.classList.remove("btn-confirming");
        btn.dataset.confirmPending = "0";
      });
      return;
    }
    if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      var ae = document.activeElement;
      var tag = ae && ae.tagName;
      if (tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
        var searchEl = document.getElementById("q");
        if (searchEl) {
          e.preventDefault();
          searchEl.focus();
        }
      }
    }
  });

  // Generic search filter on directory pages
  var q = document.getElementById("q");
  if (q && !document.querySelector(".library")) {
    q.oninput = function () {
      var v = q.value.trim().toLowerCase();
      var els = document.querySelectorAll("[data-search]");
      for (var i = 0; i < els.length; i++) {
        var el = els[i];
        el.style.display = !v || el.getAttribute("data-search").toLowerCase().indexOf(v) >= 0 ? "" : "none";
      }
    };
  }

  // Project detail ARIA tabs with keyboard navigation
  var tabBtns = [].slice.call(document.querySelectorAll(".tab"));
  var tabPanels = [].slice.call(document.querySelectorAll(".tab-panel"));
  if (tabBtns.length && tabPanels.length) {
    function showTab(id, focusBtn) {
      for (var i = 0; i < tabBtns.length; i++) {
        var active = tabBtns[i].getAttribute("data-tab") === id;
        tabBtns[i].className = "tab" + (active ? " on" : "");
        tabBtns[i].setAttribute("aria-selected", active ? "true" : "false");
        tabBtns[i].setAttribute("tabindex", active ? "0" : "-1");
        if (active && focusBtn) tabBtns[i].focus();
      }
      for (var j = 0; j < tabPanels.length; j++) {
        tabPanels[j].style.display = tabPanels[j].id === "tab-" + id ? "" : "none";
      }
    }
    tabBtns.forEach(function (btn, idx) {
      btn.onclick = function () {
        showTab(btn.getAttribute("data-tab"), false);
      };
      btn.addEventListener("keydown", function (e) {
        var nextIdx = null;
        if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabBtns.length;
        else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabBtns.length) % tabBtns.length;
        else if (e.key === "Home") nextIdx = 0;
        else if (e.key === "End") nextIdx = tabBtns.length - 1;
        if (nextIdx !== null) {
          e.preventDefault();
          showTab(tabBtns[nextIdx].getAttribute("data-tab"), true);
        }
      });
    });
    var h = location.hash.replace("#", "");
    showTab(h && document.getElementById("tab-" + h) ? h : "overview", false);
  }

  // Ideas library viewer
  var libDocs = [].slice.call(document.querySelectorAll(".doc"));
  var libArts = [].slice.call(document.querySelectorAll(".art"));
  var libChips = [].slice.call(document.querySelectorAll(".mini-chip"));
  if (libDocs.length && libArts.length) {
    var stageFilter = "all";
    function showArt(slug, push) {
      var found = false;
      for (var i = 0; i < libArts.length; i++) {
        var on = libArts[i].getAttribute("data-slug") === slug;
        libArts[i].className = "art" + (on ? "" : " hide");
        if (on) found = true;
      }
      if (!found) return;
      for (var j = 0; j < libDocs.length; j++) {
        libDocs[j].className = "doc" + (libDocs[j].getAttribute("data-slug") === slug ? " on" : "");
      }
      if (push) {
        try { history.replaceState(null, "", "#" + slug); } catch (e) { location.hash = slug; }
      }
    }
    function filterIdeas() {
      var v = (q && q.value ? q.value : "").trim().toLowerCase();
      for (var i = 0; i < libDocs.length; i++) {
        var okS = stageFilter === "all" || libDocs[i].getAttribute("data-stage") === stageFilter;
        var okQ = !v || (libDocs[i].getAttribute("data-search") || "").toLowerCase().indexOf(v) >= 0;
        libDocs[i].style.display = okS && okQ ? "" : "none";
      }
    }
    libDocs.forEach(function (d) {
      d.onclick = function (e) {
        e.preventDefault();
        showArt(this.getAttribute("data-slug"), true);
      };
    });
    if (q) q.oninput = filterIdeas;
    libChips.forEach(function (c) {
      c.onclick = function () {
        libChips.forEach(function (m) { m.classList.remove("on"); });
        this.classList.add("on");
        stageFilter = this.getAttribute("data-f");
        filterIdeas();
      };
    });
    var ih = decodeURIComponent((location.hash || "").replace("#", ""));
    if (ih) showArt(ih, false);
  }

  // Usage heatmap click detail
  var heatCells = [].slice.call(document.querySelectorAll("#heat i"));
  var dayOut = document.getElementById("day-detail");
  if (heatCells.length && dayOut) {
    function showHeat(el) {
      heatCells.forEach(function (c) { c.classList.remove("sel"); });
      el.classList.add("sel");
      dayOut.textContent = el.getAttribute("data-detail");
    }
    heatCells.forEach(function (c) {
      c.addEventListener("click", function () { showHeat(c); });
    });
    showHeat(heatCells[heatCells.length - 1]);
  }

  // Workbench API client + SSE fragment refresh
  async function apiPost(url, payload) {
    var resp = await fetch(url, {
      method: "POST",
      headers: localeHeaders({
        "Content-Type": "application/json",
        "X-Loomind-CSRF": "1"
      }),
      body: JSON.stringify(payload)
    });
    var data = {};
    try { data = await resp.json(); } catch (e) {}
    return { status: resp.status, ok: resp.ok, data: data };
  }

  function formatError(res) {
    if (res.data && Array.isArray(res.data.errors) && res.data.errors.length) {
      return res.data.errors.join(" · ");
    }
    if (res.data && res.data.message) return res.data.message;
    return uiText("failed");
  }

  async function refreshNowBoard() {
    var board = document.getElementById("now-board");
    if (!board) return;
    var activeTag = document.activeElement && document.activeElement.tagName;
    if (activeTag === "INPUT" || activeTag === "TEXTAREA" || dirtyForms.size) return;
    try {
      var r = await fetch("/now/fragment", { headers: localeHeaders({ "X-Requested-With": "fetch" }) });
      if (r.ok) {
        board.innerHTML = await r.text();
        bindWorkbenchHandlers();
      }
    } catch (e) {}
  }

  function bindWorkbenchHandlers() {
    document.querySelectorAll("form[data-loomind-api]").forEach(function (form) {
      restoreDraft(form);
      var limits = { text: 140, next: 120, summary: 150 };
      Object.keys(limits).forEach(function (name) {
        var input = form.elements.namedItem(name);
        if (!input || input.dataset.hasCounter) return;
        input.dataset.hasCounter = "1";
        var counter = document.createElement("output");
        counter.className = "char-count";
        counter.setAttribute("aria-label", uiText("characters"));
        input.insertAdjacentElement("afterend", counter);
        function updateCounter() {
          var count = Array.from(input.value).length;
          var numberFormat = new Intl.NumberFormat(localeConfig.locale);
          counter.textContent = numberFormat.format(count) + " / " + numberFormat.format(limits[name]);
          counter.classList.toggle("is-over-limit", count > limits[name]);
        }
        input.addEventListener("input", updateCounter);
        updateCounter();
      });
    });

    document.querySelectorAll("form[data-loomind-api]").forEach(function (form) {
      if (form.dataset.bound === "1") return;
      form.dataset.bound = "1";
      form.addEventListener("submit", async function (e) {
        e.preventDefault();
        var errBox = form.querySelector(".wb-err");
        if (errBox) {
          errBox.textContent = "";
          errBox.classList.remove("is-visible");
        }
        var submitBtn = form.querySelector('button[type="submit"]');
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.setAttribute("aria-busy", "true");
        }
        try {
          var url = form.getAttribute("data-loomind-api");
          var fd = new FormData(form);
          var payload = {};
          fd.forEach(function (val, key) {
            payload[key] = val;
          });
          form.querySelectorAll('input[type="checkbox"]').forEach(function (cb) {
            payload[cb.name] = !!cb.checked;
          });
          if (typeof payload.options_raw === "string") {
            payload.options = payload.options_raw.split("\n").map(function (s) { return s.trim(); }).filter(Boolean);
            delete payload.options_raw;
          }
          if (payload.next === "") delete payload.next;

          var res = await apiPost(url, payload);
          if (!res.ok || (res.data && res.data.ok === false)) {
            var msg = formatError(res);
            if (errBox) {
              errBox.textContent = msg;
              errBox.classList.add("is-visible");
            }
            showToast(msg, "error");
            return;
          }
          clearDraft(form);
          showToast(uiText("saved"), "ok");
          if (document.getElementById("now-board")) {
            var activeEl = document.activeElement;
            if (activeEl && form.contains(activeEl)) activeEl.blur();
            await refreshNowBoard();
          } else {
            location.reload();
          }
        } catch (error) {
          if (errBox) {
            errBox.textContent = uiText("failed");
            errBox.classList.add("is-visible");
          }
          showToast(uiText("failed"), "error");
        } finally {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.removeAttribute("aria-busy");
          }
        }
      });
    });

    document.querySelectorAll("[data-loomind-release]").forEach(function (btn) {
      if (btn.dataset.bound === "1") return;
      btn.dataset.bound = "1";
      var resetTimer = null;
      btn.addEventListener("click", async function () {
        var slug = btn.getAttribute("data-loomind-release");
        var force = btn.getAttribute("data-force") === "1";

        if (force && btn.dataset.confirmPending !== "1") {
          btn.dataset.origLabel = btn.textContent;
          btn.textContent = btn.getAttribute("data-confirm-label") || uiText("force_confirm");
          btn.classList.add("btn-confirming");
          btn.dataset.confirmPending = "1";
          if (resetTimer) clearTimeout(resetTimer);
          resetTimer = setTimeout(function () {
            if (btn.dataset.confirmPending === "1") {
              btn.textContent = btn.dataset.origLabel || uiText("force_release");
              btn.classList.remove("btn-confirming");
              btn.dataset.confirmPending = "0";
            }
          }, 4000);
          return;
        }

        if (resetTimer) clearTimeout(resetTimer);
        btn.disabled = true;
        btn.setAttribute("aria-busy", "true");
        try {
          var res = await apiPost("/api/v1/release", { slug: slug, by: "web", force: force });
          if (res.ok && (!res.data || res.data.ok !== false)) {
            showToast(uiText("released"), "ok");
            if (document.getElementById("now-board")) {
              await refreshNowBoard();
            } else {
              location.reload();
            }
          } else {
            showToast(formatError(res), "error");
          }
        } catch (error) {
          showToast(uiText("failed"), "error");
        } finally {
          btn.disabled = false;
          btn.removeAttribute("aria-busy");
          if (btn.dataset.origLabel) btn.textContent = btn.dataset.origLabel;
          btn.classList.remove("btn-confirming");
          btn.dataset.confirmPending = "0";
        }
      });
    });
  }

  var preferencesForm = document.querySelector("[data-locale-preference]");
  if (preferencesForm) {
    preferencesForm.querySelector('button[type="submit"]').disabled = false;
    preferencesForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      var button = preferencesForm.querySelector('button[type="submit"]');
      var errorBox = preferencesForm.querySelector(".wb-err");
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      errorBox.hidden = true;
      try {
        var response = await apiPost("/api/v1/preferences/locale", { locale: preferencesForm.elements.locale.value });
        if (!response.ok) throw new Error("Preference save failed");
        var destination = new URL(location.href);
        destination.searchParams.delete("lang");
        destination.searchParams.delete("k");
        location.assign(destination.pathname + destination.search + destination.hash);
      } catch (error) {
        errorBox.hidden = false;
        errorBox.classList.add("is-visible");
        errorBox.textContent = uiText("failed");
      } finally {
        button.disabled = false;
        button.removeAttribute("aria-busy");
      }
    });
  }

  bindWorkbenchHandlers();

  async function refreshConnections() {
    if (!connectionsBoard || document.hidden) return;
    try {
      var response = await fetch("/connections", { credentials: "same-origin", headers: localeHeaders({"X-Requested-With": "fetch"}) });
      if (!response.ok || response.redirected) return;
      var doc = new DOMParser().parseFromString(await response.text(), "text/html");
      var next = doc.getElementById("connections-board");
      if (next) connectionsBoard.innerHTML = next.innerHTML;
    } catch (err) { /* Keep the last rendered diagnostics while disconnected. */ }
  }

  var connectionsBoard = document.getElementById("connections-board");
  if (connectionsBoard) {
    setInterval(refreshConnections, 60000);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) refreshConnections();
    });
  }

  // SSE subscription on workbench and connections pages
  var nowBoard = document.getElementById("now-board");
  var sseBadge = document.getElementById("sse-status");
  if ((nowBoard || connectionsBoard) && typeof EventSource !== "undefined") {
    var timer = null;
    var es = new EventSource("/api/v1/stream");
    es.onopen = function () {
      if (sseBadge) {
        sseBadge.classList.add("is-live");
        sseBadge.querySelector("span:last-child").textContent = uiText("live");
      }
    };
    es.onerror = function () {
      if (sseBadge) {
        sseBadge.classList.remove("is-live");
        sseBadge.querySelector("span:last-child").textContent = uiText("reconnecting");
      }
    };
    es.addEventListener("update", function () {
      if (timer) clearTimeout(timer);
      timer = setTimeout(connectionsBoard ? refreshConnections : refreshNowBoard, 250);
    });
  }

  // W3C WebMCP progressive tool registration for browser-native agents
  if (typeof navigator !== "undefined" && navigator.modelContext && typeof navigator.modelContext.registerTool === "function") {
    var tools = [
      {
        name: "loomind_connections",
        description: "Get collector health, source bindings, freshness and diagnostics.",
        inputSchema: { type: "object", properties: {} },
        execute: async function () {
          var r = await fetch("/api/v1/connections", {headers: localeHeaders()});
          if (!r.ok) throw new Error("Connection diagnostics unavailable (HTTP " + r.status + ")");
          return await r.json();
        }
      },
      {
        name: "loomind_status",
        description: "Get Loomind focus, available projects, active claims, blocked decisions, and recent events.",
        inputSchema: { type: "object", properties: {} },
        execute: async function () {
          var r = await fetch("/api/v1/status", {headers: localeHeaders()});
          return await r.json();
        }
      },
      {
        name: "loomind_claim",
        description: "Claim a project slug atomically.",
        inputSchema: {
          type: "object",
          properties: {
            slug: { type: "string" },
            note: { type: "string" },
            by: { type: "string" },
            ttl_min: { type: "integer" }
          },
          required: ["slug"]
        },
        execute: async function (args) {
          return (await apiPost("/api/v1/claim", args || {})).data;
        }
      },
      {
        name: "loomind_release",
        description: "Release an active project claim.",
        inputSchema: {
          type: "object",
          properties: {
            slug: { type: "string" },
            by: { type: "string" },
            force: { type: "boolean" }
          },
          required: ["slug"]
        },
        execute: async function (args) {
          return (await apiPost("/api/v1/release", args || {})).data;
        }
      },
      {
        name: "loomind_progress",
        description: "Record validated project progress (updates doing and appends an event).",
        inputSchema: {
          type: "object",
          properties: {
            slug: { type: "string" },
            text: { type: "string" },
            next: { type: "string" },
            by: { type: "string" },
            release: { type: "boolean" }
          },
          required: ["slug", "text"]
        },
        execute: async function (args) {
          return (await apiPost("/api/v1/progress", args || {})).data;
        }
      },
      {
        name: "loomind_timeline",
        description: "Get merged workspace events and git commits for the past N days.",
        inputSchema: {
          type: "object",
          properties: {
            slug: { type: "string" },
            days: { type: "integer" }
          }
        },
        execute: async function (args) {
          var p = new URLSearchParams();
          if (args && args.slug) p.set("slug", args.slug);
          if (args && args.days) p.set("days", String(args.days));
          var r = await fetch("/api/v1/timeline?" + p.toString(), {headers: localeHeaders()});
          return await r.json();
        }
      },
      {
        name: "loomind_idea",
        description: "Create or update an idea with classification, stage, and body.",
        inputSchema: {
          type: "object",
          properties: {
            title: { type: "string" },
            type: { type: "string" },
            stage: { type: "string", description: "Legacy stage alias" },
            stage_code: { type: "string", enum: ["idea", "developing", "proposal", "drafted", "untriaged"] },
            body: { type: "string" },
            project: { type: "string" },
            summary: { type: "string" }
          },
          required: ["title"]
        },
        execute: async function (args) {
          return (await apiPost("/api/v1/ideas", args || {})).data;
        }
      },
      {
        name: "loomind_decision",
        description: "Register an open decision with explicit options and evidence.",
        inputSchema: {
          type: "object",
          properties: {
            question: { type: "string" },
            options: { type: "array", items: { type: "string" } },
            project: { type: "string" },
            evidence: { type: "string" },
            impact: { type: "string" },
            blocking: { type: "boolean" }
          },
          required: ["question", "options", "project"]
        },
        execute: async function (args) {
          return (await apiPost("/api/v1/decisions", args || {})).data;
        }
      }
    ];
    tools.forEach(function (t) {
      try {
        navigator.modelContext.registerTool(t);
      } catch (e) {}
    });
  }
})();
