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
  var VERDICT = { proven: "내 자료에 있음", partial: "일부만 있음", missing: "내 자료에 없음" };
  var LINES_SHOWN = 2; // 근거 줄은 이만큼만 먼저 보이고 나머지는 접는다
  var HIRING_KIND = { entry: "지원 자격", employment: "고용 형태" };
  var GATE_KIND = { experience: "경력", education: "학력", other: "조건" };
  var SECTION = { intro: "회사·팀 소개", duties: "주요 업무", required: "자격 요건", preferred: "우대 사항", etc: "기타" };
  var SECTION_ORDER = ["intro", "duties", "required", "preferred", "etc"];
  // 필수/우대 구분 (F13): 근거 문장 섹션 중 가장 무거운 것. 내 자료 탭에서 묶음 제목으로만 보인다.
  var TIER_ORDER = ["required", "duties", "preferred", "intro", "etc"];
  // 증거 깊이 이름표 (F14, A55). 점수가 아니라 근거의 종류다: 더하거나 평균 내지 않는다.
  var DEPTH_LABELS = { 1: "L1 학습", 2: "L2 교육 실습", 3: "L3 독립 구현", 4: "L4 사용자 검증", 5: "L5 실측 성과" };
  var DEPTH_MEANINGS = {
    1: "배운 것만 적혀 있어요. 강의, 자격증 같은 줄이에요.",
    2: "교육 과정 안에서 만들었어요. 부트캠프 과제, 수업 실습 같은 줄이에요.",
    3: "교육 과정 밖에서 직접 만들었어요.",
    4: "만든 것을 다른 사람이 썼어요.",
    5: "만든 결과를 숫자로 쟀어요."
  };
  var DEPTH_GUIDE_TITLE = "증거 깊이 보는 법";
  var DEPTH_GUIDE_LEAD = "근거 줄이 어떤 종류의 경험인지 알려 주는 이름표예요. 숫자는 순서일 뿐, 더하거나 견주는 값이 아니에요.";
  var DEPTH_LIMIT_NOTE = "증거 깊이는 적힌 글을 한 줄씩만 보고 정해요. 해 봤지만 적지 않은 경험은 알 수 없어요.";
  var REQ_GROUP = { required: "필수 요건", duties: "주요 업무", preferred: "우대 사항" };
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

  var state = { dev: false, mode: "basic", report: null, files: { posting: [], materials: [] }, job: null, busy: false, chatRequest: null };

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

  function reveal(node) {
    var panel = node.closest('[role="tabpanel"]');
    if (panel && panel.hidden) selectResultTab($(panel.getAttribute("aria-labelledby")));
    var d = node.closest("details");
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
  /** 근거 줄의 깊이 이름표와 걸린 단서. 판정이 없는 줄(나열·소개)은 null. */
  function depthTag(report, lid) {
    var ld = null;
    (report.line_depths || []).forEach(function (x) { if (x.line_id === lid) ld = x; });
    if (!ld || !DEPTH_LABELS[ld.level]) return null;
    var words = (ld.cues || []).map(function (c) { return "'" + c.slice(c.indexOf(":") + 1) + "'"; });
    return el("span", { className: "depth-tag depth-" + ld.level, title: DEPTH_MEANINGS[ld.level] },
      el("b", null, DEPTH_LABELS[ld.level]), words.length ? " · 단서: " + words.join(", ") : "");
  }

  function materialLines(report, lineIds, withDepth) {
    var items = [];
    (lineIds || []).forEach(function (lid) {
      var t = lineText(report, lid);
      if (t === null) return;
      var tag = withDepth ? depthTag(report, lid) : null;
      items.push(el("li", null, el("span", { className: "line-no" }, lid + "번 줄"),
        tag ? el("span", { className: "line-body" }, el("q", null, t), tag) : el("q", null, t)));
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
  function tierRank(tier) {
    var i = TIER_ORDER.indexOf(tier);
    return i < 0 ? TIER_ORDER.length : i;
  }

  function byTier(list, tierOf) {
    // 안정 정렬: 같은 구분 안에서는 원래 순서
    return list.map(function (x, i) { return { x: x, i: i, r: tierRank(tierOf(x)) }; })
      .sort(function (a, b) { return a.r - b.r || a.i - b.i; })
      .map(function (o) { return o.x; });
  }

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
    // 캡처 이미지는 AI만 읽는다 (A60): 기본 모드에서는 권하지 않는다
    var ai = state.mode === "ai";
    $("posting-text").placeholder = ai ? "공고 링크나 본문, 본문 캡처를 붙여넣으세요." : "공고 링크나 본문을 붙여넣으세요.";
    $("posting-kinds").textContent = "PDF, DOCX, TXT, MD" + (ai ? ", 캡처 이미지" : "") + " · 1개";
    $("materials-kinds").textContent = "PDF, DOCX, TXT, MD" + (ai ? ", 캡처 이미지" : "") + " · 5개, 합계 20MB";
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
  var IMAGE_EXTS = [".png", ".jpg", ".jpeg", ".webp"];  // 화면 캡처: AI 모드에서만 AI가 읽는다 (A60)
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
    show($("posting-count-wrap"), !link && !state.files.posting.length && !!$("posting-text").value);
    var n = $("materials-text").value.split("\n").filter(function (ln) { return LINK_LINE_RE.test(ln); }).length;
    setKindLine("materials", !n ? "" : n > MAX_LINKS
      ? "링크가 " + n + "개예요. 앞의 " + MAX_LINKS + "개만 열어서 읽을게요."
      : "링크 " + n + "개를 열어서 읽을게요.");
    ["posting", "materials"].forEach(function (w) { if (!canOffer(w, clip.link[w])) hideClip(w); });
    updateAnalyzeLabel();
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
    if (IMAGE_EXTS.indexOf(ext) >= 0) {
      if (state.mode !== "ai") return "캡처 이미지는 AI 모드에서만 읽어요. 공고 내용을 글로 붙여넣어 주세요.";
    } else if (FILE_EXTS.indexOf(ext) < 0) {
      if (/^\.(gif|heic)$/.test(ext)) return "이 이미지 형식은 읽지 못해요. PNG나 JPG 캡처로 올려 주세요.";
      if (/^\.(hwpx?|doc|pptx?|key|pages)$/.test(ext)) return "이 형식은 아직 바로 읽지 못해요. PDF로 저장해서 올려 주세요.";
      return "PDF, Word(.docx), txt, md, 캡처 이미지(PNG·JPG) 파일만 읽을 수 있어요.";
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
        el("button", { type: "button", className: "file-remove", "aria-label": f.name + " 제거", title: "파일 제거", onclick: function () { removeFile(which, f); } },
          $("file-remove-icon").content.cloneNode(true))));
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
      if (which === "posting") setTimeout(advanceOnLink, 0);  // 붙여넣은 글이 칸에 들어간 뒤 본다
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

  // 복사한 링크 붙여넣기 제안: 칸에 들어오거나 다른 창에서 돌아오면 클립보드에 링크가 있는지 본다.
  // 읽기 권한이 이미 있을 때만 미리 읽어 주소를 보여 준다. 권한이 없으면 칸이 비었을 때 버튼만 두고,
  // 누르면 브라우저가 권한(또는 붙여넣기 확인)을 묻는다. 클립보드 글은 화면 안에서만 보고 서버로 보내지 않는다.
  var clip = { link: { posting: null, materials: null }, used: {}, closed: { posting: false, materials: false } };

  /** 클립보드 글이 링크 하나뿐이면 주소(맨 주소는 https://를 붙인다), 아니면 null. */
  function clipLink(text) {
    var t = String(text || "").trim();
    if (!t || t.length > 2048 || /\s/.test(t)) return null;
    if (/^https?:\/\/[^\s<>"'“”]{3,2040}$/i.test(t)) return t;
    return BARE_LINK_RE.test(t) ? "https://" + t : null;
  }

  function linkCount(text) {
    return text.split("\n").filter(function (ln) { return LINK_LINE_RE.test(ln); }).length;
  }

  /** 이 칸에 이 링크를 붙여넣자고 할 만한가 (공고는 빈 칸만, 내 자료는 없는 링크를 한도까지). */
  function canOffer(which, link) {
    var v = $(which + "-text").value;
    if (state.busy || (which === "posting" && state.files.posting.length)) return false;
    if (!link) return !v.trim() && !clip.closed[which];
    if (clip.used[link] || which === "materials" && $("posting-text").value.indexOf(link) >= 0) return false;
    return which === "posting" ? !v.trim() : v.indexOf(link) < 0 && linkCount(v) < MAX_LINKS;
  }

  function hideClip(which) {
    clip.link[which] = null;
    show($(which + "-clip"), false);
  }

  function showClip(which, link) {
    if (!canOffer(which, link)) { hideClip(which); return; }
    clip.link[which] = link;
    var text = $(which + "-clip-text");
    clear(text);
    if (link) {
      var shown = link.replace(/^https?:\/\/(www\.)?/i, "");
      append(text, ["복사한 링크가 있어요 · ", el("b", { text: shown.length > 48 ? shown.slice(0, 47) + "…" : shown })]);
    } else {
      append(text, "복사한 링크가 있나요?");
    }
    show($(which + "-clip-use"), true);
    show($(which + "-clip"), true);
  }

  function clipNote(which, msg) {
    clip.link[which] = null;
    $(which + "-clip-text").textContent = msg;
    show($(which + "-clip-use"), false);
    show($(which + "-clip"), true);
  }

  function clipReader() {
    var cb = navigator.clipboard;
    return window.isSecureContext && cb && typeof cb.readText === "function" ? cb : null;
  }

  function peekClipboard(which) {
    var cb = clipReader();
    if (!cb || state.busy) return;
    var query = navigator.permissions && navigator.permissions.query
      ? navigator.permissions.query({ name: "clipboard-read" }).then(function (p) { return p.state; }, function () { return "unknown"; })
      : Promise.resolve("unknown");
    query.then(function (st) {
      if (st === "denied") { hideClip(which); return; }
      if (st !== "granted") { showClip(which, null); return; }
      cb.readText().then(function (t) {
        var link = clipLink(t);
        if (link) showClip(which, link); else showClip(which, null);
      }, function () { showClip(which, null); });
    });
  }

  function pasteLink(which, link) {
    var box = $(which + "-text");
    clip.used[link] = true;
    if (which === "posting") box.value = link;
    else box.value = box.value.replace(/\s+$/, "") + (box.value.trim() ? "\n" : "") + link;
    hideClip(which);
    box.dispatchEvent(new Event("input"));
    box.focus();
    if (which === "posting") advanceOnLink();
  }

  function onClipUse(which) {
    if (clip.link[which]) { pasteLink(which, clip.link[which]); return; }
    var cb = clipReader();
    if (!cb) { clipNote(which, "칸을 눌러 직접 붙여넣어 주세요."); return; }
    cb.readText().then(function (t) {
      var link = clipLink(t);
      if (link && canOffer(which, link)) pasteLink(which, link);
      else if (link) clipNote(which, "이미 넣은 링크예요.");
      else clipNote(which, "복사한 내용이 링크가 아니에요. 글은 칸에 직접 붙여넣어 주세요.");
    }, function () { clipNote(which, "클립보드를 읽지 못했어요. 칸에 직접 붙여넣어 주세요."); });
  }

  function setupClip(which) {
    $(which + "-text").addEventListener("focus", function () { peekClipboard(which); });
    $(which + "-clip-use").addEventListener("click", function () { onClipUse(which); });
    $(which + "-clip-close").addEventListener("click", function () {
      if (clip.link[which]) clip.used[clip.link[which]] = true; else clip.closed[which] = true;
      hideClip(which);
      $(which + "-text").focus();
    });
  }

  /** 공고 페이지에서 복사하고 돌아오면 지금 보이는 단계의 칸을 다시 살핀다. */
  function watchClipboardReturn() {
    function recheck() {
      if (document.visibilityState === "hidden" || !$("analysis-dialog").open) return;
      peekClipboard($("posting-step").hidden ? "materials" : "posting");
    }
    window.addEventListener("focus", recheck);
    document.addEventListener("visibilitychange", recheck);
  }

  // 공고 칸에 링크 하나만 붙여넣으면 "다음"을 누르지 않아도 내 자료 단계로 넘어간다.
  // 안내 줄("링크네요…")을 잠깐 보여 준 뒤 넘어가고, 그 사이 칸이 바뀌면 넘어가지 않는다.
  var ADVANCE_MS = 700;
  var advanceTimer = null;

  function advanceOnLink() {
    clearTimeout(advanceTimer);
    var value = $("posting-text").value;
    if (!clipLink(value) || state.files.posting.length) return;
    advanceTimer = setTimeout(function () {
      if (state.busy || !$("analysis-dialog").open || $("posting-step").hidden || $("posting-text").value !== value) return;
      setWizardStep("materials");
    }, ADVANCE_MS);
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

  /** 회사 이름·홈페이지는 대부분 공고에서 찾으니 접어 두고, 적은 값이 있거나 고치려 할 때만 편다. */
  function showCompanyFields(on) {
    on = on || !!($("opt-company").value.trim() || $("opt-company-url").value.trim());
    show($("company-fields"), on);
    show($("company-auto"), !on);
    $("company-edit").setAttribute("aria-expanded", on ? "true" : "false");
  }

  /** 결과에서 회사가 틀렸을 때: 입력은 그대로 두고 내 자료 단계의 회사 칸을 열어 준다. */
  function fixCompany(focusId) {
    if (state.busy) return;
    $("opt-trends").checked = true;
    syncOptionRows();
    showCompanyFields(true);
    openWizard("materials");
    $(focusId).focus();
  }

  function updateAnalyzeLabel() {
    var hasMaterials = $("materials-text").value.trim() || state.files.materials.length;
    $("analyze-btn").textContent = $("materials-step").hidden ? "다음" : hasMaterials ? "분석하기" : "공고만 분석";
  }

  function setBusy(on, finished) {
    state.busy = on;
    ["start-btn", "demo-btn", "reopen-btn", "analyze-btn"].forEach(function (id) { $(id).disabled = on; });
    show($("cancel-analysis"), on);
    if (!on) stopProgress(finished);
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


  function clearInputs() {
    clearErrors();
    $("posting-text").value = "";
    $("materials-text").value = "";
    state.files = { posting: [], materials: [] };
    renderFiles("posting");
    renderFiles("materials");
    $("opt-company").value = "";
    $("opt-company-url").value = "";
    showCompanyFields(false);
    hideClip("posting");
    hideClip("materials");
    updateCount();
    if ($("analysis-dialog").open) $("posting-text").focus();
  }

  function discardAnalysis() {
    if (state.job) {
      var job = state.job;
      state.job = null;
      job.abort();
    }
    setBusy(false, false);
    state.report = null;
    resetChat();
    show($("results"), false);
    show($("landing"), true);
  }

  function resetAll() {
    discardAnalysis();
    clearInputs();
    openWizard("posting");
  }

  function cancelAnalysis() {
    discardAnalysis();
    openWizard("materials");
  }

  function setWizardStep(step) {
    var isPosting = step === "posting";
    show($("posting-step"), isPosting);
    show($("materials-step"), !isPosting);
    show($("clear-btn"), isPosting);
    show($("wizard-back"), !isPosting);
    $("posting-indicator").setAttribute("aria-current", isPosting ? "step" : "false");
    $("materials-indicator").setAttribute("aria-current", isPosting ? "false" : "step");
    $("wizard-title").textContent = isPosting ? "어떤 공고를 볼까요?" : "내 자료를 추가할까요?";
    if (!isPosting) $("wizard-options").open = true;  // 내 자료 단계에서는 옵션을 펼쳐 두고 바로 고르게 한다
    if (isPosting) clearTimeout(advanceTimer);
    updateAnalyzeLabel();
    $("wizard-fields").scrollTop = 0;
    $("wizard-title").focus({ preventScroll: true });
  }

  function openWizard(step) {
    if (state.busy) return;
    var dialog = $("analysis-dialog");
    if (!dialog.open) dialog.showModal();
    setWizardStep(step);
  }

  function openDemo() {
    if (state.busy) return;
    clearErrors();
    state.files.posting = [];
    $("posting-text").value = $("demo-posting").content.textContent.trim();
    renderFiles("posting");
    updateCount();
    openWizard("posting");
  }

  function onSubmit(ev) {
    ev.preventDefault();
    if (state.busy) return;
    clearErrors();
    var text = $("posting-text").value.trim();
    var file = state.files.posting[0] || null;
    if (!file && !text) {
      setWizardStep("posting");
      setFieldError("posting", "공고 링크나 글을 붙여넣거나 파일을 올려 주세요.");
      $("posting-text").focus();
      return;
    }
    if ($("materials-step").hidden) {
      setWizardStep("materials");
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

    $("analysis-dialog").close();
    resetChat();
    setBusy(true);
    show($("landing"), false);
    show($("results"), false);
    startProgress();
    var shown = false;  // 중간 결과를 이미 보여 줬는가
    var finished = false;

    function onReport(report) {
      if (!shown) {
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
        setBusy(false, true);
        // 처음부터 다 끝난 결과면 결과로 옮겨 준다. 읽는 중이었다면 자리를 지킨다.
        if (!$("results").contains(document.activeElement) && window.scrollY < $("results").offsetTop) {
          scrollAndFocus($("results"), $("results-title"));
        }
      })
      .catch(function (err) {
        if (state.job !== job) return;  // 새로 분석을 눌러 멈춘 요청
        state.job = null;
        setBusy(false, false);
        if (err && !err.status && window.console) console.error(err);
        var msg = errorText(err && err.name === "TypeError" ? null : err, "서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.");
        if (shown) {  // 반쯤 채워진 결과를 완성본처럼 남기지 않는다
          show($("results"), false);
          state.report = null;
          resetChat();
        }
        show($("landing"), true);
        var field = err && err.body && err.body.field;
        openWizard(field === "posting" ? "posting" : "materials");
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

  function resultTabs() {
    return Array.from($("result-tabs").querySelectorAll('[role="tab"]'));
  }

  function tabPanel(tab) {
    return $(tab.getAttribute("aria-controls"));
  }

  function selectResultTab(tab) {
    resultTabs().forEach(function (candidate) {
      var selected = candidate === tab;
      candidate.setAttribute("aria-selected", String(selected));
      candidate.tabIndex = selected ? 0 : -1;
      show(tabPanel(candidate), selected);
    });
    var strip = $("result-tabs");
    var stripBounds = strip.getBoundingClientRect();
    var tabBounds = tab.getBoundingClientRect();
    var offset = Math.min(0, tabBounds.left - stripBounds.left) + Math.max(0, tabBounds.right - stripBounds.right);
    if (offset) strip.scrollLeft += offset;
  }

  function syncResultTabs(reset) {
    var tabs = resultTabs();
    tabs.forEach(function (tab) {
      show(tab, Array.from(tabPanel(tab).children).some(function (section) { return !section.hidden; }));
    });
    var current = !reset && tabs.find(function (tab) { return !tab.hidden && tab.getAttribute("aria-selected") === "true"; });
    if (!current) selectResultTab($("tab-overview"));
  }

  function activateResultTab(tab) {
    selectResultTab(tab);
    scrollAndFocus($("results"), tab);
  }

  function onResultTabKey(ev) {
    var tabs = resultTabs().filter(function (tab) { return !tab.hidden; });
    var index = tabs.indexOf(ev.target);
    if (index === -1) return;
    var next;
    if (ev.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
    else if (ev.key === "ArrowLeft") next = tabs[(index + tabs.length - 1) % tabs.length];
    else if (ev.key === "Home") next = tabs[0];
    else if (ev.key === "End") next = tabs[tabs.length - 1];
    if (!next) return;
    ev.preventDefault();
    activateResultTab(next);
  }

  function isPending(report, part) { return (report.pending || []).indexOf(part) >= 0; }

  /** first: 새 분석의 첫 결과. 그 뒤에 오는 결과는 바뀐 곳만 다시 그려 펼친 카드와 읽던 자리를 지킨다 (A46). */
  function renderReport(report, first) {
    var before = first ? null : state.report;
    function landed(part) { return !before || isPending(before, part) !== isPending(report, part); }
    var last = !(report.pending || []).length;
    state.report = report;
    if (!$("chat-card").hidden) renderStarters();
    if (report.mode) setMode(report.mode === "ai" ? "ai" : state.mode);
    show($("dl-error"), false);
    ["dl-md", "dl-json", "pdf-btn"].forEach(function (id) { $(id).disabled = !last; });
    renderMeta(report);
    var restNotices = renderPostingWarning(report);
    if (first) {
      $("downloads-fold").open = false;
      $("original-fold").open = false;
      renderGates(report);
    }
    renderBrief(report);
    renderNotices(restNotices);
    if (landed("signals")) { renderSignals(report); renderMap(report); }
    if (landed("materials") || landed("signals")) renderMaterials(report);
    if (landed("proposals")) renderProposals(report);
    if (landed("rewrites")) renderRewrites(report);
    if (landed("trends") || landed("company") || landed("signals")) renderTrends(report);
    if (last) { renderExcluded(report); renderUsage(report); }
    else { show($("excluded-card"), false); show($("usage-card"), false); }
    show($("results"), true);
    syncResultTabs(first);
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
    var title = p.title || "분석 결과";
    $("results-title").textContent = title;
    var parts = [];
    if (report.company && !title.includes(report.company)) parts.push(report.company);
    if (state.dev) parts.push("기준일 " + fmtDate(report.generated_at), report.mode === "ai" ? "AI 모드" : "기본 모드");
    var meta = $("report-meta");
    clear(meta);
    append(meta, parts.join(" · "));
    if (p.source_url && /^https?:\/\//i.test(p.source_url)) {
      append(meta, [parts.length ? " · " : "", el("a", { href: p.source_url, target: "_blank", rel: "noopener noreferrer" }, "원문 공고")]);
    }
    show(meta, !!meta.textContent);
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

  function renderBrief(report) {
    var list = $("brief-points");
    clear(list);
    var isPosting = report.looks_like_posting !== false;
    show($("result-brief"), isPosting);
    if (!isPosting) return;
    if (isPending(report, "signals")) {
      list.appendChild(el("li", { className: "waiting" }, "핵심 문장을 찾고 있어요."));
      return;
    }
    var points = (report.brief && report.brief.points) || [];
    points.forEach(function (point) {
      var signal = signalById(report, point.signal_id);
      var quote = ((signal && signal.sent_ids) || []).map(function (id) { return sentText(report, id); }).find(Boolean);
      list.appendChild(el("li", { className: "result-point" },
        quote === point.name ? null : el("h4", null, point.name),
        quote ? el("q", { className: "result-quote" }, quote) : null));
    });
    if (!points.length) list.appendChild(el("li", { className: "muted" }, "뚜렷한 신호를 찾지 못했어요."));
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
    notices.forEach(function (n) { ul.appendChild(el("li", null, n)); });
    show($("notices-fold"), notices.length > 0);
    setCount("notices-count", notices.length ? notices.length + "건" : "");
  }

  function renderSignals(report) {
    var box = $("signals");
    if (isPending(report, "signals")) { renderWaiting("signals-card", "signals-count", box, "이 공고만의 신호와 가이드를 쓰고 있어요."); return; }
    clear(box);
    var sigs = report.signals || [];
    show($("signals-card"), sigs.length > 0);
    setCount("signals-count", sigs.length ? sigs.length + "개" : "");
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

  /** 돌아가기 동작은 신호 탭과 대화창에서 각각 다르다. */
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
          onclick: function () { clearHighlights(); back.go(); }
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
    highlightSentences(signal.sent_ids, "신호: " + signal.name, {
      text: "← 신호로 돌아가기", go: function () { scrollAndFocus(card, btn, "center"); }
    });
  }

  function scrollToSentence(sid, chip) {
    document.querySelectorAll("#signals button[aria-pressed]").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
    setChatOpen(false);
    highlightSentences([sid], "대화 근거", {
      text: "← 대화로 돌아가기", go: function () { setChatOpen(true); chip.focus(); }
    });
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
    setCount("materials-count", waiting ? "분석 중" : "");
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
    function sigTier(d) { var s = signalById(report, d.signal_id); return s ? s.tier : "etc"; }
    // 신호 카드는 강도(이 공고만의 정도)만 보이고, 여기서는 공고의 어느 칸에서 나왔는지로 묶어 채울 순서를 보인다 (A54).
    // 배지 대신 묶음 제목을 쓴다: 강도 배지와 한 줄에 섞이면 무엇이 더 중요한지 헷갈린다.
    var groupKey = function (d) { var t = sigTier(d); return REQ_GROUP[t] ? t : "other"; };
    var sorted = byTier(diags, sigTier);
    var keys = sorted.map(groupKey).filter(function (k, i, a) { return a.indexOf(k) === i; });
    var lastKey = null;
    sorted.forEach(function (d) {
      var k = groupKey(d);
      if (keys.length > 1 && k !== lastKey) {
        var n = sorted.filter(function (x) { return groupKey(x) === k; }).length;
        listBox.appendChild(el("li", { className: "diag-group step-head" }, (REQ_GROUP[k] || "그 밖의 내용") + "에서 나온 신호 " + n + "개"));
      }
      lastKey = k;
      listBox.appendChild(el("li", { className: "diag" + (keys.length > 1 ? " step-item" : "") },
        el("div", { className: "diag-head" }, el("h5", null, signalName(report, d.signal_id)), verdictTag(d.verdict)),
        d.note ? el("p", { className: "diag-note" }, leadText(d.note, d.focus)) : null,
        materialLines(report, d.line_ids, true),
        d.gap ? el("p", { className: "diag-gap" }, el("span", { className: "gap-label" }, "보강할 점"), el("span", null, d.gap)) : null));
    });

    if (diags.some(function (d) { return d.depth; })) {
      // 이름표 뜻을 접어 둔다: L 숫자만 보고는 처음 온 사람이 알 수 없다
      listBox.appendChild(el("li", { className: "depth-limit" },
        el("details", { className: "sub-fold depth-guide" },
          el("summary", null, DEPTH_GUIDE_TITLE),
          el("p", null, DEPTH_GUIDE_LEAD),
          el("dl", null, [1, 2, 3, 4, 5].map(function (n) {
            return el("div", null, el("dt", null, DEPTH_LABELS[n]), el("dd", null, DEPTH_MEANINGS[n]));
          }))),
        el("p", null, DEPTH_LIMIT_NOTE)));
    }

    // 공통 요건
    var checks = report.requirement_checks || [];
    var box = $("checks");
    clear(box);
    show($("checks-empty"), !checks.length);
    $("checks-empty").textContent = "자격 요건·주요 업무·우대 사항에서 확인할 공통 요건을 찾지 못했습니다.";
    if (!checks.length) return;
    // 필수 요건 → 주요 업무 → 우대 사항 묶음 (F13). 묶음 안에서는 있음 → 없음.
    function group(tier, list) {
      var ul = el("ul", { className: "check-list" });
      var found = list.filter(function (c) { return c.status === "found"; });
      found.concat(list.filter(function (c) { return c.status !== "found"; })).forEach(function (c) {
        var ok = c.status === "found";
        var src = sentText(report, c.sent_id);
        ul.appendChild(el("li", { className: "check " + (ok ? "check-found" : "check-missing") },
          el("div", { className: "check-head" },
            el("strong", null, c.item),
            verdictTag(ok ? "proven" : "missing")),
          src !== null ? el("p", { className: "check-src" }, el("span", { className: "section-tag" }, "공고: "), el("q", null, src)) : null,
          ok ? materialLines(report, c.line_ids) : null));
      });
      return el("div", { className: "check-group check-tier-" + tier },
        el("h5", { className: "step-head" }, (REQ_GROUP[tier] || SECTION[tier] || tier) + " (" + list.length + "개 중 " + found.length + "개 있음)"), ul);
    }
    var groups = 0;
    TIER_ORDER.forEach(function (tier) {
      var list = checks.filter(function (c) { return (c.tier || "required") === tier; });
      if (!list.length) return;
      box.appendChild(group(tier, list));
      groups += 1;
    });
    box.classList.toggle("one", groups < 2);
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
          el("div", { className: "level-box" }, el("h5", null, "최소 버전"), checklist(p.minimum)),
          el("div", { className: "level-box" }, el("h5", null, "확장"), checklist(p.extension))),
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

  function companyHost(url) {
    try { return new URL(url).hostname.replace(/^www\./, ""); } catch (e) { return ""; }
  }

  /** 항목마다 어디서 왔는지 바로 보인다: 출처 링크와 날짜, 펼치면 근거 문장. */
  function source(url, label, when, quote) {
    return el("div", { className: "co-source" },
      el("p", { className: "co-source-line" }, outLink(url, label + " ↗") || label, el("span", null, companyHost(url) + " · " + when)),
      quote ? el("details", { className: "co-evidence" }, el("summary", null, "근거 문장 보기"), el("blockquote", null, quote)) : null);
  }

  function guessLine(label, text, strong) {
    return text ? el("div", { className: "co-guess" },
      el("p", { className: "co-guess-label" }, el("span", { className: "badge badge-hyp" }, "가설"), " " + label),
      el("p", { className: strong ? "co-question" : null }, text)) : null;
  }

  function coPanel(title, children, cls) {
    return el("section", { className: "co-panel" + (cls ? " " + cls : "") }, el("h4", { className: "co-kicker" }, title), children);
  }

  /** 회사 사이트·블로그에서 확인한 것 (A51): 정리한 내용이 먼저, 출처는 항목마다, 바로 가기는 맨 아래. */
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
        "회사 공식 사이트를 찾지 못했어요. ",
        el("button", { type: "button", className: "btn text-btn", onclick: function () { fixCompany("opt-company-url"); } }, "홈페이지 주소 적기")));
    }
    function notes(kind) { return (prof.notes || []).filter(function (n) { return n.kind === kind; }); }
    function noteItem(n, cls) {
      var where = "출처: " + (n.url === prof.careers_url ? "채용 페이지" : "회사 사이트");
      return el("div", { className: "co-note" }, el("p", { className: cls || null }, n.summary),
        source(n.url, where, n.checked_on + " 확인", n.quote));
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
    if (prof.site_url) {
      box.appendChild(el("p", { className: "company-fix" }, "찾은 회사가 다른가요? ",
        el("button", { type: "button", className: "btn text-btn", onclick: function () { fixCompany("opt-company"); } }, "회사 바꾸기")));
    }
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
        source(p.url, "원문 글 읽기", p.published_at || "날짜 표시 없음, " + p.checked_on + " 확인", p.quote)
      ]));
    });
  }

  /** 정리한 내용을 다 본 뒤, 직접 가 보고 싶은 사람을 위한 자리. */
  function renderCompanySources(report) {
    var box = $("company-sources");
    clear(box);
    var prof = report.company_profile;
    var tiles = !prof ? [] : [
      [prof.site_url, "공식 사이트", "제품과 서비스를 직접 살펴보기"],
      [prof.blog_url, "회사 블로그", "다른 글도 더 읽어 보기"],
      [prof.careers_url, "채용 페이지", "다른 공고와 채용 안내 보기"]
    ].filter(function (t) { return /^https?:\/\//i.test(t[0] || ""); }).map(function (t) {
      return el("a", { className: "co-tile", href: t[0], target: "_blank", rel: "noopener noreferrer" },
        el("strong", null, t[1] + " ↗"), el("span", null, t[2]), el("span", { className: "co-tile-host" }, companyHost(t[0])));
    });
    if (tiles.length) {
      box.appendChild(el("section", { className: "co-visit" }, el("h4", { className: "co-kicker" }, "직접 둘러보기"),
        el("div", { className: "co-tiles" }, tiles)));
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
          f.stale ? el("span", { className: "badge badge-stale" }, "지난 소식") : null),
        el("p", { className: "fact-title" }, f.summary),
        source(f.url, "기사 읽기", f.published_at, f.quote)));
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

  // ---------------------------------------------------------------- 바로가기

  function onJumpLink(ev) {
    var href = ev.currentTarget.getAttribute("href") || "";
    var target = $(href.slice(1));
    if (!target) return;
    ev.preventDefault();
    var heading = target.querySelector("h3[tabindex]");
    scrollAndFocus(target, heading);
  }

  // ---------------------------------------------------------------- 대화

  /** 대화가 비어 있으면 시작 질문 버튼을 보인다. 질문은 엔진이 답을 찾는 것만 서버가 골라 준다 (A57). */
  function renderStarters() {
    var log = $("chat-log");
    if (log.querySelector(".msg")) return;
    clear(log);
    var qs = (state.report && state.report.chat_starters) || [];
    if (!qs.length) return;
    log.appendChild(el("div", { className: "chat-starters", id: "chat-starters" },
      el("p", { className: "muted" }, "이런 걸 물어볼 수 있어요"),
      qs.map(function (q) {
        return el("button", { type: "button", className: "starter-btn", onclick: function () {
          $("chat-input").value = q;
          $("chat-form").requestSubmit();
        } }, q);
      })));
  }

  function setChatOpen(open, focus) {
    if (open) renderStarters();
    show($("chat-card"), open);
    $("chat-toggle").setAttribute("aria-expanded", String(open));
    if (focus) $(open ? "chat-input" : "chat-toggle").focus({ preventScroll: true });
  }

  function resetChat() {
    if (state.chatRequest) state.chatRequest.abort();
    state.chatRequest = null;
    setChatOpen(false);
    clear($("chat-log"));
    $("chat-input").value = "";
    $("chat-btn").disabled = false;
  }

  function onChat(ev) {
    ev.preventDefault();
    var input = $("chat-input");
    var q = input.value.trim();
    if (!q || !state.report || state.chatRequest) return;
    var request = new AbortController();
    state.chatRequest = request;
    var btn = $("chat-btn");
    btn.disabled = true;
    var log = $("chat-log");
    var starters = $("chat-starters");
    if (starters) log.removeChild(starters);
    log.appendChild(el("div", { className: "msg msg-q" }, el("span", { className: "who" }, "질문"), q));
    var pending = el("div", { className: "msg msg-a pending" }, el("span", { className: "ico-loupe", "aria-hidden": "true" }), " 공고를 훑어보는 중…");
    log.appendChild(pending);
    log.scrollTop = log.scrollHeight;
    input.value = "";
    input.focus({ preventScroll: true });
    var report = state.report;
    postJSON("/api/chat", { posting: report.posting, question: q }, { signal: request.signal })
      .then(function (r) { return r.json(); })
      .then(function (ans) {
        if (state.chatRequest !== request) return;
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
          chips.childNodes.length ? el("div", null, el("span", { className: "muted" }, "근거 문장"), chips) : null);
        log.replaceChild(node, pending);
      })
      .catch(function (err) {
        if (state.chatRequest !== request) return;
        log.replaceChild(el("div", { className: "msg msg-a msg-error" }, errorText(err, "답을 받지 못했습니다.")), pending);
        if (!input.value) input.value = q;
      })
      .then(function () {
        if (state.chatRequest !== request) return;
        state.chatRequest = null;
        btn.disabled = false;
        log.scrollTop = log.scrollHeight;
      });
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
    $("pdf-btn").addEventListener("click", onPdf);
    window.addEventListener("afterprint", function () { document.body.classList.remove("print-onepager"); });
    setupBox("posting");
    setupBox("materials");
    setupClip("posting");
    setupClip("materials");
    watchClipboardReturn();
    guardWindowDrop();
    $("start-btn").addEventListener("click", function () { openWizard("posting"); });
    $("demo-btn").addEventListener("click", openDemo);
    $("wizard-close").addEventListener("click", function () { $("analysis-dialog").close(); });
    $("analysis-dialog").addEventListener("close", function () {
      if (!state.busy && document.activeElement === document.body && !$("landing").hidden) $("start-btn").focus();
    });
    $("wizard-back").addEventListener("click", function () { setWizardStep("posting"); });
    $("clear-btn").addEventListener("click", clearInputs);
    $("new-btn").addEventListener("click", resetAll);
    $("reopen-btn").addEventListener("click", function () { openWizard("posting"); });
    $("cancel-analysis").addEventListener("click", cancelAnalysis);
    $("opt-proposals").addEventListener("change", syncOptionRows);
    $("opt-trends").addEventListener("change", syncOptionRows);
    $("company-edit").addEventListener("click", function () { showCompanyFields(true); $("opt-company").focus(); });
    $("analyze-form").addEventListener("submit", onSubmit);
    resultTabs().forEach(function (tab) {
      tab.addEventListener("click", function () { activateResultTab(tab); });
    });
    $("result-tabs").addEventListener("keydown", onResultTabKey);
    $("chat-toggle").addEventListener("click", function () { setChatOpen(true, true); });
    $("chat-close").addEventListener("click", function () { setChatOpen(false, true); });
    $("chat-card").addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") setChatOpen(false, true);
    });
    $("chat-form").addEventListener("submit", onChat);
    var downloads = $("downloads-fold");
    document.addEventListener("click", function (ev) {
      if (ev.isTrusted && downloads.open && !downloads.contains(ev.target)) downloads.open = false;
    });
    downloads.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && downloads.open) {
        downloads.open = false;
        downloads.querySelector("summary").focus();
      }
    });
    $("dl-md").addEventListener("click", onDownloadMd);
    $("dl-json").addEventListener("click", onDownloadJson);
    renderFiles("posting");
    renderFiles("materials");
    syncOptionRows();
    updateCount();
    loadMode();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
