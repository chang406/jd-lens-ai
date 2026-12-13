/* JD-Lens v2 화면. 빌드 단계 없음.
 * 보안: 데이터는 모두 textContent / DOM API로만 그린다 (HTML 문자열 삽입 금지).
 * 인용 글자는 report.posting / report.materials 에서 ID로 꺼낸다 (DECISION A2).
 * 신호 점수 숫자는 화면에 보이지 않는다 (이유만 말로).
 */
(function () {
  "use strict";

  var LEVEL = { strong: "강함", medium: "보통" };
  var CLS = { unique: "고유", common: "공통", info: "정보" };
  var VERDICT = { proven: "증명됨", partial: "일부", missing: "없음" };
  var SECTION = { intro: "회사·팀 소개", duties: "주요 업무", required: "자격 요건", preferred: "우대 사항", etc: "기타" };
  var SECTION_ORDER = ["intro", "duties", "required", "preferred", "etc"];
  var BREAKDOWN = {
    emphasis: "강조 표현이 있습니다",
    position: "회사·팀 소개 또는 주요 업무에 나옵니다",
    making: "산출물을 직접 만드는 일입니다",
    repeat: "같은 주제가 여러 섹션에 반복됩니다",
    specific: "회사 환경·제약이나 기준선에 없는 기술이 나옵니다",
    preferred_only: "우대 사항에만 나옵니다"
  };
  var RULES = {
    V1: "공고 근거 없음", V2: "외부 근거 불일치", V3: "날짜 문제", V4: "공통 문장만으로 된 신호",
    V5: "내 자료 근거 없음", V6: "원문에 없는 내용", V7: "제안 연결·기간 문제"
  };

  var state = { mode: "basic", report: null, inputTab: "url", busy: false };

  // ---------------------------------------------------------------- DOM 도우미

  function $(id) { return document.getElementById(id); }

  /** el("div", {className: "x", onclick: fn}, "텍스트", childNode, [배열]) */
  function el(tag, props) {
    var node = document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (k) {
        var v = props[k];
        if (v === undefined || v === null || v === false) return;
        if (k === "className") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k.slice(0, 2) === "on" && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (k === "dataset") Object.keys(v).forEach(function (d) { node.dataset[d] = v[d]; });
        else node.setAttribute(k, v === true ? "" : String(v));
      });
    }
    for (var i = 2; i < arguments.length; i++) append(node, arguments[i]);
    return node;
  }

  function append(node, child) {
    if (child === undefined || child === null || child === false) return;
    if (Array.isArray(child)) { child.forEach(function (c) { append(node, c); }); return; }
    node.appendChild(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function show(node, on) { node.hidden = !on; }

  function sentText(report, sid) {
    var list = (report.posting && report.posting.sentences) || [];
    for (var i = 0; i < list.length; i++) if (list[i].sent_id === sid) return list[i].text;
    return null;
  }

  function lineText(report, lid) {
    var lines = (report.materials && report.materials.lines) || [];
    for (var i = 0; i < lines.length; i++) if (lines[i].line_id === lid) return lines[i].text;
    return null;
  }

  function signalName(report, sid) {
    var sigs = report.signals || [];
    for (var i = 0; i < sigs.length; i++) if (sigs[i].signal_id === sid) return sigs[i].name;
    return sid;
  }

  function sentDomId(sid) { return "sent-" + String(sid).replace(/[^A-Za-z0-9_-]/g, "_"); }

  // ---------------------------------------------------------------- API

  function readError(res) {
    return res.json().then(function (body) { return body; }, function () { return {}; }).then(function (body) {
      var err = new Error((body && body.error) || "요청을 처리하지 못했습니다. (" + res.status + ")");
      err.status = res.status;
      err.body = body || {};
      throw err;
    });
  }

  function postJSON(url, payload) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload),
      credentials: "same-origin"
    }).then(function (res) { return res.ok ? res : readError(res); });
  }

  // ---------------------------------------------------------------- 모드

  function setMode(mode) {
    state.mode = mode === "ai" ? "ai" : "basic";
    var badge = $("mode-badge");
    badge.textContent = state.mode === "ai" ? "AI 모드" : "기본 모드";
    badge.classList.toggle("badge-ai", state.mode === "ai");
    var trends = $("opt-trends");
    trends.disabled = state.mode !== "ai";
    if (trends.disabled) trends.checked = false;
    $("trends-hint").textContent = state.mode === "ai"
      ? "공개 웹 자료에서 최근 6개월 소식을 찾아 출처·날짜와 함께 보여 드립니다."
      : "회사 동향은 AI 모드에서만 쓸 수 있습니다. 이 서버는 기본 모드로 동작합니다.";
    syncOptionRows();
  }

  function loadMode() {
    fetch("/healthz", { headers: { "Accept": "application/json" } })
      .then(function (r) { return r.ok ? r.json() : { mode: "basic" }; })
      .then(function (b) { setMode(b.mode); }, function () { setMode("basic"); });
  }

  // ---------------------------------------------------------------- 입력 폼

  function selectTab(name, focus) {
    state.inputTab = name;
    [["url", "tab-url", "panel-url"], ["text", "tab-text", "panel-text"]].forEach(function (t) {
      var on = t[0] === name;
      var tab = $(t[1]);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      $(t[2]).hidden = !on;
      if (on && focus) tab.focus();
    });
  }

  function syncOptionRows() {
    show($("weeks-row"), $("opt-proposals").checked);
    show($("company-row"), $("opt-trends").checked && !$("opt-trends").disabled);
  }

  function setBusy(on, msg) {
    state.busy = on;
    var btn = $("analyze-btn");
    btn.disabled = on;
    btn.setAttribute("aria-busy", on ? "true" : "false");
    btn.textContent = on ? "분석 중…" : "분석하기";
    $("form-status").textContent = msg || "";
  }

  function showFormError(msg) {
    var box = $("form-error");
    box.textContent = msg || "";
    box.hidden = !msg;
  }

  function collectOptions() {
    return {
      prep_weeks: parseInt($("opt-weeks").value, 10) || 2,
      want_proposals: $("opt-proposals").checked,
      want_trends: $("opt-trends").checked && !$("opt-trends").disabled,
      company: $("opt-company").value.trim() || null
    };
  }

  function onSubmit(ev) {
    ev.preventDefault();
    if (state.busy) return;
    showFormError("");
    var url = $("posting-url").value.trim();
    var text = $("posting-text").value.trim();
    var useUrl = state.inputTab === "url";
    if (useUrl && !url) { showFormError("공고 주소를 넣어 주세요."); $("posting-url").focus(); return; }
    if (!useUrl && !text) { showFormError("공고 내용을 붙여넣어 주세요."); $("posting-text").focus(); return; }

    var opts = collectOptions();
    var materials = $("materials-text").value.trim();
    var files = $("materials-files").files;
    var req;
    if (files && files.length) {
      var fd = new FormData();
      if (useUrl) fd.append("url", url); else fd.append("text", text);
      if (materials) fd.append("materials", materials);
      fd.append("prep_weeks", String(opts.prep_weeks));
      fd.append("want_proposals", opts.want_proposals ? "true" : "false");
      fd.append("want_trends", opts.want_trends ? "true" : "false");
      if (opts.company) fd.append("company", opts.company);
      for (var i = 0; i < files.length; i++) fd.append("files", files[i], files[i].name);
      req = fetch("/api/analyze/upload", { method: "POST", body: fd, credentials: "same-origin" })
        .then(function (res) { return res.ok ? res : readError(res); });
    } else {
      var payload = Object.assign({}, opts, { materials: materials || null });
      if (useUrl) payload.url = url; else payload.text = text;
      req = postJSON("/api/analyze", payload);
    }

    setBusy(true, useUrl ? "공고를 가져와 분석하고 있습니다…" : "분석하고 있습니다…");
    req.then(function (res) { return res.json(); })
      .then(function (report) {
        setBusy(false, "분석이 끝났습니다.");
        renderReport(report);
      })
      .catch(function (err) {
        setBusy(false, "");
        var msg = err && err.message ? err.message : "요청을 처리하지 못했습니다.";
        if (err && err.body && err.body.need_text) {
          selectTab("text", false);
          msg += " 텍스트 붙여넣기 칸으로 바꿔 두었습니다.";
          showFormError(msg);
          $("posting-text").focus();
          return;
        }
        showFormError(msg);
      });
  }

  // ---------------------------------------------------------------- 결과

  function renderReport(report) {
    state.report = report;
    if (report.mode) setMode(report.mode === "ai" ? "ai" : state.mode);
    renderMeta(report);
    renderNotices(report);
    renderSignals(report);
    renderDiagnosis(report);
    renderProposals(report);
    renderRewrites(report);
    renderTrends(report);
    renderMap(report);
    renderExcluded(report);
    renderUsage(report);
    clear($("chat-log"));
    show($("results"), true);
    $("results-title").focus();
  }

  function fmtDate(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }

  function renderMeta(report) {
    var p = report.posting || {};
    var parts = [];
    if (p.title) parts.push(p.title);
    parts.push("기준일 " + fmtDate(report.generated_at));
    parts.push(report.mode === "ai" ? "AI 모드" : "기본 모드");
    var meta = $("report-meta");
    clear(meta);
    append(meta, parts.join(" · "));
    if (p.source_url && /^https?:\/\//i.test(p.source_url)) {
      append(meta, [" · ", el("a", { href: p.source_url, target: "_blank", rel: "noopener noreferrer" }, "원문 공고")]);
    }
  }

  function renderNotices(report) {
    var ul = $("notices");
    clear(ul);
    (report.notices || []).forEach(function (n) { ul.appendChild(el("li", { className: "alert alert-info" }, n)); });
  }

  function judgementMap(report) {
    var m = {};
    (report.judgements || []).forEach(function (j) { m[j.sent_id] = j; });
    return m;
  }

  function renderSignals(report) {
    var box = $("signals");
    clear(box);
    var sigs = report.signals || [];
    if (!sigs.length) {
      box.appendChild(el("p", { className: "empty" }, "이 공고에서 두드러지는 신호를 찾지 못했습니다. 공고 문장 지도에서 문장별 판정을 확인해 주세요."));
      return;
    }
    sigs.forEach(function (s) {
      var quotes = el("ul", { className: "evidence" });
      (s.sent_ids || []).forEach(function (sid) {
        var t = sentText(report, sid);
        if (t === null) return;
        quotes.appendChild(el("li", null,
          el("q", null, t), " ",
          el("span", { className: "verified", title: "공고 원문에서 그대로 가져온 문장입니다" }, "원문 확인됨"),
          " ", el("span", { className: "section-tag" }, SECTION[sid.split("-")[0]] || "")));
      });
      var reasons = el("ul", { className: "reasons" });
      Object.keys(s.breakdown || {}).forEach(function (k) {
        if (BREAKDOWN[k]) reasons.appendChild(el("li", null, BREAKDOWN[k]));
      });
      var card = el("article", {
        className: "signal level-" + (s.level === "strong" ? "strong" : "medium"),
        dataset: { signal: s.signal_id }
      },
        el("div", { className: "signal-head" },
          el("span", { className: "badge level " + (s.level === "strong" ? "level-strong" : "level-medium") }, LEVEL[s.level] || "보통"),
          el("h4", null, s.name),
          s.named_by === "ai" ? el("span", { className: "badge badge-soft" }, "AI 이름") : null),
        quotes,
        reasons.childNodes.length ? el("div", { className: "why" }, el("span", { className: "why-label" }, "이렇게 본 이유"), reasons) : null,
        el("button", {
          type: "button", className: "btn btn-small",
          "aria-pressed": "false",
          onclick: function (ev) { toggleHighlight(s, ev.currentTarget); }
        }, "문장 지도에서 보기"));
      box.appendChild(card);
    });
  }

  function toggleHighlight(signal, btn) {
    var already = btn.getAttribute("aria-pressed") === "true";
    document.querySelectorAll(".sentence.hl").forEach(function (n) { n.classList.remove("hl"); });
    document.querySelectorAll("#signals button[aria-pressed]").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
    if (already) return;
    btn.setAttribute("aria-pressed", "true");
    var first = null;
    (signal.sent_ids || []).forEach(function (sid) {
      var n = $(sentDomId(sid));
      if (n) { n.classList.add("hl"); if (!first) first = n; }
    });
    if (first) { first.scrollIntoView({ behavior: "smooth", block: "center" }); }
  }

  function scrollToSentence(sid) {
    var n = $(sentDomId(sid));
    if (!n) return;
    document.querySelectorAll(".sentence.hl").forEach(function (x) { x.classList.remove("hl"); });
    n.classList.add("hl");
    n.scrollIntoView({ behavior: "smooth", block: "center" });
    var summary = n.querySelector("summary");
    if (summary) summary.focus();
  }

  function renderMap(report) {
    var box = $("sentence-map");
    clear(box);
    var jm = judgementMap(report);
    var bySection = {};
    ((report.posting && report.posting.sentences) || []).forEach(function (s) {
      (bySection[s.section] = bySection[s.section] || []).push(s);
    });
    SECTION_ORDER.forEach(function (sec) {
      var list = bySection[sec];
      if (!list || !list.length) return;
      var ol = el("ol", { className: "sentences" });
      list.forEach(function (s) {
        var j = jm[s.sent_id] || { cls: "info", reason: "판정 없음" };
        var cls = CLS[j.cls] ? j.cls : "info";
        var detail = el("div", { className: "sent-detail" },
          el("p", null, el("strong", null, "판정 이유: "), j.reason || ""),
          (j.matched_items && j.matched_items.length) ? el("p", null, el("strong", null, "일치한 기준선 항목: "), j.matched_items.join(", ")) : null);
        ol.appendChild(el("li", { id: sentDomId(s.sent_id), className: "sentence cls-bg-" + cls, dataset: { sid: s.sent_id } },
          el("details", null,
            el("summary", { title: j.reason || "" },
              el("span", { className: "cls cls-" + cls }, CLS[cls]), " ",
              el("span", { className: "sent-text" }, s.text)),
            detail)));
      });
      box.appendChild(el("section", { className: "map-section" }, el("h4", null, SECTION[sec] || sec), ol));
    });
  }

  function renderDiagnosis(report) {
    var card = $("diagnosis-card");
    var diags = report.diagnoses || [];
    if (!report.materials || !diags.length) { show(card, false); return; }
    show(card, true);
    var cov = report.coverage;
    $("coverage").textContent = cov
      ? "강한 신호 " + cov.strong_total + "개 중 " + cov.strong_proven + "개 증명" + (cov.strong_partial ? ", " + cov.strong_partial + "개 일부" : "")
      : "";
    var tbody = $("diagnosis-table").querySelector("tbody");
    clear(tbody);
    diags.forEach(function (d) {
      var lines = el("ul", { className: "evidence-lines" });
      (d.line_ids || []).forEach(function (lid) {
        var t = lineText(report, lid);
        if (t === null) return;
        lines.appendChild(el("li", null, el("span", { className: "line-no" }, lid + "번 줄"), " ", el("q", null, t)));
      });
      var cell = el("td", null, lines.childNodes.length ? lines : el("span", { className: "muted" }, "근거 줄 없음"),
        d.note ? el("p", { className: "note" }, d.note) : null);
      var v = VERDICT[d.verdict] ? d.verdict : "missing";
      tbody.appendChild(el("tr", null,
        el("th", { scope: "row" }, signalName(report, d.signal_id)),
        el("td", null, el("span", { className: "chip verdict-" + v }, VERDICT[v])),
        cell));
    });
  }

  function renderProposals(report) {
    var card = $("proposals-card");
    var box = $("proposals");
    clear(box);
    var props = report.proposals || [];
    show(card, props.length > 0);
    props.forEach(function (p) {
      var plan = el("ol", { className: "plan" });
      (p.weekly_plan || []).forEach(function (w, i) { plan.appendChild(el("li", null, /^\s*\d+\s*주차/.test(w) ? null : el("strong", null, (i + 1) + "주차 "), w)); });
      var done = el("ul", { className: "checklist" });
      (p.done_criteria || []).forEach(function (c) { done.appendChild(el("li", null, c)); });
      var dels = el("ul", null);
      (p.deliverables || []).forEach(function (c) { dels.appendChild(el("li", null, c)); });
      var linked = (p.signal_ids || []).map(function (sid) { return signalName(report, sid); }).join(", ");
      box.appendChild(el("article", { className: "proposal" },
        el("div", { className: "signal-head" },
          el("span", { className: "badge " + (p.kind === "reinforce" ? "badge-reinforce" : "badge-new") }, p.kind === "reinforce" ? "보강안" : "새 프로젝트"),
          el("h4", null, p.title),
          el("span", { className: "badge badge-soft" }, p.weeks + "주")),
        el("p", { className: "one-liner" }, p.one_liner),
        el("p", null, el("strong", null, "왜 이 공고에: "), p.why),
        linked ? el("p", { className: "muted" }, "연결된 신호: " + linked) : null,
        dels.childNodes.length ? el("div", null, el("h5", null, "결과물"), dels) : null,
        el("div", null, el("h5", null, "주차별 계획"), plan),
        el("div", null, el("h5", null, "완료 기준"), done)));
    });
  }

  function renderRewrites(report) {
    var card = $("rewrites-card");
    var box = $("rewrites");
    clear(box);
    var list = report.rewrites || [];
    show(card, list.length > 0);
    list.forEach(function (r) {
      var before = lineText(report, r.line_id);
      box.appendChild(el("div", { className: "rewrite" },
        el("p", null, el("span", { className: "line-no" }, "고치기 전 (" + r.line_id + "번 줄)"), " ", el("q", null, before === null ? "" : before)),
        el("p", null, el("span", { className: "line-no" }, "고친 뒤"), " ", r.after)));
    });
  }

  function renderTrends(report) {
    var facts = report.facts || [];
    var hyps = report.hypotheses || [];
    show($("trends-card"), facts.length > 0 || hyps.length > 0);
    var ul = $("facts");
    clear(ul);
    facts.forEach(function (f) {
      var link = /^https?:\/\//i.test(f.url || "")
        ? el("a", { href: f.url, target: "_blank", rel: "noopener noreferrer" }, "출처")
        : null;
      ul.appendChild(el("li", { className: "fact" },
        el("div", { className: "fact-head" },
          el("time", { datetime: f.published_at }, f.published_at),
          f.stale ? el("span", { className: "badge badge-stale" }, "지난 소식") : null,
          link),
        el("p", null, f.summary),
        f.quote ? el("blockquote", null, f.quote) : null));
    });
    var hu = $("hypotheses");
    clear(hu);
    hyps.forEach(function (h) {
      hu.appendChild(el("li", null, el("span", { className: "badge badge-hyp" }, "가설"), " ", h.text));
    });
    show($("hypotheses-wrap"), hyps.length > 0);
  }

  function renderExcluded(report) {
    var list = report.excluded || [];
    var card = $("excluded-card");
    show(card, list.length > 0);
    $("excluded-summary").textContent = "제외 " + list.length + "건";
    var ul = $("excluded");
    clear(ul);
    list.forEach(function (v) {
      ul.appendChild(el("li", null, el("span", { className: "chip" }, (RULES[v.rule] || v.rule)), " ", v.reason));
    });
  }

  function renderUsage(report) {
    var u = report.usage || {};
    var on = report.mode === "ai";
    show($("usage-card"), on);
    var dl = $("usage");
    clear(dl);
    if (!on) return;
    var rows = [
      ["AI 호출", (u.llm_calls || 0) + "회"],
      ["입력 토큰", String(u.input_tokens || 0)],
      ["출력 토큰", String(u.output_tokens || 0)],
      ["웹 검색", (u.web_searches || 0) + "회"],
      ["연 페이지", (u.pages_fetched || 0) + "개"],
      ["비용 (USD)", "$" + Number(u.cost_usd || 0).toFixed(4) + " / 상한 $" + Number(u.budget_usd || 0).toFixed(2)]
    ];
    if (u.budget_exhausted) rows.push(["상태", "비용 상한에 닿아 남은 AI 단계를 건너뛰었습니다"]);
    rows.forEach(function (r) { dl.appendChild(el("div", null, el("dt", null, r[0]), el("dd", null, r[1]))); });
  }

  // ---------------------------------------------------------------- 대화

  function onChat(ev) {
    ev.preventDefault();
    var input = $("chat-input");
    var q = input.value.trim();
    if (!q || !state.report) return;
    var btn = $("chat-btn");
    btn.disabled = true;
    var log = $("chat-log");
    log.appendChild(el("div", { className: "msg msg-q" }, el("span", { className: "who" }, "질문"), q));
    var pending = el("div", { className: "msg msg-a pending" }, "답을 찾고 있습니다…");
    log.appendChild(pending);
    var report = state.report;
    postJSON("/api/chat", { posting: report.posting, question: q })
      .then(function (r) { return r.json(); })
      .then(function (ans) {
        var chips = el("div", { className: "chips" });
        (ans.sent_ids || []).forEach(function (sid) {
          var t = sentText(report, sid);
          if (t === null) return;
          chips.appendChild(el("button", {
            type: "button", className: "chip chip-sent", title: "문장 지도에서 보기",
            onclick: function () { scrollToSentence(sid); }
          }, t));
        });
        var node = el("div", { className: "msg msg-a" + (ans.found ? "" : " not-found") },
          el("span", { className: "who" }, ans.answered_by === "ai" ? "답 (AI)" : "답"),
          el("p", null, ans.answer),
          (ans.notices || []).length ? el("div", { className: "muted" }, (ans.notices || []).map(function (n) { return el("p", { className: "muted" }, n); })) : null,
          chips.childNodes.length ? el("div", null, el("span", { className: "muted" }, "근거 문장"), chips) : null);
        log.replaceChild(node, pending);
        input.value = "";
      })
      .catch(function (err) {
        log.replaceChild(el("div", { className: "msg msg-a alert-error" }, err.message || "답을 받지 못했습니다."), pending);
      })
      .then(function () { btn.disabled = false; input.focus(); });
  }

  // ---------------------------------------------------------------- 내려받기

  function saveBlob(blob, name) {
    var url = URL.createObjectURL(blob);
    var a = el("a", { href: url, download: name });
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function onDownloadJson() {
    if (!state.report) return;
    saveBlob(new Blob([JSON.stringify(state.report, null, 2)], { type: "application/json" }), "jd-lens-report.json");
  }

  function onDownloadMd() {
    if (!state.report) return;
    var btn = $("dl-md");
    btn.disabled = true;
    postJSON("/api/report.md", { report: state.report })
      .then(function (r) { return r.blob(); })
      .then(function (b) { saveBlob(b, "jd-lens-report.md"); })
      .catch(function (err) { showFormError(err.message || "Markdown을 만들지 못했습니다."); })
      .then(function () { btn.disabled = false; });
  }

  // ---------------------------------------------------------------- 시작

  function init() {
    $("tab-url").addEventListener("click", function () { selectTab("url", false); });
    $("tab-text").addEventListener("click", function () { selectTab("text", false); });
    document.querySelector(".tabs").addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowRight" || ev.key === "ArrowLeft" || ev.key === "Home" || ev.key === "End") {
        ev.preventDefault();
        selectTab(state.inputTab === "url" ? "text" : "url", true);
      }
    });
    $("posting-text").addEventListener("input", function () {
      $("posting-count").textContent = $("posting-text").value.length.toLocaleString("ko-KR");
    });
    $("opt-proposals").addEventListener("change", syncOptionRows);
    $("opt-trends").addEventListener("change", syncOptionRows);
    $("analyze-form").addEventListener("submit", onSubmit);
    $("chat-form").addEventListener("submit", onChat);
    $("dl-md").addEventListener("click", onDownloadMd);
    $("dl-json").addEventListener("click", onDownloadJson);
    selectTab("url", false);
    syncOptionRows();
    loadMode();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
