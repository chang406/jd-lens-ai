/* JD-Lens 화면. 빌드 단계 없음.
 * 보안: 데이터는 모두 textContent / DOM API로만 그린다 (HTML 문자열 삽입 금지).
 * 인용 글자는 report.posting / report.materials 에서 ID로 꺼낸다 (DECISION A2).
 * 신호 점수 숫자는 화면에 보이지 않는다 (이유만 말로).
 */
(function () {
  "use strict";

  var LEVEL = { strong: "강함", medium: "보통" };
  var CLS = { unique: "고유", common: "공통", info: "정보" };
  // 판정은 "자료에 근거 문장이 보이는가"만 본다: 실력 평가처럼 읽히지 않게 쓴다 (A47)
  var VERDICT = { proven: "내 자료에 있음", partial: "일부 있음", missing: "안 적혀 있음" };
  var LINES_SHOWN = 2; // 근거 줄은 이만큼만 먼저 보이고 나머지는 접는다
  var HIRING_KIND = { entry: "지원 자격", employment: "고용 형태" };
  var GATE_KIND = { experience: "경력", education: "학력", other: "조건" };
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
    V5: "내 자료 근거 없음", V6: "원문에 없는 내용", V7: "제안 연결·완료 기준 문제"
  };
  var QUOTES_SHOWN = 4;  // "근거 보기"를 펼친 뒤 한 번에 보이는 근거 수

  // 체험용 합성 공고·이력서 (실제 회사·인물과 관계없음)

  var state = { dev: false, mode: "basic", report: null, files: { posting: [], materials: [] }, job: null, busy: false, chatVisible: false };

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

  function reducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  /** 접힌 카드(details) 안에 있으면 바깥 카드까지 모두 펼친다. */
  function reveal(node) {
    var d = node && node.closest ? node.closest("details") : null;
    while (d) {
      d.open = true;
      d = d.parentElement ? d.parentElement.closest("details") : null;
    }
  }

  function setCount(id, text) {
    var n = $(id);
    if (n) n.textContent = text || "";
  }

  function scrollAndFocus(target, focusNode, block) {
    if (!target) return;
    reveal(target);
    target.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: block || "start" });
    if (focusNode) focusNode.focus({ preventScroll: true });
  }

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

  function sectionOf(sid) { return SECTION[String(sid).split("-")[0]] || ""; }

  /** 공고 원문 인용 한 줄 (강조 규칙 B, DECISION A38): 위에 "공고 원문 · 섹션" 출처, 아래 원문 문장.
   *  원문을 보여 주는 곳은 모두 이 모양을 쓴다 (li.src-quote 안에 넣는다). */
  function quoteParts(sid, t) {
    return [el("span", { className: "quote-src", title: "공고 원문에서 그대로 가져와 코드로 맞춰 본 문장입니다" },
      el("span", { className: "verified" }, "공고 원문"), " · ", el("span", { className: "section-tag" }, sectionOf(sid))),
      el("q", { className: "quote-text" }, t)];
  }

  function postingQuote(report, sid) {
    var t = sentText(report, sid);
    if (t === null) return null;
    return quoteParts(sid, t);
  }

  /** 헤드라인의 '…' 안 신호 이름에 형광펜 (강조 규칙 A). 문자열을 나눠 노드로만 만든다. */
  function markedHeadline(text, points) {
    var levels = {};
    (points || []).forEach(function (pt) { if (pt && pt.name) levels[pt.name] = pt.level === "strong" ? "strong" : "medium"; });
    var out = [];
    var re = /'([^']{1,80})'/g, last = 0, m;
    while ((m = re.exec(text || "")) !== null) {
      if (!levels[m[1]]) continue;
      if (m.index > last) out.push(text.slice(last, m.index));
      out.push("'", el("span", { className: "mark mark-" + levels[m[1]] }, m[1]), "'");
      last = m.index + m[0].length;
    }
    if (last < (text || "").length) out.push(text.slice(last));
    return out;
  }

  /** 내 자료 근거 줄: 앞의 몇 줄만 보이고 나머지는 접는다 (A47). */
  function materialLines(report, lineIds) {
    var items = [];
    (lineIds || []).forEach(function (lid) {
      var t = lineText(report, lid);
      if (t === null) return;
      items.push(el("li", null, el("span", { className: "line-no" }, lid + "번 줄"), el("q", null, t)));
    });
    if (!items.length) return null;
    var box = el("div", { className: "evidence-box" }, el("ul", { className: "evidence-lines" }, items.slice(0, LINES_SHOWN)));
    var rest = items.slice(LINES_SHOWN);
    if (rest.length) {
      box.appendChild(el("details", { className: "sub-fold" },
        el("summary", null, "근거 " + rest.length + "줄 더 보기"),
        el("ul", { className: "evidence-lines" }, rest)));
    }
    return box;
  }

  /** 판정 태그: 아이콘(✓ · 반원 · 점선 원)과 글자. 색만으로 구분하지 않는다. 누르는 기능은 없다 (A47). */
  function verdictTag(verdict, count) {
    var v = VERDICT[verdict] ? verdict : "missing";
    return el("span", { className: "v-tag v-" + v }, el("span", { className: "v-ico", "aria-hidden": "true" }),
      VERDICT[v] + (count === undefined ? "" : " " + count));
  }

  /** 첫 문장은 굵게, 나머지는 보통 글씨로. focus는 첫 문장이나 나머지에서 한 곳만 형광펜 (A47). */
  function leadText(text, focus) {
    text = String(text || "");
    var m = /^[\s\S]{4,200}?[.!?](?=\s)/.exec(text);
    var lead = m ? m[0] : text, rest = m ? text.slice(m[0].length) : "", used = false;
    function marked(t) {
      var at = focus && !used ? t.indexOf(focus) : -1;
      if (at < 0) return [t];
      used = true;
      return [t.slice(0, at), el("span", { className: "mark" }, focus), t.slice(at + focus.length)];
    }
    return [el("strong", { className: "lead" }, marked(lead)), rest ? el("span", null, marked(rest)) : null];
  }

  /** 고친 문장에서 사용자가 채울 빈칸을 눈에 띄게. */
  function withBlanks(text) {
    var out = [], re = /\[채워 넣기(?::\s{0,3})?([^\]]{0,80})\]/g, last = 0, m;
    while ((m = re.exec(text || "")) !== null) {
      if (m.index > last) out.push(text.slice(last, m.index));
      out.push(el("span", { className: "blank" }, "채워 넣기" + (m[1] ? ": " + m[1] : "")));
      last = m.index + m[0].length;
    }
    if (last < (text || "").length) out.push(text.slice(last));
    return out;
  }

  // ---------------------------------------------------------------- API

  function readError(res) {
    return res.json().then(function (body) { return body; }, function () { return {}; }).then(function (body) {
      var err = new Error((body && body.error) || "요청을 처리하지 못했습니다. (" + res.status + ")");
      err.status = res.status;
      err.body = body || {};
      var ra = parseInt(res.headers.get("Retry-After") || "", 10);
      if (!isNaN(ra) && ra > 0) err.retryAfter = ra;
      throw err;
    });
  }

  function errorText(err, fallback) {
    if (err && err.status === 429) {
      return err.retryAfter
        ? "요청이 너무 많습니다. " + err.retryAfter + "초 뒤에 다시 시도해 주세요."
        : "요청이 너무 많습니다. 잠시 뒤에 다시 시도해 주세요.";
    }
    return (err && err.message) || fallback;
  }

  var NDJSON = "application/x-ndjson";

  /** 한 줄에 하나씩 오는 JSON을 받는 대로 onEvent에 넘긴다. 다 받으면 끝난다. */
  function readEvents(res, onEvent) {
    var reader = res.body.getReader();
    var decoder = new TextDecoder();
    var rest = "";
    function take(text) {
      var lines = (rest + text).split("\n");
      rest = lines.pop();
      lines.forEach(function (ln) { if (ln.trim()) onEvent(JSON.parse(ln)); });
    }
    function next() {
      return reader.read().then(function (r) {
        if (r.done) { take(decoder.decode() + "\n"); return; }
        take(decoder.decode(r.value, { stream: true }));
        return next();
      });
    }
    return next();
  }

  function postJSON(url, payload, extra) {
    return fetch(url, Object.assign({
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": (extra && extra.accept) || "application/json" },
      body: JSON.stringify(payload),
      credentials: "same-origin"
    }, extra && extra.signal ? { signal: extra.signal } : {})).then(function (res) { return res.ok ? res : readError(res); });
  }

  // ---------------------------------------------------------------- 모드

  function setMode(mode) {
    state.mode = mode === "ai" ? "ai" : "basic";
    var badge = $("mode-badge");
    badge.textContent = state.mode === "ai" ? "AI 모드" : "기본 모드";
    badge.classList.toggle("badge-ai", state.mode === "ai");
    show(badge, state.dev);  // 쓰는 사람이 고를 수 없는 설정이라 개발 모드에서만 보인다 (A45)
    var trends = $("opt-trends");
    trends.disabled = state.mode !== "ai";
    if (trends.disabled) trends.checked = false;
    show($("trends-row"), state.mode === "ai");
    show($("image-pdf-hint"), state.mode === "ai");
    syncOptionRows();
  }

  function loadMode() {
    fetch("/healthz", { headers: { "Accept": "application/json" } })
      .then(function (r) { return r.ok ? r.json() : { mode: "basic" }; })
      .then(function (b) { state.dev = !!b.dev; setMode(b.mode); }, function () { setMode("basic"); });
  }

  // ---------------------------------------------------------------- 입력 폼

  // 공고와 내 자료가 같은 입력 상자를 쓴다: 글·링크는 칸에, 파일은 끌어다 놓거나 고르기 (DECISION A41).
  // 링크인지 글인지는 서버(intake/source.py)가 정한다. 여기 정규식은 "링크로 읽을게요" 안내용이다.
  var FILE_EXTS = [".pdf", ".docx", ".txt", ".md"];
  var MAX_FILES = { posting: 1, materials: 5 };
  var MAX_TOTAL_BYTES = 20 * 1024 * 1024 - 256 * 1024;  // 서버 상한에서 글 칸 몫을 남긴다
  var MAX_LINKS = 3;
  var LINK_RE = /https?:\/\/[^\s<>"'“”]{3,2048}/gi;
  var BARE_LINK_RE = /^(?:[A-Za-z0-9-]{1,63}\.){1,5}[A-Za-z]{2,24}\/\S{0,2000}$|^www\.(?:[A-Za-z0-9-]{1,63}\.){1,5}[A-Za-z]{2,24}$/;
  var LINK_LINE_RE = /^\s*(?:(?:[-*•·]\s{0,3})?[^\s:：\/][^:：\/\n]{0,19}[:：]\s{0,3})?<?https?:\/\/[^\s<>]{4,2000}>?\s*$/i;

  /** 공고 칸의 글이 사실상 링크 하나뿐이면 그 주소, 아니면 null. */
  function postingLink() {
    var t = $("posting-text").value.trim();
    if (!t || t.length > 8192) return null;
    if (BARE_LINK_RE.test(t)) return "https://" + t;
    var m = t.match(LINK_RE);
    return m && m.length === 1 && t.replace(LINK_RE, "").trim().length <= 150 ? m[0] : null;
  }

  function hostOf(url) {
    try { return new URL(url).host; } catch (e) { return url; }
  }

  function setKindLine(which, text) {
    var p = $(which + "-kind");
    if (p.textContent !== text) p.textContent = text;
    p.hidden = !text;
  }

  function updateKinds() {
    var link = state.files.posting.length ? null : postingLink();
    setKindLine("posting", link ? "링크네요. " + hostOf(link) + " 페이지를 열어서 읽을게요." : "");
    show($("posting-count-wrap"), !link && !state.files.posting.length);
    var n = $("materials-text").value.split("\n").filter(function (ln) { return LINK_LINE_RE.test(ln); }).length;
    setKindLine("materials", !n ? "" : n > MAX_LINKS
      ? "링크가 " + n + "개예요. 앞의 " + MAX_LINKS + "개만 열어서 읽을게요."
      : "링크 " + n + "개를 열어서 읽을게요.");
  }

  function fileExt(name) {
    var m = /\.[A-Za-z0-9]{1,8}$/.exec(name || "");
    return m ? m[0].toLowerCase() : "";
  }

  function fileSize(n) {
    return n >= 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + "MB" : Math.max(1, Math.round(n / 1024)) + "KB";
  }

  /** 올리기 전에 알 수 있는 문제는 바로 알려 준다. 괜찮으면 null. */
  function fileProblem(file) {
    var ext = fileExt(file.name);
    if (FILE_EXTS.indexOf(ext) < 0) {
      if (/^\.(png|jpe?g|webp|gif|heic)$/.test(ext)) return "이미지 속 글자는 아직 읽지 못해요. 내용을 글로 붙여넣어 주세요.";
      if (/^\.(hwpx?|doc|pptx?|key|pages)$/.test(ext)) return "이 형식은 아직 바로 읽지 못해요. PDF로 저장해서 올려 주세요.";
      return "PDF, Word(.docx), txt, md 파일만 읽을 수 있어요.";
    }
    if (!file.size) return "빈 파일이에요.";
    return null;
  }

  function addFiles(which, list) {
    var problems = [];
    var next = which === "posting" ? [] : state.files[which].slice();
    Array.prototype.forEach.call(list, function (f) {
      var bad = fileProblem(f);
      if (bad) { problems.push(f.name + ": " + bad); return; }
      if (next.some(function (g) { return g.name === f.name && g.size === f.size && g.lastModified === f.lastModified; })) return;
      if (next.length >= MAX_FILES[which]) {
        problems.push(f.name + ": " + (which === "posting" ? "공고 파일은 하나만 올릴 수 있어요." : "파일은 " + MAX_FILES[which] + "개까지 올릴 수 있어요."));
        return;
      }
      var other = state.files[which === "posting" ? "materials" : "posting"];
      var total = next.concat(other, [f]).reduce(function (sum, g) { return sum + g.size; }, 0);
      if (total > MAX_TOTAL_BYTES) { problems.push(f.name + ": 파일 합계가 20MB를 넘어요."); return; }
      next.push(f);
    });
    if (next.length) state.files[which] = next;
    renderFiles(which);
    setFieldError(which, problems.join("\n"));
  }

  function removeFile(which, file) {
    state.files[which] = state.files[which].filter(function (f) { return f !== file; });
    setFieldError(which, "");
    renderFiles(which);
    (which === "posting" ? $("posting-text") : $(which + "-pick")).focus();
  }

  function renderFiles(which, badName) {
    var ul = $(which + "-files");
    var files = state.files[which];
    clear(ul);
    files.forEach(function (f) {
      ul.appendChild(el("li", { className: "file-chip" + (f.name === badName ? " file-bad" : "") },
        el("span", { className: "file-ext", "aria-hidden": "true" }, fileExt(f.name).slice(1).toUpperCase()),
        el("span", { className: "file-name" }, f.name),
        el("span", { className: "file-size" }, fileSize(f.size)),
        el("button", { type: "button", className: "file-remove", "aria-label": f.name + " 빼기", onclick: function () { removeFile(which, f); } }, "빼기")));
    });
    show(ul, files.length > 0);
    if (which === "posting") {
      // 공고는 하나만 분석한다: 파일이 있으면 글 칸을 접어 둔다 (쓴 글은 지우지 않는다)
      show($("posting-text"), !files.length);
      $("posting-pick").textContent = files.length ? "다른 파일로 바꾸기" : "파일 고르기";
    }
    updateKinds();
  }

  function hasFiles(ev) {
    var types = ev.dataTransfer && ev.dataTransfer.types;
    return !!types && Array.prototype.indexOf.call(types, "Files") >= 0;
  }

  function setupBox(which) {
    var box = $(which + "-box");
    var input = $(which + "-input");
    $(which + "-pick").addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () {
      var picked = Array.prototype.slice.call(input.files);
      input.value = "";  // 같은 파일을 뺐다가 다시 골라도 change가 온다
      if (picked.length) addFiles(which, picked);
    });
    box.addEventListener("dragover", function (ev) {
      if (!hasFiles(ev)) return;
      ev.preventDefault();
      ev.dataTransfer.dropEffect = state.busy ? "none" : "copy";
      if (!state.busy) box.classList.add("over");
    });
    box.addEventListener("dragleave", function (ev) {
      if (!ev.relatedTarget || !box.contains(ev.relatedTarget)) box.classList.remove("over");
    });
    box.addEventListener("drop", function (ev) {
      box.classList.remove("over");
      if (!hasFiles(ev)) return;
      ev.preventDefault();
      if (!state.busy && ev.dataTransfer.files.length) addFiles(which, ev.dataTransfer.files);
    });
    // 파일을 복사해 칸에 붙여넣기 (글이 함께 있으면 글이 먼저다)
    $(which + "-text").addEventListener("paste", function (ev) {
      var cb = ev.clipboardData;
      if (!cb || !cb.files || !cb.files.length || cb.getData("text/plain")) return;
      ev.preventDefault();
      addFiles(which, cb.files);
    });
    $(which + "-text").addEventListener("input", function () {
      setFieldError(which, "");
      updateCount();
      updateKinds();
    });
  }

  /** 상자 밖에 떨어뜨려도 브라우저가 파일을 열며 화면을 떠나지 않게 한다. */
  function guardWindowDrop() {
    var depth = 0;
    function mark(on) { document.body.classList.toggle("dragging-file", on); }
    window.addEventListener("dragenter", function (ev) { if (hasFiles(ev)) { depth += 1; mark(true); } });
    window.addEventListener("dragleave", function (ev) { if (hasFiles(ev)) { depth = Math.max(0, depth - 1); mark(depth > 0); } });
    window.addEventListener("dragover", function (ev) {
      if (!hasFiles(ev) || ev.defaultPrevented) return;
      ev.preventDefault();
      ev.dataTransfer.dropEffect = "none";
    });
    window.addEventListener("drop", function (ev) { depth = 0; mark(false); if (hasFiles(ev)) ev.preventDefault(); });
  }

  function syncOptionRows() {
    show($("company-row"), $("opt-trends").checked && !$("opt-trends").disabled);
  }

  function setBusy(on, msg) {
    state.busy = on;
    var btn = $("analyze-btn");
    btn.disabled = on;
    btn.setAttribute("aria-busy", on ? "true" : "false");
    btn.textContent = on ? "읽는 중…" : "분석하기";
    $("form-status").textContent = msg || "";
    if (!on) stopProgress(!!msg);
  }

  // 분석 중 진행 표시 (A46): 서버가 보낸 단계 목록을 그리고, 서버가 시작·끝을 알릴 때만 바꾼다.
  // 함께 도는 단계(group이 같은 단계)는 한 줄로 묶고, 그 아래 작은 항목에 끝나는 대로 체크를 붙인다 (A49).
  var progressTimer = null;
  function startProgress() {
    var t0 = Date.now();
    clear($("progress"));
    $("progress-title").textContent = "분석하고 있어요";
    $("progress-lead").textContent = "";
    $("progress-time").textContent = "";
    show($("progress-card"), true);
    progressTimer = setInterval(function () {
      $("progress-time").textContent = Math.round((Date.now() - t0) / 1000) + "초";
    }, 1000);
    scrollAndFocus($("progress-card"), $("progress-title"), "nearest");
  }
  function planProgress(steps) {
    var ol = $("progress");
    clear(ol);
    var group = null;
    (steps || []).forEach(function (st) {
      var item = el("li", { dataset: { step: st.id } }, el("span", null, st.label));
      if (!st.group) { group = null; ol.appendChild(item); return; }
      if (!group || group.dataset.group !== st.group) {
        group = el("li", { className: "progress-group", dataset: { group: st.group } }, el("span", null, st.group), el("ul", { className: "progress-sub" }));
        ol.appendChild(group);
      }
      group.lastChild.appendChild(item);
    });
  }
  function progressItem(id) {
    return Array.prototype.filter.call($("progress").querySelectorAll("li"), function (li) { return li.dataset.step === id; })[0] || null;
  }
  function markProgress(id, mark) {
    var li = progressItem(id);
    if (!li) return;
    setProgress(li, mark);
    var group = li.parentNode.parentNode;
    if (!group.dataset.group) return;
    var total = li.parentNode.children.length, done = li.parentNode.querySelectorAll(".done").length;
    group.firstChild.textContent = group.dataset.group + " (" + done + "/" + total + " 완료)";
    setProgress(group, done === total ? "done" : "now");
  }
  function setProgress(li, mark) {
    li.classList.toggle("done", mark === "done");
    li.classList.toggle("now", mark !== "done");
    if (li.dataset.group) return;  // 묶음은 제목의 (n/m 완료)가 상태를 말한다
    if (mark === "done") li.setAttribute("aria-label", li.textContent + " 끝"); else li.removeAttribute("aria-label");
  }
  function noteProgress(id, text) {
    var li = progressItem(id);
    if (li) li.firstChild.textContent = text;
  }
  function stopProgress(finished) {
    if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
    // 이미 아래로 내려가 읽는 중이면 위의 카드를 지우지 않는다: 지우면 읽던 자리가 밀린다
    if (finished && $("progress-card").getBoundingClientRect().bottom < 0) {
      $("progress-title").textContent = "분석을 마쳤어요";
      $("progress-lead").textContent = "";
      return;
    }
    show($("progress-card"), false);
  }

  function showFormError(msg) {
    var box = $("form-error");
    box.textContent = msg || "";
    box.hidden = !msg;
  }

  /** 입력 상자 바로 아래 오류. which: "posting" | "materials" */
  function setFieldError(which, msg) {
    var box = $(which + "-error");
    box.textContent = msg || "";
    box.hidden = !msg;
    if (msg) $(which + "-text").setAttribute("aria-invalid", "true"); else $(which + "-text").removeAttribute("aria-invalid");
    $(which + "-box").classList.toggle("has-error", !!msg);
  }

  function clearErrors() {
    showFormError("");
    setFieldError("posting", "");
    setFieldError("materials", "");
  }

  function collectOptions() {
    return {
      want_proposals: $("opt-proposals").checked,
      want_trends: $("opt-trends").checked && !$("opt-trends").disabled,
      company: $("opt-company").value.trim() || null,
      company_url: $("opt-company-url").value.trim() || null
    };
  }

  function updateCount() {
    $("posting-count").textContent = $("posting-text").value.length.toLocaleString("ko-KR");
  }


  /** 입력 칸(공고·내 자료의 글과 파일, 회사 이름)과 오류를 비운다. 결과는 그대로 둔다. */
  function clearInputs() {
    clearErrors();
    $("posting-text").value = "";
    $("materials-text").value = "";
    state.files = { posting: [], materials: [] };
    renderFiles("posting");
    renderFiles("materials");
    $("opt-company").value = "";
    $("opt-company-url").value = "";
    updateCount();
    $("sample-status").textContent = "입력을 모두 지웠어요.";
    $("posting-text").focus();
  }

  /** 새로 분석: 입력과 결과를 모두 비우고 처음 화면으로. */
  function resetAll() {
    if (state.job) {
      var job = state.job;
      state.job = null;
      job.abort();
      setBusy(false, "");
    }
    state.report = null;
    clear($("chat-log"));
    show($("results"), false);
    show($("chat-fab"), false);
    $("form-status").textContent = "";
    show($("form-wrap"), true);
    show($("input-summary"), false);
    $("reopen-btn").setAttribute("aria-expanded", "true");
    clearInputs();
    $("sample-status").textContent = "입력과 결과를 모두 비웠습니다. 새 공고를 넣어 주세요.";
    scrollAndFocus($("input-card"), $("posting-text"));
  }

  function inputSummaryText(link, file, text, report) {
    var parts = [file ? "공고 파일 " + file.name : link ? "공고 링크 " + hostOf(link)
      : "공고 글 " + text.length.toLocaleString("ko-KR") + "자"];
    var n = report.materials && report.materials.lines ? report.materials.lines.length : 0;
    parts.push(n ? "내 자료 " + n + "줄" : "내 자료 없음");
    return parts.join(" · ");
  }

  function collapseForm(summary) {
    $("input-summary-text").textContent = summary;
    show($("input-summary"), true);
    show($("form-wrap"), false);
    $("reopen-btn").setAttribute("aria-expanded", "false");
  }

  function expandForm() {
    show($("form-wrap"), true);
    show($("input-summary"), false);
    $("reopen-btn").setAttribute("aria-expanded", "true");
    scrollAndFocus($("input-card"), $("form-title"));
  }

  function onSubmit(ev) {
    ev.preventDefault();
    if (state.busy) return;
    clearErrors();
    var text = $("posting-text").value.trim();
    var file = state.files.posting[0] || null;
    var link = file ? null : postingLink();
    if (!file && !text) {
      setFieldError("posting", "공고 링크나 글을 붙여넣거나 파일을 올려 주세요.");
      $("posting-text").focus();
      return;
    }

    var opts = collectOptions();
    var materials = $("materials-text").value.trim();
    var files = state.files.materials;
    var req;
    var job = new AbortController();  // "새로 분석"을 누르면 서버도 남은 일을 멈춘다
    state.job = job;
    if (file || files.length) {
      var fd = new FormData();
      if (file) fd.append("posting_file", file, file.name); else fd.append("text", text);
      if (materials) fd.append("materials", materials);
      fd.append("want_proposals", opts.want_proposals ? "true" : "false");
      fd.append("want_trends", opts.want_trends ? "true" : "false");
      if (opts.company) fd.append("company", opts.company);
      if (opts.company_url) fd.append("company_url", opts.company_url);
      files.forEach(function (f) { fd.append("files", f, f.name); });
      req = fetch("/api/analyze/upload", {
        method: "POST", body: fd, credentials: "same-origin", headers: { "Accept": NDJSON }, signal: job.signal
      })
        .then(function (res) { return res.ok ? res : readError(res); });
    } else {
      req = postJSON("/api/analyze", Object.assign({}, opts, { text: text, materials: materials || null }), { accept: NDJSON, signal: job.signal });
    }

    setBusy(true, "");
    show($("results"), false);
    startProgress();
    var shown = false;  // 중간 결과를 이미 보여 줬는가
    var finished = false;

    function onReport(report) {
      if (!shown) {
        collapseForm(inputSummaryText(link, file, text, report));
        shown = true;
        renderReport(report, true);
        $("progress-lead").textContent = report.pending.length
          ? "먼저 나온 결과를 아래에 보여 드려요. 나머지는 끝나는 대로 채워져요." : "";
      } else {
        renderReport(report, false);
      }
    }

    function onEvent(ev) {
      if (state.job !== job) return;
      if (ev.event === "plan") planProgress(ev.steps);
      else if (ev.event === "step") markProgress(ev.step, ev.state);
      else if (ev.event === "note") noteProgress(ev.step, ev.text);
      else if (ev.event === "report") onReport(ev.report);
      else if (ev.event === "done") { finished = true; onReport(ev.report); }
      else if (ev.event === "error") {
        var err = new Error((ev.body && ev.body.error) || "요청을 처리하지 못했습니다.");
        err.status = ev.status;
        err.body = ev.body || {};
        throw err;
      }
    }

    req.then(function (res) { return readEvents(res, onEvent); })
      .then(function () {
        if (state.job !== job) return;
        if (!finished) throw new Error("연결이 끊겨 분석을 마치지 못했어요. 다시 분석해 주세요.");
        state.job = null;
        setBusy(false, "다 읽었어요. 아래에서 결과를 보세요.");
        // 처음부터 다 끝난 결과면 결과로 옮겨 준다. 읽는 중이었다면 자리를 지킨다.
        if (!$("results").contains(document.activeElement) && window.scrollY < $("results").offsetTop) {
          scrollAndFocus($("results"), $("results-title"));
        }
      })
      .catch(function (err) {
        if (state.job !== job) return;  // 새로 분석을 눌러 멈춘 요청
        state.job = null;
        setBusy(false, "");
        if (err && !err.status && window.console) console.error(err);
        var msg = errorText(err && err.name === "TypeError" ? null : err, "서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.");
        if (shown) {  // 반쯤 채워진 결과를 완성본처럼 남기지 않는다
          show($("results"), false);
          state.report = null;
          updateFab();
          expandForm();
        }
        var field = err && err.body && err.body.field;
        if (field === "posting" || field === "materials") {
          // 어느 칸의 어느 파일이 문제인지 그 상자 바로 아래에 보여 준다
          if (err.body.file) renderFiles(field, err.body.file);
          setFieldError(field, msg);
          scrollAndFocus($(field + "-box"), $(field + "-text").hidden ? $(field + "-pick") : $(field + "-text"), "center");
          return;
        }
        showFormError(msg);
        scrollAndFocus($("form-error"), null, "center");
      });
  }

  // ---------------------------------------------------------------- 결과

  // 섹션 머리말: 결과 숫자를 넣은 문장이 있으면 바꾸고, 없으면 고정 문장으로 되돌린다 (A36)
  function renderIntros(report) {
    var intros = (report.brief && report.brief.intros) || {};
    document.querySelectorAll("[data-intro]").forEach(function (p) {
      if (!p.dataset.base) p.dataset.base = p.textContent;
      var key = p.getAttribute("data-intro");
      var early = key === "brief" && isPending(report, "signals");  // 신호 수가 아직 없다
      p.textContent = (!early && intros[key]) || p.dataset.base;
    });
  }

  function isPending(report, part) { return (report.pending || []).indexOf(part) >= 0; }

  /** first: 새 분석의 첫 결과. 그 뒤에 오는 결과는 바뀐 곳만 다시 그려 펼친 카드와 읽던 자리를 지킨다 (A46). */
  function renderReport(report, first) {
    var before = first ? null : state.report;
    function landed(part) { return !before || isPending(before, part) !== isPending(report, part); }
    var last = !(report.pending || []).length;
    state.report = report;
    if (report.mode) setMode(report.mode === "ai" ? "ai" : state.mode);
    show($("dl-error"), false);
    ["dl-md", "dl-json", "pdf-btn"].forEach(function (id) { $(id).disabled = !last; });
    renderMeta(report);
    var restNotices = renderPostingWarning(report);
    if (first) {
      document.querySelectorAll("#results details.fold").forEach(function (d) { d.open = false; });
      renderGates(report);
      clear($("chat-log"));
    }
    renderBrief(report);
    renderIntros(report);
    renderNotices(restNotices);
    if (landed("signals")) { renderSignals(report); renderMap(report); }
    if (landed("materials") || landed("signals")) renderMaterials(report);
    if (landed("proposals")) renderProposals(report);
    if (landed("rewrites")) renderRewrites(report);
    if (landed("trends") || landed("company") || landed("signals")) renderTrends(report);
    if (last) { renderExcluded(report); renderUsage(report); }
    else { show($("excluded-card"), false); show($("usage-card"), false); }
    show($("results"), true);
    updateFab();
    if (first) scrollAndFocus(last ? $("results") : $("progress-card"), last ? $("results-title") : $("progress-title"));
  }

  /** 아직 만드는 중인 카드: 제목 옆에 "쓰는 중…"만 보이고 안에는 한 줄을 둔다. */
  function renderWaiting(cardId, countId, box, text) {
    show($(cardId), true);
    setCount(countId, "쓰는 중…");
    clear(box);
    box.appendChild(el(box.tagName === "UL" ? "li" : "p", { className: "waiting" }, text));
  }

  function fmtDate(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }

  function renderMeta(report) {
    var p = report.posting || {};
    var parts = ["기준일 " + fmtDate(report.generated_at)];
    if (state.dev) parts.push(report.mode === "ai" ? "AI 모드" : "기본 모드");
    if (report.company) parts.splice(0, 0, "회사 " + report.company);
    var meta = $("report-meta");
    clear(meta);
    append(meta, parts.join(" · "));
    if (p.source_url && /^https?:\/\//i.test(p.source_url)) {
      append(meta, [" · ", el("a", { href: p.source_url, target: "_blank", rel: "noopener noreferrer" }, "원문 공고")]);
    }
  }

  /** 공고처럼 보이지 않으면 맨 위 경고. 경고에 쓴 안내는 아래 안내 목록에서 뺀다. 남은 안내를 돌려준다. */
  function renderPostingWarning(report) {
    var notices = (report.notices || []).slice();
    var bad = report.looks_like_posting === false;
    show($("posting-warning"), bad);
    if (!bad) return notices;
    var idx = -1;
    for (var i = 0; i < notices.length; i++) {
      if (/공고/.test(notices[i]) && /(않|아닌|아니|보이지|어려)/.test(notices[i])) { idx = i; break; }
    }
    var text = idx >= 0 ? notices.splice(idx, 1)[0]
      : "입력한 내용이 채용공고처럼 보이지 않습니다. 아래 결과는 정확하지 않을 수 있어요. 공고 본문을 다시 붙여넣어 주세요.";
    $("posting-warning-text").textContent = text;
    return notices;
  }

  function renderGates(report) {
    var gates = report.gates || [];
    var ul = $("gates");
    clear(ul);
    var hiring = report.hiring || [];
    var total = gates.length + hiring.length;
    show($("gates-card"), total > 0);
    $("gates-card").classList.toggle("no-gates", !gates.length);
    setCount("gates-count", total ? total + "건" : "");
    gates.forEach(function (g) {
      var quotes = el("ul", { className: "evidence" });
      (g.sent_ids || []).forEach(function (sid) {
        var q = postingQuote(report, sid);
        if (q) quotes.appendChild(el("li", null, q));
      });
      ul.appendChild(el("li", { className: "gate" },
        el("div", { className: "gate-head" },
          el("span", { className: "badge badge-gate" }, GATE_KIND[g.kind] || "조건"),
          el("strong", null, g.label)),
        quotes.childNodes.length ? quotes : null));
    });
    // 신입 지원 가능·고용 형태 (A42): 걸림이 아니므로 빨간색을 쓰지 않는다
    hiring.forEach(function (h) {
      var quotes = el("ul", { className: "evidence" });
      if (h.from_title && report.posting && report.posting.title) {
        quotes.appendChild(el("li", { className: "src-quote" },
          el("span", { className: "quote-src" }, el("span", { className: "verified" }, "공고 원문"), " · ", el("span", { className: "section-tag" }, "제목")),
          el("q", { className: "quote-text" }, report.posting.title)));
      }
      (h.sent_ids || []).forEach(function (sid) {
        var q = postingQuote(report, sid);
        if (q) quotes.appendChild(el("li", { className: "src-quote" }, q));
      });
      ul.appendChild(el("li", { className: "gate hiring" },
        el("div", { className: "gate-head" },
          el("span", { className: "badge badge-hiring" }, HIRING_KIND[h.kind] || "안내"),
          el("strong", null, h.label)),
        h.action ? el("p", { className: "hiring-action" }, h.action) : null,
        quotes.childNodes.length ? quotes : null));
    });
  }

  function strongCount(report) {
    return (report.signals || []).filter(function (s) { return s.level === "strong"; }).length;
  }

  function coverageText(cov) {
    if (!cov) return "";
    if (!cov.strong_total) return "이 공고에는 강한 신호가 없어요. 보통 신호에 대한 판정을 아래에서 확인해 주세요.";
    return "강한 신호 " + cov.strong_total + "개 중 내 자료에 있음 " + cov.strong_proven + "개" +
      (cov.strong_partial ? ", 일부 " + cov.strong_partial + "개" : "");
  }

  function shorten(text, max) {
    text = String(text || "");
    return text.length > max ? text.slice(0, max - 1) + "…" : text;
  }

  /** 흔한 요건(기준선과 겹친 항목)을 많이 나온 순으로. */
  function commonItems(report) {
    var count = {};
    (report.judgements || []).forEach(function (j) {
      if (j.cls !== "common") return;
      (j.matched_items || []).forEach(function (it) { count[it] = (count[it] || 0) + 1; });
    });
    return Object.keys(count).sort(function (a, b) { return count[b] - count[a] || (a < b ? -1 : 1); });
  }

  function clsCounts(report) {
    var c = { unique: 0, common: 0, info: 0 };
    (report.judgements || []).forEach(function (j) { if (c[j.cls] !== undefined) c[j.cls] += 1; });
    return c;
  }

  /** 공고 문장 구성: 숫자 세 칸 "공고 문장 → 지운 문장 → 남은 문장" + 찾은 신호 수 (단순 통계라 작게, 막대 없이, A38). */
  function renderComposition(report) {
    var box = $("dash-comp");
    clear(box);
    var c = clsCounts(report);
    var total = c.unique + c.common + c.info;
    var nSig = (report.signals || []).length, ns = strongCount(report);
    if (!total) return false;
    function step(cls, n, label) {
      return el("div", { className: "comp-step " + cls }, el("b", null, String(n)), el("span", null, label));
    }
    append(box, [
      step("comp-all", total, "공고 문장"), el("span", { className: "comp-arr", "aria-hidden": "true" }, "→"),
      step("comp-cut", c.common + c.info, "흔한 요건 " + c.common + " · 조건·절차 " + c.info), el("span", { className: "comp-arr", "aria-hidden": "true" }, "→"),
      step("comp-keep", c.unique, "이 공고만의 문장"),
      nSig ? el("span", { className: "comp-found" }, "찾은 신호 " + nSig + "개",
        ns ? el("span", { className: "lv-badge lv-strong" }, "강함 " + ns) : null,
        nSig - ns ? el("span", { className: "lv-badge lv-medium" }, "보통 " + (nSig - ns)) : null) : null]);
    box.setAttribute("aria-label", "공고 문장 " + total + "개 중 흔한 요건 " + c.common + "개와 조건·절차 " + c.info + "개를 지우고 이 공고만의 문장 " + c.unique + "개가 남았어요. 여기서 신호 " + nSig + "개(강함 " + ns + "개)를 찾았어요");
    return true;
  }

  function signalAnchor(sid) { return "signal-" + String(sid).replace(/[^A-Za-z0-9_-]/g, "_"); }
  function signalById(report, sid) {
    return (report.signals || []).filter(function (s) { return s.signal_id === sid; })[0] || null;
  }

  /** 신호 카드 맨 위 두 줄: 무슨 뜻인지, 무엇을 하면 되는지 (DECISION A23). */
  function guideLines(sig) {
    if (!sig || !(sig.meaning || sig.action)) return null;
    return el("dl", { className: "sig-guide" },
      sig.meaning ? el("dt", null, "의미") : null,
      sig.meaning ? el("dd", null, sig.meaning) : null,
      sig.action ? el("dt", { className: "dt-action" }, "할 일") : null,
      sig.action ? el("dd", { className: "dd-action" }, sig.action) : null);
  }

  /** 신호 타일: 누르면 코드로 원문과 맞춰 본 근거 문장이 펼쳐진다. */
  function signalTile(report, pt) {
    var sig = signalById(report, pt.signal_id);
    var lv = pt.level === "strong" ? "strong" : "medium";
    var quotes = el("ul", { className: "tile-quotes" });
    ((sig && sig.sent_ids) || []).forEach(function (sid) {
      var t = sentText(report, sid);
      if (t === null) return;
      quotes.appendChild(el("li", { className: "src-quote" }, quoteParts(sid, t)));
    });
    var body = el("div", { className: "tile-body", hidden: true },
      sig && sig.action ? el("p", { className: "tile-action" }, el("span", { className: "action-label" }, "할 일"), el("span", { className: "action-text" }, sig.action)) : null,
      quotes.childNodes.length ? el("p", { className: "tile-reason" }, "근거" + (pt.reason ? " · " + pt.reason : "")) : null,
      quotes,
      sig ? el("button", { type: "button", className: "link-btn", onclick: function () {
        highlightSentences(sig.sent_ids, "신호: " + sig.name, { text: "← 한눈에 보기로 돌아가기", node: $("brief-card"), focus: head });
      } }, "공고 원문에서 위치 보기") : null);
    var head = el("button", {
      type: "button", className: "tile-head", "aria-expanded": "false",
      onclick: function (ev) {
        var open = ev.currentTarget.getAttribute("aria-expanded") !== "true";
        ev.currentTarget.setAttribute("aria-expanded", open ? "true" : "false");
        body.hidden = !open;
      }
    },
      el("span", { className: "meter meter-" + lv, "aria-label": "강도 " + LEVEL[lv] },
        el("i", null), el("i", null), el("i", null)),
      el("span", { className: "tile-name" }, el("span", { className: "mark" }, pt.name)),
      quotes.childNodes.length ? el("span", { className: "tile-count" }, "근거 " + quotes.childNodes.length + "문장") : null,
      pt.verdict ? verdictTag(pt.verdict) : null,
      el("span", { className: "tile-why" }, (sig && sig.meaning) || pt.reason || ""));
    return el("li", { className: "sig-tile tile-" + lv }, head, body);
  }

  /** 첫 화면: 걸림 조건 배지, 흔한 것 → 이 공고만의 것 도식, 다른 점, 지금 할 일. (문장 구성은 막대 대신 숫자 세 칸, A38) */
  function renderBrief(report) {
    var b = report.brief || { headline: "", points: [], notes: [], gate_count: 0, next_action: "", next_target: "map-card" };
    var wait = isPending(report, "signals");
    var hl = $("brief-headline");
    clear(hl);
    append(hl, wait ? el("span", { className: "waiting" }, "이 공고가 가장 강조하는 것을 찾고 있어요") : markedHeadline(b.headline || "", b.points));

    var badges = $("dash-badges");
    clear(badges);
    (report.gates || []).forEach(function (g) {
      badges.appendChild(el("a", { href: "#gates-card", className: "gate-badge", onclick: onJumpLink }, g.label));
    });
    (report.hiring || []).forEach(function (h) {
      badges.appendChild(el("a", { href: "#gates-card", className: "hiring-badge", onclick: onJumpLink }, h.label));
    });
    show(badges, badges.childNodes.length > 0);
    show($("verdict-hint"), (b.points || []).some(function (pt) { return pt.verdict; }));

    var common = commonItems(report);
    var cbox = $("dash-common");
    clear(cbox);
    common.slice(0, 10).forEach(function (it) { cbox.appendChild(el("span", { className: "chip chip-common" }, it)); });
    if (!common.length) cbox.appendChild(el("span", { className: "muted" }, "흔한 요건이 거의 없어요"));
    if (common.length > 10) cbox.appendChild(el("span", { className: "muted" }, "외 " + (common.length - 10) + "개"));

    // 다시 그려도 펼쳐 둔 신호와 키보드 자리는 그대로 둔다
    var ol = $("brief-points");
    var heads = Array.prototype.slice.call(ol.querySelectorAll(".tile-head"));
    var opened = heads.map(function (h) { return h.getAttribute("aria-expanded") === "true"; });
    var focused = heads.indexOf(document.activeElement);
    clear(ol);
    (b.points || []).forEach(function (pt) { ol.appendChild(signalTile(report, pt)); });
    Array.prototype.forEach.call(ol.querySelectorAll(".tile-head"), function (h, i) {
      if (opened[i]) h.click();
      if (i === focused) h.focus({ preventScroll: true });
    });
    if (wait) ol.appendChild(el("li", { className: "waiting" }, "신호 이름과 할 일을 쓰고 있어요"));
    else if (!(b.points || []).length) ol.appendChild(el("li", { className: "muted" }, "뚜렷한 신호를 찾지 못했어요"));


    var trust = $("dash-trust");
    clear(trust);
    var nQuotes = (report.signals || []).reduce(function (n, s) { return n + (s.sent_ids || []).length; }, 0);
    [["기준선 비교", "같은 직무 공고의 흔한 요건 목록과 대조해 걸러 냈어요"],
     ["원문 대조", "신호의 근거 문장 " + nQuotes + "개를 공고 원문과 코드로 맞춰 봤어요"],
     ["걸림 조건", (report.gates || []).length ? "지원 자격을 가르는 조건 " + report.gates.length + "건을 따로 뽑았어요" : "지원 자격을 가르는 조건을 찾아봤어요 (없음)"]
    ].forEach(function (t) {
      trust.appendChild(el("li", null, el("strong", null, t[0]), el("span", null, t[1])));
    });

    // 공고가 아니거나 비어 있으면 도식은 숨긴다 (빈 칸만 보이면 헷갈린다)
    var isPosting = report.looks_like_posting !== false && ((report.posting && report.posting.sentences) || []).length > 0;
    show($("dash-compare"), isPosting);
    show($("dash-comp"), renderComposition(report) && isPosting);
    show($("dash-trust"), isPosting && !wait);

    var notes = $("brief-notes");
    clear(notes);
    (b.notes || []).forEach(function (n, i) {
      if (i === 0 && b.gate_count > 0) return; // 걸림 조건은 위 배지로 보인다
      notes.appendChild(el("li", null, n));
    });
    show(notes, notes.childNodes.length > 0);
    var a = $("brief-action");
    var deciding = wait || isPending(report, "proposals") || isPending(report, "materials");
    a.textContent = deciding ? "결과가 모이면 가장 먼저 할 일을 골라 드릴게요" : b.next_action || "";
    a.setAttribute("href", deciding ? "#progress-card" : "#" + (b.next_target || "map-card"));
  }

  // ---------------------------------------------------------------- PDF 한 장 (인쇄)

  function buildOnepager(report) {
    var b = report.brief || { headline: "", points: [] };
    var box = $("onepager");
    clear(box);
    var p = report.posting || {};
    box.appendChild(el("header", { className: "op-head" },
      el("h1", null, "JD-Lens 한 장 요약"),
      el("p", null, [p.title, "기준일 " + fmtDate(report.generated_at)].filter(function (x) { return x; }).join(" · "))));
    box.appendChild(el("p", { className: "op-headline" }, markedHeadline(b.headline || "", b.points)));
    if ((report.gates || []).length || (report.hiring || []).length) {
      box.appendChild(el("div", { className: "op-badges" },
        (report.gates || []).map(function (g) { return el("span", { className: "gate-badge" }, g.label); }),
        (report.hiring || []).map(function (h) { return el("span", { className: "hiring-badge" }, h.label); })));
    }
    var sigs = el("div", { className: "op-col" }, el("h2", null, "이 공고만의 신호"));
    (b.points || []).forEach(function (pt) {
      var sig = signalById(report, pt.signal_id);
      var q = sig ? sentText(report, sig.sent_ids[0]) : null;
      if (q && q.length > 90) q = q.slice(0, 89) + "…";
      sigs.appendChild(el("div", { className: "op-sig" },
        el("strong", null, (pt.level === "strong" ? "■■■ " : "■■□ ") + pt.name),
        sig && sig.meaning ? el("p", null, el("b", null, "의미 "), sig.meaning) : el("p", null, pt.reason || ""),
        sig && sig.action ? el("p", { className: "op-do" }, el("b", null, "할 일 "), sig.action) : null,
        q ? el("blockquote", null, "근거: " + q) : null));
    });
    var common = el("div", { className: "op-col op-common" }, el("h2", null, "같은 직무 공고에 흔한 것"),
      el("p", null, commonItems(report).slice(0, 12).join(" · ") || "거의 없음"));
    box.appendChild(el("div", { className: "op-grid" }, sigs, common));
    var props = report.proposals || [];
    if (props.length) {
      var pl = el("div", { className: "op-props" }, el("h2", null, "포트폴리오 제안"));
      props.forEach(function (pr) {
        pl.appendChild(el("div", { className: "op-prop" }, el("strong", null, pr.title), el("p", null, pr.one_liner),
          el("p", { className: "op-small" }, "최소 버전: " + (pr.minimum || []).join(" / "))));
      });
      box.appendChild(pl);
    }
    box.appendChild(el("p", { className: "op-action" }, "지금 할 일: " + (b.next_action || "")));
    box.appendChild(el("footer", null, "회사 공식 입장이 아니며, 기준일 기준의 공개 자료 분석입니다. 인용 문장은 모두 공고 원문과 코드로 대조했습니다."));
  }

  function onPdf() {
    if (!state.report) return;
    buildOnepager(state.report);
    document.body.classList.add("print-onepager");
    window.print();
  }

  function renderNotices(notices) {
    var ul = $("notices");
    clear(ul);
    notices.forEach(function (n) { ul.appendChild(el("li", { className: "alert alert-info" }, n)); });
  }

  function renderSignals(report) {
    var box = $("signals");
    if (isPending(report, "signals")) { renderWaiting("signals-card", "signals-count", box, "이 공고만의 신호와 가이드를 쓰고 있어요."); return; }
    clear(box);
    var sigs = report.signals || [];
    var cnt = $("signals-count");
    clear(cnt);
    if (sigs.length) {
      var ns = strongCount(report);
      append(cnt, [sigs.length + "개 ",
        ns ? el("span", { className: "lv-badge lv-strong" }, "강함 " + ns) : null,
        sigs.length - ns ? el("span", { className: "lv-badge lv-medium" }, "보통 " + (sigs.length - ns)) : null]);
    } else {
      cnt.textContent = "찾지 못함";
    }
    if (!sigs.length) {
      box.appendChild(el("p", { className: "empty-state" }, "이 공고에서 두드러지는 신호를 찾지 못했어요. 근거 문장 모아 보기의 '원문 전체 보기'에서 공고를 확인해 주세요."));
      return;
    }
    sigs.forEach(function (s) {
      var quotes = el("ul", { className: "evidence" });
      var extra = [];
      (s.sent_ids || []).forEach(function (sid) {
        var q = postingQuote(report, sid);
        if (!q) return;
        var li = el("li", { className: "src-quote" }, q);
        if (quotes.childNodes.length >= QUOTES_SHOWN) { li.hidden = true; extra.push(li); }
        quotes.appendChild(li);
      });
      var more = null;
      if (extra.length) {
        var moreLabel = "근거 더 보기 (" + extra.length + "개)";
        more = el("button", {
          type: "button", className: "link-btn", "aria-expanded": "false",
          onclick: function (ev) {
            var b = ev.currentTarget;
            var open = b.getAttribute("aria-expanded") !== "true";
            extra.forEach(function (li) { li.hidden = !open; });
            b.setAttribute("aria-expanded", open ? "true" : "false");
            b.textContent = open ? "근거 접기" : moreLabel;
          }
        }, moreLabel);
      }
      var card = el("article", {
        className: "signal level-" + (s.level === "strong" ? "strong" : "medium"),
        id: signalAnchor(s.signal_id),
        dataset: { signal: s.signal_id }
      },
        el("div", { className: "signal-head" },
          el("span", { className: "lv-badge " + (s.level === "strong" ? "lv-strong" : "lv-medium") }, LEVEL[s.level] || "보통"),
          el("h4", null, el("span", { className: "mark" + (s.level === "strong" ? "" : " mark-medium") }, s.name))),
        guideLines(s),
        el("details", { className: "evidence-fold" },
          el("summary", null, "근거 보기 (" + quotes.childNodes.length + "문장)"),
          quotes,
          more,
          el("button", {
            type: "button", className: "btn btn-small map-btn",
            "aria-pressed": "false",
            onclick: function (ev) { toggleHighlight(s, ev.currentTarget); }
          }, "공고 원문에서 위치 보기")));
      box.appendChild(card);
    });
  }

  function clearHighlights() {
    document.querySelectorAll(".sentence.hl").forEach(function (n) { n.classList.remove("hl"); });
    document.querySelectorAll(".hl-label").forEach(function (n) { n.parentNode.removeChild(n); });
    $("sentence-map").classList.remove("focusing");
  }

  /** 문장들을 강조하고 이름표를 붙인 뒤, 첫 문장으로 옮겨 포커스한다. back: {text, node, focus} */
  function highlightSentences(sids, label, back) {
    clearHighlights();
    var first = null;
    (sids || []).forEach(function (sid) {
      var n = $(sentDomId(sid));
      if (!n) return;
      n.classList.add("hl");
      var tag = el("div", { className: "hl-label" }, el("span", { className: "hl-name" }, label));
      if (!first) {
        first = n;
        tag.appendChild(el("button", {
          type: "button", className: "link-btn back-btn",
          onclick: function () { clearHighlights(); scrollAndFocus(back.node, back.focus, "center"); }
        }, back.text));
      }
      n.insertBefore(tag, n.firstChild);
    });
    // 옮겨 온 동안은 나머지 원문 형광펜을 흐리게 해서 테두리 문장만 보이게 한다 (A38)
    if (first) { $("sentence-map").classList.add("focusing"); scrollAndFocus(first, first, "center"); }
  }

  function toggleHighlight(signal, btn) {
    var already = btn.getAttribute("aria-pressed") === "true";
    document.querySelectorAll("#signals button[aria-pressed]").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
    if (already) { clearHighlights(); return; }
    btn.setAttribute("aria-pressed", "true");
    var card = btn.closest(".signal");
    highlightSentences(signal.sent_ids, "신호: " + signal.name, { text: "← 신호로 돌아가기", node: card, focus: btn });
  }

  function scrollToSentence(sid, chip) {
    document.querySelectorAll("#signals button[aria-pressed]").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
    highlightSentences([sid], "대화 근거", { text: "← 대화로 돌아가기", node: $("chat-card"), focus: chip });
  }

  var HEADING_LIKE = /^\s*(?:\[[^\]]{1,60}\]|【[^】]{1,60}】|<[^>]{1,60}>|「[^」]{1,60}」)\s*$/;

  /** 근거 문장 모아 보기: 신호·걸림 조건별로 근거 문장만 (DECISION A21). 원문 전체는 접어 둔다. */
  function renderEvidenceGroups(report) {
    var box = $("evidence-groups");
    clear(box);
    var groups = [];
    (report.gates || []).forEach(function (g) { groups.push({ title: "걸림 조건 · " + g.label, cls: "grp-gate", ids: g.sent_ids || [] }); });
    (report.hiring || []).forEach(function (h) { groups.push({ title: (HIRING_KIND[h.kind] || "안내") + " · " + h.label, cls: "grp-hiring", ids: h.sent_ids || [] }); });
    var b = report.brief || { points: [] };
    var order = (b.points || []).map(function (p) { return p.signal_id; });
    var sigs = (report.signals || []).slice().sort(function (x, y) {
      var ix = order.indexOf(x.signal_id), iy = order.indexOf(y.signal_id);
      return (ix < 0 ? 99 : ix) - (iy < 0 ? 99 : iy);
    });
    sigs.forEach(function (s) {
      groups.push({ title: s.name, level: s.level === "strong" ? "strong" : "medium", cls: "grp-signal", ids: s.sent_ids || [] });
    });
    var n = 0;
    groups.forEach(function (g) {
      var ul = el("ul", { className: "grp-quotes" });
      g.ids.forEach(function (sid) {
        var t = sentText(report, sid);
        if (t === null || HEADING_LIKE.test(t)) return;
        n += 1;
        ul.appendChild(el("li", { className: "src-quote" }, quoteParts(sid, t)));
      });
      if (!ul.childNodes.length) return;
      box.appendChild(el("section", { className: "grp " + g.cls },
        el("h4", null,
          g.level ? el("span", { className: "meter meter-" + g.level, "aria-label": "강도 " + LEVEL[g.level] }, el("i", null), el("i", null), el("i", null)) : null,
          " ", g.title),
        ul));
    });
    if (!box.childNodes.length) box.appendChild(el("p", { className: "empty-state" }, "표시할 신호·걸림 조건 문장이 없어요. 원문 전체 보기에서 공고를 확인해 주세요."));
    setCount("map-count", n ? "문장 " + n + "개" : "");
  }

  /** 원문 전체 (접힘). 신호·걸림 조건 문장만 진하게, 소제목 줄은 작은 제목으로. */
  function renderMap(report) {
    renderEvidenceGroups(report);
    $("original-fold").open = false;
    var box = $("sentence-map");
    clear(box);
    var marks = {};
    function mark(sid) { marks[sid] = true; }
    (report.signals || []).forEach(function (s) { (s.sent_ids || []).forEach(mark); });
    (report.gates || []).concat(report.hiring || []).forEach(function (g) { (g.sent_ids || []).forEach(mark); });
    var bySection = {};
    ((report.posting && report.posting.sentences) || []).forEach(function (s) {
      (bySection[s.section] = bySection[s.section] || []).push(s);
    });
    SECTION_ORDER.forEach(function (sec) {
      var list = bySection[sec];
      if (!list || !list.length) return;
      var ol = el("ol", { className: "sentences" });
      list.forEach(function (s) {
        var head = HEADING_LIKE.test(s.text);
        ol.appendChild(el("li", {
          id: sentDomId(s.sent_id), className: "sentence " + (head ? "subhead" : marks[s.sent_id] ? "key" : "dim"),
          tabindex: "-1", dataset: { sid: s.sent_id }
        }, el("span", { className: "sent-text" }, head ? s.text.replace(/^\s*[\[【<「]|[\]】>」]\s*$/g, "") : s.text)));
      });
      box.appendChild(el("section", { className: "map-section" }, el("h4", null, SECTION[sec] || sec), ol));
    });
  }

  /** 내 자료를 어디서 얼마나 읽었는지: "읽음 · n자 · 제목" / "읽지 못함 · 이유" (DECISION A24). */
  function renderMaterialSources(report) {
    var ul = $("material-sources");
    clear(ul);
    var KIND = { text: "붙여넣은 글", file: "파일", url: "링크" };
    (report.material_sources || []).forEach(function (s) {
      var ok = s.status === "read";
      var label = s.kind === "text" ? KIND.text : (KIND[s.kind] || "") + " " + s.name;
      var parts = ok
        ? [s.read_by === "ai" ? "AI가 이미지에서 읽음" : "읽음", Number(s.chars || 0).toLocaleString("ko-KR") + "자", s.title || "", s.reason || ""]
        : ["읽지 못함", s.reason || ""];
      ul.appendChild(el("li", { className: ok ? "src-ok" : "src-fail" },
        el("span", { className: "src-state" }, ok ? "✓" : "✕"), " ",
        el("span", { className: "src-name" }, label), " ",
        el("span", { className: "muted" }, parts.filter(Boolean).join(" · "))));
    });
    show(ul, (report.material_sources || []).length > 0);
  }

  function renderMaterials(report) {
    var card = $("materials-card");
    show(card, !!report.materials);
    if (!report.materials) return;
    var waiting = isPending(report, "materials");
    setCount("materials-count", waiting ? "근거 찾는 중…" : (report.diagnoses || []).length ? coverageText(report.coverage) : "");
    renderMaterialSources(report);

    // 신호별 근거
    var diags = report.diagnoses || [];
    var hasDiag = diags.length > 0;
    show($("coverage"), hasDiag);
    show($("diagnosis-list"), hasDiag);
    show($("diagnosis-empty"), !hasDiag);
    $("diagnosis-empty").textContent = waiting ? "신호마다 내 자료에서 근거를 찾고 있어요. 아래 공통 요건은 먼저 볼 수 있어요." : (report.signals || []).length
      ? "신호별 근거를 확인하지 못했습니다. 아래 공통 요건과 위 안내를 참고해 주세요."
      : "이 공고에서 두드러지는 신호를 찾지 못해 신호별 근거 확인은 건너뛰었습니다. 아래 공통 요건 확인과 위 안내를 참고해 주세요.";
    var cover = $("coverage");
    clear(cover);
    ["proven", "partial", "missing"].forEach(function (v) {
      var n = diags.filter(function (d) { return d.verdict === v; }).length;
      if (n) cover.appendChild(verdictTag(v, n + "개"));
    });
    var listBox = $("diagnosis-list");
    clear(listBox);
    diags.forEach(function (d) {
      listBox.appendChild(el("li", { className: "diag" },
        el("div", { className: "diag-head" }, el("h5", null, signalName(report, d.signal_id)), verdictTag(d.verdict)),
        d.note ? el("p", { className: "diag-note" }, leadText(d.note, d.focus)) : null,
        materialLines(report, d.line_ids),
        d.gap ? el("p", { className: "diag-gap" }, el("span", { className: "gap-label" }, "보강할 점"), el("span", null, d.gap)) : null));
    });

    // 공통 요건
    var checks = report.requirement_checks || [];
    var box = $("checks");
    clear(box);
    show($("checks-empty"), !checks.length);
    $("checks-empty").textContent = "자격 요건에서 확인할 공통 요건을 찾지 못했습니다.";
    if (!checks.length) return;
    var found = checks.filter(function (c) { return c.status === "found"; });
    var missing = checks.filter(function (c) { return c.status !== "found"; });
    function group(title, cls, list, withLines) {
      var ul = el("ul", { className: "check-list" });
      list.forEach(function (c) {
        var src = sentText(report, c.sent_id);
        ul.appendChild(el("li", { className: "check " + cls },
          el("strong", null, c.item),
          src !== null ? el("p", { className: "check-src" }, el("span", { className: "section-tag" }, "공고: "), el("q", null, src)) : null,
          withLines ? materialLines(report, c.line_ids) : null));
      });
      return el("div", { className: "check-group" }, el("h5", null, title + " (" + list.length + "개)"), ul);
    }
    if (found.length) box.appendChild(group("내 자료에 보이는 것", "check-found", found, true));
    if (missing.length) box.appendChild(group("내 자료에 안 보이는 것", "check-missing", missing, false));
    box.classList.toggle("one", !missing.length || !found.length);
  }

  function renderProposals(report) {
    var card = $("proposals-card");
    var box = $("proposals");
    if (isPending(report, "proposals")) { renderWaiting("proposals-card", "proposals-count", box, "신호를 보여 줄 프로젝트를 고르고 있어요."); return; }
    clear(box);
    var props = report.proposals || [];
    show(card, props.length > 0);
    setCount("proposals-count", props.length ? props.length + "개" : "");
    props.forEach(function (p) {
      function checklist(items) {
        var ul = el("ul", { className: "checklist" });
        (items || []).forEach(function (c) { ul.appendChild(el("li", null, c)); });
        return ul;
      }
      var dels = el("ul", null);
      (p.deliverables || []).forEach(function (c) { dels.appendChild(el("li", null, c)); });
      var linked = (p.signal_ids || []).map(function (sid) { return signalName(report, sid); }).join(", ");
      box.appendChild(el("article", { className: "proposal" },
        el("div", { className: "signal-head" },
          el("span", { className: "badge " + (p.kind === "reinforce" ? "badge-reinforce" : "badge-new") }, p.kind === "reinforce" ? "보강안" : "새 프로젝트"),
          el("h4", null, p.title)),
        el("p", { className: "one-liner" }, p.one_liner),
        linked ? el("div", { className: "tags" }, el("span", { className: "tag" }, "신호: " + linked)) : null,
        el("div", { className: "levels" },
          el("div", { className: "level-box" }, el("h5", null, "최소 버전"), el("p", { className: "muted small" }, "여기까지면 지원서에 쓸 수 있어요"), checklist(p.minimum)),
          el("div", { className: "level-box" }, el("h5", null, "확장"), el("p", { className: "muted small" }, "시간이 되면 더 해 보세요"), checklist(p.extension))),
        el("details", { className: "sub-fold" },
          el("summary", null, "왜 이 제안인지 · 결과물"),
          el("p", null, p.why),
          dels.childNodes.length ? el("div", null, el("h5", null, "결과물"), dels) : null)));
    });
  }

  // 신호 이름표: 한눈에 보기와 같은 강도 막대. 누르면 그 신호 카드로 간다.
  function signalChip(report, sid) {
    var s = signalById(report, sid);
    if (!s) return el("span", { className: "sig-chip" }, signalName(report, sid));
    return el("a", { className: "sig-chip", href: "#" + signalAnchor(sid), onclick: onJumpLink },
      el("span", { className: "meter meter-" + s.level, role: "img", "aria-label": "강도 " + LEVEL[s.level] }, el("i", null), el("i", null), el("i", null)), s.name);
  }

  function renderRewrites(report) {
    var card = $("rewrites-card");
    var box = $("rewrites");
    if (isPending(report, "rewrites")) { renderWaiting("rewrites-card", "rewrites-count", box, "내 자료 문장을 다듬고 있어요."); return; }
    clear(box);
    var list = report.rewrites || [];
    show(card, list.length > 0);
    setCount("rewrites-count", list.length ? list.length + "줄" : "");
    list.forEach(function (r) {
      var before = lineText(report, r.line_id);
      var chips = (r.signal_ids || []).map(function (sid) { return signalChip(report, sid); });
      box.appendChild(el("div", { className: "rewrite" },
        el("div", { className: "rw-before" }, el("span", { className: "rw-label" }, "고치기 전 · 내 자료 " + r.line_id + "번 줄"),
          el("p", null, before === null ? "" : before)),
        el("div", { className: "rw-after" }, el("span", { className: "rw-label" }, "이렇게 고쳐 보세요"),
          el("p", null, withBlanks(r.after)),
          chips.length ? el("div", { className: "rw-signals" }, el("span", { className: "rw-signals-label" }, "이 문장이 보여 주는 신호"), chips) : null)));
    });
  }

  function outLink(url, text) {
    return /^https?:\/\//i.test(url || "") ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text) : null;
  }

  function hostOf(url) {
    try { return new URL(url).hostname.replace(/^www\./, ""); } catch (e) { return ""; }
  }

  /** 근거는 여기서 바로 보인다. 바깥 주소는 맨 아래 "읽은 자료와 바로 가기"에만 둔다. */
  function evidence(quote, source) {
    return quote ? el("details", { className: "co-evidence" }, el("summary", null, "근거 문장 보기"),
      el("blockquote", null, quote), el("p", { className: "muted small" }, source)) : null;
  }

  function guessLine(label, text, strong) {
    return text ? el("div", { className: "co-guess" },
      el("p", { className: "co-guess-label" }, el("span", { className: "badge badge-hyp" }, "가설"), " " + label),
      el("p", { className: strong ? "co-question" : null }, text)) : null;
  }

  function coPanel(title, children, cls) {
    return el("section", { className: "co-panel" + (cls ? " " + cls : "") }, el("h4", { className: "co-kicker" }, title), children);
  }

  /** 회사 사이트·블로그에서 확인한 것 (A51): 정리한 내용이 먼저, 주소는 맨 뒤. */
  function renderCompany(report) {
    var box = $("company-body");
    clear(box);
    if (isPending(report, "company")) {
      box.appendChild(el("p", { className: "waiting" }, "회사 공식 사이트와 블로그를 대신 읽고 있어요."));
      return;
    }
    var prof = report.company_profile;
    if (!prof) return;
    if (!prof.site_url) {
      box.appendChild(el("p", { className: "company-missing" },
        "회사 공식 사이트를 찾지 못했어요. 옵션의 '회사 홈페이지'에 주소를 적고 다시 분석하면 읽어 볼게요."));
    }
    function notes(kind) { return (prof.notes || []).filter(function (n) { return n.kind === kind; }); }
    function noteItem(n, cls) {
      var where = n.url === prof.careers_url ? "채용 페이지" : "회사 사이트";
      return el("div", { className: "co-note" }, el("p", { className: cls || null }, n.summary),
        evidence(n.quote, where + " · " + n.checked_on + " 확인"));
    }
    var business = notes("business");
    if (business.length) {
      box.appendChild(coPanel((report.company ? report.company + " · " : "") + "이런 회사예요",
        business.map(function (n, i) { return noteItem(n, i ? null : "co-lead"); }), "co-main"));
    }
    var small = [["culture", "일하는 방식"], ["team", "지원하는 직무가 하는 일"]].map(function (k) {
      var list = notes(k[0]);
      return list.length ? coPanel(k[1], list.map(function (n) { return noteItem(n); })) : null;
    }).filter(Boolean);
    if (small.length) box.appendChild(el("div", { className: "co-grid" }, small));
    (prof.posts || []).forEach(function (p, i) {
      var chips = (p.signal_ids || []).map(function (sid) { return signalChip(report, sid); });
      var story = p.problem && p.solution
        ? el("dl", { className: "co-story" }, [["문제", p.problem], ["해결", p.solution], ["결과", p.result]].map(function (r) {
          return r[1] ? el("div", null, el("dt", null, r[0]), el("dd", null, r[1])) : null;
        }))
        : el("p", null, p.summary);
      box.appendChild(coPanel("회사 블로그에서 읽은 이야기 " + (i + 1), [
        el("h5", { className: "co-post-title" }, p.title),
        story,
        chips.length ? el("div", { className: "rw-signals" }, el("span", { className: "rw-signals-label" }, "이어지는 공고 신호"), chips) : null,
        guessLine("공고와 이어 보면", p.guess),
        guessLine("면접에서 나올 만한 질문", p.question, true),
        evidence(p.quote, "회사 블로그 · " + (p.published_at || "날짜 표시 없음, " + p.checked_on + " 확인"))
      ]));
    });
  }

  function renderCompanySources(report) {
    var box = $("company-sources");
    clear(box);
    var prof = report.company_profile;
    var seen = {};
    var items = [];
    function add(url, name) {
      if (!url || seen[url]) return;
      seen[url] = true;
      var link = outLink(url, name);
      if (link) items.push(el("li", null, link, el("span", { className: "muted small" }, " " + hostOf(url))));
    }
    if (prof) {
      add(prof.site_url, "공식 사이트");
      add(prof.careers_url, "채용 페이지");
      (prof.notes || []).forEach(function (n) { add(n.url, "회사 사이트의 다른 페이지"); });
      add(prof.blog_url, "회사 블로그");
      (prof.posts || []).forEach(function (p) { add(p.url, p.title); });
    }
    (report.facts || []).forEach(function (f) { add(f.url, "기사: " + f.summary); });
    if (items.length) {
      box.appendChild(el("details", { className: "co-sources" },
        el("summary", null, "읽은 자료와 바로 가기 " + items.length + "개"), el("ul", null, items)));
    }
    var missing = [];
    if (prof && prof.site_url) {
      if (!(prof.notes || []).some(function (n) { return n.kind === "team"; })) missing.push("팀 소개");
      if (!prof.blog_url) missing.push("회사 블로그");
      else if (!(prof.posts || []).length) missing.push("이 공고와 이어지는 최근 2년 블로그 글");
    }
    if (missing.length) box.appendChild(el("p", { className: "muted small" }, "공개된 자료에서 찾지 못한 것: " + missing.join(", ")));
  }

  function renderTrends(report) {
    renderCompany(report);
    var waiting = isPending(report, "company") || isPending(report, "trends");
    var prof = report.company_profile;
    var facts = report.facts || [];
    var hyps = report.hypotheses || [];
    var counts = [];
    if (prof && !prof.site_url) counts.push("공식 사이트 못 찾음");
    if (prof && (prof.notes || []).length) counts.push("소개 " + prof.notes.length);
    if (prof && (prof.posts || []).length) counts.push("블로그 " + prof.posts.length);
    if (facts.length) counts.push("소식 " + facts.length);
    show($("trends-card"), waiting || !!prof || facts.length > 0 || hyps.length > 0);
    setCount("trends-count", waiting ? "쓰는 중…" : counts.join(" · "));
    clear($("company-sources"));
    if (!waiting) renderCompanySources(report);
    var ul = $("facts");
    clear(ul);
    if (isPending(report, "trends")) {
      show($("news-panel"), true);
      show($("hypotheses-wrap"), false);
      ul.appendChild(el("li", { className: "waiting" }, "공개된 최근 소식을 찾아 읽고 있어요."));
      return;
    }
    show($("news-panel"), facts.length > 0 || hyps.length > 0);
    facts.forEach(function (f) {
      ul.appendChild(el("li", { className: "fact" },
        el("div", { className: "fact-head" },
          el("time", { datetime: f.published_at }, f.published_at),
          f.stale ? el("span", { className: "badge badge-stale" }, "지난 소식") : null),
        el("p", { className: "fact-title" }, f.summary),
        evidence(f.quote, "기사 · " + hostOf(f.url))));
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
    var on = report.mode === "ai" && state.dev; // 개발자용 (JDLENS_DEV_MODE)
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

  // ---------------------------------------------------------------- 바로가기·대화 버튼

  function onJumpLink(ev) {
    var href = ev.currentTarget.getAttribute("href") || "";
    var target = $(href.slice(1));
    if (!target) return;
    ev.preventDefault();
    var heading = target.querySelector("h3[tabindex]");
    if (target.id === "chat-card") heading = $("chat-input");
    scrollAndFocus(target, heading);
  }

  function updateFab() {
    show($("chat-fab"), !!state.report && !$("results").hidden && !state.chatVisible);
  }

  function watchChat() {
    if (!("IntersectionObserver" in window)) return;
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { state.chatVisible = e.isIntersecting; });
      updateFab();
    }, { threshold: 0.15 });
    io.observe($("chat-card"));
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
    var pending = el("div", { className: "msg msg-a pending" }, el("span", { className: "ico-loupe", "aria-hidden": "true" }), " 공고를 훑어보는 중…");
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
            type: "button", className: "chip chip-sent src-quote", title: "공고 원문에서 위치 보기",
            onclick: function (e) { scrollToSentence(sid, e.currentTarget); }
          }, t));
        });
        var node = el("div", { className: "msg msg-a" + (ans.found ? "" : " not-found") },
          el("span", { className: "who" }, ans.answered_by === "ai" ? "답 (AI)" : "답"),
          el("p", null, ans.answer),
          (ans.notices || []).length ? el("div", { className: "muted" }, (ans.notices || []).map(function (n) { return el("p", { className: "muted" }, n); })) : null,
          chips.childNodes.length ? el("div", null, el("span", { className: "muted" }, "근거 문장 (누르면 공고 원문 위치로 이동)"), chips) : null);
        log.replaceChild(node, pending);
        input.value = "";
      })
      .catch(function (err) {
        log.replaceChild(el("div", { className: "msg msg-a msg-error" }, errorText(err, "답을 받지 못했습니다.")), pending);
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

  /** 서버(app.md_filenames)와 같은 규칙의 ASCII 파일 이름 바탕 */
  function fileBase(report) {
    var p = report.posting || {};
    var src = (p.title || "").trim();
    if (!src && p.sentences && p.sentences.length) src = p.sentences[0].text;
    var slug = String(src).slice(0, 200).normalize("NFKD").toLowerCase()
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40).replace(/-+$/, "");
    if ((slug.match(/[a-z0-9]/g) || []).length < 2) slug = "report";
    var d = new Date(report.generated_at || Date.now());
    if (isNaN(d.getTime())) d = new Date();
    var day = d.getFullYear() + String(d.getMonth() + 1).padStart(2, "0") + String(d.getDate()).padStart(2, "0");
    return "jd-lens-" + slug + "-" + day;
  }

  function nameFromDisposition(h) {
    if (!h) return null;
    var m = /filename\*=UTF-8''([^;]+)/i.exec(h);
    if (m) { try { return decodeURIComponent(m[1]); } catch (e) { /* 아래로 */ } }
    m = /filename="([^"]+)"/i.exec(h);
    return m ? m[1] : null;
  }

  function showDlError(msg) {
    var box = $("dl-error");
    box.textContent = msg;
    show(box, true);
  }

  function onDownloadJson() {
    if (!state.report) return;
    saveBlob(new Blob([JSON.stringify(state.report, null, 2)], { type: "application/json" }), fileBase(state.report) + ".json");
  }

  function onDownloadMd() {
    if (!state.report) return;
    var btn = $("dl-md");
    btn.disabled = true;
    show($("dl-error"), false);
    var fallback = fileBase(state.report) + ".md";
    postJSON("/api/report.md", { report: state.report })
      .then(function (r) {
        var name = nameFromDisposition(r.headers.get("Content-Disposition")) || fallback;
        return r.blob().then(function (b) { saveBlob(b, name); });
      })
      .catch(function (err) { showDlError(errorText(err, "Markdown을 만들지 못했습니다.")); })
      .then(function () { btn.disabled = false; });
  }

  // ---------------------------------------------------------------- 시작

  function init() {
    $("brief-action").addEventListener("click", onJumpLink);
    $("pdf-btn").addEventListener("click", onPdf);
    window.addEventListener("afterprint", function () { document.body.classList.remove("print-onepager"); });
    setupBox("posting");
    setupBox("materials");
    guardWindowDrop();
    $("clear-btn").addEventListener("click", clearInputs);
    $("new-btn").addEventListener("click", resetAll);
    $("reopen-btn").addEventListener("click", expandForm);
    $("opt-proposals").addEventListener("change", syncOptionRows);
    $("opt-trends").addEventListener("change", syncOptionRows);
    $("analyze-form").addEventListener("submit", onSubmit);
    $("chat-form").addEventListener("submit", onChat);
    $("dl-md").addEventListener("click", onDownloadMd);
    $("dl-json").addEventListener("click", onDownloadJson);
    $("chat-fab").addEventListener("click", onJumpLink);
    renderFiles("posting");
    renderFiles("materials");
    syncOptionRows();
    updateCount();
    watchChat();
    loadMode();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
