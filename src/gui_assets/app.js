/* Hunt-the-Job — Local-First Workspace Frontend (Zero-build vanilla JS, crisp SVG icons) */
(() => {
  "use strict";

  const TOKEN = window.__HTJ_TOKEN__ || "";
  const $ = (id) => document.getElementById(id);

  /* Crisp minimalist inline SVGs (no emoji dependencies) */
  const ICONS = {
    moon: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`,
    sun: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>`,
    check: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>`,
    x: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>`,
    external: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>`,
    file: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><polyline points="14 2 14 8 20 8"/></svg>`,
    mail: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>`,
    pin: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="12" x2="12" y1="17" y2="22"/><path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z"/></svg>`,
    alert: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>`,
    sparkles: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg>`,
    edit: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/><path d="m15 5 4 4"/></svg>`,
    send: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></svg>`,
    bookmark: `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/></svg>`,
  };

  function iconEl(name) {
    const span = document.createElement("span");
    span.style.display = "inline-flex";
    span.style.alignItems = "center";
    span.innerHTML = ICONS[name] || "";
    return span;
  }

  const STATUS_LABELS = {
    discovered: "New",
    evaluated: "Scored",
    tailored: "Docs Ready",
    applied: "Applied",
    interviewing: "Interviewing",
    offer: "Offer",
    rejected: "Rejected",
    withdrawn: "Withdrawn",
    skipped: "Skipped",
  };

  const KIND_LABELS = {
    fact: "True Fact",
    style_sample: "Style Sample",
    preference: "Preference",
  };

  const state = {
    view: "discover",
    inbox: [],
    inboxIndex: 0,
    showingDismissed: false,
    dismissed: [],
    jobs: [],
    selectedJobId: null,
    selectedJob: null,
    stageFilter: "",
    checkedJobIds: new Set(),
    memoryItems: [],
    memoryKindFilter: "",
    insights: null,
    config: null,
    clipperCode: "",
    selectedSources: new Set(),
    activeRunId: null,
    activeApplyRunId: null,
    activeSearchRunId: null,
    pollTimer: null,
    searchPollTimer: null,
  };

  /* ─── Helpers ─────────────────────────────────────────────────────────── */
  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.remove("show"), 3200);
  }

  function safeUrl(raw) {
    try {
      const u = new URL(raw);
      return ["http:", "https:"].includes(u.protocol) ? u.href : null;
    } catch {
      return null;
    }
  }

  function shortHost(href) {
    try {
      return new URL(href).hostname.replace(/^www\./, "");
    } catch {
      return "link";
    }
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    for (const c of Array.isArray(children) ? children : [children]) {
      if (c === null || c === undefined) continue;
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return node;
  }

  async function api(path, opts = {}) {
    const headers = { "X-Hunt-Token": TOKEN, ...(opts.headers || {}) };
    if (opts.body && typeof opts.body === "object") {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch(path, { ...opts, headers });
    } catch {
      throw new Error("Cannot reach the local Hunt the Job server — check that `python main.py --gui` is running and refresh the page.");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  /* Safe Markdown -> DOM renderer (no innerHTML injection; renders headings, bold, italic, bullets, paragraphs) */
  function appendInlineMd(parent, text) {
    const tokenRe = /(\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|`[^`\n]+?`)/g;
    let last = 0;
    let m;
    while ((m = tokenRe.exec(text)) !== null) {
      if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      const tok = m[0];
      if (tok.startsWith("**")) parent.appendChild(el("strong", { text: tok.slice(2, -2) }));
      else if (tok.startsWith("`")) parent.appendChild(el("code", { class: "mono", text: tok.slice(1, -1) }));
      else parent.appendChild(el("em", { text: tok.slice(1, -1) }));
      last = tokenRe.lastIndex;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  function renderMarkdownInto(container, md) {
    container.innerHTML = "";
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    let listEl = null;
    let paraLines = [];

    function flushPara() {
      if (!paraLines.length) return;
      const p = document.createElement("p");
      paraLines.forEach((ln, idx) => {
        if (idx > 0) p.appendChild(document.createElement("br"));
        appendInlineMd(p, ln);
      });
      container.appendChild(p);
      paraLines = [];
    }
    function flushList() {
      if (listEl) { container.appendChild(listEl); listEl = null; }
    }

    for (const raw of lines) {
      const ln = raw.trimEnd();
      const trimmed = ln.trim();
      if (!trimmed) { flushPara(); flushList(); continue; }
      if (/^---+$/.test(trimmed)) { flushPara(); flushList(); container.appendChild(document.createElement("hr")); continue; }
      const h2 = trimmed.match(/^#{1,2}\s+(.+)$/);
      if (h2) { flushPara(); flushList(); const h = document.createElement("h2"); appendInlineMd(h, h2[1]); container.appendChild(h); continue; }
      const h3 = trimmed.match(/^###\s+(.+)$/);
      if (h3) { flushPara(); flushList(); const h = document.createElement("h3"); appendInlineMd(h, h3[1]); container.appendChild(h); continue; }
      const li = trimmed.match(/^[-*•]\s+(.+)$/);
      if (li) {
        flushPara();
        if (!listEl) listEl = document.createElement("ul");
        const item = document.createElement("li");
        appendInlineMd(item, li[1]);
        listEl.appendChild(item);
        continue;
      }
      flushList();
      paraLines.push(trimmed);
    }
    flushPara();
    flushList();
  }

  function scoreColor(score, dealbreaker) {
    if (dealbreaker || (score !== null && score < 40)) return "var(--bad)";
    if (score === null || score === undefined) return "var(--text-3)";
    if (score >= 75) return "var(--ok)";
    if (score >= 60) return "var(--warn)";
    return "var(--bad)";
  }

  function renderScoreRing(score, grade, dealbreaker) {
    const pct = score === null || score === undefined ? 0 : Math.max(0, Math.min(100, score));
    const r = 28;
    const circ = 2 * Math.PI * r;
    const offset = circ * (1 - pct / 100);
    const col = scoreColor(score, dealbreaker);
    const wrap = el("div", { class: "score-ring" });
    wrap.innerHTML = `<svg width="68" height="68" viewBox="0 0 68 68">
      <circle cx="34" cy="34" r="${r}" fill="none" stroke="var(--border)" stroke-width="6"/>
      <circle cx="34" cy="34" r="${r}" fill="none" stroke="${col}" stroke-width="6"
              stroke-dasharray="${circ}" stroke-dashoffset="${offset}" stroke-linecap="round"/>
    </svg>`;
    wrap.appendChild(el("div", { class: "score-ring-val", text: score === null || score === undefined ? "—" : String(score) }));
    return wrap;
  }

  /* ─── Theme ───────────────────────────────────────────────────────────── */
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("htj_theme", theme);
    $("themeLabel").textContent = theme === "dark" ? "Light mode" : "Dark mode";
    $("themeIcon").innerHTML = theme === "dark" ? ICONS.sun : ICONS.moon;
  }

  function initTheme() {
    const saved = localStorage.getItem("htj_theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    applyTheme(saved || (prefersDark ? "dark" : "light"));
    $("btnTheme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "dark" ? "light" : "dark");
    });
  }

  /* ─── Navigation ──────────────────────────────────────────────────────── */
  const VIEW_TITLES = {
    discover: "Find Jobs",
    pipeline: "Saved Jobs",
    memory: "Saved Facts & Style",
    settings: "Setup & Settings",
  };

  function switchView(view) {
    state.view = view;
    $("topbarTitle").textContent = VIEW_TITLES[view] || view;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
    if (view === "discover") loadInbox();
    if (view === "pipeline") loadJobs();
    if (view === "memory") loadMemory();
    if (view === "settings") loadConfig();
  }

  /* ─── Major Board Quick-Search Links ──────────────────────────────────── */
  function updateMajorBoardLinks() {
    const q = encodeURIComponent(($("searchQuery").value || "").trim() || ((state.config && state.config.preferences.target_roles && state.config.preferences.target_roles[0]) || "Software Engineer"));
    const loc = encodeURIComponent(($("searchLocation").value || "").trim());
    $("linkLinkedIn").href = `https://www.linkedin.com/jobs/search/?keywords=${q}${loc ? `&location=${loc}` : ""}`;
    $("linkIndeed").href = `https://www.indeed.com/jobs?q=${q}${loc ? `&l=${loc}` : ""}`;
    $("linkGlassdoor").href = `https://www.glassdoor.com/Job/jobs.htm?sc.keyword=${q}`;
  }

  /* ─── Source Multi-Select Dropdown ────────────────────────────────────── */
  function updateSourcesSummary() {
    const n = state.selectedSources.size;
    const total = (state.config && state.config.source_meta && state.config.source_meta.length) || 0;
    if (n === 0) $("sourcesSummary").textContent = "No sources selected";
    else if (n === total && total > 0) $("sourcesSummary").textContent = `All sources (${n})`;
    else $("sourcesSummary").textContent = `${n} source${n === 1 ? "" : "s"} selected`;
  }

  function renderSourcesDropdown(meta, defaults) {
    const wrap = $("sourceCheckboxes");
    wrap.innerHTML = "";
    state.selectedSources = new Set(defaults || []);
    const groups = new Map();
    (meta || []).forEach((s) => {
      if (!groups.has(s.region)) groups.set(s.region, []);
      groups.get(s.region).push(s);
    });
    groups.forEach((items, regionName) => {
      wrap.appendChild(el("div", { class: "dropdown-group-title", text: regionName }));
      items.forEach((s) => {
        const chk = el("input", { type: "checkbox", class: "src-chk", value: s.id });
        chk.checked = state.selectedSources.has(s.id);
        chk.addEventListener("change", () => {
          if (chk.checked) state.selectedSources.add(s.id);
          else state.selectedSources.delete(s.id);
          updateSourcesSummary();
        });
        wrap.appendChild(el("label", { class: "source-opt" }, [
          chk,
          el("div", {}, [
            el("div", { class: "source-opt-name", text: s.name }),
            el("div", { class: "source-opt-desc", text: s.desc }),
          ]),
        ]));
      });
    });
    updateSourcesSummary();
  }

  /* ─── Dynamic Model Dropdowns (Top Bar & Settings) ───────────────────── */
  function _formatModelLabel(m) {
    const parts = [m.id];
    if (m.running) parts.push("(loaded)");
    else if (m.source === "installed") parts.push("(installed)");
    if (m.context_length) {
      const k = Math.round(m.context_length / 1000);
      parts.push(`· ${k}k ctx`);
    }
    if (m.pricing && m.pricing.prompt) {
      const p = parseFloat(m.pricing.prompt);
      if (Number.isFinite(p)) {
        parts.push(p === 0 ? "· free" : `· $${(p * 1e6).toFixed(2)}/M`);
      }
    }
    return parts.join(" ");
  }

  function _populateModelSelect(sel, data, preferredVal = "", includeDefault = true) {
    if (!sel) return;
    sel.innerHTML = "";
    const models = (data && data.models) || [];
    if (includeDefault) {
      const defLabel = data && data.configured_model
        ? `Default (${data.configured_model})`
        : (data && data.auth_required && !models.length ? data.auth_message : "Default model");
      sel.appendChild(el("option", { value: "", text: defLabel }));
    } else {
      const placeholder = (data && data.auth_required && !models.length)
        ? data.auth_message
        : (models.length ? "Select a live model…" : "No models detected (enter custom ID below)");
      sel.appendChild(el("option", { value: "", text: placeholder }));
    }
    models.forEach((m) => {
      sel.appendChild(el("option", { value: m.id, text: _formatModelLabel(m) }));
    });
    if (preferredVal && [...sel.options].some((o) => o.value === preferredVal)) {
      sel.value = preferredVal;
    } else if (!includeDefault && data && data.configured_model && [...sel.options].some((o) => o.value === data.configured_model)) {
      sel.value = data.configured_model;
    }
  }

  async function refreshTopbarModels(keepSelected = true) {
    const prov = $("provider").value || "";
    const prev = keepSelected ? ($("modelSelect").value || localStorage.getItem("htj_model") || "") : "";
    try {
      const qs = prov ? `?provider=${encodeURIComponent(prov)}` : "";
      const data = await api(`/api/llm/models${qs}`);
      _populateModelSelect($("modelSelect"), data, prev, true);
    } catch {
      _populateModelSelect($("modelSelect"), { models: [] }, "", true);
    }
  }

  async function refreshSettingsModels(prov) {
    try {
      const data = await api(`/api/llm/models?provider=${encodeURIComponent(prov)}`);
      const curInput = ($("cfgLlmModel").value || "").trim();
      _populateModelSelect($("cfgLlmModelSelect"), data, curInput, false);
      if ($("cfgModelHint")) {
        $("cfgModelHint").textContent = (data && data.auth_message)
          ? data.auth_message
          : `${(data.models || []).length} model(s) discovered dynamically`;
      }
      if (data && data.auth && state.config) {
        state.config.oauth = state.config.oauth || {};
        state.config.oauth[prov] = data.auth;
        renderCloudOauthPanel(prov);
      }
    } catch {
      _populateModelSelect($("cfgLlmModelSelect"), { models: [] }, "", false);
      if ($("cfgModelHint")) $("cfgModelHint").textContent = "";
    }
  }

  /* ─── Health & LLM Status ─────────────────────────────────────────────── */
  async function refreshHealth() {
    try {
      const [h, srv] = await Promise.all([api("/api/health"), api("/api/llm/status")]);
      const dot = $("llmDot");
      const txt = $("llmStatusText");
      if (srv && srv.status === "ready") {
        dot.className = "dot ok";
        txt.textContent = `${srv.active || "Local AI"} ready`;
      } else if (srv && srv.status === "loading") {
        dot.className = "dot warn";
        txt.textContent = "AI model loading…";
      } else if (h.cloud_tasks && h.cloud_tasks.length) {
        dot.className = "dot ok";
        txt.textContent = "Cloud AI configured";
      } else {
        dot.className = "dot warn";
        txt.textContent = "AI starts on demand";
      }
    } catch {
      $("llmDot").className = "dot bad";
      $("llmStatusText").textContent = "Server unreachable";
    }
  }

  async function refreshCounts() {
    try {
      const c = await api("/api/counts");
      $("badgeInbox").textContent = c.triage.inbox ?? 0;
      $("badgeSaved").textContent = c.triage.saved ?? 0;
      $("dismissedCount").textContent = c.triage.dismissed ?? 0;
    } catch { /* ignore */ }
  }

  /* ─── VIEW 1: FIND JOBS (TRIAGE QUEUE) ────────────────────────────────── */
  async function loadInbox() {
    try {
      const q = ($("inboxFilter").value || "").trim();
      if (state.showingDismissed) {
        const rows = await api(`/api/jobs?triage=dismissed&all=1${q ? `&q=${encodeURIComponent(q)}` : ""}`);
        state.dismissed = rows;
        renderDismissedList();
        return;
      }
      const data = await api(`/api/inbox${q ? `?q=${encodeURIComponent(q)}` : ""}`);
      state.inbox = data.jobs || [];
      $("badgeInbox").textContent = data.counts.inbox ?? 0;
      $("badgeSaved").textContent = data.counts.saved ?? 0;
      $("dismissedCount").textContent = data.counts.dismissed ?? 0;
      if (state.inboxIndex >= state.inbox.length) state.inboxIndex = Math.max(0, state.inbox.length - 1);
      renderInbox();
    } catch (e) {
      toast(`Could not load jobs: ${e.message}`);
    }
  }

  function renderDismissedList() {
    const list = $("inboxList");
    const detail = $("triageDetail");
    list.innerHTML = "";
    if (!state.dismissed.length) {
      detail.innerHTML = `<div class="card empty-state"><h3>No skipped jobs</h3><p>Jobs you skip appear here so you can restore them anytime.</p></div>`;
      return;
    }
    const card = el("div", { class: "card" }, [
      el("div", { class: "card-header" }, [el("h3", { class: "card-title", text: `Skipped Jobs (${state.dismissed.length})` })]),
    ]);
    state.dismissed.forEach((j) => {
      card.appendChild(el("div", { class: "row", style: "padding:10px 0;border-bottom:1px solid var(--border);justify-content:space-between;" }, [
        el("div", {}, [
          el("div", { style: "font-weight:600;", text: j.title }),
          el("div", { class: "muted small", text: `${j.company} · ${j.location || "Location not specified"}` }),
        ]),
        el("button", {
          class: "btn btn-sm",
          text: "Move back to Review",
          onclick: async () => {
            await api(`/api/inbox/${j.id}/restore`, { method: "POST", body: {} });
            toast("Moved back to review queue");
            loadInbox();
          },
        }),
      ]));
    });
    detail.innerHTML = "";
    detail.appendChild(card);
  }

  function renderInbox() {
    const list = $("inboxList");
    const detail = $("triageDetail");
    list.innerHTML = "";
    if (!state.inbox.length) {
      detail.innerHTML = `<div class="card empty-state">
        <h3>No unreviewed jobs right now</h3>
        <p>Click <strong>Search Jobs</strong> above to fetch fresh roles, or click <strong>+ Add Job</strong> to paste one.</p>
      </div>`;
      return;
    }
    state.inbox.forEach((job, idx) => {
      const item = el("div", {
        class: `triage-item${idx === state.inboxIndex ? " active" : ""}`,
        onclick: () => { state.inboxIndex = idx; renderInbox(); },
      }, [
        el("div", { class: "triage-item-title", text: job.title }),
        el("div", { class: "triage-item-meta" }, [
          el("span", { text: job.company }),
          job.remote ? el("span", { class: "pill ok", text: "Remote" }) : null,
          job.score !== null && job.score !== undefined ? el("span", { class: "pill accent", text: `${job.score} (${job.grade || "—"})` }) : null,
        ]),
      ]);
      list.appendChild(item);
    });

    const cur = state.inbox[state.inboxIndex];
    const card = el("div", { class: "triage-card" });
    const head = el("div", { class: "row", style: "justify-content:space-between;align-items:flex-start;" }, [
      el("div", {}, [
        el("h2", { style: "margin:0 0 4px;font-size:19px;", text: cur.title }),
        el("div", { class: "row muted" }, [
          el("strong", { text: cur.company }),
          el("span", { text: `· ${cur.location || "Location not specified"}` }),
          cur.remote ? el("span", { class: "pill ok", text: "Remote" }) : null,
          el("span", { class: "pill", text: cur.source || "board" }),
        ]),
      ]),
      cur.score !== null && cur.score !== undefined ? renderScoreRing(cur.score, cur.grade, cur.dealbreaker) : null,
    ]);
    card.appendChild(head);

    if (cur.affinity && cur.affinity.reasons && cur.affinity.reasons.length) {
      const affCls = cur.affinity.delta >= 0 ? "pill ok" : "pill warn";
      card.appendChild(el("div", { style: "margin-top:10px;", class: "row" },
        cur.affinity.reasons.map((r) => el("span", { class: affCls }, [iconEl("sparkles"), r]))
      ));
    }

    if (cur.red_flags && cur.red_flags.length) {
      card.appendChild(el("div", { style: "margin-top:10px;", class: "row" },
        cur.red_flags.map((f) => el("span", { class: "pill bad" }, [iconEl("alert"), f]))
      ));
    }

    if (cur.pros && cur.pros.length) {
      card.appendChild(el("ul", { class: "bullet-list", style: "margin-top:12px;" },
        cur.pros.map((p) => el("li", { text: p }))
      ));
    }

    card.appendChild(el("div", { class: "preview-box", style: "margin-top:14px;", text: cur.preview || "No description preview available." }));

    const actions = el("div", { class: "triage-actions" });
    actions.appendChild(el("button", {
      class: "btn btn-ok",
      onclick: () => approveInboxJob(cur.id, false),
    }, [iconEl("bookmark"), "Save Job ", el("kbd", { text: "A" })]));
    actions.appendChild(el("button", {
      class: "btn btn-primary",
      onclick: () => approveInboxJob(cur.id, true),
    }, [iconEl("sparkles"), "Save & Tailor"]));
    actions.appendChild(el("button", {
      class: "btn btn-danger",
      onclick: () => dismissInboxJob(cur.id),
    }, [iconEl("x"), "Skip ", el("kbd", { text: "X" })]));

    const href = safeUrl(cur.url);
    if (href) {
      actions.appendChild(el("a", {
        class: "btn",
        href,
        target: "_blank",
        rel: "noopener noreferrer",
      }, ["Open job posting", iconEl("external")]));
    }
    actions.appendChild(el("span", { class: "spacer" }));
    actions.appendChild(el("span", { class: "muted small" }, [
      "Next / Prev: ", el("kbd", { text: "J" }), " / ", el("kbd", { text: "K" }),
    ]));
    card.appendChild(actions);

    detail.innerHTML = "";
    detail.appendChild(card);
  }

  async function approveInboxJob(jobId, tailorNow) {
    try {
      const res = await api(`/api/inbox/${jobId}/approve`, {
        method: "POST",
        body: { tailor: Boolean(tailorNow), provider: $("provider").value || "", model: $("modelSelect").value || "" },
      });
      toast(tailorNow ? "Saved & queued for tailoring!" : "Added to Saved Jobs");
      await loadInbox();
      if (tailorNow && res.run_id) {
        state.selectedJobId = jobId;
        switchView("pipeline");
        pollRun(res.run_id);
      }
    } catch (e) {
      toast(`Could not save job: ${e.message}`);
    }
  }

  async function dismissInboxJob(jobId) {
    try {
      await api(`/api/inbox/${jobId}/dismiss`, { method: "POST", body: {} });
      toast("Skipped (won't appear again in future searches)");
      await loadInbox();
    } catch (e) {
      toast(`Could not skip job: ${e.message}`);
    }
  }

  async function runBoardSearch() {
    const selected = [...state.selectedSources];
    if (!selected.length) {
      toast("Select at least one job source first.");
      $("sourcesDropdown").classList.add("open");
      return;
    }
    $("sourcesDropdown").classList.remove("open");
    const limitVal = parseInt($("searchLimit").value, 10);
    const body = {
      query: $("searchQuery").value.trim() || null,
      location: $("searchLocation").value.trim() || null,
      limit: Number.isFinite(limitVal) ? limitVal : 20,
      sources: selected,
    };
    try {
      const res = await api("/api/search", { method: "POST", body });
      state.activeSearchRunId = res.run_id;
      $("searchLogWrap").style.display = "block";
      $("searchLog").textContent = "Searching selected job boards…\n";
      $("btnSearchBoards").disabled = true;
      $("btnStopSearch").style.display = "inline-flex";
      pollSearch(res.run_id, 0);
    } catch (e) {
      toast(`Search failed: ${e.message}`);
    }
  }

  async function pollSearch(runId, since) {
    try {
      const r = await api(`/api/runs/${runId}?since=${since || 0}`);
      const lines = r.log || r.logs || [];
      if (lines.length) {
        $("searchLog").textContent += lines.join("\n") + "\n";
        $("searchLog").scrollTop = $("searchLog").scrollHeight;
      }
      const nextSince = Number.isFinite(r.log_total) ? r.log_total : (since + lines.length);
      if (r.status === "queued" || r.status === "running") {
        state.searchPollTimer = setTimeout(() => pollSearch(runId, nextSince), 900);
        return;
      }
      $("btnSearchBoards").disabled = false;
      $("btnStopSearch").style.display = "none";
      state.activeSearchRunId = null;
      if (r.status === "done") {
        toast(`Search finished: ${(r.result && r.result.total) || 0} new job(s) ready to review`);
      } else if (r.error) {
        toast(`Search error: ${r.error}`);
      }
      loadInbox();
    } catch (e) {
      $("btnSearchBoards").disabled = false;
      $("btnStopSearch").style.display = "none";
      toast(`Search polling failed: ${e.message}`);
    }
  }

  /* ─── VIEW 2: SAVED JOBS ──────────────────────────────────────────────── */
  async function loadJobs() {
    try {
      const q = ($("jobSearch").value || "").trim();
      const qs = new URLSearchParams({ triage: "saved", all: "1" });
      if (q) qs.set("q", q);
      if (state.stageFilter) qs.set("status", state.stageFilter);
      state.jobs = await api(`/api/jobs?${qs.toString()}`);
      $("jobListCount").textContent = `${state.jobs.length} saved job${state.jobs.length === 1 ? "" : "s"}`;
      renderJobList();
      refreshCounts();
      if (state.selectedJobId && state.jobs.some((j) => j.id === state.selectedJobId)) {
        selectJob(state.selectedJobId, false);
      } else if (state.jobs.length && !state.selectedJobId) {
        selectJob(state.jobs[0].id, false);
      }
    } catch (e) {
      toast(`Could not load saved jobs: ${e.message}`);
    }
  }

  function renderJobList() {
    const list = $("jobList");
    list.innerHTML = "";
    $("btnBulkDelete").style.display = state.checkedJobIds.size ? "inline-flex" : "none";
    if (!state.jobs.length) {
      list.appendChild(el("div", { class: "empty-state small", text: "No saved jobs match this filter." }));
      return;
    }
    state.jobs.forEach((j) => {
      const chk = el("input", {
        type: "checkbox",
        onclick: (ev) => {
          ev.stopPropagation();
          if (chk.checked) state.checkedJobIds.add(j.id);
          else state.checkedJobIds.delete(j.id);
          $("btnBulkDelete").style.display = state.checkedJobIds.size ? "inline-flex" : "none";
        },
      });
      chk.checked = state.checkedJobIds.has(j.id);
      const row = el("div", {
        class: `job-row${j.id === state.selectedJobId ? " active" : ""}`,
        onclick: () => selectJob(j.id, true),
      }, [
        chk,
        el("div", { class: "job-row-body" }, [
          el("div", { class: "job-row-title", text: j.title }),
          el("div", { class: "job-row-sub", text: `${j.company}${j.location ? ` · ${j.location}` : ""}` }),
          el("div", { class: "job-row-badges" }, [
            j.fit_score !== null && j.fit_score !== undefined
              ? el("span", { class: `pill ${j.fit_score >= 75 && !j.dealbreaker_triggered ? "ok" : (j.fit_score >= 60 ? "warn" : "bad")}`, text: `${j.fit_score} ${j.grade || ""}`.trim() })
              : null,
            el("span", { class: "pill", text: STATUS_LABELS[j.status] || j.status || "New" }),
            j.cover_verified === 1 ? el("span", { class: "pill ok" }, [iconEl("check"), "Verified"]) : null,
          ]),
        ]),
      ]);
      list.appendChild(row);
    });
  }

  async function selectJob(jobId, hideImport = true) {
    if (hideImport) $("importPanel").style.display = "none";
    state.selectedJobId = jobId;
    renderJobList();
    try {
      const [job, sugg, preflight] = await Promise.all([
        api(`/api/jobs/${jobId}`),
        api(`/api/jobs/${jobId}/hint-suggestions`).catch(() => ({ terms: [], memory_facts: [], presets: [] })),
        api(`/api/jobs/${jobId}/apply-preflight?mode=guided`).catch(() => null),
      ]);
      state.selectedJob = job;
      renderJobDetail(job, sugg, preflight);
    } catch (e) {
      toast(`Could not load job: ${e.message}`);
    }
  }

  function appendHintText(textarea, addition) {
    const cur = textarea.value.trim();
    if (cur.includes(addition)) return;
    textarea.value = cur ? `${cur}\n- ${addition}` : `- ${addition}`;
  }

  function renderJobDetail(job, sugg, preflight) {
    const root = $("jobDetail");
    root.innerHTML = "";

    // 1. Header & Stage
    const headerCard = el("div", { class: "card" });
    const stageSelect = el("select", { class: "select", style: "width:auto;", "aria-label": "Application stage" },
      Object.entries(STATUS_LABELS).map(([val, label]) => {
        const opt = el("option", { value: val, text: label });
        if (job.status === val) opt.selected = true;
        return opt;
      })
    );
    stageSelect.addEventListener("change", async () => {
      try {
        await api(`/api/jobs/${job.id}/status`, { method: "POST", body: { status: stageSelect.value } });
        toast(`Status set to ${STATUS_LABELS[stageSelect.value] || stageSelect.value}`);
        loadJobs();
      } catch (e) { toast(e.message); }
    });

    // Deduplicated links: ONE primary "Open job posting" button + compact domain link(s) for any extras
    const uniqueLinks = [];
    const seenHref = new Set();
    for (const raw of (job.links || [])) {
      const href = safeUrl(raw);
      if (!href) continue;
      const key = href.replace(/\/+$/, "").toLowerCase();
      if (!seenHref.has(key)) {
        seenHref.add(key);
        uniqueLinks.push(href);
      }
    }
    const linkEls = uniqueLinks.map((href, idx) =>
      el("a", {
        class: "btn btn-sm",
        href,
        target: "_blank",
        rel: "noopener noreferrer",
      }, [idx === 0 ? "Open job posting" : shortHost(href), iconEl("external")])
    );

    const editDrawer = el("div", { id: "jobEditDrawer", style: "display:none;margin-top:14px;padding-top:14px;border-top:1px solid var(--border);" });
    const edTitle = el("input", { class: "input", id: "editJobTitle", value: job.title || "" });
    const edCompany = el("input", { class: "input", id: "editJobCompany", value: job.company || "" });
    const edLocation = el("input", { class: "input", id: "editJobLocation", value: job.location || "" });
    const edUrl = el("input", { class: "input mono", id: "editJobUrl", placeholder: "https://company.com/careers/apply", value: job.url || (uniqueLinks[0] || "") });
    const edRaw = el("textarea", { class: "textarea", id: "editJobRaw", rows: "6" });
    edRaw.value = job.raw_text || "";
    const rawWrap = el("div", { style: "display:none;margin-top:10px;" }, [
      el("div", { class: "field" }, [el("label", { text: "Job Posting Text (editing marks score for re-evaluation)" }), edRaw]),
    ]);
    const btnToggleRaw = el("button", {
      type: "button",
      class: "btn btn-sm",
      text: "Edit Posting Text",
      onclick: () => {
        const show = rawWrap.style.display === "none";
        rawWrap.style.display = show ? "block" : "none";
        btnToggleRaw.textContent = show ? "Hide Posting Text" : "Edit Posting Text";
      },
    });

    editDrawer.appendChild(el("div", { class: "grid-2" }, [
      el("div", { class: "field" }, [el("label", { text: "Job Title" }), edTitle]),
      el("div", { class: "field" }, [el("label", { text: "Company" }), edCompany]),
    ]));
    editDrawer.appendChild(el("div", { class: "grid-2", style: "margin-top:10px;" }, [
      el("div", { class: "field" }, [el("label", { text: "Location" }), edLocation]),
      el("div", { class: "field" }, [el("label", { text: "Primary Application / Job Link" }), edUrl]),
    ]));
    editDrawer.appendChild(rawWrap);
    editDrawer.appendChild(el("div", { class: "row", style: "margin-top:12px;" }, [
      btnToggleRaw,
      el("span", { class: "spacer" }),
      el("button", {
        type: "button",
        class: "btn btn-sm",
        text: "Cancel",
        onclick: () => { editDrawer.style.display = "none"; },
      }),
      el("button", {
        type: "button",
        class: "btn btn-primary btn-sm",
        id: "btnSaveJobEdit",
        text: "Save Changes",
        onclick: async () => {
          try {
            const payload = {
              title: edTitle.value.trim(),
              company: edCompany.value.trim(),
              location: edLocation.value.trim(),
              url: edUrl.value.trim(),
            };
            if (rawWrap.style.display !== "none" && edRaw.value.trim() !== (job.raw_text || "").trim()) {
              payload.raw_text = edRaw.value.trim();
            }
            await api(`/api/jobs/${job.id}`, { method: "POST", body: payload });
            toast("Job details saved!");
            await loadJobs();
            selectJob(job.id);
          } catch (e) { toast(`Could not save: ${e.message}`); }
        },
      }),
    ]));

    headerCard.appendChild(el("div", { class: "row", style: "justify-content:space-between;align-items:flex-start;" }, [
      el("div", {}, [
        el("h2", { style: "margin:0 0 4px;font-size:19px;", text: job.title }),
        el("div", { class: "muted", text: `${job.company} · ${job.location || "Location not specified"}` }),
      ]),
      el("div", { class: "row" }, [
        ...linkEls,
        el("button", {
          type: "button",
          class: "btn btn-sm",
          id: "btnEditJob",
          onclick: () => {
            editDrawer.style.display = editDrawer.style.display === "none" ? "block" : "none";
          },
        }, [iconEl("edit"), "Edit"]),
        stageSelect,
        el("button", {
          class: "btn btn-danger btn-sm",
          text: "Delete",
          onclick: async () => {
            if (!confirm(`Delete "${job.title}" and its generated files?`)) return;
            try {
              await api(`/api/jobs/${job.id}`, { method: "DELETE" });
              toast("Job deleted");
              state.selectedJobId = null;
              $("jobDetail").innerHTML = `<div class="card empty-state"><h3>Job deleted</h3></div>`;
              loadJobs();
            } catch (e) { toast(e.message); }
          },
        }),
      ]),
    ]));
    headerCard.appendChild(editDrawer);

    // Score & Match Analysis
    if (job.score !== null && job.score !== undefined) {
      const scoreBlock = el("div", { class: "score-wrap", style: "margin-top:16px;padding-top:14px;border-top:1px solid var(--border);" }, [
        renderScoreRing(job.score, job.grade, job.dealbreaker),
        el("div", { style: "flex:1;" }, [
          el("div", { class: "row", style: "margin-bottom:6px;" }, [
            el("span", { class: `pill ${job.dealbreaker ? "bad" : (job.score >= 75 ? "ok" : "warn")}`, text: `Match Grade ${job.grade || "—"}` }),
            job.dealbreaker ? el("span", { class: "pill bad" }, [iconEl("alert"), "Dealbreaker flagged"]) : null,
            job.evaluation_stale ? el("span", { class: "pill warn", text: "Posting edited — rescore recommended" }) : null,
          ]),
          el("div", { class: "muted", text: job.summary || "" }),
        ]),
      ]);
      headerCard.appendChild(scoreBlock);

      if ((job.pros && job.pros.length) || (job.cons && job.cons.length)) {
        headerCard.appendChild(el("div", { class: "grid-2", style: "margin-top:12px;" }, [
          el("div", {}, [
            el("div", { class: "small", style: "font-weight:600;color:var(--ok);", text: "Why it fits" }),
            el("ul", { class: "bullet-list" }, (job.pros || []).map((p) => el("li", { text: p }))),
          ]),
          el("div", {}, [
            el("div", { class: "small", style: "font-weight:600;color:var(--bad);", text: "Gaps to watch" }),
            el("ul", { class: "bullet-list" }, (job.cons || []).map((c) => el("li", { text: c }))),
          ]),
        ]));
      }
    }
    root.appendChild(headerCard);

    // 2. Tailoring Notes & Generation Controls
    const hintsCard = el("div", { class: "card" });
    hintsCard.appendChild(el("div", { class: "card-header" }, [
      el("div", {}, [
        el("h3", { class: "card-title", text: "Customize Resume & Cover Letter" }),
        el("div", { class: "muted", text: "Optional: click any topic below to steer what gets emphasized, or add your own notes." }),
      ]),
    ]));

    const cvHintEl = el("textarea", { class: "textarea", id: "cvHintsInput", rows: "3", placeholder: "e.g. Highlight my cloud migration project and API performance work…" });
    cvHintEl.value = job.cv_hints || "";
    const letterHintEl = el("textarea", { class: "textarea", id: "letterHintsInput", rows: "3", placeholder: "e.g. Available in 2 weeks; excited about their developer tools…" });
    letterHintEl.value = job.letter_hints || "";

    if (sugg.terms && sugg.terms.length) {
      hintsCard.appendChild(el("div", { class: "row", style: "margin-bottom:10px;gap:6px;" }, [
        el("span", { class: "muted small", text: "Skills in this job:" }),
        ...sugg.terms.slice(0, 10).map((t) => el("button", {
          type: "button",
          class: "chip",
          text: `+ ${t}`,
          onclick: () => appendHintText(cvHintEl, `Highlight experience with ${t}`),
        })),
      ]));
    }
    if (sugg.memory_facts && sugg.memory_facts.length) {
      hintsCard.appendChild(el("div", { class: "row", style: "margin-bottom:10px;gap:6px;" }, [
        el("span", { class: "muted small", text: "Your saved facts:" }),
        ...sugg.memory_facts.map((m) => el("button", {
          type: "button",
          class: "chip",
          onclick: () => appendHintText(letterHintEl, `${m.topic}: ${m.content}`),
        }, [iconEl("pin"), m.topic])),
      ]));
    }
    if (sugg.presets && sugg.presets.length) {
      hintsCard.appendChild(el("div", { class: "row", style: "margin-bottom:12px;gap:6px;" }, [
        el("span", { class: "muted small", text: "Quick instructions:" }),
        ...sugg.presets.map((p) => el("button", {
          type: "button",
          class: "chip",
          text: p.label,
          onclick: () => appendHintText(p.target === "cv" ? cvHintEl : letterHintEl, p.text),
        })),
      ]));
    }

    hintsCard.appendChild(el("div", { class: "grid-2" }, [
      el("div", { class: "field" }, [
        el("label", { text: "Resume Focus (prioritizes items already in your CV)" }),
        cvHintEl,
      ]),
      el("div", { class: "field" }, [
        el("label", { text: "Extra Notes for Cover Letter (true facts or motivation)" }),
        letterHintEl,
        el("div", { class: "row", style: "margin-top:4px;justify-content:flex-end;" }, [
          el("button", {
            type: "button",
            class: "btn btn-sm",
            onclick: async () => {
              const txt = letterHintEl.value.trim();
              if (!txt) return toast("Write a cover letter note first.");
              await api("/api/memory", {
                method: "POST",
                body: { kind: "fact", topic: `Note from ${job.company}`, content: txt, source: "hint_promoted" },
              });
              toast("Saved for future applications!");
              loadMemory();
            },
          }, [iconEl("bookmark"), "Remember for future jobs"]),
        ]),
      ]),
    ]));

    const chkResume = el("input", { type: "checkbox" }); chkResume.checked = true;
    const chkLetter = el("input", { type: "checkbox" }); chkLetter.checked = true;
    const chkReeval = el("input", { type: "checkbox" });
    const chkIgnoreDb = el("input", { type: "checkbox" });
    const hasDocs = Boolean(job.cover_letter || job.resume_md);
    const btnGen = el("button", {
      type: "button",
      class: "btn btn-primary",
      id: "btnGenerateJob",
      text: hasDocs ? "Regenerate Documents" : "Create Resume & Cover Letter",
      onclick: async () => {
        try {
          const res = await api("/api/runs", {
            method: "POST",
            body: {
              job_id: job.id,
              cv_hints: cvHintEl.value,
              letter_hints: letterHintEl.value,
              make_resume: chkResume.checked,
              make_letter: chkLetter.checked,
              reevaluate: chkReeval.checked,
              ignore_dealbreaker: chkIgnoreDb.checked,
              provider: $("provider").value || "",
              model: $("modelSelect").value || "",
            },
          });
          pollRun(res.run_id);
        } catch (e) { toast(e.message); }
      },
    });
    const btnStop = el("button", {
      type: "button",
      class: "btn btn-danger",
      id: "btnStopRun",
      style: "display:none;",
      text: "Cancel",
      onclick: async () => {
        if (!state.activeRunId) return;
        await api(`/api/runs/${state.activeRunId}/cancel`, { method: "POST" });
        toast("Cancelling…");
      },
    });

    hintsCard.appendChild(el("div", { class: "row", style: "margin-top:14px;" }, [
      el("label", { class: "row small" }, [chkResume, "Resume"]),
      el("label", { class: "row small" }, [chkLetter, "Cover Letter"]),
      el("label", { class: "row small" }, [chkReeval, "Re-score job"]),
      job.dealbreaker ? el("label", { class: "row small" }, [chkIgnoreDb, "Ignore dealbreaker"]) : null,
      el("span", { class: "spacer" }),
      btnStop,
      btnGen,
    ]));
    hintsCard.appendChild(el("div", { id: "runLogWrap", style: "display:none;margin-top:12px;" }, [
      el("div", { class: "log-box", id: "runLog" }),
    ]));
    root.appendChild(hintsCard);

    // 3. Generated Documents & Fact Check
    const docsCard = el("div", { class: "card" });
    const files = job.files || {};
    const dlButtons = [];
    if (files.resume_pdf) dlButtons.push(el("a", { class: "btn btn-sm", href: `${files.resume_pdf}?t=${TOKEN}`, target: "_blank" }, [iconEl("file"), "Download Resume PDF"]));
    if (files.cover_pdf) dlButtons.push(el("a", { class: "btn btn-sm", href: `${files.cover_pdf}?t=${TOKEN}`, target: "_blank" }, [iconEl("mail"), "Download Cover Letter PDF"]));

    docsCard.appendChild(el("div", { class: "card-header" }, [
      el("div", { class: "row" }, [
        el("h3", { class: "card-title", text: "Generated Documents" }),
        job.resume_verified !== null ? el("span", { class: `pill ${job.resume_verified ? "ok" : "warn"}` }, [
          job.resume_verified ? iconEl("check") : iconEl("alert"),
          `Resume ${job.resume_verified ? "Verified" : "Needs Review"}`,
        ]) : null,
        job.cover_verified !== null ? el("span", { class: `pill ${job.cover_verified ? "ok" : "warn"}` }, [
          job.cover_verified ? iconEl("check") : iconEl("alert"),
          `Letter ${job.cover_verified ? "Verified" : "Needs Review"}`,
        ]) : null,
      ]),
      el("div", { class: "row" }, dlButtons),
    ]));

    const tabBar = el("div", { class: "tabs" });

    function makeEditableDocPanel(kind, content, emptyMsg) {
      const wrap = el("div", { class: `tab-panel${kind === "cover" ? " active" : ""}` });
      const viewBox = el("div", { class: "doc-preview" });
      if (content) renderMarkdownInto(viewBox, content);
      else viewBox.textContent = emptyMsg;
      const editWrap = el("div", { style: "display:none;" });
      const edArea = el("textarea", { class: "textarea mono", rows: "14" });
      edArea.value = content || "";
      const bar = el("div", { class: "row", style: "margin-top:8px;justify-content:flex-end;" });
      const btnEditDoc = content ? el("button", {
        type: "button",
        class: "btn btn-sm",
        id: kind === "cover" ? "btnEditCoverDoc" : "btnEditResumeDoc",
        onclick: () => {
          viewBox.style.display = "none";
          btnEditDoc.style.display = "none";
          editWrap.style.display = "block";
        },
      }, [iconEl("edit"), "Edit & Update PDF"]) : null;
      if (btnEditDoc) bar.appendChild(btnEditDoc);

      editWrap.appendChild(edArea);
      editWrap.appendChild(el("div", { class: "row", style: "margin-top:8px;justify-content:flex-end;" }, [
        el("button", {
          type: "button",
          class: "btn btn-sm",
          text: "Cancel",
          onclick: () => {
            editWrap.style.display = "none";
            viewBox.style.display = "block";
            if (btnEditDoc) btnEditDoc.style.display = "inline-flex";
          },
        }),
        el("button", {
          type: "button",
          class: "btn btn-primary btn-sm",
          text: "Save & Re-render PDF",
          onclick: async () => {
            try {
              const updated = await api(`/api/jobs/${job.id}/document`, {
                method: "POST",
                body: { kind, markdown: edArea.value },
              });
              toast(updated.pdf_warning ? `Saved text (PDF warning: ${updated.pdf_warning})` : "Saved & PDF updated!");
              selectJob(job.id);
            } catch (e) { toast(`Could not save document: ${e.message}`); }
          },
        }),
      ]));
      wrap.appendChild(viewBox);
      wrap.appendChild(bar);
      wrap.appendChild(editWrap);
      return wrap;
    }

    const panels = {
      letter: makeEditableDocPanel("cover", job.cover_letter, 'No cover letter created yet. Click "Create Resume & Cover Letter" above.'),
      resume: makeEditableDocPanel("resume", job.resume_md, "No tailored resume created yet."),
      audit: el("div", { class: "tab-panel" }, [
        el("div", { class: "muted", text: job.resume_pages ? `Resume length: ${job.resume_pages} page(s)` : "Fact-check results will appear here after generating documents." }),
        (job.cover_problems && job.cover_problems.length)
          ? el("ul", { class: "bullet-list", style: "color:var(--bad);" }, job.cover_problems.map((p) => el("li", { text: p })))
          : el("div", { class: "muted small", style: "margin-top:6px;", text: "All cover letter claims passed fact-checking." }),
      ]),
      posting: el("div", { class: "tab-panel" }, [
        el("div", { class: "doc-preview raw-text", text: job.raw_text || "" }),
      ]),
    };

    [["letter", "Cover Letter"], ["resume", "Tailored Resume"], ["audit", "Fact Check"], ["posting", "Original Posting"]].forEach(([key, label], i) => {
      const btn = el("button", {
        type: "button",
        class: `tab-btn${i === 0 ? " active" : ""}`,
        text: label,
        onclick: () => {
          tabBar.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
          Object.entries(panels).forEach(([k, p]) => p.classList.toggle("active", k === key));
        },
      });
      tabBar.appendChild(btn);
    });
    docsCard.appendChild(tabBar);
    Object.values(panels).forEach((p) => docsCard.appendChild(p));
    root.appendChild(docsCard);

    // 4. Optional Assisted & Automated Apply Card
    const applyCard = el("div", { class: "card" });
    const atsLabel = preflight && preflight.ats && preflight.ats !== "none" ? preflight.ats : "direct form";
    applyCard.appendChild(el("div", { class: "card-header" }, [
      el("div", {}, [
        el("h3", { class: "card-title", text: "Assisted & Automated Apply (Optional)" }),
        el("div", { class: "muted", text: "Auto-fill application forms using only verified details from your CV and tailored PDFs. You stay in control." }),
      ]),
      el("span", { class: "pill accent", text: `Portal: ${atsLabel}` }),
    ]));

    if (preflight && preflight.checks) {
      applyCard.appendChild(el("div", { class: "row", style: "margin-bottom:12px;gap:6px;" },
        preflight.checks.map((c) => el("span", { class: `pill ${c.ok ? "ok" : "warn"}`, title: c.detail }, [
          c.ok ? iconEl("check") : iconEl("alert"),
          c.label,
        ]))
      ));
    }

    const defaultMode = (state.config && state.config.preferences && state.config.preferences.apply && state.config.preferences.apply.default_mode) || "guided";
    const applyUrlInp = el("input", { class: "input", id: "applyTargetUrl", placeholder: "Application form URL (auto-filled from job link)", value: (preflight && preflight.target_url) || job.url || "" });
    const applyModeSel = el("select", { class: "select", id: "applyModeSel" }, [
      el("option", { value: "dry_run", text: "Preview Form (Dry-Run)" }),
      el("option", { value: "guided", text: "Guided Auto-Fill (recommended)" }),
      el("option", { value: "auto_submit", text: "Full Auto-Submit (opt-in)" }),
    ]);
    applyModeSel.value = defaultMode;

    const optInWrap = el("label", { class: "row small", style: "margin-top:10px;padding:10px 12px;background:var(--warn-soft);border-radius:var(--radius-sm);color:var(--text);display:none;flex-wrap:nowrap;align-items:flex-start;" });
    const optInChk = el("input", { type: "checkbox", id: "applyOptInChk", style: "margin-top:3px;flex-shrink:0;" });
    optInWrap.appendChild(optInChk);
    optInWrap.appendChild(document.createTextNode("I have reviewed my tailored documents and explicitly allow automatic submission (pauses safely on CAPTCHA, login walls, or unanswered required questions)."));

    const syncOptIn = () => {
      optInWrap.style.display = applyModeSel.value === "auto_submit" ? "flex" : "none";
      if (applyModeSel.value !== "auto_submit") optInChk.checked = false;
    };
    applyModeSel.addEventListener("change", syncOptIn);
    syncOptIn();

    const applyLogWrap = el("div", { id: "applyLogWrap", style: "display:none;margin-top:10px;" }, [
      el("div", { class: "log-box", id: "applyLog" }),
    ]);

    const applyErrEl = el("div", { id: "applyErrBox", style: "display:none;margin-top:10px;padding:10px 12px;border-radius:var(--radius-sm);background:var(--bad-soft);color:var(--bad);font-size:12.5px;" });
    if (preflight && preflight.is_major_board && preflight.blocking_reasons && preflight.blocking_reasons.length) {
      applyErrEl.textContent = preflight.blocking_reasons[0];
      applyErrEl.style.display = "block";
    }

    const useLlmChk = el("input", { type: "checkbox", id: "applyUseLlmChk" });
    useLlmChk.checked = true;

    const btnStopApply = el("button", {
      type: "button",
      class: "btn btn-danger",
      id: "btnStopApply",
      style: "display:none;",
      text: "Stop",
      onclick: async () => {
        if (!state.activeApplyRunId) return;
        try {
          await api(`/api/runs/${state.activeApplyRunId}/cancel`, { method: "POST" });
          toast("Stopping Apply Assistant…");
        } catch (e) {
          toast(`Could not stop run: ${e.message}`);
        }
      },
    });

    const btnRunApply = el("button", {
      type: "button",
      class: "btn btn-primary",
      id: "btnRunAutoApply",
      onclick: async () => {
        const mode = applyModeSel.value;
        applyErrEl.style.display = "none";
        if (mode === "auto_submit" && !optInChk.checked) {
          applyErrEl.textContent = "Check the opt-in confirmation box above before running Full Auto-Submit.";
          applyErrEl.style.display = "block";
          return;
        }
        try {
          const res = await api(`/api/jobs/${job.id}/apply`, {
            method: "POST",
            body: {
              mode,
              target_url: applyUrlInp.value.trim(),
              allow_submit: optInChk.checked,
              use_llm: useLlmChk.checked,
              provider: $("provider").value || "",
              model: $("modelSelect").value || "",
            },
          });
          state.activeApplyRunId = res.run_id;
          applyLogWrap.style.display = "block";
          $("applyLog").textContent = `Running ${mode}…\n`;
          btnRunApply.disabled = true;
          btnStopApply.style.display = "inline-flex";
          pollApplyRun(res.run_id, 0, job.id, btnRunApply, btnStopApply, applyErrEl);
        } catch (e) {
          applyErrEl.textContent = e.message;
          applyErrEl.style.display = "block";
          toast(`Apply assistant: ${e.message}`);
        }
      },
    }, [iconEl("send"), "Run Apply Assistant"]);

    const btnCopyLetter = job.cover_letter ? el("button", {
      type: "button",
      class: "btn btn-sm",
      text: "Copy Cover Letter",
      onclick: async () => {
        try {
          await navigator.clipboard.writeText(job.cover_letter);
          toast("Cover letter copied to clipboard!");
        } catch { toast("Select and copy the cover letter from the Generated Documents box above."); }
      },
    }) : null;

    const btnSaveApplyUrl = el("button", {
      type: "button",
      class: "btn btn-sm",
      id: "btnSaveApplyUrl",
      text: "Save URL",
      title: "Save this URL as the job's primary application link",
      onclick: async () => {
        const u = applyUrlInp.value.trim();
        if (!u) return toast("Enter a valid http(s) URL first.");
        try {
          await api(`/api/jobs/${job.id}`, { method: "POST", body: { url: u } });
          toast("Application URL saved to job!");
          selectJob(job.id);
        } catch (e) { toast(`Could not save URL: ${e.message}`); }
      },
    });

    applyCard.appendChild(el("div", { class: "grid-2" }, [
      el("div", { class: "field" }, [
        el("label", { text: "Application URL (direct company / ATS form link)" }),
        el("div", { class: "row", style: "flex-wrap:nowrap;gap:6px;" }, [applyUrlInp, btnSaveApplyUrl]),
      ]),
      el("div", { class: "field" }, [el("label", { text: "Apply Mode" }), applyModeSel]),
    ]));
    applyCard.appendChild(el("div", { class: "row", style: "margin-top:10px;" }, [
      el("label", { class: "row small" }, [useLlmChk, "Use selected AI model to answer custom screening questions (strictly from your CV & saved facts)"]),
    ]));
    applyCard.appendChild(optInWrap);
    applyCard.appendChild(applyErrEl);
    applyCard.appendChild(el("div", { class: "row", style: "margin-top:12px;" }, [
      el("span", { class: "muted small", text: "Always optional — never submits unless you explicitly choose Full Auto-Submit." }),
      el("span", { class: "spacer" }),
      btnCopyLetter,
      btnStopApply,
      btnRunApply,
    ]));
    applyCard.appendChild(applyLogWrap);

    if (job.apply_runs && job.apply_runs.length) {
      const latest = job.apply_runs[0];
      const stCls = latest.status === "submitted" || latest.status === "dry_run_ok" || latest.status === "ready_for_review" ? "ok" : (latest.status === "blocked" ? "warn" : "bad");
      const auditBox = el("div", { style: "margin-top:14px;padding-top:12px;border-top:1px solid var(--border);" });
      auditBox.appendChild(el("div", { class: "row", style: "margin-bottom:8px;" }, [
        el("span", { class: `pill ${stCls}`, text: `Last run (${latest.mode}): ${latest.status}` }),
        el("span", { class: "muted small", text: latest.message || "" }),
        latest.screenshot_path
          ? el("a", { class: "btn btn-sm", style: "margin-left:auto;", href: `/files/${job.id}/apply_screenshot?t=${TOKEN}`, target: "_blank", text: "View Form Screenshot" })
          : null,
      ]));
      if (latest.filled_fields && latest.filled_fields.length) {
        const tbl = el("table", { class: "pos-table", style: "margin-top:8px;" }, [
          el("thead", {}, [el("tr", {}, [el("th", { text: "Form Field" }), el("th", { text: "Filled Value" }), el("th", { text: "Source" })])]),
          el("tbody", {}, latest.filled_fields.map((f) => el("tr", {}, [
            el("td", { text: f.field || "" }),
            el("td", { class: "mono", text: f.value || "" }),
            el("td", { class: "muted small", text: f.source || f.mapped_to || "" }),
          ]))),
        ]);
        auditBox.appendChild(tbl);
      }
      if (latest.unanswered_questions && latest.unanswered_questions.length) {
        auditBox.appendChild(el("div", { class: "small", style: "color:var(--warn);margin-top:10px;font-weight:600;", text: "Questions needing your manual answer:" }));
        auditBox.appendChild(el("ul", { class: "bullet-list" },
          latest.unanswered_questions.map((u) => el("li", { text: `${u.field}: ${u.reason}` }))
        ));
      }
      applyCard.appendChild(auditBox);
    }
    root.appendChild(applyCard);

    // 5. Application Tracker & Outreach Email
    const trackCard = el("div", { class: "card" });
    trackCard.appendChild(el("div", { class: "card-header" }, [
      el("div", {}, [
        el("h3", { class: "card-title", text: "Application Status & Follow-Up" }),
        el("div", { class: "muted", text: "Track your progress from Applied to Interviewing and Offer." }),
      ]),
      el("span", { class: "pill accent", text: STATUS_LABELS[job.status] || job.status }),
    ]));

    // 1-click Application Stage bar
    const stageBar = el("div", { class: "row", style: "margin-bottom:14px;gap:6px;" });
    [
      ["tailored", "Docs Ready"],
      ["applied", "Applied"],
      ["interviewing", "Interviewing"],
      ["offer", "Offer"],
      ["rejected", "Rejected"],
      ["withdrawn", "Withdrawn"],
    ].forEach(([stVal, stLbl]) => {
      stageBar.appendChild(el("button", {
        type: "button",
        class: `chip${job.status === stVal ? " active" : ""}`,
        "data-set-stage": stVal,
        text: stLbl,
        onclick: async () => {
          try {
            await api(`/api/jobs/${job.id}/status`, { method: "POST", body: { status: stVal } });
            toast(`Stage updated to ${stLbl}`);
            await loadJobs();
            selectJob(job.id);
          } catch (e) { toast(e.message); }
        },
      }));
    });
    trackCard.appendChild(stageBar);

    const appDate = el("input", { class: "input", type: "date", value: (job.applied_at || new Date().toISOString().slice(0, 10)).slice(0, 10) });
    const appSal = el("input", { class: "input", placeholder: "e.g. 95,000 USD", value: job.expected_salary || "" });
    const contactNameInp = el("input", { class: "input", placeholder: "Recruiter / hiring manager name (optional)", value: job.contact_name || "" });
    const contactEmailInp = el("input", { class: "input", placeholder: "recruiter@company.com (optional)", value: job.contact_email || "" });
    const outreachKindSel = el("select", { class: "select", style: "width:auto;" }, [
      el("option", { value: "initial", text: "Initial intro email" }),
      el("option", { value: "followup", text: "Follow-up email" }),
      el("option", { value: "thankyou", text: "Post-interview thank you" }),
    ]);
    const noteInput = el("input", { class: "input", placeholder: "Add a personal note (e.g. interview takeaway, recruiter feedback)…" });

    trackCard.appendChild(el("div", { class: "grid-2" }, [
      el("div", { class: "field" }, [el("label", { text: "Date Applied" }), appDate]),
      el("div", { class: "field" }, [el("label", { text: "Salary Expectation Submitted" }), appSal]),
    ]));

    // Interview Details section (always visible when Interviewing / Offer or when interview details exist)
    const showInterview = job.status === "interviewing" || job.status === "offer" || Boolean(job.interview_at || job.interview_stage);
    const interviewDateInp = el("input", { class: "input", id: "interviewDateInp", type: "date", value: (job.interview_at || "").slice(0, 10) });
    const interviewStageInp = el("input", { class: "input", id: "interviewStageInp", placeholder: "e.g. Recruiter Screen, Technical Round, Final Panel", value: job.interview_stage || "" });
    const interviewBox = el("div", {
      id: "interviewDetailsBox",
      style: `display:${showInterview ? "block" : "none"};margin-top:12px;padding:12px 14px;background:var(--surface-2);border-radius:var(--radius-sm);`,
    }, [
      el("div", { class: "small", style: "font-weight:600;margin-bottom:8px;", text: "Interview Details" }),
      el("div", { class: "grid-2" }, [
        el("div", { class: "field" }, [el("label", { text: "Next Interview Date" }), interviewDateInp]),
        el("div", { class: "field" }, [el("label", { text: "Interview Round / Stage" }), interviewStageInp]),
      ]),
      el("div", { class: "row", style: "margin-top:8px;justify-content:flex-end;" }, [
        el("button", {
          type: "button",
          class: "btn btn-primary btn-sm",
          id: "btnSaveInterview",
          text: "Save Interview Details",
          onclick: async () => {
            try {
              const st = job.status === "offer" ? null : "interviewing";
              const summaryNote = [interviewStageInp.value.trim(), interviewDateInp.value].filter(Boolean).join(" · ");
              await api(`/api/jobs/${job.id}/stage-details`, {
                method: "POST",
                body: {
                  ...(st ? { status: st } : {}),
                  interview_at: interviewDateInp.value,
                  interview_stage: interviewStageInp.value.trim(),
                  note: summaryNote ? `Interview: ${summaryNote}` : "Updated interview details",
                },
              });
              toast("Interview details saved!");
              await loadJobs();
              selectJob(job.id);
            } catch (e) { toast(e.message); }
          },
        }),
      ]),
    ]);
    trackCard.appendChild(interviewBox);

    // Offer Details section (visible when Offer or when offer details exist)
    const showOffer = job.status === "offer" || Boolean(job.offer_amount || job.offer_deadline);
    const offerAmountInp = el("input", { class: "input", id: "offerAmountInp", placeholder: "e.g. 85,000 EUR + 10% bonus", value: job.offer_amount || "" });
    const offerDeadlineInp = el("input", { class: "input", id: "offerDeadlineInp", type: "date", value: (job.offer_deadline || "").slice(0, 10) });
    const offerBox = el("div", {
      id: "offerDetailsBox",
      style: `display:${showOffer ? "block" : "none"};margin-top:12px;padding:12px 14px;background:var(--ok-soft);border-radius:var(--radius-sm);`,
    }, [
      el("div", { class: "small", style: "font-weight:600;margin-bottom:8px;color:var(--ok);", text: "Offer Details" }),
      el("div", { class: "grid-2" }, [
        el("div", { class: "field" }, [el("label", { text: "Offered Compensation" }), offerAmountInp]),
        el("div", { class: "field" }, [el("label", { text: "Response Deadline" }), offerDeadlineInp]),
      ]),
      el("div", { class: "row", style: "margin-top:8px;justify-content:flex-end;" }, [
        el("button", {
          type: "button",
          class: "btn btn-ok btn-sm",
          id: "btnSaveOffer",
          text: "Save Offer Details",
          onclick: async () => {
            try {
              const summaryNote = [offerAmountInp.value.trim(), offerDeadlineInp.value ? `deadline ${offerDeadlineInp.value}` : ""].filter(Boolean).join(" · ");
              await api(`/api/jobs/${job.id}/stage-details`, {
                method: "POST",
                body: {
                  status: "offer",
                  offer_amount: offerAmountInp.value.trim(),
                  offer_deadline: offerDeadlineInp.value,
                  note: summaryNote ? `Offer: ${summaryNote}` : "Updated offer details",
                },
              });
              toast("Offer details saved!");
              await loadJobs();
              selectJob(job.id);
            } catch (e) { toast(e.message); }
          },
        }),
      ]),
    ]);
    trackCard.appendChild(offerBox);

    trackCard.appendChild(el("div", { class: "grid-2", style: "margin-top:12px;" }, [
      el("div", { class: "field" }, [el("label", { text: "Contact Name" }), contactNameInp]),
      el("div", { class: "field" }, [el("label", { text: "Contact Email" }), contactEmailInp]),
    ]));
    trackCard.appendChild(el("div", { class: "row", style: "margin-top:10px;" }, [
      el("button", {
        type: "button",
        class: "btn btn-primary btn-sm",
        text: job.applied_at ? "Save Application Details" : "Mark as Applied",
        onclick: async () => {
          try {
            await api(`/api/jobs/${job.id}/application`, {
              method: "POST",
              body: { applied_date: appDate.value, expected_salary: appSal.value, mark_applied: !job.applied_at },
            });
            toast("Application details saved");
            selectJob(job.id);
            loadJobs();
          } catch (e) { toast(e.message); }
        },
      }),
      el("span", { class: "spacer" }),
      outreachKindSel,
      el("button", {
        type: "button",
        class: "btn btn-sm",
        onclick: async () => {
          try {
            toast("Writing recruiter email draft…");
            await api(`/api/jobs/${job.id}/outreach`, {
              method: "POST",
              body: {
                kind: outreachKindSel.value,
                contact_name: contactNameInp.value.trim(),
                contact_email: contactEmailInp.value.trim(),
                provider: $("provider").value || "",
                model: $("modelSelect").value || "",
              },
            });
            toast("Email draft saved!");
            selectJob(job.id);
          } catch (e) { toast(`Could not draft email: ${e.message}`); }
        },
      }, [iconEl("mail"), "Draft Recruiter Email"]),
    ]));

    if (job.outreach_md) {
      trackCard.appendChild(el("div", { class: "doc-preview", style: "margin-top:12px;", text: job.outreach_md }));
    }

    trackCard.appendChild(el("div", { class: "row", style: "margin-top:12px;" }, [
      el("div", { style: "flex:1;" }, [noteInput]),
      el("button", {
        type: "button",
        class: "btn btn-sm",
        text: "Add Note",
        onclick: async () => {
          if (!noteInput.value.trim()) return;
          await api(`/api/jobs/${job.id}/note`, { method: "POST", body: { note: noteInput.value.trim() } });
          noteInput.value = "";
          toast("Note added");
          selectJob(job.id);
        },
      }),
    ]));

    if (job.history && job.history.length) {
      trackCard.appendChild(el("ul", { class: "bullet-list", style: "margin-top:10px;" },
        job.history.slice(-6).reverse().map((h) => el("li", { text: `[${(h.at || "").slice(0, 10)}] ${STATUS_LABELS[h.status] || h.status}${h.note ? ` — ${h.note}` : ""}` }))
      ));
    }
    root.appendChild(trackCard);
  }

  async function pollApplyRun(runId, since, jobId, btn, stopBtn, errEl) {
    try {
      const r = await api(`/api/runs/${runId}?since=${since || 0}`);
      const box = $("applyLog");
      const lines = r.log || r.logs || [];
      if (box && lines.length) {
        box.textContent += lines.join("\n") + "\n";
        box.scrollTop = box.scrollHeight;
      }
      const nextSince = Number.isFinite(r.log_total) ? r.log_total : (since + lines.length);
      if (r.status === "queued" || r.status === "running") {
        setTimeout(() => pollApplyRun(runId, nextSince, jobId, btn, stopBtn, errEl), 600);
        return;
      }
      state.activeApplyRunId = null;
      if (btn) btn.disabled = false;
      if (stopBtn) stopBtn.style.display = "none";
      if (r.status === "done" && r.result) {
        toast(r.result.message || "Apply assistant finished.");
        await loadJobs();
        if (state.selectedJobId === jobId) selectJob(jobId);
      } else if (r.status === "cancelled") {
        toast("Apply assistant stopped.");
        await loadJobs();
        if (state.selectedJobId === jobId) selectJob(jobId);
      } else if (r.error) {
        if (errEl) {
          errEl.textContent = r.error;
          errEl.style.display = "block";
        }
        toast(`Apply assistant: ${r.error}`);
      }
    } catch (e) {
      state.activeApplyRunId = null;
      if (btn) btn.disabled = false;
      if (stopBtn) stopBtn.style.display = "none";
      if (errEl) {
        errEl.textContent = `Could not check run status: ${e.message}`;
        errEl.style.display = "block";
      }
      toast(`Status check failed: ${e.message}`);
    }
  }

  async function pollRun(runId, since = 0) {
    state.activeRunId = runId;
    const wrap = $("runLogWrap");
    const box = $("runLog");
    const stopBtn = $("btnStopRun");
    const genBtn = $("btnGenerateJob");
    if (wrap) wrap.style.display = "block";
    if (stopBtn) stopBtn.style.display = "inline-flex";
    if (genBtn) genBtn.disabled = true;
    try {
      const r = await api(`/api/runs/${runId}?since=${since || 0}`);
      const lines = r.log || r.logs || [];
      if (box && lines.length) {
        box.textContent += lines.join("\n") + "\n";
        box.scrollTop = box.scrollHeight;
      }
      const nextSince = Number.isFinite(r.log_total) ? r.log_total : (since + lines.length);
      if (r.status === "queued" || r.status === "running") {
        state.pollTimer = setTimeout(() => pollRun(runId, nextSince), 900);
        return;
      }
      state.activeRunId = null;
      if (stopBtn) stopBtn.style.display = "none";
      if (genBtn) genBtn.disabled = false;
      if (r.status === "done") {
        toast("Documents ready!");
        if (r.result && r.result.job_id) state.selectedJobId = r.result.job_id;
        await loadJobs();
        if (state.selectedJobId) selectJob(state.selectedJobId);
      } else if (r.status === "cancelled") {
        toast("Cancelled.");
      } else if (r.error) {
        toast(`Failed: ${r.error}`);
      }
      refreshHealth();
    } catch (e) {
      state.activeRunId = null;
      if (stopBtn) stopBtn.style.display = "none";
      if (genBtn) genBtn.disabled = false;
      toast(`Status check failed: ${e.message}`);
    }
  }

  /* ─── VIEW 3: SAVED FACTS & STYLE ─────────────────────────────────────── */
  async function loadMemory() {
    try {
      const qs = state.memoryKindFilter ? `?kind=${encodeURIComponent(state.memoryKindFilter)}` : "";
      const data = await api(`/api/memory${qs}`);
      state.memoryItems = data.items || [];
      state.insights = data.insights || {};
      $("badgeMemory").textContent = state.memoryItems.length;
      renderInsights();
      renderMemoryList();
    } catch (e) {
      toast(`Could not load saved notes: ${e.message}`);
    }
  }

  function renderInsights() {
    const ins = state.insights || {};
    $("insightsDecisionCount").textContent = `${ins.total_decisions || 0} decisions`;
    const body = $("insightsBody");
    body.innerHTML = "";
    if (!ins.total_decisions) {
      body.textContent = "As you save or skip jobs in Find Jobs, your preferences will appear here transparently.";
      return;
    }
    body.appendChild(el("div", { class: "row", style: "margin-bottom:10px;" }, [
      el("span", { class: "pill ok", text: `Saved: ${ins.approves}` }),
      el("span", { class: "pill bad", text: `Skipped: ${ins.dismisses}` }),
      ins.remote_approve_rate !== null && ins.remote_approve_rate !== undefined
        ? el("span", { class: "pill accent", text: `Remote share: ${Math.round(ins.remote_approve_rate * 100)}%` })
        : null,
    ]));
    if (ins.liked_signals && ins.liked_signals.length) {
      body.appendChild(el("div", { class: "small", style: "font-weight:600;margin-top:8px;", text: "Topics in jobs you save:" }));
      body.appendChild(el("div", { class: "row", style: "margin-top:5px;gap:6px;" },
        ins.liked_signals.map((s) => el("span", { class: "pill ok", text: `${s.keyword} (+${s.net})` }))
      ));
    }
    if (ins.avoided_signals && ins.avoided_signals.length) {
      body.appendChild(el("div", { class: "small", style: "font-weight:600;margin-top:10px;", text: "Topics in jobs you skip:" }));
      body.appendChild(el("div", { class: "row", style: "margin-top:5px;gap:6px;" },
        ins.avoided_signals.map((s) => el("span", { class: "pill warn", text: `${s.keyword} (${s.net})` }))
      ));
    }
  }

  function renderMemoryList() {
    const list = $("memoryList");
    list.innerHTML = "";
    if (!state.memoryItems.length) {
      list.appendChild(el("div", { class: "empty-state small", text: "No saved facts or style samples yet." }));
      return;
    }
    state.memoryItems.forEach((m) => {
      const kindCls = m.kind === "fact" ? "ok" : (m.kind === "style_sample" ? "accent" : "warn");
      const contentEl = el("div", { class: "muted", style: "margin-top:6px;white-space:pre-wrap;", text: m.content });
      const edBox = el("div", { style: "display:none;margin-top:10px;padding:10px 12px;background:var(--surface-2);border-radius:var(--radius-sm);" });
      const edTopic = el("input", { class: "input", value: m.topic });
      const edContent = el("textarea", { class: "textarea", rows: "3" });
      edContent.value = m.content;
      edBox.appendChild(el("div", { class: "field" }, [el("label", { text: "Short Title" }), edTopic]));
      edBox.appendChild(el("div", { class: "field", style: "margin-top:8px;" }, [el("label", { text: "Details" }), edContent]));
      edBox.appendChild(el("div", { class: "row", style: "margin-top:8px;justify-content:flex-end;" }, [
        el("button", {
          type: "button",
          class: "btn btn-sm",
          text: "Cancel",
          onclick: () => { edBox.style.display = "none"; contentEl.style.display = "block"; },
        }),
        el("button", {
          type: "button",
          class: "btn btn-primary btn-sm",
          text: "Save",
          onclick: async () => {
            try {
              await api(`/api/memory/${m.id}`, {
                method: "POST",
                body: { topic: edTopic.value.trim(), content: edContent.value.trim() },
              });
              toast("Saved!");
              loadMemory();
            } catch (e) { toast(e.message); }
          },
        }),
      ]));

      list.appendChild(el("div", { style: "padding:12px 0;border-bottom:1px solid var(--border);" }, [
        el("div", { class: "row", style: "justify-content:space-between;" }, [
          el("div", { class: "row" }, [
            el("span", { class: `pill ${kindCls}`, text: KIND_LABELS[m.kind] || m.kind }),
            el("strong", { text: m.topic }),
            m.pinned ? el("span", { class: "pill accent" }, [iconEl("pin"), "Pinned"]) : null,
          ]),
          el("div", { class: "row" }, [
            el("button", {
              type: "button",
              class: "btn btn-sm",
              onclick: () => {
                const show = edBox.style.display === "none";
                edBox.style.display = show ? "block" : "none";
                contentEl.style.display = show ? "none" : "block";
              },
            }, [iconEl("edit"), "Edit"]),
            el("button", {
              type: "button",
              class: "btn btn-sm",
              text: m.pinned ? "Unpin" : "Pin",
              onclick: async () => {
                await api(`/api/memory/${m.id}`, { method: "POST", body: { pinned: !m.pinned } });
                loadMemory();
              },
            }),
            el("button", {
              type: "button",
              class: "btn btn-danger btn-sm",
              text: "Delete",
              onclick: async () => {
                await api(`/api/memory/${m.id}`, { method: "DELETE" });
                toast("Removed");
                loadMemory();
              },
            }),
          ]),
        ]),
        contentEl,
        edBox,
      ]));
    });
  }

  /* ─── VIEW 4: SETUP & SETTINGS ────────────────────────────────────────── */
  function setSettingsStep(step) {
    document.querySelectorAll(".step-pill").forEach((b) => b.classList.toggle("active", b.dataset.step === String(step)));
    document.querySelectorAll(".settings-step").forEach((c) => { c.style.display = c.id === `step-${step}` ? "block" : "none"; });
  }

  async function loadConfig() {
    try {
      const cfg = await api("/api/config");
      state.config = cfg;
      $("onboardingBanner").style.display = cfg.onboarded ? "none" : "flex";

      const defaults = (cfg.preferences.discovery && cfg.preferences.discovery.default_sources) || cfg.sources;
      renderSourcesDropdown(cfg.source_meta || [], defaults);
      updateMajorBoardLinks();

      $("cfgCvMarkdown").value = cfg.cv_markdown || "";
      updatePhotoPreview(Boolean(cfg.has_photo));
      if (cfg.cv_summary) {
        const sm = cfg.cv_summary;
        $("cvParseSummary").textContent = `Parsed CV: ${sm.name || "Unnamed"} · ${sm.experiences} roles (${sm.bullets} bullets) · ${sm.skill_groups} skill groups`;
      }

      const p = cfg.preferences || {};
      $("cfgRoles").value = (p.target_roles || []).join("\n");
      $("cfgLocations").value = (p.target_locations || []).join("\n");
      $("cfgMinSalary").value = (p.compensation && p.compensation.minimum_base_salary) || 0;
      $("cfgCurrency").value = (p.compensation && p.compensation.currency) || "USD";
      $("cfgExpField").value = (p.evaluation && p.evaluation.experience_field) || "";
      $("cfgDealbreakers").value = (p.dealbreakers || []).join("\n");
      $("cfgDifferentiators").value = ((p.evaluation && p.evaluation.differentiators) || []).join("\n");
      $("cfgPdfSubtitle").value = (p.pdf && p.pdf.subtitle) || "";
      $("cfgPdfLocation").value = (p.pdf && p.pdf.location) || "";
      $("cfgRegionLabel").value = (p.discovery && p.discovery.region_label) || "";
      $("cfgRemoteRegions").value = ((p.discovery && p.discovery.remote_eligible_regions) || []).join(", ");
      $("cfgAvailability").value = (p.tailoring && p.tailoring.availability) || "";

      const llmCfg = p.llm || {};
      const activeProv = (llmCfg.providers && llmCfg.providers.evaluation) || "llamacpp";
      $("cfgLlmProvider").value = activeProv;
      syncLlmFieldsFromProvider(activeProv, llmCfg);
      refreshSettingsModels(activeProv);

      // Step 4: Auto-Apply Profile & Multi-Country API Keys
      const ap = p.apply || {};
      $("cfgApplyFirst").value = ap.first_name || "";
      $("cfgApplyLast").value = ap.last_name || "";
      $("cfgApplyEmail").value = ap.email || "";
      $("cfgApplyPhone").value = ap.phone || "";
      $("cfgApplyLinkedin").value = ap.linkedin_url || "";
      $("cfgApplyGithub").value = ap.github_url || "";
      $("cfgApplyAuth").value = ap.work_authorization || "";
      if ($("cfgApplyPhoto")) $("cfgApplyPhoto").value = ap.photo_path || "";
      $("cfgApplySponsor").value = ap.requires_sponsorship === true ? "true" : (ap.requires_sponsorship === false ? "false" : "");
      $("cfgApplyMode").value = ap.default_mode || "guided";

      const sopts = (p.discovery && p.discovery.source_options) || {};
      const adz = sopts.adzuna || {};
      $("cfgAdzunaId").value = adz.app_id || "";
      $("cfgAdzunaKey").value = adz.app_key || "";
      $("cfgAdzunaCountries").value = Array.isArray(adz.countries) ? adz.countries.join(", ") : (adz.country || "");
      $("cfgJoobleKey").value = (sopts.jooble && sopts.jooble.api_key) || "";
    } catch (e) {
      toast(`Could not load settings: ${e.message}`);
    }
  }

  async function loadClipper() {
    try {
      const data = await api("/api/clipper");
      state.clipperCode = data.bookmarklet || "";
      if ($("clipperDragBar")) $("clipperDragBar").href = state.clipperCode;
      if ($("clipperDragSettings")) $("clipperDragSettings").href = state.clipperCode;
    } catch { /* ignore */ }
  }

  function renderCloudOauthPanel(prov) {
    const panel = $("cloudOauthPanel");
    if (!panel) return;
    const isCloud = prov === "openrouter" || prov === "vertex";
    panel.style.display = isCloud ? "block" : "none";
    if (!isCloud) return;
    const oauth = (state.config && state.config.oauth && state.config.oauth[prov]) || {};
    const gFields = $("googleOauthClientFields");
    if (gFields) gFields.style.display = prov === "vertex" ? "grid" : "none";

    if (prov === "openrouter") {
      $("oauthTitle").textContent = "OpenRouter 1-Click OAuth";
      $("oauthStatusText").textContent = oauth.connected
        ? `Connected via ${oauth.method === "oauth" ? "OpenRouter OAuth" : oauth.method}`
        : "Not connected — sign in with 1 click or paste an API key below";
      $("btnOauthConnect").textContent = oauth.connected ? "Reconnect OpenRouter" : "Sign in with OpenRouter";
      $("btnOauthDisconnect").style.display = oauth.method === "oauth" ? "inline-flex" : "none";
    } else {
      $("oauthTitle").textContent = "Google Cloud Vertex AI Sign-In";
      if (oauth.connected && oauth.method === "oauth") {
        $("oauthStatusText").textContent = `Connected via Google OAuth${oauth.project_id ? ` (project: ${oauth.project_id})` : ""}`;
      } else if (oauth.connected && oauth.method === "adc") {
        $("oauthStatusText").textContent = `Connected via gcloud ADC${oauth.project_id ? ` (project: ${oauth.project_id})` : ""}`;
      } else {
        $("oauthStatusText").textContent = "Not signed in — use Sign in with Google (Desktop OAuth) or `gcloud auth application-default login`";
      }
      $("btnOauthConnect").textContent = oauth.connected ? "Reconnect Google" : "Sign in with Google";
      $("btnOauthDisconnect").style.display = oauth.method === "oauth" ? "inline-flex" : "none";
    }
  }

  function syncLlmFieldsFromProvider(prov, llmCfg) {
    const block = (llmCfg && llmCfg[prov]) || {};
    $("cfgLlmModel").value = block.model || (block.models && Object.values(block.models)[0]) || "";
    if (prov === "vertex") {
      if ($("cfgLlmUrlLabel")) $("cfgLlmUrlLabel").textContent = "Vertex Region / Location";
      if ($("cfgLlmKeyLabel")) $("cfgLlmKeyLabel").textContent = "Google Cloud Project ID";
      $("cfgLlmUrl").value = block.location || "global";
      $("cfgLlmKey").value = block.project_id || "";
      if ($("cfgGoogleClientId")) $("cfgGoogleClientId").value = block.oauth_client_id || "";
      if ($("cfgGoogleClientSecret")) $("cfgGoogleClientSecret").value = block.oauth_client_secret || "";
    } else if (prov === "openrouter") {
      if ($("cfgLlmUrlLabel")) $("cfgLlmUrlLabel").textContent = "OpenRouter API Base URL";
      if ($("cfgLlmKeyLabel")) $("cfgLlmKeyLabel").textContent = "Manual API Key (optional if signed in via OAuth)";
      $("cfgLlmUrl").value = block.base_url || "https://openrouter.ai/api/v1";
      $("cfgLlmKey").value = block.api_key || "";
    } else {
      if ($("cfgLlmUrlLabel")) $("cfgLlmUrlLabel").textContent = "Local Server URL";
      if ($("cfgLlmKeyLabel")) $("cfgLlmKeyLabel").textContent = "Local Server API Key";
      $("cfgLlmUrl").value = block.base_url || "http://127.0.0.1:8080/v1";
      $("cfgLlmKey").value = block.api_key || (prov === "strata" ? "strata" : "llama");
    }
    renderCloudOauthPanel(prov);
  }

  function updatePhotoPreview(hasPhoto) {
    const img = $("cvPhotoPreview");
    const status = $("cvPhotoStatus");
    const rmBtn = $("btnRemovePhoto");
    if (!img || !status) return;
    if (hasPhoto) {
      img.src = `/api/config/photo?t=${encodeURIComponent(TOKEN)}&v=${Date.now()}`;
      img.style.display = "block";
      status.textContent = "Profile photo ready — automatically embedded in your tailored Resume PDF.";
      if (rmBtn) rmBtn.style.display = "inline-flex";
    } else {
      img.removeAttribute("src");
      img.style.display = "none";
      status.textContent = "No photo uploaded — resume PDF renders without a photo.";
      if (rmBtn) rmBtn.style.display = "none";
    }
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  }

  function linesOf(val) {
    return String(val || "").split("\n").map((s) => s.trim()).filter(Boolean);
  }

  /* ─── Event Wiring ────────────────────────────────────────────────────── */
  function bindEvents() {
    document.querySelectorAll(".nav-item").forEach((b) =>
      b.addEventListener("click", () => switchView(b.dataset.view))
    );
    $("btnStartOnboarding").addEventListener("click", () => {
      switchView("settings");
      setSettingsStep(1);
    });
    $("btnQuickImport").addEventListener("click", () => {
      switchView("pipeline");
      $("importPanel").style.display = "block";
      $("impText").focus();
    });
    $("btnCloseImport").addEventListener("click", () => { $("importPanel").style.display = "none"; });

    $("btnImportRun").addEventListener("click", async () => {
      try {
        const res = await api("/api/runs", {
          method: "POST",
          body: {
            url: $("impUrl").value.trim(),
            title: $("impTitle").value.trim(),
            company: $("impCompany").value.trim(),
            location: $("impLocation").value.trim(),
            text: $("impText").value,
            make_resume: $("impResume").checked,
            make_letter: $("impLetter").checked,
            provider: $("provider").value || "",
            model: $("modelSelect").value || "",
          },
        });
        $("importPanel").style.display = "none";
        $("impText").value = "";
        $("impUrl").value = "";
        toast("Job added — scoring & tailoring…");
        pollRun(res.run_id);
      } catch (e) {
        toast(e.message);
      }
    });

    // Sources dropdown toggle & presets
    $("btnSourcesDropdown").addEventListener("click", (ev) => {
      ev.stopPropagation();
      const dd = $("sourcesDropdown");
      const open = dd.classList.toggle("open");
      $("btnSourcesDropdown").setAttribute("aria-expanded", String(open));
    });
    $("sourcesDropdownPanel").addEventListener("click", (ev) => ev.stopPropagation());
    document.addEventListener("click", () => {
      $("sourcesDropdown").classList.remove("open");
      $("btnSourcesDropdown").setAttribute("aria-expanded", "false");
    });

    $("btnSrcGlobal").addEventListener("click", () => {
      const globalIds = new Set(["himalayas", "jobicy", "weworkremotely", "themuse", "remotive", "remoteok", "ats_boards"]);
      state.selectedSources = globalIds;
      document.querySelectorAll(".src-chk").forEach((c) => { c.checked = globalIds.has(c.value); });
      updateSourcesSummary();
    });
    $("btnSrcAll").addEventListener("click", () => {
      document.querySelectorAll(".src-chk").forEach((c) => { c.checked = true; state.selectedSources.add(c.value); });
      updateSourcesSummary();
    });
    $("btnSrcNone").addEventListener("click", () => {
      state.selectedSources.clear();
      document.querySelectorAll(".src-chk").forEach((c) => { c.checked = false; });
      updateSourcesSummary();
    });

    // Discover controls
    $("searchQuery").addEventListener("input", updateMajorBoardLinks);
    $("searchLocation").addEventListener("input", updateMajorBoardLinks);
    $("btnSearchBoards").addEventListener("click", runBoardSearch);
    $("btnStopSearch").addEventListener("click", async () => {
      if (state.activeSearchRunId) {
        await api(`/api/runs/${state.activeSearchRunId}/cancel`, { method: "POST" });
        toast("Stopping search…");
      }
    });
    $("inboxFilter").addEventListener("input", () => loadInbox());
    $("btnToggleDismissed").addEventListener("click", () => {
      state.showingDismissed = !state.showingDismissed;
      $("btnToggleDismissed").classList.toggle("btn-primary", state.showingDismissed);
      loadInbox();
    });

    // Saved Jobs filters
    $("jobSearch").addEventListener("input", () => loadJobs());
    $("stageFilters").querySelectorAll(".chip").forEach((c) => {
      c.addEventListener("click", () => {
        $("stageFilters").querySelectorAll(".chip").forEach((x) => x.classList.remove("active"));
        c.classList.add("active");
        state.stageFilter = c.dataset.stage;
        loadJobs();
      });
    });
    $("btnBulkDelete").addEventListener("click", async () => {
      const ids = [...state.checkedJobIds];
      if (!ids.length || !confirm(`Delete ${ids.length} selected job(s)?`)) return;
      try {
        await api("/api/jobs/delete", { method: "POST", body: { ids } });
        state.checkedJobIds.clear();
        toast(`Deleted ${ids.length} job(s)`);
        loadJobs();
      } catch (e) { toast(e.message); }
    });

    // Saved Facts & Style controls
    $("memKindFilters").querySelectorAll(".chip").forEach((c) => {
      c.addEventListener("click", () => {
        $("memKindFilters").querySelectorAll(".chip").forEach((x) => x.classList.remove("active"));
        c.classList.add("active");
        state.memoryKindFilter = c.dataset.kind;
        loadMemory();
      });
    });
    $("btnAddMemory").addEventListener("click", async () => {
      try {
        await api("/api/memory", {
          method: "POST",
          body: {
            kind: $("memKind").value,
            topic: $("memTopic").value.trim(),
            content: $("memContent").value.trim(),
            pinned: $("memPinned").checked,
          },
        });
        $("memTopic").value = "";
        $("memContent").value = "";
        $("memPinned").checked = false;
        toast("Saved!");
        loadMemory();
      } catch (e) { toast(e.message); }
    });

    // Settings & Onboarding
    document.querySelectorAll(".step-pill").forEach((b) =>
      b.addEventListener("click", () => setSettingsStep(b.dataset.step))
    );
    document.querySelectorAll("[data-next-step]").forEach((b) =>
      b.addEventListener("click", () => setSettingsStep(b.dataset.nextStep))
    );

    $("fileUploadCv").addEventListener("change", async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      $("cvParseSummary").textContent = `Reading ${file.name} and structuring with AI…`;
      try {
        const b64 = await fileToBase64(file);
        const res = await api("/api/config/upload-cv", {
          method: "POST",
          body: {
            filename: file.name,
            content_base64: b64,
            provider: $("provider").value || "",
            model: $("modelSelect").value || "",
            use_llm: true,
          },
        });
        $("cfgCvMarkdown").value = res.markdown;
        const sm = res.summary;
        if (res.method === "llm") {
          $("cvParseSummary").textContent = `Formatted with AI: ${sm.name || "Unnamed"} · ${sm.experiences} roles (${sm.bullets} bullets) · ${sm.skill_groups} skill groups — review and click Save CV.`;
          toast("CV structured with AI! Review and click Save CV.");
        } else if (res.method === "already_structured") {
          $("cvParseSummary").textContent = `Loaded structured CV: ${sm.name || "Unnamed"} · ${sm.experiences} roles (${sm.bullets} bullets) · ${sm.skill_groups} skill groups — review and click Save CV.`;
          toast("Structured CV loaded — review and click Save CV.");
        } else {
          $("cvParseSummary").textContent = `Extracted raw text from ${file.name} (AI not connected: ${res.llm_error || "configure Step 3"}). Connect an AI provider/model, then click Format CV with AI.`;
          toast("Extracted raw PDF text — select an AI model and click Format CV with AI.");
        }
      } catch (e) {
        $("cvParseSummary").textContent = "";
        toast(`CV upload failed: ${e.message}`);
      } finally {
        ev.target.value = "";
      }
    });

    $("btnFormatCvAi").addEventListener("click", async () => {
      const raw = ($("cfgCvMarkdown").value || "").trim();
      if (raw.length < 40) { toast("Paste your resume text or upload a file first."); return; }
      const btn = $("btnFormatCvAi");
      btn.disabled = true;
      $("cvParseSummary").textContent = "Formatting CV with AI…";
      try {
        const res = await api("/api/config/format-cv", {
          method: "POST",
          body: {
            text: raw,
            provider: $("provider").value || "",
            model: $("modelSelect").value || "",
          },
        });
        $("cfgCvMarkdown").value = res.markdown;
        const sm = res.summary;
        if (res.method === "llm") {
          $("cvParseSummary").textContent = `Formatted with AI: ${sm.name || "Unnamed"} · ${sm.experiences} roles (${sm.bullets} bullets) · ${sm.skill_groups} skill groups — review and click Save CV.`;
          toast("CV formatted with AI! Review and click Save CV.");
        } else {
          $("cvParseSummary").textContent = `AI formatting failed: ${res.llm_error || "no AI provider connected"}. Pick a working provider & model in the Top Bar or Step 3, then click Format CV with AI again.`;
          toast(`AI formatting failed: ${res.llm_error || "check Step 3 AI settings"}`);
        }
      } catch (e) {
        $("cvParseSummary").textContent = "";
        toast(`Format failed: ${e.message}`);
      } finally {
        btn.disabled = false;
      }
    });

    $("fileUploadLetter").addEventListener("change", async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      try {
        const b64 = await fileToBase64(file);
        const res = await api("/api/config/upload-letter", {
          method: "POST",
          body: { filename: file.name, content_base64: b64, save_to_memory: true },
        });
        $("letterUploadNote").textContent = `Saved style sample from ${file.name} (${res.word_count} words). Used for writing style only — never factual claims.`;
        toast("Writing style sample saved!");
        loadMemory();
      } catch (e) { toast(`Upload failed: ${e.message}`); }
    });

    $("btnSaveCv").addEventListener("click", async () => {
      const btn = $("btnSaveCv");
      btn.disabled = true;
      try {
        const res = await api("/api/config/cv", {
          method: "POST",
          body: {
            markdown: $("cfgCvMarkdown").value,
            provider: $("provider").value || "",
            model: $("modelSelect").value || "",
          },
        });
        if (res.markdown) $("cfgCvMarkdown").value = res.markdown;
        if (res.summary) {
          const sm = res.summary;
          $("cvParseSummary").textContent = `Saved CV: ${sm.name || "Unnamed"} · ${sm.experiences} roles (${sm.bullets} bullets) · ${sm.skill_groups} skill groups`;
        }
        $("onboardingBanner").style.display = res.onboarded ? "none" : "flex";
        toast(res.method === "llm" ? "CV formatted with AI and saved!" : "CV saved!");
      } catch (e) { toast(e.message); }
      finally { btn.disabled = false; }
    });

    $("fileUploadPhoto").addEventListener("change", async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      try {
        const b64 = await fileToBase64(file);
        const res = await api("/api/config/upload-photo", {
          method: "POST",
          body: { filename: file.name, content_base64: b64 },
        });
        updatePhotoPreview(Boolean(res.has_photo));
        if ($("cfgApplyPhoto") && res.photo_path) $("cfgApplyPhoto").value = res.photo_path;
        toast("CV profile photo saved!");
      } catch (e) {
        toast(`Photo upload failed: ${e.message}`);
      } finally {
        ev.target.value = "";
      }
    });

    $("btnRemovePhoto").addEventListener("click", async () => {
      try {
        await api("/api/config/photo", { method: "DELETE" });
        updatePhotoPreview(false);
        if ($("cfgApplyPhoto")) $("cfgApplyPhoto").value = "";
        toast("CV profile photo removed.");
      } catch (e) {
        toast(e.message);
      }
    });

    $("btnSavePrefs").addEventListener("click", async () => {
      try {
        const base = structuredClone((state.config && state.config.preferences) || {});
        base.target_roles = linesOf($("cfgRoles").value);
        base.target_locations = linesOf($("cfgLocations").value);
        base.compensation = {
          ...(base.compensation || {}),
          minimum_base_salary: parseInt($("cfgMinSalary").value, 10) || 0,
          currency: $("cfgCurrency").value.trim() || "USD",
        };
        base.dealbreakers = linesOf($("cfgDealbreakers").value);
        base.evaluation = {
          ...(base.evaluation || {}),
          experience_field: $("cfgExpField").value.trim(),
          differentiators: linesOf($("cfgDifferentiators").value),
        };
        base.pdf = {
          ...(base.pdf || {}),
          subtitle: $("cfgPdfSubtitle").value.trim(),
          location: $("cfgPdfLocation").value.trim(),
        };
        base.discovery = {
          ...(base.discovery || {}),
          region_label: $("cfgRegionLabel").value.trim() || "target region",
          remote_eligible_regions: $("cfgRemoteRegions").value.split(",").map((s) => s.trim()).filter(Boolean),
        };
        base.tailoring = {
          ...(base.tailoring || {}),
          availability: $("cfgAvailability").value.trim(),
        };
        const res = await api("/api/config/preferences", {
          method: "POST",
          body: {
            ...base,
            _provider: $("provider").value || "",
            _model: $("modelSelect").value || "",
            _normalize: true,
          },
        });
        state.config.preferences = res.preferences;
        $("cfgRoles").value = (res.preferences.target_roles || []).join("\n");
        $("cfgLocations").value = (res.preferences.target_locations || []).join("\n");
        $("cfgCurrency").value = (res.preferences.compensation && res.preferences.compensation.currency) || "USD";
        $("cfgRegionLabel").value = (res.preferences.discovery && res.preferences.discovery.region_label) || "";
        $("cfgRemoteRegions").value = ((res.preferences.discovery && res.preferences.discovery.remote_eligible_regions) || []).join(", ");
        $("onboardingBanner").style.display = res.onboarded ? "none" : "flex";
        toast(res.normalized_with_llm ? "Preferences cleaned with AI & saved!" : "Preferences saved!");
      } catch (e) { toast(e.message); }
    });

    $("provider").addEventListener("change", () => {
      localStorage.setItem("htj_provider", $("provider").value);
      localStorage.removeItem("htj_model");
      refreshTopbarModels(false);
    });
    $("modelSelect").addEventListener("change", () => {
      localStorage.setItem("htj_model", $("modelSelect").value);
    });

    $("cfgLlmProvider").addEventListener("change", () => {
      const prov = $("cfgLlmProvider").value;
      syncLlmFieldsFromProvider(prov, state.config && state.config.preferences.llm);
      refreshSettingsModels(prov);
    });
    $("cfgLlmModelSelect").addEventListener("change", () => {
      if ($("cfgLlmModelSelect").value) $("cfgLlmModel").value = $("cfgLlmModelSelect").value;
    });
    $("btnRefreshModels").addEventListener("click", () => {
      refreshSettingsModels($("cfgLlmProvider").value);
      refreshTopbarModels(true);
      toast("Refreshed available models");
    });

    $("btnOauthConnect").addEventListener("click", async () => {
      const prov = $("cfgLlmProvider").value;
      try {
        if (prov === "vertex") {
          // Persist OAuth client ID/secret first if edited
          const cid = ($("cfgGoogleClientId") && $("cfgGoogleClientId").value.trim()) || "";
          const csec = ($("cfgGoogleClientSecret") && $("cfgGoogleClientSecret").value.trim()) || "";
          if (cid && state.config && state.config.preferences) {
            const base = structuredClone(state.config.preferences);
            base.llm = base.llm || {};
            base.llm.vertex = { ...(base.llm.vertex || {}), oauth_client_id: cid, oauth_client_secret: csec, project_id: $("cfgLlmKey").value.trim() };
            const saved = await api("/api/config/preferences", { method: "POST", body: base });
            state.config.preferences = saved.preferences;
          }
          const res = await api("/api/oauth/google/start", { method: "POST", body: {} });
          window.location.href = res.auth_url;
        } else if (prov === "openrouter") {
          const res = await api("/api/oauth/openrouter/start", { method: "POST", body: {} });
          window.location.href = res.auth_url;
        }
      } catch (e) {
        toast(e.message);
      }
    });

    $("btnOauthDisconnect").addEventListener("click", async () => {
      const prov = $("cfgLlmProvider").value;
      try {
        const res = await api("/api/oauth/disconnect", { method: "POST", body: { provider: prov } });
        if (state.config) state.config.oauth = res.oauth;
        renderCloudOauthPanel(prov);
        refreshSettingsModels(prov);
        refreshTopbarModels(false);
        toast("Disconnected.");
      } catch (e) {
        toast(e.message);
      }
    });

    $("btnTestLlm").addEventListener("click", async () => {
      const prov = $("cfgLlmProvider").value;
      const cfg = prov === "vertex"
        ? { project_id: $("cfgLlmKey").value.trim(), location: $("cfgLlmUrl").value.trim() || "global", model: $("cfgLlmModel").value.trim() }
        : { base_url: $("cfgLlmUrl").value.trim(), api_key: $("cfgLlmKey").value.trim(), model: $("cfgLlmModel").value.trim() };
      $("llmTestResult").textContent = "Testing connection…";
      try {
        const res = await api("/api/config/test-llm", { method: "POST", body: { provider: prov, config: cfg } });
        $("llmTestResult").innerHTML = `<span class="pill ${res.ok ? "ok" : "bad"}">${res.ok ? "Connected" : "Failed"}</span> ${res.message}`;
      } catch (e) {
        $("llmTestResult").textContent = e.message;
      }
    });

    $("btnSaveLlm").addEventListener("click", async () => {
      try {
        const base = structuredClone((state.config && state.config.preferences) || {});
        const prov = $("cfgLlmProvider").value;
        base.llm = base.llm || {};
        base.llm.providers = { evaluation: prov, analysis: prov, tailoring: prov, outreach: prov };
        if (prov === "vertex") {
          base.llm.vertex = {
            ...(base.llm.vertex || {}),
            project_id: $("cfgLlmKey").value.trim(),
            location: $("cfgLlmUrl").value.trim() || "global",
            model: $("cfgLlmModel").value.trim(),
            oauth_client_id: ($("cfgGoogleClientId") && $("cfgGoogleClientId").value.trim()) || "",
            oauth_client_secret: ($("cfgGoogleClientSecret") && $("cfgGoogleClientSecret").value.trim()) || "",
          };
        } else {
          base.llm[prov] = {
            ...(base.llm[prov] || {}),
            base_url: $("cfgLlmUrl").value.trim(),
            api_key: $("cfgLlmKey").value.trim(),
            model: $("cfgLlmModel").value.trim(),
          };
        }
        const res = await api("/api/config/preferences", { method: "POST", body: base });
        state.config.preferences = res.preferences;
        toast("AI settings saved!");
        refreshHealth();
        refreshTopbarModels(false);
      } catch (e) { toast(e.message); }
    });

    $("btnSaveApplyApi").addEventListener("click", async () => {
      try {
        const base = structuredClone((state.config && state.config.preferences) || {});
        const sponVal = $("cfgApplySponsor").value;
        base.apply = {
          ...(base.apply || {}),
          enabled: true,
          first_name: $("cfgApplyFirst").value.trim(),
          last_name: $("cfgApplyLast").value.trim(),
          email: $("cfgApplyEmail").value.trim(),
          phone: $("cfgApplyPhone").value.trim(),
          linkedin_url: $("cfgApplyLinkedin").value.trim(),
          github_url: $("cfgApplyGithub").value.trim(),
          work_authorization: $("cfgApplyAuth").value.trim(),
          photo_path: $("cfgApplyPhoto") ? $("cfgApplyPhoto").value.trim() : "",
          requires_sponsorship: sponVal === "true" ? true : (sponVal === "false" ? false : null),
          default_mode: $("cfgApplyMode").value || "guided",
        };
        base.discovery = base.discovery || {};
        base.discovery.source_options = base.discovery.source_options || {};
        const adzCountries = $("cfgAdzunaCountries").value.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
        base.discovery.source_options.adzuna = {
          ...(base.discovery.source_options.adzuna || {}),
          app_id: $("cfgAdzunaId").value.trim(),
          app_key: $("cfgAdzunaKey").value.trim(),
          ...(adzCountries.length ? { countries: adzCountries } : {}),
        };
        base.discovery.source_options.jooble = {
          ...(base.discovery.source_options.jooble || {}),
          api_key: $("cfgJoobleKey").value.trim(),
        };
        const res = await api("/api/config/preferences", { method: "POST", body: base });
        state.config.preferences = res.preferences;
        toast("Auto-Apply & API settings saved!");
      } catch (e) { toast(e.message); }
    });

    $("btnCopyClipper").addEventListener("click", async () => {
      if (!state.clipperCode) return;
      try {
        await navigator.clipboard.writeText(state.clipperCode);
        toast("Bookmarklet code copied! Create a browser bookmark and paste this as its URL.");
      } catch {
        toast("Drag the 'Send to Hunt the Job' button directly onto your bookmarks bar.");
      }
    });

    $("btnRotateClipper").addEventListener("click", async () => {
      if (!confirm("Regenerate your clipper secret link? Existing dragged bookmarklets will need to be re-dragged.")) return;
      try {
        const res = await api("/api/clipper/rotate", { method: "POST", body: {} });
        state.clipperCode = res.bookmarklet || "";
        if ($("clipperDragBar")) $("clipperDragBar").href = state.clipperCode;
        if ($("clipperDragSettings")) $("clipperDragSettings").href = state.clipperCode;
        toast("Clipper secret rotated — drag the updated button to your bookmarks bar.");
      } catch (e) { toast(e.message); }
    });

    [$("clipperDragBar"), $("clipperDragSettings")].forEach((elLink) => {
      if (!elLink) return;
      elLink.addEventListener("click", (ev) => {
        ev.preventDefault();
        toast("Drag this button to your browser bookmarks bar — then click it on any LinkedIn, Indeed, Glassdoor, or company career page!");
      });
    });

    // Global keyboard shortcuts
    document.addEventListener("keydown", (ev) => {
      const tag = (ev.target && ev.target.tagName) || "";
      if (["INPUT", "TEXTAREA", "SELECT"].includes(tag) || ev.metaKey || ev.ctrlKey || ev.altKey) return;
      const k = ev.key.toLowerCase();
      if (k === "t") {
        const cur = document.documentElement.getAttribute("data-theme");
        applyTheme(cur === "dark" ? "light" : "dark");
        return;
      }
      if (state.view === "discover" && !state.showingDismissed && state.inbox.length) {
        const cur = state.inbox[state.inboxIndex];
        if (!cur) return;
        if (k === "j") { state.inboxIndex = Math.min(state.inbox.length - 1, state.inboxIndex + 1); renderInbox(); }
        else if (k === "k") { state.inboxIndex = Math.max(0, state.inboxIndex - 1); renderInbox(); }
        else if (k === "a" || k === "l") { approveInboxJob(cur.id, false); }
        else if (k === "x" || k === "d") { dismissInboxJob(cur.id); }
      }
    });
  }

  /* ─── Boot ────────────────────────────────────────────────────────────── */
  async function boot() {
    initTheme();
    bindEvents();
    const savedProv = localStorage.getItem("htj_provider");
    if (savedProv !== null && [...$("provider").options].some((o) => o.value === savedProv)) {
      $("provider").value = savedProv;
    }
    await Promise.all([loadConfig(), loadClipper(), loadInbox(), loadMemory(), refreshHealth(), refreshTopbarModels(true)]);
    const params = new URLSearchParams(window.location.search);
    const clippedJob = parseInt(params.get("job") || "", 10);
    const oauthProv = params.get("oauth");
    if (Number.isFinite(clippedJob) && clippedJob > 0) {
      state.selectedJobId = clippedJob;
      switchView("pipeline");
      toast("Job clipped and added to Saved Jobs!");
      history.replaceState({}, "", "/");
    } else if (oauthProv) {
      switchView("settings");
      setSettingsStep(3);
      if ([...$("cfgLlmProvider").options].some((o) => o.value === oauthProv)) {
        $("cfgLlmProvider").value = oauthProv;
        syncLlmFieldsFromProvider(oauthProv, state.config && state.config.preferences.llm);
        refreshSettingsModels(oauthProv);
      }
      toast(`Connected to ${oauthProv === "openrouter" ? "OpenRouter" : "Google Cloud Vertex AI"}!`);
      history.replaceState({}, "", "/");
    } else if (state.config && !state.config.onboarded) {
      switchView("settings");
    }
  }

  boot();
})();
