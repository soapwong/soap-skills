(function () {
  "use strict";

  var dom = {};
  var state = {
    session: null,
    page: null,
    pageCache: {},
    pageIndex: 0,
    filter: "all",
    workspace: "pages",
    inspectorTab: "visual",
    mode: "select",
    zoom: 100,
    selected: null,
    selectedRegion: null,
    drafts: {},
    localManuals: [],
    drag: null,
    dragFrameId: 0,
    busy: false,
    requestId: 0
  };

  var STATUS_LABELS = {
    pending: "待处理",
    accepted: "已接受",
    ignored: "已忽略",
    empty: "无候选",
    pass: "通过",
    review: "需复核"
  };

  var KIND_LABELS = {
    figure: "插图",
    table: "表格",
    article: "章节",
    contents: "目录",
    page_offset: "页码偏移",
    header_pattern: "页眉规则",
    footer_pattern: "页脚规则",
    blank_page: "空白页",
    non_content_page: "非正文页"
  };

  function qs(selector, root) {
    return (root || document).querySelector(selector);
  }

  function qsa(selector, root) {
    return Array.from((root || document).querySelectorAll(selector));
  }

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function clone(value) {
    if (value === undefined) {
      return undefined;
    }
    return JSON.parse(JSON.stringify(value));
  }

  function valueText(value) {
    return value === undefined || value === null ? "" : String(value);
  }

  function escapeHtml(value) {
    return valueText(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function escapeAttr(value) {
    return escapeHtml(value);
  }

  function icon(name) {
    return '<i data-icon="' + escapeAttr(name) + '" aria-hidden="true"></i>';
  }

  function renderIcons(root) {
    if (window.ReviewIcons && typeof window.ReviewIcons.replace === "function") {
      window.ReviewIcons.replace(root || document);
    }
  }

  function kindLabel(value) {
    return KIND_LABELS[value] || valueText(value) || "未分类";
  }

  function statusLabel(value) {
    return STATUS_LABELS[value] || valueText(value) || "待处理";
  }

  function statusClass(value) {
    if (value === "accepted" || value === "configured" || value === "confirmed" || value === "done") {
      return "accepted";
    }
    if (value === "ignored") {
      return "ignored";
    }
    return "pending";
  }

  function numberValue(value, fallback) {
    var parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function integerValue(value, fallback) {
    var parsed = Number(value);
    return Number.isInteger(parsed) ? parsed : fallback;
  }

  function finiteNumber(value) {
    var parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : NaN;
  }

  function validBox(box) {
    return Array.isArray(box) && box.length === 4 && box.every(function (item) {
      return Number.isFinite(Number(item));
    }) && Number(box[2]) > Number(box[0]) && Number(box[3]) > Number(box[1]);
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function clampBox(box, width, height) {
    if (!Array.isArray(box) || box.length !== 4) {
      return null;
    }
    var values = box.map(Number);
    if (!values.every(Number.isFinite)) {
      return null;
    }
    var left = clamp(Math.min(values[0], values[2]), 0, width);
    var right = clamp(Math.max(values[0], values[2]), 0, width);
    var top = clamp(Math.min(values[1], values[3]), 0, height);
    var bottom = clamp(Math.max(values[1], values[3]), 0, height);
    return [left, top, right, bottom];
  }

  function formatBox(box) {
    if (!Array.isArray(box)) {
      return "未设置";
    }
    return box.map(function (value) {
      return Number.isFinite(Number(value)) ? Number(value).toFixed(1).replace(/\.0$/, "") : "?";
    }).join(" × ");
  }

  function uniqueStrings(values) {
    var seen = {};
    var result = [];
    (Array.isArray(values) ? values : []).forEach(function (value) {
      var text = valueText(value).trim();
      if (text && !seen[text]) {
        seen[text] = true;
        result.push(text);
      }
    });
    return result;
  }

  function linesFromText(value) {
    return uniqueStrings(valueText(value).split(/\r?\n/));
  }

  function textFromLines(values) {
    return (Array.isArray(values) ? values : []).map(valueText).join("\n");
  }

  function safeJson(value) {
    var output;
    try {
      output = JSON.stringify(value, null, 2);
    } catch (error) {
      output = "无法显示数据";
    }
    return escapeHtml(output || "");
  }

  function slugId(value) {
    var result = valueText(value).toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "");
    return result || "visual";
  }

  function idIsValid(value) {
    return /^[a-z0-9][a-z0-9-]*$/.test(valueText(value));
  }

  function pageNumber() {
    return state.page && state.page.page ? state.page.page.number : null;
  }

  function pageSize() {
    var page = state.page && state.page.page ? state.page.page : {};
    return {
      width: numberValue(page.width, 1),
      height: numberValue(page.height, 1)
    };
  }

  function currentPageSummary() {
    if (!state.session || !Array.isArray(state.session.pages)) {
      return null;
    }
    return state.session.pages[state.pageIndex] || null;
  }

  function currentPageDecision() {
    var decisions = state.page && isObject(state.page.decisions) ? state.page.decisions : {};
    var pages = isObject(decisions.pages) ? decisions.pages : {};
    var decision = pages[String(pageNumber())];
    return isObject(decision) && isObject(decision.value) ? decision : null;
  }

  function currentSnapshot() {
    var decision = currentPageDecision();
    return decision ? clone(decision.value) : {};
  }

  function setText(element, value) {
    if (element) {
      element.textContent = valueText(value);
    }
  }

  function setStatus(message) {
    setText(dom.globalStatus, message || "");
  }

  function setError(message) {
    setText(dom.globalError, message || "");
  }

  function setFormError(message) {
    var element = qs("[data-form-error]", dom.inspectorContent) || dom.exportError;
    if (element) {
      element.textContent = message || "";
    }
  }

  function clearErrors() {
    setError("");
    setFormError("");
    if (dom.exportError) {
      dom.exportError.textContent = "";
    }
  }

  function apiError(payload, status) {
    if (payload && payload.error && payload.error.message) {
      return payload.error.message;
    }
    return "请求失败（" + status + "）";
  }

  async function request(path, options) {
    var init = Object.assign({}, options || {});
    var headers = Object.assign({ Accept: "application/json" }, init.headers || {});
    if (init.body !== undefined && init.body !== null && typeof init.body !== "string") {
      init.body = JSON.stringify(init.body);
      headers["Content-Type"] = "application/json";
    }
    init.headers = headers;
    var response;
    var payload;
    try {
      response = path === "/api/session" ? await fetch("/api/session", init) : await fetch(path, init);
      payload = await response.json();
    } catch (error) {
      throw new Error("无法连接本地复核服务");
    }
    if (!response.ok) {
      throw new Error(apiError(payload, response.status));
    }
    return payload;
  }

  async function loadSession(options) {
    var settings = options || {};
    var session = await request("/api/session", { method: "GET" });
    if (!session || !Array.isArray(session.pages)) {
      throw new Error("复核服务返回了无效的页面列表");
    }
    state.session = session;
    if (settings.keepPage && state.page && state.page.page) {
      var current = session.pages.findIndex(function (item) {
        return item.number === state.page.page.number;
      });
      state.pageIndex = current >= 0 ? current : 0;
    } else {
      state.pageIndex = clamp(integerValue(state.pageIndex, 0), 0, Math.max(0, session.pages.length - 1));
    }
    setText(dom.sessionTitle, session.title || "扫描书复核工作台");
    setText(dom.pageTotal, session.totals && session.totals.pages);
    setText(dom.pendingTotal, session.totals && session.totals.pending);
    dom.undoButton.setAttribute("data-fixed-disabled", session.can_undo ? "false" : "true");
    dom.undoButton.disabled = !session.can_undo;
    renderQueue();
    renderWorkspaceTabs();
    return session;
  }

  async function loadPage(number) {
    var requestId = ++state.requestId;
    setStatus("正在加载第 " + number + " 页");
    var page = await request("/api/pages/" + encodeURIComponent(number), { method: "GET" });
    if (requestId !== state.requestId) {
      return;
    }
    if (!page || !page.page) {
      throw new Error("复核服务返回了无效的页面数据");
    }
    state.page = page;
    state.pageCache[number] = page;
    state.drafts = {};
    state.localManuals = [];
    state.selected = null;
    state.selectedRegion = null;
    resetInspectorPanels();
    renderAll();
    setStatus("第 " + number + " 页已加载");
  }

  async function refreshPage() {
    if (!state.session || !state.session.pages.length) {
      renderAll();
      return;
    }
    var summary = state.session.pages[state.pageIndex];
    if (!summary) {
      return;
    }
    await loadPage(summary.number);
  }

  async function refreshAfterChange(message) {
    state.pageCache = {};
    await loadSession({ keepPage: true });
    await refreshPage();
    state.busy = false;
    updateBusyState();
    setStatus(message);
  }

  async function applyCommand(command, message) {
    if (state.busy) {
      return;
    }
    state.busy = true;
    clearErrors();
    setStatus("正在保存复核决定");
    updateBusyState();
    try {
      await request("/api/apply", { method: "POST", body: command });
      await refreshAfterChange(message);
    } catch (error) {
      state.busy = false;
      setError(error.message || "保存失败");
      setFormError(error.message || "保存失败");
      updateBusyState();
    }
  }

  function updateBusyState() {
    qsa("button, input, select, textarea", document).forEach(function (control) {
      var fixedDisabled = control.getAttribute("data-fixed-disabled") === "true";
      control.disabled = state.busy || fixedDisabled;
    });
  }

  function renderQueue() {
    if (!dom.pageQueue || !state.session) {
      return;
    }
    var pages = state.session.pages.filter(function (item) {
      return state.filter === "all" || item.status === state.filter;
    });
    dom.pageQueue.innerHTML = pages.map(function (item) {
      var active = state.page && state.page.page && state.page.page.number === item.number;
      return '<li class="page-row">' +
        '<button class="page-row-button' + (active ? " is-active" : "") + '" type="button" data-page-number="' + escapeAttr(item.number) + '">' +
        '<span class="page-row-main"><span class="page-row-number">第 ' + escapeHtml(item.number) + ' 页</span>' +
        '<span class="status-chip status-' + escapeAttr(statusClass(item.status)) + '">' + escapeHtml(statusLabel(item.status)) + '</span></span>' +
        '<span class="page-row-meta"><span>' + escapeHtml(item.pending_count) + ' 项待处理</span><span>' + escapeHtml(item.candidate_count) + ' 项证据</span></span>' +
        '</button></li>';
    }).join("");
    dom.queueEmpty.hidden = pages.length !== 0;
    setText(dom.queueCount, pages.length);
    qsa("[data-filter]", dom.pageList).forEach(function (button) {
      var active = button.getAttribute("data-filter") === state.filter;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function renderWorkspaceTabs() {
    qsa("[data-workspace-tab]").forEach(function (button) {
      var active = button.getAttribute("data-workspace-tab") === state.workspace;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    qsa("[data-workspace]").forEach(function (panel) {
      panel.classList.toggle("is-mobile-active", panel.getAttribute("data-workspace") === state.workspace);
    });
  }

  function selectWorkspace(value) {
    if (["pages", "canvas", "review"].indexOf(value) < 0) {
      return;
    }
    state.workspace = value;
    renderWorkspaceTabs();
  }

  function renderAll() {
    renderQueue();
    renderWorkspaceTabs();
    renderCanvas();
    renderInspector();
    updateBusyState();
  }

  function candidateDecision(candidateId, group) {
    var decisions = state.page && isObject(state.page.decisions) ? state.page.decisions : {};
    var selected = isObject(decisions[group]) ? decisions[group] : {};
    return isObject(selected[candidateId]) ? selected[candidateId] : null;
  }

  function configuredVisualForCandidate(candidateId) {
    var visuals = state.page && Array.isArray(state.page.configured_visuals) ? state.page.configured_visuals : [];
    return visuals.find(function (visual) {
      return visual && visual.candidate_id === candidateId;
    }) || null;
  }

  function hasCurrentVisualCandidate(candidateId) {
    var candidates = state.page && Array.isArray(state.page.visual_candidates) ? state.page.visual_candidates : [];
    return candidates.some(function (candidate) {
      return candidate && candidate.candidate_id === candidateId;
    });
  }

  function candidateState(candidate) {
    var id = candidate && candidate.candidate_id;
    var decision = candidateDecision(id, "visuals");
    if (decision && decision.decision === "ignore") {
      return "ignored";
    }
    if (decision && decision.decision === "accept") {
      return "accepted";
    }
    var configured = configuredVisualForCandidate(id);
    if (configured && configured.enabled === true) {
      return "accepted";
    }
    if (candidate && typeof candidate.status === "string") {
      if (candidate.status === "ignored") {
        return "ignored";
      }
      if (["configured", "accepted", "confirmed", "done"].indexOf(candidate.status.toLowerCase()) >= 0) {
        return "accepted";
      }
    }
    return "pending";
  }

  function structureState(candidate) {
    var id = candidate && candidate.candidate_id;
    var decision = candidateDecision(id, "structure");
    if (decision && decision.decision === "ignore") {
      return "ignored";
    }
    if (decision && decision.decision === "accept") {
      return "accepted";
    }
    if (candidate && typeof candidate.status === "string") {
      if (candidate.status === "ignored") {
        return "ignored";
      }
      if (["configured", "accepted", "confirmed", "done"].indexOf(candidate.status.toLowerCase()) >= 0) {
        return "accepted";
      }
    }
    return "pending";
  }

  function candidateBaseVisual(candidate) {
    var candidateId = valueText(candidate.candidate_id);
    var decision = candidateDecision(candidateId, "visuals");
    if (decision && decision.decision === "accept" && isObject(decision.visual)) {
      return clone(decision.visual);
    }
    var configured = configuredVisualForCandidate(candidateId);
    if (configured) {
      return clone(configured);
    }
    var size = pageSize();
    var proposed = clampBox(candidate.box, size.width, size.height);
    var id = slugId(candidateId) + "-visual";
    var used = visualEntries().some(function (entry) {
      return entry.visual && entry.visual.id === id;
    });
    if (used) {
      id = "visual-" + slugId(candidateId);
    }
    return {
      id: id,
      enabled: true,
      kind: candidate.kind === "table" ? "table" : "figure",
      page: pageNumber(),
      caption: "",
      crop: proposed || [0, 0, 0, 0],
      text_exclusion_boxes: proposed ? [clone(proposed)] : [],
      anchor_y: proposed ? proposed[1] : undefined,
      candidate_id: candidateId
    };
  }

  function editableVisual(value) {
    var visual = clone(value) || {};
    var region = Array.isArray(visual.region) ? visual.region.map(Number) : null;
    if (region && region.length === 2 && region.every(Number.isFinite) && region[1] > region[0]) {
      if (!Array.isArray(visual.text_exclusion_boxes)) {
        visual.text_exclusion_boxes = [[0, region[0], pageSize().width, region[1]]];
      }
      if (!Number.isFinite(Number(visual.anchor_y))) {
        visual.anchor_y = region[0];
      }
      delete visual.region;
    }
    if (!Array.isArray(visual.text_exclusion_boxes)) {
      visual.text_exclusion_boxes = [];
    }
    return visual;
  }

  function visualKeyForCandidate(candidateId) {
    return "candidate:" + valueText(candidateId);
  }

  function visualKeyForManual(visualId) {
    return "manual:" + valueText(visualId);
  }

  function visualEntries() {
    if (!state.page) {
      return [];
    }
    var entries = [];
    var byId = {};
    var decisions = isObject(state.page.decisions) ? state.page.decisions : {};
    var visualDecisions = isObject(decisions.visuals) ? decisions.visuals : {};
    var manualDecisions = isObject(decisions.manual_visuals) ? decisions.manual_visuals : {};
    var configured = Array.isArray(state.page.configured_visuals) ? state.page.configured_visuals : [];

    configured.forEach(function (visual) {
      if (!isObject(visual) || !visual.id) {
        return;
      }
      var id = valueText(visual.id);
      var manual = manualDecisions[id];
      if (manual && manual.decision === "remove") {
        return;
      }
      var effective = clone(visual);
      var candidateId = visual.candidate_id || null;
      var source = candidateId && hasCurrentVisualCandidate(candidateId) ? "candidate" : "manual";
      if (manual && manual.decision === "upsert" && isObject(manual.visual)) {
        effective = clone(manual.visual);
        source = "manual";
      }
      if (candidateId && hasCurrentVisualCandidate(candidateId) && visualDecisions[candidateId] && visualDecisions[candidateId].decision === "accept" && isObject(visualDecisions[candidateId].visual)) {
        effective = clone(visualDecisions[candidateId].visual);
        source = "candidate";
      }
      var key = source === "candidate" ? visualKeyForCandidate(candidateId) : visualKeyForManual(id);
      var entry = { key: key, visual: effective, source: source, candidateId: candidateId, configured: true };
      entries.push(entry);
      byId[id] = entry;
    });

    Object.keys(manualDecisions).forEach(function (id) {
      var decision = manualDecisions[id];
      if (!decision || decision.decision !== "upsert" || !isObject(decision.visual)) {
        return;
      }
      if (byId[id]) {
        return;
      }
      var key = visualKeyForManual(id);
      var entry = { key: key, visual: clone(decision.visual), source: "manual", candidateId: null, configured: false };
      entries.push(entry);
      byId[id] = entry;
    });

    Object.keys(visualDecisions).forEach(function (candidateId) {
      var decision = visualDecisions[candidateId];
      if (!decision || decision.decision !== "accept" || !isObject(decision.visual)) {
        return;
      }
      var id = valueText(decision.visual.id);
      if (byId[id]) {
        return;
      }
      entries.push({
        key: visualKeyForCandidate(candidateId),
        visual: clone(decision.visual),
        source: "candidate",
        candidateId: candidateId,
        configured: false
      });
      byId[id] = entries[entries.length - 1];
    });

    state.localManuals.forEach(function (visual) {
      var id = valueText(visual.id);
      if (!byId[id]) {
        entries.push({ key: visualKeyForManual(id), visual: clone(visual), source: "manual", candidateId: null, configured: false, local: true });
        byId[id] = entries[entries.length - 1];
      }
    });
    return entries;
  }

  function entryForKey(key) {
    var entry = visualEntries().find(function (item) {
      return item.key === key;
    }) || null;
    if (entry || !valueText(key).startsWith("candidate:")) {
      return entry;
    }
    var candidateId = valueText(key).slice("candidate:".length);
    var candidate = (state.page.visual_candidates || []).find(function (item) {
      return item.candidate_id === candidateId;
    });
    if (!candidate) {
      return null;
    }
    return {
      key: key,
      visual: draftForCandidate(candidate),
      source: "candidate",
      candidateId: candidateId,
      candidate: candidate,
      configured: false
    };
  }

  function draftForEntry(entry) {
    if (!entry) {
      return null;
    }
    if (!state.drafts[entry.key]) {
      state.drafts[entry.key] = editableVisual(entry.visual);
    }
    return state.drafts[entry.key];
  }

  function draftForCandidate(candidate) {
    var key = visualKeyForCandidate(candidate.candidate_id);
    if (!state.drafts[key]) {
      state.drafts[key] = editableVisual(candidateBaseVisual(candidate));
    }
    return state.drafts[key];
  }

  function selectedVisualContext() {
    if (!state.selected) {
      return null;
    }
    if (state.selected.type === "candidate") {
      var candidate = (state.page.visual_candidates || []).find(function (item) {
        return item.candidate_id === state.selected.id;
      });
      return candidate ? { key: visualKeyForCandidate(candidate.candidate_id), visual: draftForCandidate(candidate), source: "candidate", candidateId: candidate.candidate_id, candidate: candidate } : null;
    }
    if (state.selected.type === "visual") {
      var entry = entryForKey(state.selected.key);
      return entry ? { key: entry.key, visual: draftForEntry(entry), source: entry.source, candidateId: entry.candidateId, entry: entry } : null;
    }
    return null;
  }

  function regionStyle(box) {
    var size = pageSize();
    var normalized = clampBox(box, size.width, size.height);
    if (!normalized) {
      return "display:none";
    }
    var left = normalized[0] / size.width * 100;
    var top = normalized[1] / size.height * 100;
    var width = (normalized[2] - normalized[0]) / size.width * 100;
    var height = (normalized[3] - normalized[1]) / size.height * 100;
    return "left:" + left + "%;top:" + top + "%;width:" + width + "%;height:" + height + "%";
  }

  function anchorStyle(value) {
    var size = pageSize();
    var y = clamp(numberValue(value, 0), 0, size.height);
    return "top:" + (y / size.height * 100) + "%";
  }

  function handlesHtml() {
    return ["nw", "n", "ne", "e", "se", "s", "sw", "w"].map(function (handle) {
      return '<span class="resize-handle handle-' + handle + '" data-handle="' + handle + '" aria-hidden="true"></span>';
    }).join("");
  }

  function regionHtml(box, attributes, label, extraClass) {
    if (!validBox(box)) {
      return "";
    }
    var selected = attributes.selected ? " is-selected" : "";
    var handles = attributes.editable ? handlesHtml() : "";
    var className = "region" + (extraClass ? " " + extraClass : "") + selected;
    var data = " data-region-key=\"" + escapeAttr(attributes.key) + "\"" +
      " data-region-type=\"" + escapeAttr(attributes.regionType) + "\"" +
      " data-region-index=\"" + escapeAttr(attributes.index === undefined ? "" : attributes.index) + "\"";
    return '<div class="' + className + '" style="' + regionStyle(box) + '"' + data + '>' +
      '<span class="region-label">' + escapeHtml(label) + '</span>' + handles + '</div>';
  }

  function candidateOverlayHtml(candidate) {
    var box = clampBox(candidate.box, pageSize().width, pageSize().height);
    if (!box) {
      return "";
    }
    var selected = state.selected && state.selected.type === "candidate" && state.selected.id === candidate.candidate_id;
    return regionHtml(box, {
      key: visualKeyForCandidate(candidate.candidate_id),
      regionType: "candidate",
      index: "",
      selected: selected,
      editable: false
    }, "候选 " + kindLabel(candidate.kind), "candidate-region");
  }

  function visualOverlayHtml(entry) {
    var visual = entry.visual;
    var draft = draftForEntry(entry);
    var selectedKey = state.selectedRegion && state.selectedRegion.key === entry.key ? state.selectedRegion : null;
    var editable = entry.source === "manual" || entry.source === "candidate";
    var output = [];
    if (validBox(draft && draft.crop)) {
      output.push(regionHtml(draft.crop, {
        key: entry.key,
        regionType: "crop",
        index: "",
        selected: Boolean(selectedKey && selectedKey.regionType === "crop"),
        editable: editable
      }, "图像裁切", ""));
    }
    var boxes = Array.isArray(draft && draft.text_exclusion_boxes) ? draft.text_exclusion_boxes : [];
    boxes.forEach(function (box, index) {
      output.push(regionHtml(box, {
        key: entry.key,
        regionType: "exclude",
        index: index,
        selected: Boolean(selectedKey && selectedKey.regionType === "exclude" && selectedKey.index === index),
        editable: editable
      }, "排除文字 " + (index + 1), "exclude"));
    });
    if (Number.isFinite(Number(draft && draft.anchor_y))) {
      var selectedAnchor = state.selectedRegion && state.selectedRegion.key === entry.key && state.selectedRegion.regionType === "anchor";
      output.push('<div class="anchor-line' + (selectedAnchor ? " is-selected" : "") + '" style="' + anchorStyle(draft.anchor_y) + '" data-anchor-key="' + escapeAttr(entry.key) + '"><span>锚点 ' + escapeHtml(Number(draft.anchor_y).toFixed(1).replace(/\.0$/, "")) + '</span></div>');
    }
    return output.join("");
  }

  function selectedCandidateOverlayHtml(entries) {
    if (!state.selected || state.selected.type !== "candidate") {
      return "";
    }
    var candidate = (state.page.visual_candidates || []).find(function (item) {
      return item.candidate_id === state.selected.id;
    });
    if (!candidate) {
      return "";
    }
    var key = visualKeyForCandidate(candidate.candidate_id);
    if (entries.some(function (entry) { return entry.key === key; })) {
      return "";
    }
    return visualOverlayHtml({
      key: key,
      visual: draftForCandidate(candidate),
      source: "candidate",
      candidateId: candidate.candidate_id,
      candidate: candidate,
      configured: false
    });
  }

  function renderCanvas() {
    if (!dom.canvasFrame || !state.page) {
      if (dom.canvasFrame) {
        dom.canvasFrame.innerHTML = '<p class="empty-state">等待页面数据</p>';
      }
      return;
    }
    var page = state.page.page;
    var candidates = Array.isArray(state.page.visual_candidates) ? state.page.visual_candidates : [];
    var entries = visualEntries();
    var overlayHtml = candidates.map(candidateOverlayHtml).join("") +
      entries.map(visualOverlayHtml).join("") +
      selectedCandidateOverlayHtml(entries) +
      (state.drag && state.drag.kind === "draw" ? '<div class="drag-preview" style="' + regionStyle(state.drag.box) + '"></div>' : "");
    var existingSheet = qs("[data-page-sheet]", dom.canvasFrame);
    var existingOverlay = existingSheet ? qs(".canvas-overlay", existingSheet) : null;
    if (existingSheet && existingOverlay && existingSheet.getAttribute("data-page-number") === String(page.number)) {
      existingSheet.style.setProperty("--zoom", String(state.zoom / 100));
      existingSheet.style.setProperty("--page-width", valueText(page.width));
      existingSheet.style.setProperty("--page-height", valueText(page.height));
      existingOverlay.innerHTML = overlayHtml;
    } else {
      var frame = '<div class="page-sheet" style="--zoom:' + (state.zoom / 100) + ';--page-width:' + escapeAttr(page.width) + ';--page-height:' + escapeAttr(page.height) + '" data-page-sheet data-page-number="' + escapeAttr(page.number) + '">' +
        '<img src="' + escapeAttr(page.image_url) + '" alt="第 ' + escapeAttr(page.number) + ' 页扫描图" draggable="false">' +
        '<div class="canvas-overlay">' + overlayHtml + '</div></div>';
      dom.canvasFrame.innerHTML = frame;
    }
    setText(dom.currentPageNumber, page.number);
    setText(dom.currentPageMeta, page.width + " × " + page.height + " pt");
    var summary = currentPageSummary();
    var status = summary ? summary.status : "pending";
    dom.currentPageStatus.className = "status-pill status-" + statusClass(status);
    setText(dom.currentPageStatus, statusLabel(status));
    setText(dom.canvasCoordinates, page.width + " × " + page.height + " pt");
    setText(dom.zoomValue, state.zoom + "%");
    dom.zoomControl.value = String(state.zoom);
    setText(dom.pagePosition, (state.pageIndex + 1) + " / " + (state.session ? state.session.pages.length : "--"));
    qsa("[data-mode]", dom.canvasToolbar).forEach(function (button) {
      var active = button.getAttribute("data-mode") === state.mode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    if (state.selectedRegion) {
      setText(dom.canvasSelectionStatus, state.selectedRegion.regionType === "anchor" ? "已选择锚点" : "已选择区域");
    } else if (state.selected) {
      setText(dom.canvasSelectionStatus, "已选择复核项");
    } else {
      setText(dom.canvasSelectionStatus, "未选择区域");
    }
  }

  function field(label, name, value, type, extra) {
    var inputType = type || "text";
    var attributes = extra || "";
    return '<label class="field-label">' + escapeHtml(label) + '<input type="' + inputType + '" name="' + escapeAttr(name) + '" value="' + escapeAttr(value) + '" ' + attributes + '></label>';
  }

  function selectField(label, name, value, options, extra) {
    return '<label class="field-label">' + escapeHtml(label) + '<select name="' + escapeAttr(name) + '" ' + (extra || "") + '>' + options.map(function (option) {
      return '<option value="' + escapeAttr(option[0]) + '"' + (option[0] === value ? " selected" : "") + '>' + escapeHtml(option[1]) + '</option>';
    }).join("") + '</select></label>';
  }

  function geometryRow(type, index, box) {
    var values = Array.isArray(box) ? box : ["", "", "", ""];
    var names = ["left", "top", "right", "bottom"];
    return '<div class="geometry-row" data-geometry="' + escapeAttr(type) + '" data-index="' + escapeAttr(index) + '">' +
      '<span class="geometry-name">' + escapeHtml(type === "crop" ? "裁切框" : "排除 " + (Number(index) + 1)) + '</span>' +
      names.map(function (name, coordinate) {
        return '<label class="geometry-axis">' + name + '<input class="geometry-input" type="number" step="0.1" data-coordinate="' + name + '" value="' + escapeAttr(values[coordinate]) + '"></label>';
      }).join("") +
      (type === "exclude" ? '<button class="icon-button geometry-delete" type="button" data-action="remove-exclusion" data-index="' + escapeAttr(index) + '" title="删除排除框" aria-label="删除排除框">' + icon("trash-2") + '</button>' : '<span></span>') +
      '</div>';
  }

  function visualEditorHtml(context) {
    if (!context || !context.visual) {
      return '<div class="subsection"><p class="helper-text">选择一个候选视觉或已配置视觉后，可以编辑它的几何边界。</p><p class="helper-text">图注不能为空；不要猜测源页没有证据的文字。</p></div>';
    }
    var visual = context.visual;
    var key = context.key;
    var isCandidate = context.source === "candidate";
    var isManual = context.source === "manual";
    var boxes = Array.isArray(visual.text_exclusion_boxes) ? visual.text_exclusion_boxes : [];
    var title = isCandidate ? "候选视觉配置" : "已配置视觉编辑";
    var candidateId = context.candidateId || "";
    var selectedCandidate = isCandidate && context.candidate;
    var reasonName = isCandidate ? "ignore-reason" : "remove-reason";
    var actions = isCandidate ?
      '<button class="button button-primary button-small" type="button" data-action="apply-candidate">' + icon("check") + '<span>接受视觉</span></button>' +
      '<button class="button button-danger button-small" type="button" data-action="ignore-candidate">' + icon("x") + '<span>忽略候选</span></button>' :
      '<button class="button button-primary button-small" type="button" data-action="save-manual">' + icon("save") + '<span>保存视觉</span></button>' +
      (isManual ? '<button class="button button-danger button-small" type="button" data-action="remove-manual">' + icon("trash-2") + '<span>删除视觉</span></button>' : "");
    return '<form class="editor-block" data-form="visual" data-visual-key="' + escapeAttr(key) + '" data-candidate-id="' + escapeAttr(candidateId) + '">' +
      '<div class="section-heading"><h3>' + escapeHtml(title) + '</h3><span class="kind-chip">PDF 点</span></div>' +
      (selectedCandidate ? '<p class="card-meta">候选编号：' + escapeHtml(candidateId) + '</p>' : "") +
      '<div class="field-grid two">' +
      field("视觉 ID", "id", visual.id || "", "text", 'data-visual-field="id"' + (isManual ? " readonly" : "")) +
      selectField("类型", "kind", visual.kind || "figure", [["figure", "插图"], ["table", "表格"]], 'data-visual-field="kind"') +
      '</div>' +
      '<label class="field-label">语义图注<input type="text" name="caption" value="' + escapeAttr(visual.caption || "") + '" data-visual-field="caption" required></label>' +
      '<fieldset class="geometry-fieldset"><legend>图像裁切</legend>' + geometryRow("crop", "", visual.crop) + '</fieldset>' +
      '<fieldset class="geometry-fieldset"><legend>正文排除框</legend>' +
      '<div class="geometry-grid" data-exclusion-list>' + boxes.map(function (box, index) { return geometryRow("exclude", index, box); }).join("") + '</div>' +
      '<button class="button button-quiet button-small" type="button" data-action="add-exclusion">' + icon("plus") + '<span>增加排除框</span></button>' +
      '</fieldset>' +
      '<div class="field-grid two">' + field("anchor_y", "anchor_y", visual.anchor_y === undefined ? "" : visual.anchor_y, "number", 'step="0.1" data-visual-field="anchor_y"') +
      field("同点位顺序（可选）", "order", visual.order === undefined ? "" : visual.order, "number", 'min="1" step="1" data-visual-field="order"') + '</div>' +
      '<p class="helper-text">裁切框决定图片内容，排除框决定正文过滤，anchor_y 决定图片插入位置。</p>' +
      '<label class="field-label">' + (isCandidate ? "忽略理由" : "删除理由") + '<input class="reason-input" type="text" name="' + reasonName + '" data-reason-field="' + reasonName + '" placeholder="请填写可追溯理由"></label>' +
      '<p class="form-error" data-form-error role="alert"></p>' +
      '<div class="inline-actions">' + actions + '</div>' +
      '</form>';
  }

  function candidateCardHtml(candidate) {
    var status = candidateState(candidate);
    var selected = state.selected && state.selected.type === "candidate" && state.selected.id === candidate.candidate_id;
    var reasons = Array.isArray(candidate.reasons) ? candidate.reasons.join("、") : "";
    return '<article class="candidate-card status-' + escapeAttr(status) + (selected ? " is-selected" : "") + '">' +
      '<div class="card-heading"><button type="button" data-action="select-candidate" data-candidate-id="' + escapeAttr(candidate.candidate_id) + '">' + escapeHtml(kindLabel(candidate.kind)) + ' · ' + escapeHtml(candidate.candidate_id) + '</button><span class="status-chip status-' + escapeAttr(status) + '">' + escapeHtml(statusLabel(status)) + '</span></div>' +
      '<p class="card-meta">页面 ' + escapeHtml(candidate.page) + (candidate.confidence === undefined ? "" : " · 置信分 " + escapeHtml(Number(candidate.confidence).toFixed(2))) + '</p>' +
      (candidate.box ? '<p class="card-meta">候选框：' + escapeHtml(formatBox(candidate.box)) + '</p>' : "") +
      (reasons ? '<p class="card-meta">信号：' + escapeHtml(reasons) + '</p>' : "") +
      '<div class="inline-actions"><button class="button button-quiet button-small" type="button" data-action="select-candidate" data-candidate-id="' + escapeAttr(candidate.candidate_id) + '">' + icon("move") + '<span>编辑</span></button></div>' +
      '</article>';
  }

  function savedVisualHtml(entry) {
    var visual = entry.visual;
    var selected = state.selected && state.selected.type === "visual" && state.selected.key === entry.key;
    var label = entry.source === "candidate" ? "候选视觉" : (entry.local ? "新建视觉" : "手工视觉");
    return '<article class="subsection' + (selected ? " is-selected" : "") + '">' +
      '<div class="card-heading"><button type="button" data-action="select-visual" data-visual-key="' + escapeAttr(entry.key) + '">' + escapeHtml(visual.caption || visual.id || "未命名视觉") + '</button><span class="kind-chip">' + escapeHtml(kindLabel(visual.kind)) + '</span></div>' +
      '<p class="card-meta">' + escapeHtml(label) + ' · ' + escapeHtml(visual.id || "无 ID") + ' · 裁切 ' + escapeHtml(formatBox(visual.crop)) + '</p>' +
      '<div class="inline-actions"><button class="button button-quiet button-small" type="button" data-action="select-visual" data-visual-key="' + escapeAttr(entry.key) + '">' + icon("move") + '<span>编辑</span></button></div>' +
      '</article>';
  }

  function newManualVisual() {
    var page = pageNumber();
    var existing = visualEntries().map(function (entry) { return valueText(entry.visual.id); });
    var base = "manual-page-" + page;
    var id = base;
    var count = 1;
    while (existing.indexOf(id) >= 0) {
      count += 1;
      id = base + "-" + count;
    }
    var visual = {
      id: id,
      enabled: true,
      kind: "figure",
      page: page,
      caption: "",
      crop: [0, 0, 0, 0],
      text_exclusion_boxes: []
    };
    state.localManuals.push(visual);
    state.selected = { type: "visual", key: visualKeyForManual(id) };
    state.selectedRegion = null;
    state.workspace = "review";
    state.inspectorTab = "visual";
    renderAll();
    setStatus("已新增手工视觉，请补充图注和边界");
  }

  function renderVisualPanel() {
    var candidates = Array.isArray(state.page.visual_candidates) ? state.page.visual_candidates : [];
    var entries = visualEntries();
    var context = selectedVisualContext();
    return '<div class="section-heading"><h3>候选视觉</h3><span class="count-badge">' + escapeHtml(candidates.length) + '</span></div>' +
      '<div class="candidate-stack">' + (candidates.length ? candidates.map(candidateCardHtml).join("") : '<p class="helper-text">当前页没有自动视觉候选。</p>') + '</div>' +
      '<div class="section-heading"><h3>已配置视觉</h3><button class="button button-quiet button-small" type="button" data-action="new-manual">' + icon("plus") + '<span>新增手工视觉</span></button></div>' +
      '<div class="saved-stack">' + (entries.length ? entries.map(savedVisualHtml).join("") : '<p class="helper-text">当前页还没有已配置视觉。</p>') + '</div>' +
      visualEditorHtml(context);
  }

  function structureCardHtml(candidate) {
    var status = structureState(candidate);
    var selected = state.selected && state.selected.type === "structure" && state.selected.id === candidate.candidate_id;
    var pages = Array.isArray(candidate.source_pages) ? candidate.source_pages.join("、") : "";
    return '<article class="structure-card status-' + escapeAttr(status) + (selected ? " is-selected" : "") + '">' +
      '<div class="card-heading"><button type="button" data-action="select-structure" data-structure-id="' + escapeAttr(candidate.candidate_id) + '">' + escapeHtml(kindLabel(candidate.kind)) + ' · ' + escapeHtml(candidate.candidate_id) + '</button><span class="status-chip status-' + escapeAttr(status) + '">' + escapeHtml(statusLabel(status)) + '</span></div>' +
      (pages ? '<p class="card-meta">来源页：' + escapeHtml(pages) + '</p>' : "") +
      (candidate.reason ? '<p class="card-meta">原因：' + escapeHtml(candidate.reason) + '</p>' : "") +
      '<pre class="structure-change">' + safeJson(candidate.proposed_change || {}) + '</pre>' +
      '<div class="inline-actions"><button class="button button-quiet button-small" type="button" data-action="accept-structure" data-structure-id="' + escapeAttr(candidate.candidate_id) + '">' + icon("check") + '<span>接受建议</span></button><button class="button button-danger button-small" type="button" data-action="ignore-structure" data-structure-id="' + escapeAttr(candidate.candidate_id) + '">' + icon("x") + '<span>忽略建议</span></button></div>' +
      (selected ? '<label class="field-label">忽略理由<input class="reason-input" type="text" data-structure-reason placeholder="请填写可追溯理由"></label><p class="form-error" data-structure-error role="alert"></p>' : "") +
      '</article>';
  }

  function chapterFormHtml() {
    var articles = Array.isArray(state.page.configured_articles) ? state.page.configured_articles : [];
    var snapshot = currentSnapshot();
    var chapter = isObject(snapshot.chapter) ? snapshot.chapter : null;
    var article = chapter && chapter.decision === "upsert" && isObject(chapter.article) ? chapter.article : (articles[0] || {});
    var defaultAction = chapter && chapter.decision ? chapter.decision : "none";
    return '<section class="editor-block"><div class="section-heading"><h3>当前页章节</h3><span class="kind-chip">chapter</span></div>' +
      '<div class="saved-stack">' + (articles.length ? articles.map(function (item) {
        return '<div class="subsection"><p class="card-meta">' + escapeHtml(item.title || "未命名章节") + ' · 起始页 ' + escapeHtml(item.start_page) + (item.end_page === undefined ? "" : ' · 结束页 ' + escapeHtml(item.end_page)) + '</p></div>';
      }).join("") : '<p class="helper-text">当前页没有已配置章节。</p>') + '</div>' +
      '<form data-form="chapter"><div class="field-grid two">' +
      selectField("操作", "chapter-action", defaultAction, [["none", "不修改"], ["upsert", "新增或更新"], ["remove", "删除"]], 'data-chapter-field="action"') +
      field("章节标题", "title", article.title || "", "text", 'data-chapter-field="title"') +
      '</div><div class="field-grid two">' +
      field("起始页", "start_page", pageNumber(), "number", 'data-chapter-field="start_page" readonly') +
      field("结束页（可选）", "end_page", article.end_page === undefined ? "" : article.end_page, "number", 'data-chapter-field="end_page" min="1"') +
      '</div><div class="field-grid two">' +
      field("日期（可选）", "date", article.date || "", "text", 'data-chapter-field="date"') +
      '<label class="check-label"><input type="checkbox" data-chapter-field="strip_opening"' + (article.strip_opening ? " checked" : "") + '><span>去除开头重复标题</span></label>' +
      '</div><label class="field-label">删除理由（删除时必填）<input class="reason-input" type="text" data-chapter-field="reason" value="' + escapeAttr(chapter && chapter.reason || "") + '"></label>' +
      '<p class="form-error" data-chapter-error role="alert"></p><div class="inline-actions"><button class="button button-primary button-small" type="submit">' + icon("save") + '<span>保存章节</span></button></div></form></section>';
  }

  function renderStructurePanel() {
    var candidates = Array.isArray(state.page.structure_candidates) ? state.page.structure_candidates : [];
    var articles = Array.isArray(state.page.configured_articles) ? state.page.configured_articles : [];
    var highConfidence = candidates.filter(function (candidate) {
      return candidate && structureState(candidate) === "pending" && Number(candidate.confidence) >= 0.85;
    });
    var batchButton = highConfidence.length
      ? '<div class="inline-actions"><button class="button button-quiet button-small" type="button" data-action="batch-accept-structure">' + icon("check") + '<span>批量接受高置信度候选（≥0.85，' + escapeHtml(highConfidence.length) + ' 项）</span></button></div>'
      : "";
    return '<div class="section-heading"><h3>结构候选</h3><span class="count-badge">' + escapeHtml(candidates.length) + '</span></div>' +
      batchButton +
      '<div class="structure-stack">' + (candidates.length ? candidates.map(structureCardHtml).join("") : '<p class="helper-text">当前页没有结构候选。</p>') + '</div>' +
      chapterFormHtml() +
      '<section class="subsection"><div class="section-heading"><h3>已配置章节</h3><span class="kind-chip">' + escapeHtml(articles.length) + ' 项</span></div><p class="helper-text">已配置章节会按起始页参与正文导航。</p></section>';
  }

  function resetInspectorPanels() {
    if (!dom.inspectorContent) {
      return;
    }
    qsa("[data-inspector-panel]", dom.inspectorContent).forEach(function (panel) {
      panel.innerHTML = "";
      panel.removeAttribute("data-render-key");
    });
  }

  function inspectorPanelKey(name) {
    var page = pageNumber();
    if (page === null) {
      return "";
    }
    if (name === "visual") {
      var visual = selectedVisualContext();
      return "page:" + page + "|visual:" + (visual ? visual.key : "none");
    }
    if (name === "structure") {
      var structure = state.selected && state.selected.type === "structure" ? state.selected.id : "none";
      return "page:" + page + "|structure:" + structure;
    }
    return "page:" + page + "|checks";
  }

  function panelControlKey(control) {
    if (control.matches("[data-visual-field], [data-geometry] input, [data-coordinate]")) {
      return null;
    }
    var category = control.getAttribute("data-check-category");
    var field = control.getAttribute("data-check-field");
    if (category && field) {
      return "check:" + category + ":" + field;
    }
    var list = control.getAttribute("data-check-list");
    if (category && list) {
      return "check-list:" + category + ":" + list + ":" + (control.type === "checkbox" ? control.value : "text");
    }
    var chapterField = control.getAttribute("data-chapter-field");
    if (chapterField) {
      return "chapter:" + chapterField;
    }
    if (control.hasAttribute("data-structure-reason")) {
      return "structure:reason";
    }
    var reasonField = control.getAttribute("data-reason-field");
    if (reasonField) {
      return "visual:reason:" + reasonField;
    }
    return control.name ? "name:" + control.name : null;
  }

  function capturePanelValues(panel) {
    var values = {};
    qsa("input, select, textarea", panel).forEach(function (control) {
      var key = panelControlKey(control);
      if (!key) {
        return;
      }
      values[key] = { value: control.value, checked: control.checked };
    });
    return values;
  }

  function restorePanelValues(panel, values) {
    qsa("input, select, textarea", panel).forEach(function (control) {
      var key = panelControlKey(control);
      var saved = key ? values[key] : null;
      if (!saved) {
        return;
      }
      if (control.type === "checkbox" || control.type === "radio") {
        control.checked = saved.checked;
      } else {
        control.value = saved.value;
      }
    });
  }

  function pageCategory(category, title, listName, listItems, decision) {
    var value = isObject(decision) ? decision : {};
    var selected = Array.isArray(value[listName]) ? value[listName] : [];
    var findings = listItems || [];
    var currentFindingIds = findings.map(function (finding) { return finding.finding_id || finding.id; });
    var missingFindingIds = category === "ocr" ? selected.filter(function (id) { return currentFindingIds.indexOf(id) < 0; }) : [];
    var findingHtml = category === "ocr" ? '<div class="finding-list">' + (findings.length || missingFindingIds.length ? findings.map(function (finding) {
      var id = finding.finding_id || finding.id;
      var checked = selected.indexOf(id) >= 0;
      var summary = finding.rule ? finding.rule + " · " : "";
      return '<label class="finding-option"><input type="checkbox" data-check-category="ocr" data-check-list="finding_ids" value="' + escapeAttr(id) + '"' + (checked ? " checked" : "") + '><span>' + escapeHtml(id + " · " + summary + (finding.text || "")) + '</span></label>';
    }).join("") + missingFindingIds.map(function (id) {
      return '<label class="finding-option"><input type="checkbox" data-check-category="ocr" data-check-list="finding_ids" value="' + escapeAttr(id) + '" checked><span>' + escapeHtml(id + " · 历史 finding，当前报告中已不存在") + '</span></label>';
    }).join("") : '<p class="helper-text">当前页没有 OCR finding。</p>') + '</div>' :
      '<textarea class="list-input" data-check-category="' + escapeAttr(category) + '" data-check-list="' + escapeAttr(listName) + '" placeholder="每行一条，留空表示没有新增项">' + escapeHtml(textFromLines(selected)) + '</textarea>';
    var configured = category === "body" || category === "leakage" ? findings : [];
    var configuredText = Array.isArray(configured) && configured.length ? '<ul class="read-only-list">' + configured.map(function (item) {
      return '<li>' + escapeHtml(typeof item === "string" ? item : item.contains || JSON.stringify(item)) + '</li>';
    }).join("") + '</ul>' : '<p class="helper-text">没有已配置的参考项。</p>';
    return '<section class="check-section"><h3>' + escapeHtml(title) + '</h3><div class="check-grid">' +
      selectField("状态", "status", value.status || "pending", [["pending", "pending · 待处理"], ["pass", "pass · 通过"], ["review", "review · 需复核"]], 'data-check-category="' + escapeAttr(category) + '" data-check-field="status"') +
      '<label class="field-label">证据说明<textarea class="reason-input" data-check-category="' + escapeAttr(category) + '" data-check-field="evidence" placeholder="通过或需复核时必须填写证据">' + escapeHtml(value.evidence || "") + '</textarea></label></div>' +
      '<div><p class="card-meta">本页已配置参考</p>' + configuredText + '</div>' +
      '<label class="field-label">' + escapeHtml(category === "ocr" ? "关联 finding" : category === "body" ? "邻接正文核对" : "禁止泄漏文字") + '</label>' + findingHtml +
      '</section>';
  }

  function renderChecksPanel() {
    var snapshot = currentSnapshot();
    var findings = Array.isArray(state.page.ocr_findings) ? state.page.ocr_findings : [];
    var body = Array.isArray(state.page.configured_text_checks) ? state.page.configured_text_checks : [];
    var global = Array.isArray(state.page.global_text_checks) ? state.page.global_text_checks : [];
    return '<form data-form="page-review" class="check-stack">' +
      pageCategory("ocr", "OCR 质量", "finding_ids", findings, snapshot.ocr) +
      pageCategory("body", "正文边界", "text_checks", body.concat(global), snapshot.body) +
      pageCategory("leakage", "图内文字泄漏", "forbidden_text", state.page.configured_forbidden_text || [], snapshot.leakage) +
      '<p class="helper-text">状态只能是 pending、pass 或 review。pass 与 review 必须留下可追溯证据。</p>' +
      '<p class="form-error" data-form-error role="alert"></p><div class="inline-actions"><button class="button button-primary" type="submit">' + icon("save") + '<span>保存页面复核</span></button></div>' +
      '</form>';
  }

  function renderInspector(options) {
    if (!dom.inspectorContent || !state.page) {
      return;
    }
    var settings = options || {};
    var panels = {
      visual: renderVisualPanel,
      structure: renderStructurePanel,
      checks: renderChecksPanel
    };
    ["visual", "structure", "checks"].forEach(function (name) {
      var panel = qs('[data-inspector-panel="' + name + '"]', dom.inspectorContent);
      var tab = qs('[data-inspector-tab="' + name + '"]', dom.inspectorTabs);
      var active = name === state.inspectorTab;
      if (panel) {
        var renderKey = inspectorPanelKey(name);
        var currentKey = panel.getAttribute("data-render-key");
        var refresh = settings.refresh === true || settings.refresh === name || Array.isArray(settings.refresh) && settings.refresh.indexOf(name) >= 0;
        var shouldRender = refresh || active && currentKey !== renderKey;
        var preserved = shouldRender && currentKey === renderKey ? capturePanelValues(panel) : null;
        if (shouldRender) {
          panel.innerHTML = panels[name]();
          if (preserved) {
            restorePanelValues(panel, preserved);
          }
          panel.setAttribute("data-render-key", renderKey);
        }
        panel.hidden = !active;
      }
      if (tab) {
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-selected", active ? "true" : "false");
      }
    });
    renderIcons(dom.inspectorContent);
    updateBusyState();
  }

  function formVisual(form) {
    var context = selectedVisualContext();
    if (!context) {
      throw new Error("请先选择一个视觉项");
    }
    var visual = clone(context.visual) || {};
    var id = qs('[name="id"]', form).value.trim();
    var caption = qs('[name="caption"]', form).value.trim();
    var kind = qs('[name="kind"]', form).value;
    var cropRow = qs('[data-geometry="crop"]', form);
    var crop = ["left", "top", "right", "bottom"].map(function (name) {
      return finiteNumber(qs('[data-coordinate="' + name + '"]', cropRow).value);
    });
    var boxes = qsa('[data-geometry="exclude"]', form).map(function (row) {
      return ["left", "top", "right", "bottom"].map(function (name) {
        return finiteNumber(qs('[data-coordinate="' + name + '"]', row).value);
      });
    });
    var anchor = finiteNumber(qs('[name="anchor_y"]', form).value);
    var orderValue = qs('[name="order"]', form).value.trim();
    if (!id) {
      throw new Error("视觉 ID 不能为空");
    }
    if (!idIsValid(id)) {
      throw new Error("视觉 ID 只能使用小写字母、数字和连字符");
    }
    if (!caption) {
      throw new Error("图注不能为空；不要猜测，请根据源页填写");
    }
    if (kind !== "figure" && kind !== "table") {
      throw new Error("视觉类型无效");
    }
    if (!validBox(crop) || boxes.some(function (box) { return !validBox(box); })) {
      throw new Error("裁切框和排除框必须是有效的四点坐标");
    }
    if (!boxes.length) {
      throw new Error("至少需要一个文字排除框");
    }
    if (!Number.isFinite(anchor)) {
      throw new Error("anchor_y 必须是有限数字");
    }
    var size = pageSize();
    var normalizedCrop = clampBox(crop, size.width, size.height);
    var normalizedBoxes = boxes.map(function (box) { return clampBox(box, size.width, size.height); });
    if (!normalizedCrop || normalizedBoxes.some(function (box) { return !box; })) {
      throw new Error("几何边界必须位于当前页面内");
    }
    visual.id = id;
    visual.enabled = true;
    visual.kind = kind;
    visual.page = pageNumber();
    visual.caption = caption;
    visual.crop = normalizedCrop;
    visual.text_exclusion_boxes = normalizedBoxes;
    visual.anchor_y = clamp(anchor, 0, size.height);
    delete visual.region;
    if (orderValue) {
      var order = integerValue(orderValue, NaN);
      if (!Number.isInteger(order) || order < 1) {
        throw new Error("order 必须是正整数");
      }
      visual.order = order;
    } else {
      delete visual.order;
    }
    if (context.source === "candidate") {
      visual.candidate_id = context.candidateId;
    } else if (context.entry && context.entry.candidateId) {
      visual.candidate_id = context.entry.candidateId;
    } else {
      delete visual.candidate_id;
    }
    return visual;
  }

  function selectedForm() {
    return qs('[data-form="visual"]', dom.inspectorContent);
  }

  function candidateById(id) {
    return (state.page.visual_candidates || []).find(function (candidate) {
      return candidate.candidate_id === id;
    }) || null;
  }

  function structureById(id) {
    return (state.page.structure_candidates || []).find(function (candidate) {
      return candidate.candidate_id === id;
    }) || null;
  }

  function applyCandidate() {
    var form = selectedForm();
    var context = selectedVisualContext();
    if (!form || !context || context.source !== "candidate") {
      setError("请先选择候选视觉");
      return;
    }
    try {
      var visual = formVisual(form);
      applyCommand({ type: "visual", candidate_id: context.candidateId, decision: "accept", visual: visual }, "视觉接受决定已保存");
    } catch (error) {
      setFormError(error.message);
      setError(error.message);
    }
  }

  function ignoreCandidate() {
    var context = selectedVisualContext();
    var form = selectedForm();
    if (!context || context.source !== "candidate" || !form) {
      setError("请先选择候选视觉");
      return;
    }
    var reason = qs('[name="ignore-reason"]', form).value.trim();
    if (!reason) {
      setFormError("忽略候选必须填写理由");
      setError("忽略候选必须填写理由");
      return;
    }
    applyCommand({ type: "visual", candidate_id: context.candidateId, decision: "ignore", reason: reason }, "视觉忽略决定已保存");
  }

  function saveManual() {
    var form = selectedForm();
    var context = selectedVisualContext();
    if (!form || !context || context.source !== "manual") {
      setError("当前视觉不是手工视觉");
      return;
    }
    try {
      var visual = formVisual(form);
      var visualId = context.entry ? context.entry.visual.id : context.visual.id;
      if (visual.id !== visualId) {
        throw new Error("手工视觉 ID 不能在保存时改变");
      }
      applyCommand({ type: "manual-visual", visual_id: visualId, decision: "upsert", visual: visual }, "手工视觉已保存");
    } catch (error) {
      setFormError(error.message);
      setError(error.message);
    }
  }

  function removeManual() {
    var context = selectedVisualContext();
    var form = selectedForm();
    if (!context || context.source !== "manual" || !form) {
      setError("当前视觉不是手工视觉");
      return;
    }
    var visualId = context.entry ? context.entry.visual.id : context.visual.id;
    if (context.entry && context.entry.local) {
      state.localManuals = state.localManuals.filter(function (visual) {
        return visual.id !== visualId;
      });
      delete state.drafts[context.key];
      state.selected = null;
      state.selectedRegion = null;
      renderAll();
      setStatus("未保存的手工视觉已删除");
      return;
    }
    var reason = qs('[name="remove-reason"]', form).value.trim();
    if (!reason) {
      setFormError("删除视觉必须填写理由");
      setError("删除视觉必须填写理由");
      return;
    }
    applyCommand({ type: "manual-visual", visual_id: visualId, decision: "remove", reason: reason }, "手工视觉删除决定已保存");
  }

  async function batchAcceptStructure() {
    if (state.busy || !state.page) {
      return;
    }
    var candidates = Array.isArray(state.page.structure_candidates) ? state.page.structure_candidates : [];
    var commands = candidates.filter(function (candidate) {
      return candidate && candidate.candidate_id && structureState(candidate) === "pending" && Number(candidate.confidence) >= 0.85;
    }).map(function (candidate) {
      return { type: "structure", candidate_id: candidate.candidate_id, decision: "accept" };
    });
    if (!commands.length) {
      return;
    }
    state.busy = true;
    clearErrors();
    setStatus("正在批量保存高置信度结构候选");
    updateBusyState();
    try {
      await request("/api/apply-batch", { method: "POST", body: { commands: commands } });
      await refreshAfterChange("已批量接受 " + commands.length + " 项高置信度结构候选");
    } catch (error) {
      state.busy = false;
      setError(error.message || "批量保存失败");
      updateBusyState();
    }
  }

  function applyStructure(id) {
    var candidate = structureById(id);
    if (!candidate) {
      setError("结构候选不存在");
      return;
    }
    var proposedChange = candidate.proposed_change;
    if (!isObject(proposedChange)) {
      setError("结构候选缺少 proposed_change");
      return;
    }
    applyCommand({ type: "structure", candidate_id: id, decision: "accept" }, "结构接受决定已保存");
  }

  function ignoreStructure(id) {
    var card = qs('[data-structure-id="' + CSS.escape(id) + '"]');
    var reasonInput = card ? qs("[data-structure-reason]", card.closest(".structure-card")) : null;
    var reason = reasonInput ? reasonInput.value.trim() : "";
    if (!reason) {
      state.selected = { type: "structure", id: id };
      renderInspector();
      setError("忽略结构候选必须填写理由");
      return;
    }
    applyCommand({ type: "structure", candidate_id: id, decision: "ignore", reason: reason }, "结构忽略决定已保存");
  }

  function readChapterCommand(form) {
    var action = qs('[data-chapter-field="action"]', form).value;
    if (action === "none") {
      throw new Error("请选择章节操作");
    }
    if (action === "remove") {
      var removeReason = qs('[data-chapter-field="reason"]', form).value.trim();
      if (!removeReason) {
        throw new Error("删除章节必须填写理由");
      }
      return { decision: "remove", reason: removeReason };
    }
    var title = qs('[data-chapter-field="title"]', form).value.trim();
    if (!title) {
      throw new Error("章节标题不能为空");
    }
    var article = {
      title: title,
      start_page: pageNumber()
    };
    var endPageValue = qs('[data-chapter-field="end_page"]', form).value.trim();
    var date = qs('[data-chapter-field="date"]', form).value.trim();
    if (endPageValue) {
      article.end_page = integerValue(endPageValue, NaN);
      if (!Number.isInteger(article.end_page) || article.end_page < pageNumber()) {
        throw new Error("结束页必须是不小于起始页的整数");
      }
    }
    if (date) {
      article.date = date;
    }
    article.strip_opening = Boolean(qs('[data-chapter-field="strip_opening"]', form).checked);
    return { decision: "upsert", article: article };
  }

  function saveChapter(form) {
    try {
      var snapshot = currentSnapshot();
      snapshot.chapter = readChapterCommand(form);
      applyCommand({ type: "page", page: pageNumber(), decision: "review", value: snapshot }, "章节复核已保存");
    } catch (error) {
      var errorElement = qs("[data-chapter-error]", form);
      if (errorElement) {
        errorElement.textContent = error.message;
      }
      setError(error.message);
    }
  }

  function readPageReview(form) {
    var snapshot = currentSnapshot();
    ["ocr", "body", "leakage"].forEach(function (category) {
      var listName = category === "ocr" ? "finding_ids" : category === "body" ? "text_checks" : "forbidden_text";
      var statusElement = qs('[data-check-category="' + category + '"][data-check-field="status"]', form);
      var evidenceElement = qs('[data-check-category="' + category + '"][data-check-field="evidence"]', form);
      var values;
      if (category === "ocr") {
        values = qsa('[data-check-category="ocr"][data-check-list="finding_ids"]:checked', form).map(function (input) { return input.value; });
      } else {
        var listElement = qs('[data-check-category="' + category + '"][data-check-list="' + listName + '"]', form);
        values = linesFromText(listElement ? listElement.value : "");
      }
      snapshot[category] = {
        status: statusElement ? statusElement.value : "pending",
        evidence: evidenceElement ? evidenceElement.value.trim() : "",
        [listName]: values
      };
    });
    return snapshot;
  }

  function savePageReview(form) {
    try {
      var snapshot = readPageReview(form);
      ["ocr", "body", "leakage"].forEach(function (category) {
        var item = snapshot[category];
        if ((item.status === "pass" || item.status === "review") && !item.evidence.trim()) {
          throw new Error(category + " 状态为 pass 或 review 时必须填写 evidence");
        }
      });
      applyCommand({ type: "page", page: pageNumber(), decision: "review", value: snapshot }, "页面复核已保存");
    } catch (error) {
      var errorElement = qs("[data-form-error]", form);
      if (errorElement) {
        errorElement.textContent = error.message;
      }
      setError(error.message);
    }
  }

  function setZoom(value) {
    state.zoom = clamp(Math.round(numberValue(value, 100) / 10) * 10, 70, 160);
    renderCanvas();
  }

  function ZoomIn() {
    setZoom(state.zoom + 10);
  }

  function ZoomOut() {
    setZoom(state.zoom - 10);
  }

  function movePage(offset) {
    if (!state.session || !state.session.pages.length) {
      return;
    }
    var target = clamp(state.pageIndex + offset, 0, state.session.pages.length - 1);
    if (target === state.pageIndex) {
      return;
    }
    state.pageIndex = target;
    var summary = state.session.pages[target];
    if (state.pageCache[summary.number]) {
      state.page = state.pageCache[summary.number];
      state.drafts = {};
      state.localManuals = [];
      state.selected = null;
      state.selectedRegion = null;
      resetInspectorPanels();
      renderAll();
      setStatus("第 " + summary.number + " 页已加载");
    } else {
      loadPage(summary.number).catch(function (error) {
        setError(error.message);
      });
    }
  }

  function jumpToPage(value) {
    var target = integerValue(value, NaN);
    if (!Number.isInteger(target) || !state.session || !state.session.pages.some(function (item) { return item.number === target; })) {
      setError("页号不存在");
      return;
    }
    state.pageIndex = state.session.pages.findIndex(function (item) { return item.number === target; });
    if (state.pageCache[target]) {
      state.page = state.pageCache[target];
      state.drafts = {};
      state.localManuals = [];
      state.selected = null;
      state.selectedRegion = null;
      resetInspectorPanels();
      renderAll();
    } else {
      loadPage(target).catch(function (error) { setError(error.message); });
    }
  }

  function pointInSheet(event, sheet) {
    var rect = sheet.getBoundingClientRect();
    var size = pageSize();
    return {
      x: clamp((event.clientX - rect.left) / rect.width * size.width, 0, size.width),
      y: clamp((event.clientY - rect.top) / rect.height * size.height, 0, size.height),
      rect: rect
    };
  }

  function boxFromPoints(start, current) {
    return [Math.min(start.x, current.x), Math.min(start.y, current.y), Math.max(start.x, current.x), Math.max(start.y, current.y)];
  }

  function moveBox(box, dx, dy) {
    var size = pageSize();
    var width = box[2] - box[0];
    var height = box[3] - box[1];
    var left = clamp(box[0] + dx, 0, size.width - width);
    var top = clamp(box[1] + dy, 0, size.height - height);
    return [left, top, left + width, top + height];
  }

  function resizeBox(box, handle, dx, dy) {
    var size = pageSize();
    var min = Math.min(4, Math.min(size.width, size.height) / 10);
    var result = box.slice();
    if (handle.indexOf("w") >= 0) {
      result[0] = clamp(box[0] + dx, 0, box[2] - min);
    }
    if (handle.indexOf("e") >= 0) {
      result[2] = clamp(box[2] + dx, box[0] + min, size.width);
    }
    if (handle.indexOf("n") >= 0) {
      result[1] = clamp(box[1] + dy, 0, box[3] - min);
    }
    if (handle.indexOf("s") >= 0) {
      result[3] = clamp(box[3] + dy, box[1] + min, size.height);
    }
    return result;
  }

  function updateDraftRegion(key, regionType, index, box) {
    var entry = entryForKey(key);
    if (!entry) {
      return;
    }
    var draft = draftForEntry(entry);
    if (regionType === "crop") {
      draft.crop = box;
    } else if (regionType === "exclude" && Array.isArray(draft.text_exclusion_boxes)) {
      draft.text_exclusion_boxes[index] = box;
    }
  }

  function updateDraftAnchor(key, value) {
    var entry = entryForKey(key);
    if (!entry) {
      return;
    }
    draftForEntry(entry).anchor_y = clamp(value, 0, pageSize().height);
  }

  function ensureSelectedEditableVisual() {
    var context = selectedVisualContext();
    if (context && (context.source === "manual" || context.source === "candidate")) {
      return context;
    }
    newManualVisual();
    return selectedVisualContext();
  }

  function onCanvasPointerDown(event) {
    var sheet = event.target.closest("[data-page-sheet]");
    if (!sheet || !state.page || state.busy) {
      return;
    }
    var handle = event.target.closest("[data-handle]");
    var region = event.target.closest("[data-region-key]");
    var anchor = event.target.closest("[data-anchor-key]");
    var point = pointInSheet(event, sheet);
    var key;
    var regionType;
    var index;

    if (state.mode === "crop" || state.mode === "exclude") {
      var selectedContext = ensureSelectedEditableVisual();
      if (!selectedContext) {
        return;
      }
      state.selectedRegion = null;
      state.drag = { kind: "draw", pointerId: event.pointerId, key: selectedContext.key, mode: state.mode, start: point, current: point, box: [point.x, point.y, point.x, point.y] };
      event.preventDefault();
      renderCanvas();
      return;
    }

    if (handle && region) {
      key = region.getAttribute("data-region-key");
      regionType = region.getAttribute("data-region-type");
      index = regionType === "exclude" ? integerValue(region.getAttribute("data-region-index"), 0) : null;
      var entry = entryForKey(key);
      var context = entry ? { source: entry.source } : null;
      if (!entry || !context || (context.source !== "manual" && context.source !== "candidate")) {
        return;
      }
      state.selected = { type: "visual", key: key };
      state.selectedRegion = { key: key, regionType: regionType, index: index };
      var draft = draftForEntry(entry);
      var startBox = regionType === "crop" ? draft.crop : draft.text_exclusion_boxes[index];
      state.drag = { kind: "resize", pointerId: event.pointerId, key: key, regionType: regionType, index: index, handle: handle.getAttribute("data-handle"), start: point, startBox: clone(startBox) };
      event.preventDefault();
      return;
    }

    if (region) {
      key = region.getAttribute("data-region-key");
      regionType = region.getAttribute("data-region-type");
      index = regionType === "exclude" ? integerValue(region.getAttribute("data-region-index"), 0) : null;
      if (regionType === "candidate") {
        var candidateId = key.replace(/^candidate:/, "");
        state.selected = { type: "candidate", id: candidateId };
        state.selectedRegion = null;
        state.inspectorTab = "visual";
        selectWorkspace("review");
        renderInspector();
        return;
      }
      var visualEntry = entryForKey(key);
      if (!visualEntry || (visualEntry.source !== "manual" && visualEntry.source !== "candidate")) {
        return;
      }
      state.selected = { type: "visual", key: key };
      state.selectedRegion = { key: key, regionType: regionType, index: index };
      var visualDraft = draftForEntry(visualEntry);
      var box = regionType === "crop" ? visualDraft.crop : visualDraft.text_exclusion_boxes[index];
      state.drag = { kind: "move", pointerId: event.pointerId, key: key, regionType: regionType, index: index, start: point, startBox: clone(box) };
      event.preventDefault();
      return;
    }

    if (anchor) {
      key = anchor.getAttribute("data-anchor-key");
      var anchorEntry = entryForKey(key);
      if (!anchorEntry || (anchorEntry.source !== "manual" && anchorEntry.source !== "candidate")) {
        return;
      }
      state.selected = { type: "visual", key: key };
      state.selectedRegion = { key: key, regionType: "anchor", index: null };
      state.drag = { kind: "anchor", pointerId: event.pointerId, key: key, start: point, startAnchor: numberValue(draftForEntry(anchorEntry).anchor_y, 0) };
      event.preventDefault();
      return;
    }

    state.selectedRegion = null;
    renderCanvas();
  }

  function onCanvasPointerMove(event) {
    var drag = state.drag;
    if (!drag || drag.pointerId !== event.pointerId || !state.page) {
      return;
    }
    var sheet = qs("[data-page-sheet]");
    if (!sheet) {
      return;
    }
    var point = pointInSheet(event, sheet);
    var dx = point.x - drag.start.x;
    var dy = point.y - drag.start.y;
    if (drag.kind === "draw") {
      drag.current = point;
      drag.box = boxFromPoints(drag.start, point);
    } else if (drag.kind === "move") {
      updateDraftRegion(drag.key, drag.regionType, drag.index, moveBox(drag.startBox, dx, dy));
    } else if (drag.kind === "resize") {
      updateDraftRegion(drag.key, drag.regionType, drag.index, resizeBox(drag.startBox, drag.handle, dx, dy));
    } else if (drag.kind === "anchor") {
      updateDraftAnchor(drag.key, drag.startAnchor + dy);
    }
    if (!state.dragFrameId && typeof window.requestAnimationFrame === "function") {
      state.dragFrameId = window.requestAnimationFrame(function () {
        state.dragFrameId = 0;
        renderCanvas();
      });
    } else if (typeof window.requestAnimationFrame !== "function") {
      renderCanvas();
    }
    event.preventDefault();
  }

  function onCanvasPointerUp(event) {
    var drag = state.drag;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    if (state.dragFrameId && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(state.dragFrameId);
      state.dragFrameId = 0;
    }
    if (drag.kind === "draw") {
      var size = pageSize();
      var box = clampBox(drag.box, size.width, size.height);
      if (box && box[2] - box[0] >= 3 && box[3] - box[1] >= 3) {
        var entry = entryForKey(drag.key);
        if (entry) {
          var draft = draftForEntry(entry);
          if (drag.mode === "crop") {
            var hadValidCrop = validBox(draft.crop);
            draft.crop = box;
            if (!Array.isArray(draft.text_exclusion_boxes) || !draft.text_exclusion_boxes.length) {
              draft.text_exclusion_boxes = [clone(box)];
            }
            if (!hadValidCrop && !Number.isFinite(Number(draft.anchor_y))) {
              draft.anchor_y = box[1];
            }
            state.selectedRegion = { key: drag.key, regionType: "crop", index: null };
          } else {
            if (!Array.isArray(draft.text_exclusion_boxes)) {
              draft.text_exclusion_boxes = [];
            }
            draft.text_exclusion_boxes.push(box);
            state.selectedRegion = { key: drag.key, regionType: "exclude", index: draft.text_exclusion_boxes.length - 1 };
          }
        }
      }
    }
    state.drag = null;
    renderCanvas();
    renderInspector({ refresh: "visual" });
    event.preventDefault();
  }

  function removeSelectedRegion() {
    var selected = state.selectedRegion;
    if (!selected) {
      return;
    }
    var entry = entryForKey(selected.key);
    if (!entry || (entry.source !== "manual" && entry.source !== "candidate")) {
      return;
    }
    var draft = draftForEntry(entry);
    if (selected.regionType === "exclude") {
      draft.text_exclusion_boxes.splice(selected.index, 1);
      state.selectedRegion = null;
      renderCanvas();
      renderInspector({ refresh: "visual" });
      setStatus("排除框已删除");
      return;
    }
    if (selected.regionType === "crop") {
      draft.crop = null;
      state.selectedRegion = null;
      renderCanvas();
      renderInspector({ refresh: "visual" });
      setStatus("裁切框已删除，请重新绘制");
    }
  }

  function addExclusion() {
    var context = selectedVisualContext();
    if (!context || (context.source !== "manual" && context.source !== "candidate")) {
      setError("请先选择可编辑视觉");
      return;
    }
    var draft = context.visual;
    if (!Array.isArray(draft.text_exclusion_boxes)) {
      draft.text_exclusion_boxes = [];
    }
    var box = validBox(draft.crop) ? clone(draft.crop) : [0, 0, 20, 20];
    draft.text_exclusion_boxes.push(box);
    state.selectedRegion = { key: context.key, regionType: "exclude", index: draft.text_exclusion_boxes.length - 1 };
    renderCanvas();
    renderInspector({ refresh: "visual" });
  }

  function syncVisualInput(target) {
    var form = target.closest('[data-form="visual"]');
    var context = selectedVisualContext();
    if (!form || !context) {
      return;
    }
    var draft = context.visual;
    var fieldName = target.getAttribute("data-visual-field");
    if (fieldName === "id" || fieldName === "caption" || fieldName === "kind") {
      draft[fieldName] = target.value;
    } else if (fieldName === "anchor_y") {
      draft.anchor_y = finiteNumber(target.value);
    } else if (fieldName === "order") {
      if (target.value.trim()) {
        draft.order = integerValue(target.value, target.value);
      } else {
        delete draft.order;
      }
    }
    var row = target.closest("[data-geometry]");
    if (row) {
      var type = row.getAttribute("data-geometry");
      var index = row.getAttribute("data-index");
      var box = ["left", "top", "right", "bottom"].map(function (name) {
        return finiteNumber(qs('[data-coordinate="' + name + '"]', row).value);
      });
      if (type === "crop") {
        draft.crop = box;
      } else if (type === "exclude") {
        if (!Array.isArray(draft.text_exclusion_boxes)) {
          draft.text_exclusion_boxes = [];
        }
        draft.text_exclusion_boxes[integerValue(index, 0)] = box;
      }
    }
    renderCanvas();
  }

  async function openExport() {
    clearErrors();
    dom.exportError.textContent = "";
    if (typeof dom.exportDialog.showModal === "function") {
      dom.exportDialog.showModal();
    } else {
      dom.exportDialog.setAttribute("open", "open");
    }
    dom.destination.focus();
  }

  function closeExport() {
    if (typeof dom.exportDialog.close === "function") {
      dom.exportDialog.close();
    } else {
      dom.exportDialog.removeAttribute("open");
    }
  }

  async function exportConfig(event) {
    event.preventDefault();
    clearErrors();
    if (state.busy) {
      return;
    }
    var destination = dom.destination.value.trim();
    if (!destination) {
      dom.exportError.textContent = "目标配置文件路径不能为空";
      return;
    }
    state.busy = true;
    updateBusyState();
    dom.exportError.textContent = "正在导出";
    try {
      await request("/api/export", {
        method: "POST",
        body: {
          destination: destination,
          overwrite: Boolean(dom.overwrite.checked),
          upgrade_v1: Boolean(dom.upgradeV1.checked)
        }
      });
      closeExport();
      setStatus("配置已导出：" + destination);
    } catch (error) {
      dom.exportError.textContent = error.message || "导出失败";
      setError(error.message || "导出失败");
    } finally {
      state.busy = false;
      updateBusyState();
    }
  }

  async function undo() {
    if (state.busy || !state.session || !state.session.can_undo) {
      return;
    }
    state.busy = true;
    clearErrors();
    setStatus("正在撤销最近决定");
    updateBusyState();
    try {
      await request("/api/undo", { method: "POST", body: {} });
      await refreshAfterChange("最近决定已撤销");
    } catch (error) {
      state.busy = false;
      setError(error.message || "撤销失败");
      updateBusyState();
    }
  }

  function onClick(event) {
    var action = event.target.closest("[data-action]");
    if (action) {
      var name = action.getAttribute("data-action");
      if (name === "undo") { undo(); return; }
      if (name === "open-export") { openExport(); return; }
      if (name === "close-export") { closeExport(); return; }
      if (name === "zoom-in") { ZoomIn(); return; }
      if (name === "zoom-out") { ZoomOut(); return; }
      if (name === "previous-page") { movePage(-1); return; }
      if (name === "next-page") { movePage(1); return; }
      if (name === "select-candidate") {
        state.selected = { type: "candidate", id: action.getAttribute("data-candidate-id") };
        state.selectedRegion = null;
        state.inspectorTab = "visual";
        selectWorkspace("review");
        renderAll();
        return;
      }
      if (name === "select-visual") {
        state.selected = { type: "visual", key: action.getAttribute("data-visual-key") };
        state.selectedRegion = null;
        state.inspectorTab = "visual";
        selectWorkspace("review");
        renderAll();
        return;
      }
      if (name === "new-manual") { newManualVisual(); return; }
      if (name === "apply-candidate") { applyCandidate(); return; }
      if (name === "ignore-candidate") { ignoreCandidate(); return; }
      if (name === "save-manual") { saveManual(); return; }
      if (name === "remove-manual") { removeManual(); return; }
      if (name === "accept-structure") { applyStructure(action.getAttribute("data-structure-id")); return; }
      if (name === "batch-accept-structure") { batchAcceptStructure(); return; }
      if (name === "ignore-structure") { ignoreStructure(action.getAttribute("data-structure-id")); return; }
      if (name === "select-structure") {
        state.selected = { type: "structure", id: action.getAttribute("data-structure-id") };
        renderInspector();
        return;
      }
      if (name === "add-exclusion") { addExclusion(); return; }
      if (name === "remove-exclusion") {
        var context = selectedVisualContext();
        var index = integerValue(action.getAttribute("data-index"), -1);
        if (context && index >= 0 && Array.isArray(context.visual.text_exclusion_boxes)) {
          context.visual.text_exclusion_boxes.splice(index, 1);
          state.selectedRegion = null;
          renderCanvas();
          renderInspector({ refresh: "visual" });
        }
        return;
      }
    }
    var pageButton = event.target.closest("[data-page-number]");
    if (pageButton) {
      jumpToPage(pageButton.getAttribute("data-page-number"));
      return;
    }
    var filterButton = event.target.closest("[data-filter]");
    if (filterButton) {
      state.filter = filterButton.getAttribute("data-filter");
      renderQueue();
      return;
    }
    var workspace = event.target.closest("[data-workspace-tab]");
    if (workspace) {
      selectWorkspace(workspace.getAttribute("data-workspace-tab"));
      return;
    }
    var inspectorTab = event.target.closest("[data-inspector-tab]");
    if (inspectorTab) {
      state.inspectorTab = inspectorTab.getAttribute("data-inspector-tab");
      renderInspector();
      return;
    }
    var modeButton = event.target.closest("[data-mode]");
    if (modeButton) {
      state.mode = modeButton.getAttribute("data-mode");
      renderCanvas();
    }
  }

  function onChange(event) {
    var target = event.target;
    if (target.matches("[data-visual-field], [data-geometry] input, [data-coordinate]")) {
      syncVisualInput(target);
      return;
    }
    if (target.id === "zoom-control") {
      setZoom(target.value);
    }
  }

  function onInput(event) {
    var target = event.target;
    if (target.matches("[data-visual-field], [data-geometry] input, [data-coordinate]")) {
      syncVisualInput(target);
    }
  }

  function onSubmit(event) {
    var form = event.target;
    if (form.id === "page-jump-form") {
      event.preventDefault();
      jumpToPage(qs("[name=page]", form).value);
      return;
    }
    if (form.id === "export-form") {
      exportConfig(event);
      return;
    }
    if (form.getAttribute("data-form") === "chapter") {
      event.preventDefault();
      saveChapter(form);
      return;
    }
    if (form.getAttribute("data-form") === "page-review") {
      event.preventDefault();
      savePageReview(form);
    }
  }

  function isEditingTarget(target) {
    return target && ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].indexOf(target.tagName) >= 0;
  }

  function onKeyDown(event) {
    if (event.key === "Escape") {
      if (dom.exportDialog && dom.exportDialog.open) {
        closeExport();
      }
      state.drag = null;
      state.selectedRegion = null;
      renderCanvas();
      return;
    }
    if (state.busy) {
      return;
    }
    if (isEditingTarget(event.target)) {
      return;
    }
    if ((event.ctrlKey || event.metaKey) && (event.key === "z" || event.key === "Z")) {
      event.preventDefault();
      undo();
      return;
    }
    if (event.key === "Delete") {
      event.preventDefault();
      removeSelectedRegion();
      return;
    }
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      movePage(-1);
      return;
    }
    if (event.key === "ArrowRight") {
      event.preventDefault();
      movePage(1);
      return;
    }
    if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      ZoomIn();
      return;
    }
    if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      ZoomOut();
    }
  }

  function bindEvents() {
    document.addEventListener("click", onClick);
    document.addEventListener("change", onChange);
    document.addEventListener("input", onInput);
    document.addEventListener("submit", onSubmit);
    document.addEventListener("keydown", onKeyDown);
    dom.canvasViewport.addEventListener("pointerdown", onCanvasPointerDown);
    window.addEventListener("pointermove", onCanvasPointerMove);
    window.addEventListener("pointerup", onCanvasPointerUp);
    window.addEventListener("pointercancel", onCanvasPointerUp);
  }

  function collectDom() {
    dom.sessionTitle = qs("#session-title");
    dom.pageTotal = qs("#page-total");
    dom.pendingTotal = qs("#pending-total");
    dom.undoButton = qs("#undo-button");
    dom.globalStatus = qs("#global-status");
    dom.globalError = qs("#global-error");
    dom.pageList = qs("#page-list");
    dom.pageQueue = qs("#page-queue");
    dom.queueEmpty = qs("#queue-empty");
    dom.queueCount = qs("#queue-count");
    dom.canvasToolbar = qs(".canvas-toolbar");
    dom.canvasViewport = qs("#canvas-viewport");
    dom.canvasFrame = qs("#canvas-frame");
    dom.currentPageNumber = qs("#current-page-number");
    dom.currentPageMeta = qs("#current-page-meta");
    dom.currentPageStatus = qs("#current-page-status");
    dom.canvasCoordinates = qs("#canvas-coordinates");
    dom.canvasSelectionStatus = qs("#canvas-selection-status");
    dom.zoomValue = qs("#zoom-value");
    dom.zoomControl = qs("#zoom-control");
    dom.pagePosition = qs("#page-position");
    dom.inspectorTabs = qs("#inspector-tabs");
    dom.inspectorContent = qs("#inspector-content");
    dom.exportDialog = qs("#export-dialog");
    dom.exportError = qs("#export-error");
    dom.destination = qs("#destination");
    dom.overwrite = qs("#overwrite");
    dom.upgradeV1 = qs("#upgrade-v1");
  }

  async function start() {
    collectDom();
    bindEvents();
    renderIcons(document);
    setStatus("正在连接本地复核服务");
    try {
      await loadSession();
      if (state.session.pages.length) {
        await loadPage(state.session.pages[state.pageIndex].number);
      } else {
        renderAll();
        setStatus("当前没有页面");
      }
    } catch (error) {
      renderQueue();
      renderCanvas();
      setError(error.message || "无法加载复核数据");
      setStatus("复核服务未就绪");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  } else {
    start();
  }
}());
