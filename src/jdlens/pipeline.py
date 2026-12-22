"""분석 파이프라인 (PRD §7): 엔진 단계를 차례로 돌리고, 공급자가 있으면 AI 단계로 보강한 뒤
검증 하네스(verify)를 마지막 관문으로 통과시킨다.

순서
  규칙(classify · 걸림 조건 · build_signals · 공통 요건) → (AI) 신호 이름
  → 동시에 [(AI) 진단 | (AI) 회사 알아보기 | (AI) 회사 동향 | (AI) 고쳐 쓰기] → (AI) 제안 → verify + apply → Report

- 제안은 진단과 동향을 쓰므로 둘을 기다린다. 나머지는 서로 기다리지 않는다 (A46).
- 단계가 끝날 때마다 `progress`로 그때까지의 리포트를 알린다. 중간 리포트도 검증을 거친다.
- 비용 상한에 닿으면 남은 AI 단계는 건너뛰고 안내 1개를 남긴다.
- AI 문제(공급자 오류, 형식 오류, 예산 초과, 예외)로 analyze가 예외를 던지는 일은 없다.
  엔진 결과로 마감한다.
"""
from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import date, datetime
from typing import Any, Literal, Protocol

from jdlens.ai import enrich
from jdlens.ai.company import CompanyCache, ai_company, find_company
from jdlens.ai.news import NewsCache
from jdlens.ai.provider import LLMProvider, NullProvider, WebTools
from jdlens.ai.site import posting_sites
from jdlens.engine.baseline import Baseline
from jdlens.engine.role import baseline_for
from jdlens.engine.classify import classify, looks_like_posting
from jdlens.engine.chat import starter_questions
from jdlens.engine.depth import depths as engine_depths
from jdlens.engine.depth import with_depth
from jdlens.engine.diagnose import coverage as engine_coverage
from jdlens.engine.diagnose import diagnose as engine_diagnose
from jdlens.engine.gates import find_gates
from jdlens.engine.guide import fill_guides
from jdlens.engine.hiring import find_hiring
from jdlens.engine.materials import load_materials
from jdlens.engine.propose import propose as engine_propose
from jdlens.engine.requirements import check_requirements
from jdlens.engine.signals import build_signals, score_group
from jdlens.engine.tier import assign_tiers
from jdlens.intake.capture import (
    Capture, apply_bounds, check_bounds, engine_bounds, mask_light, needs_trim, normalize_paste, number_lines,
)
from jdlens.intake.posting import parse_posting
from jdlens.models import (
    AnalyzeOptions,
    ChatAnswer,
    CompanyProfile,
    Diagnosis,
    Fact,
    Hypothesis,
    Materials,
    Posting,
    PostingMeta,
    Proposal,
    Report,
    RequirementCheck,
    Rewrite,
    SentenceJudgement,
    Signal,
    Violation,
)
from jdlens.brief import make_brief
from jdlens.verify import VerifyContext, apply, verify, verify_chat

AI_PARALLEL = 4  # 한 분석이 동시에 돌리는 AI 단계 수
AHEAD_MIN_USD = 0.15  # 이만큼 남아 있을 때만 회사 자료를 먼저 찾는다: 모자라면 공고 신호가 예산을 먼저 쓴다 (A53)
PARTS = ("signals", "materials", "company", "trends", "proposals", "rewrites")  # 리포트에서 AI가 채우는 부분
AI_ONLY_NOTICE = "회사 알아보기는 AI 모드에서만 제공됩니다."
NO_COMPANY_NOTICE = "회사 알아보기: 공고에서 회사 이름을 찾지 못해 건너뛰었어요. 옵션의 '회사 이름'에 적고 다시 분석해 주세요."
SKIPPED_NOTICE = "비용 상한에 닿아 남은 AI 단계({steps})를 건너뛰고 기본 결과를 썼습니다."
CRASH_NOTICE = "{step}: AI 단계에서 예기치 않은 오류가 나 기본 결과를 썼습니다."
EMPTY_POSTING_NOTICE = "공고에서 분석할 문장을 찾지 못했어요. 공고 본문을 텍스트로 붙여 넣었는지 확인해 주세요."
NO_SIGNAL_NOTICE = (
    "이 공고에서는 기준선과 다른 고유 신호를 찾지 못했어요. 문장 대부분이 직무 공통 요건이거나 회사 안내(복리후생·채용 절차)입니다. "
    "포트폴리오 제안은 공고의 고유 신호에 연결해야 해서 이번에는 만들지 않았어요. "
    "문장 지도에서 '공통'으로 표시된 요건을 기본기로 준비하시고, 팀 소개·주요 업무가 더 자세한 공고 원문이 있다면 그것으로 다시 분석해 보세요."
)
COMMON_ONLY_NOTICE = "이 공고는 기준선과 다른 고유 신호가 적어, 공통 요건 기준으로 내 자료를 확인했어요."
NOT_POSTING_NOTICE = "채용공고가 아닌 것 같아요. 공고의 주요 업무·자격 요건이 들어 있는지 확인해 주세요."
REVERIFY_NOTICE = "내려받기 전에 리포트를 다시 검사해 {n}건을 뺐습니다."

_TITLE_COMPANY_RE = re.compile(
    r"^\s*(?:\[\s*([^\]]{1,40}?)\s*\]|【\s*([^】]{1,40}?)\s*】|「\s*([^」]{1,40}?)\s*」|<\s*([^>]{1,40}?)\s*>|\(\s*([^)]{1,40}?)\s*\))"
)


# ---------------------------------------------------------------- 보조


def infer_company(posting: Posting, options: AnalyzeOptions) -> str | None:
    """동향 검색용 회사 이름: options.company → 공고 제목의 "[회사] …" → 없음."""
    if options.company and options.company.strip():
        return options.company.strip()
    if posting.meta and posting.meta.company and len(posting.meta.company.strip()) <= 40:
        return posting.meta.company.strip()  # 붙여넣은 페이지에서 고른 회사 이름 줄 (A34)
    if posting.title:
        m = _TITLE_COMPANY_RE.match(posting.title)
        name = next((g for g in (m.groups() if m else ()) if g and g.strip()), None)
        if name:
            return name.strip()
    return _company_from_text(posting)


_COMPANY_LABEL_RE = re.compile(r"^\s*(?:회사\s*명|회사\s*이름|기업\s*명|회사)\s*[:：]\s*(.{1,40}?)\s*$")
_CORP_RE = re.compile(r"(?:\(주\)|㈜|주식회사)\s*([가-힣A-Za-z0-9&.]{2,20})|([가-힣A-Za-z0-9&.]{2,20})\s*(?:\(주\)|㈜|주식회사)")
_SUBJECT_RE = re.compile(r"(?<![가-힣A-Za-z0-9])([가-힣]{2,10}|[A-Z][A-Za-z0-9&.]{1,19})(?:는|은|의|에서는|에서|가|이)(?=\s)")
_NOT_COMPANY = {
    "우리", "저희", "당사", "회사", "우리팀", "팀", "고객", "사용자", "지원자", "개발자", "엔지니어", "포지션", "이번", "이곳",
    "여러분", "본인", "서비스", "제품", "플랫폼", "모든", "다양한", "이런", "그런", "해당", "업무", "직무", "합류", "이분",
    "데이터", "시스템", "문제", "기술", "개발", "경험", "역량", "사람", "동료", "구성원", "조직", "채용", "전형", "과정",
    "결과", "코드", "모델", "연구", "프로젝트", "인프라", "운영", "기획", "디자인", "비즈니스", "마케팅", "영업", "이들",
    "The", "We", "Our", "This", "You",
}


def _company_from_text(posting: Posting) -> str | None:
    """공고 본문에서 회사 이름을 찾는다: '회사명:' 줄 → (주)/주식회사 표기 → 소개 문단에서 주어로 2번 이상 나온 이름."""
    sents = posting.sentences
    for s in sents:
        m = _COMPANY_LABEL_RE.match(s.text)
        if m:
            return m.group(1).strip()
    for s in sents:
        m = _CORP_RE.search(s.text)
        if m:
            name = re.sub(r"(?:에서는|에서|는|은|의|가|이|와|과|를|을)$", "", (m.group(1) or m.group(2)).strip())
            if len(name) >= 2:
                return name
    counts: dict[str, int] = {}
    first: dict[str, int] = {}
    for i, s in enumerate(sents):
        weight = 2 if s.section == "intro" else 1
        for m in _SUBJECT_RE.finditer(s.text):
            name = m.group(1)
            if name in _NOT_COMPANY or len(name) < 2:
                continue
            counts[name] = counts.get(name, 0) + weight
            first.setdefault(name, i)
    if not counts:
        return None
    best = max(counts, key=lambda n: (counts[n], -first[n]))
    return best if counts[best] >= 3 else None


class _RecordingWeb:
    """WebTools를 감싸 실제로 연 페이지(오늘 열어 다시 쓰는 기사 포함) 본문을 모은다 (V2의 기준)."""

    def __init__(self, inner: WebTools, usage: Any = None) -> None:
        self.inner = inner
        self.usage = usage
        self.pages: dict[str, str] = {}
        self.searches = 0
        self.closed = False  # 분석을 그만뒀다: 먼저 시작해 둔 찾기가 더 검색하거나 열지 않게 한다 (A53)
        self._lock = threading.Lock()  # 검색은 여러 개가 함께 돈다 (A46)

    def web_search(self, query: str, domains: Sequence[str] | None = None) -> list[dict]:
        if self.closed:
            raise RuntimeError("분석이 중단됨")
        res = self.inner.web_search(query, domains)
        with self._lock:
            self.searches += 1
            if self.usage is not None:
                self.usage.web_searches += 1
        return res

    def fetch_page(self, url: str) -> dict:
        if self.closed:
            raise RuntimeError("분석이 중단됨")
        page = self.inner.fetch_page(url)
        if isinstance(page, dict) and page.get("text"):
            with self._lock:
                self.pages[url] = str(page["text"])
                if page.get("final_url"):  # 다른 주소로 옮겨졌으면 근거에는 옮겨진 주소가 적힌다 (V2)
                    self.pages[str(page["final_url"])] = str(page["text"])
                if self.usage is not None:
                    self.usage.pages_fetched += 1
        return page

    def reuse(self, pages: Mapping[str, Mapping[str, Any]]) -> None:
        """오늘 이미 연 기사를 다시 쓴다: V2가 대조할 본문으로 넣고, 연 페이지 수에는 세지 않는다 (A48)."""
        with self._lock:
            self.pages.update({u: str(p["text"]) for u, p in pages.items()})

    def snapshot(self) -> dict[str, str]:
        with self._lock:  # 다른 단계가 아직 페이지를 여는 중일 수 있다
            return dict(self.pages)


def _is_ai(provider: LLMProvider | None) -> bool:
    return provider is not None and not isinstance(provider, NullProvider)


class _AIRunner:
    """AI 단계 실행기: 예산 확인, 예외 차단, 안내·위반 수집. 여러 단계를 동시에 돌려도 된다 (A46).

    안내·위반은 먼저 끝난 순서가 아니라 ORDER 순서로 모은다 (같은 응답이면 같은 리포트).
    """

    ORDER = ("name_signals", "diagnose", "company", "trends", "propose", "rewrite")

    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider
        self._notices: dict[str, list[str]] = {}
        self._violations: dict[str, list[Violation]] = {}
        self._skipped: set[str] = set()

    @property
    def exhausted(self) -> bool:
        usage = getattr(self.provider, "usage", None)
        return bool(usage is not None and usage.budget_exhausted)

    def run(self, step: str, fn: Callable[[], enrich.Enriched[Any]], fallback: Any) -> Any:
        if self.exhausted:
            self._skipped.add(step)
            return fallback
        try:
            res = fn()
        except Exception:  # noqa: BLE001 — AI 문제로 분석이 멈추지 않는다
            self._notices[step] = [CRASH_NOTICE.format(step=enrich.STEP_LABELS.get(step, step))]
            return fallback
        finally:
            release = getattr(getattr(self.provider, "meter", None), "release", None)
            if release is not None:
                release()
        self._notices[step] = list(res.notices)
        self._violations[step] = list(res.violations)
        return res.value

    @property
    def violations(self) -> list[Violation]:
        return [v for step in self.ORDER for v in self._violations.get(step, [])]

    def final_notices(self) -> list[str]:
        out = [n for step in self.ORDER for n in self._notices.get(step, [])]
        skipped = [enrich.STEP_LABELS.get(step, step) for step in self.ORDER if step in self._skipped]
        if skipped:
            out.append(SKIPPED_NOTICE.format(steps=", ".join(skipped)))
        return out


def _stop_finders_on_error(progress: Progress, recorder: _RecordingWeb | None) -> Progress:
    """알림이 예외를 던지면(보는 사람이 떠났다) 먼저 시작해 둔 찾기도 더 나아가지 않게 한다 (A53)."""

    def tell(step: str, state: Literal["start", "done"], report: Report | None = None) -> None:
        try:
            progress(step, state, report)
        except BaseException:
            if recorder is not None:
                recorder.closed = True
            raise

    return tell


def _start_ahead(provider: LLMProvider, finders: Mapping[str, Callable[[], Any]]) -> dict[str, Future[Any]]:
    """회사 자료 찾기를 먼저 시작한다 (A53). 결과와 예외는 그 자료를 쓰는 단계가 받는다."""

    def release_after(find: Callable[[], Any]) -> Any:
        try:
            return find()
        finally:
            release = getattr(getattr(provider, "meter", None), "release", None)
            if release is not None:
                release()

    pool = ThreadPoolExecutor(max_workers=len(finders))
    try:
        return {step: pool.submit(release_after, find) for step, find in finders.items()}
    finally:
        pool.shutdown(wait=False)  # 맡긴 일은 끝까지 돌고, 스레드는 그 뒤에 사라진다


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


# ---------------------------------------------------------------- analyze


class Progress(Protocol):
    """분석 진행 알림 (A46). 예외를 던지면 분석을 멈춘다 (사용자가 떠난 경우)."""

    def __call__(self, step: str, state: Literal["start", "done"], report: Report | None = None) -> None: ...


def _no_progress(step: str, state: str, report: Report | None = None) -> None:
    return None


def analyze(
    posting: Posting,
    materials_text: str | None,
    options: AnalyzeOptions,
    provider: LLMProvider | None = None,
    web: WebTools | None = None,
    today: date | None = None,
    *,
    baseline: Baseline | None = None,
    progress: Progress = _no_progress,
    news_cache: NewsCache | None = None,
    company_cache: CompanyCache | None = None,
) -> Report:
    """news_cache: 같은 회사의 기사를 하루 동안 다시 쓴다 (A48). 없으면 매번 새로 찾는다.
    company_cache: 같은 회사의 사이트와 블로그 글 목록을 하루 동안 다시 쓴다 (A51).

    progress: 단계(rules, signals, materials, company, trends, rewrites, proposals)가 시작하고 끝날 때 부른다.
    끝날 때는 그때까지의 리포트를 함께 준다. 중간 리포트도 검증(F9)을 거치고, 아직 없는 부분은 `pending`에 적는다."""
    today = today or date.today()
    baseline = baseline or baseline_for(posting)
    ai_mode = _is_ai(provider)
    runner = _AIRunner(provider) if ai_mode else None  # type: ignore[arg-type]
    notices: list[str] = []

    # F2·F3 엔진
    progress("rules", "start")
    judgements = classify(posting, baseline)
    is_posting = looks_like_posting(posting, judgements, baseline)
    gates = find_gates(posting, judgements)
    hiring = find_hiring(posting, gates)
    signals = build_signals(posting, judgements, baseline)

    # F4 내 자료 (공통 요건 확인은 신호와 관계없다)
    materials: Materials | None = None
    if materials_text and materials_text.strip():
        materials = load_materials(materials_text)
        if not materials.lines:
            materials = None
    requirement_checks: list[RequirementCheck] = []
    if materials is not None:
        requirement_checks = check_requirements(posting, judgements, materials, baseline)
    line_depths = engine_depths(materials)  # F14: 줄마다 한 번. 진단의 depth는 판정이 정해진 뒤 build()에서 붙인다

    diagnoses: list[Diagnosis] = []
    proposals: list[Proposal] = []
    facts: list[Fact] = []
    hypotheses: list[Hypothesis] = []
    rewrites: list[Rewrite] = []
    profile: CompanyProfile | None = None
    company = infer_company(posting, options)
    recorder: _RecordingWeb | None = None
    want_trends = False
    if options.want_trends:
        if runner is None:
            notices.append(AI_ONLY_NOTICE)
        elif company is None:
            notices.append(NO_COMPANY_NOTICE)
        else:
            want_trends = True
            recorder = _RecordingWeb(web, getattr(provider, "usage", None)) if web is not None else None

    def build(pending: Sequence[str] = ()) -> Report:
        """지금까지의 결과로 리포트를 만들고 검증한다. pending에 든 부분은 비워 둔다."""
        shown = [] if "signals" in pending else signals
        diag = [] if "signals" in pending or "materials" in pending else with_depth(diagnoses, line_depths)
        report = Report(
            mode="ai" if ai_mode else "basic",
            generated_at=datetime.combine(today, datetime.now().time()),
            posting=posting,
            judgements=judgements,
            signals=shown,
            materials=materials,
            diagnoses=diag,
            line_depths=line_depths,
            gates=gates,
            hiring=hiring,
            requirement_checks=requirement_checks,
            looks_like_posting=is_posting,
            coverage=engine_coverage(shown, diag) if materials is not None and "materials" not in pending else None,
            proposals=proposals,
            rewrites=rewrites,
            facts=facts,
            hypotheses=hypotheses,
            company_profile=profile,
            options=options,
            company=company,
            pending=list(pending),
        )
        if runner is not None and not pending:
            report.excluded = list(runner.violations)
        # F9 관문: 중간 결과도 검증을 거친 것만 내보낸다
        ctx = VerifyContext(
            posting=posting,
            judgements=judgements,
            materials=materials,
            today=today,
            fetched_pages=recorder.snapshot() if recorder else {},
        )
        report = apply(report, verify(report, ctx))
        report.brief = make_brief(report)
        report.chat_starters = _starters(report)
        return report

    if runner is None:
        signals = assign_tiers(fill_guides(signals, posting), posting)
        if materials is not None:
            diagnoses = engine_diagnose(signals, posting, materials, baseline)
        if options.want_proposals and signals:
            proposals = engine_propose(signals, posting, diagnoses, baseline)
        progress("rules", "done")
    else:
        ai = runner
        pending = ["signals"]
        if materials is not None:
            pending.append("materials")
        if want_trends:
            pending += ["company", "trends"]
        if options.want_proposals:
            pending.append("proposals")
        if materials is not None:
            pending.append("rewrites")
        if not signals:  # 신호가 없으면 신호에 기대는 AI 단계는 돌지 않는다
            pending = [p for p in pending if p in ("company", "trends")]
        progress = _stop_finders_on_error(progress, recorder)
        progress("rules", "done", build(pending) if pending else None)

        # 회사 사이트·블로그·기사 찾기는 AI가 정리한 신호를 기다리지 않는다: 규칙이 만든 신호로 먼저 시작한다 (A53)
        rule_signals = signals
        finders: dict[str, Callable[[], Any]] = {}
        if want_trends and recorder is not None:
            finders["company"] = lambda: find_company(
                provider, recorder, company, rule_signals, today,  # type: ignore[arg-type]
                site_url=options.company_url, posting_urls=posting_sites(s.text for s in posting.sentences), cache=company_cache,
            )
            finders["trends"] = lambda: enrich.find_news(
                provider, recorder, company, rule_signals, today, news_cache)  # type: ignore[arg-type]
        meter = getattr(provider, "meter", None)
        # 비교 실행용 스위치 (A58): 실제 공급자의 설정에서 읽고, 없으면 켠다
        trends_focus = bool(getattr(getattr(provider, "settings", None), "trends_focus", True))
        ahead: dict[str, Future[Any]] = {}
        if finders and (meter is None or meter.room() >= AHEAD_MIN_USD):
            for step in finders:
                progress(step, "start")
            ahead = _start_ahead(provider, finders)  # type: ignore[arg-type]
        # 먼저 시작했으면 그 결과를 기다리고, 아니면 그 단계에서 찾는다
        found = {step: ahead[step].result if step in ahead else find for step, find in finders.items()}

        if signals:
            progress("signals", "start")
            signals = ai.run(
                "name_signals",
                lambda: enrich.ai_name_signals(
                    provider, posting, judgements, signals,  # type: ignore[arg-type]
                    score_fn=lambda ids: score_group(posting, judgements, ids, baseline),
                ),
                signals,
            )
            signals = assign_tiers(fill_guides(signals, posting), posting)
            pending.remove("signals")
            if not signals:  # 검증에서 모두 빠졌다: 신호에 기대는 단계는 할 일이 없다
                pending = [p for p in pending if p in ("company", "trends")]
            progress("signals", "done", build(pending) if pending else None)

        # 신호가 정해지면 내 자료·동향·고쳐 쓰기는 서로 기다릴 일이 없다. 제안만 진단과 동향을 기다린다 (A46)
        engine_diag = engine_diagnose(signals, posting, materials, baseline) if materials is not None else []
        jobs: dict[str, Callable[[], Any]] = {}
        if "materials" in pending:
            jobs["materials"] = lambda: ai.run(
                "diagnose",
                lambda: enrich.ai_diagnose(provider, signals, posting, materials, engine_diag),  # type: ignore[arg-type]
                engine_diag,
            )
        if "company" in pending:
            jobs["company"] = lambda: ai.run(
                "company",
                lambda: ai_company(
                    provider, recorder, company, signals, today,  # type: ignore[arg-type]
                    role=posting.title, found=found.get("company"),
                ),
                None,
            )
        if "trends" in pending:
            jobs["trends"] = lambda: ai.run(
                "trends",
                lambda: enrich.ai_trends(provider, recorder, company, signals, today,  # type: ignore[arg-type]
                                         found=found.get("trends"), focus=trends_focus),
                enrich.Trends(),
            )
        if "rewrites" in pending:
            jobs["rewrites"] = lambda: ai.run(
                "rewrite",
                lambda: enrich.ai_rewrite(provider, signals, materials),  # type: ignore[arg-type]
                [],
            )

        def propose() -> list[Proposal]:
            base = engine_propose(signals, posting, diagnoses, baseline)
            return ai.run(
                "propose",
                lambda: enrich.ai_propose(
                    provider, signals, diagnoses, facts, base,  # type: ignore[arg-type]
                    has_materials=materials is not None, posting=posting, materials=materials,
                ),
                base,
            )

        with ThreadPoolExecutor(max_workers=AI_PARALLEL) as pool:
            running: dict[Future[Any], str] = {}

            def start(step: str, job: Callable[[], Any]) -> None:
                if step not in ahead:
                    progress(step, "start")
                running[pool.submit(job)] = step

            for step, job in jobs.items():
                start(step, job)
            while True:
                if "proposals" in pending and "proposals" not in running.values() \
                        and not {"materials", "trends"} & set(pending):
                    start("proposals", propose)
                if not running:
                    break
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for fut in sorted(done, key=lambda f: PARTS.index(running[f])):
                    step, value = running.pop(fut), fut.result()
                    if step == "materials":
                        diagnoses = value
                    elif step == "company":
                        profile = value
                    elif step == "trends":
                        facts, hypotheses = list(value.facts), list(value.hypotheses)
                    elif step == "rewrites":
                        rewrites = value
                    else:
                        proposals = value
                    pending.remove(step)
                    progress(step, "done", build(pending) if pending else None)
        wait(ahead.values())  # 비용 상한으로 건너뛴 단계의 찾기가 아직 돌 수 있다: 사용량을 다 센 뒤에 마친다
        notices.extend(ai.final_notices())

    report = build()
    # 빈 결과에는 이유를 남긴다 (신호가 없으면 V7상 제안도 만들 수 없다: 제안은 신호 ID에 연결돼야 한다)
    if not posting.sentences:
        notices.insert(0, EMPTY_POSTING_NOTICE)
    elif not is_posting:
        notices.insert(0, NOT_POSTING_NOTICE)
    elif not report.signals:
        lead = [NO_SIGNAL_NOTICE]
        if report.materials is not None:
            lead.append(COMMON_ONLY_NOTICE)
        notices[:0] = lead
    report.notices = _dedupe(notices)

    # F11 사용량
    if ai_mode:
        usage = getattr(provider, "usage", None)
        if usage is not None:
            report.usage = usage.model_copy()
    return report


# 복사가 막혔거나 본문이 이미지인 공고 (A60). 캡처는 AI가 읽으므로 AI 모드에서만 된다.
CAPTURE_TIP = ("복사가 막혔거나 본문이 이미지인 공고는 본문을 화면 캡처(윈도우 Win+Shift+S, 맥 ⌘+Ctrl+Shift+4)해서 "
               "공고 칸에 붙여넣거나 이미지로 올려 주세요(AI 모드).")
TRIM_NOTICE = "{origin}에서 메뉴·추천 공고 등 {dropped}줄을 빼고 공고 본문 {kept}줄로 분석했어요."
NO_BODY_HINT = (
    "공고 본문(주요 업무·자격 요건)을 찾지 못했어요. 페이지 전체를 복사하면 본문이 빠질 때가 있어요. "
    "공고 본문 글자 위를 한 번 클릭한 뒤 Ctrl+A(맥은 ⌘A)로 다시 복사해 붙여넣어 주세요. "
    + CAPTURE_TIP
)


# 같은 상황을 입력 방식에 맞게 말한다 (A41)
ORIGIN_LABEL = {"paste": "붙여넣은 글", "url": "공고 페이지", "file": "올린 파일"}
NO_BODY_HINT_FILE = (
    "올린 파일에서 공고 본문(주요 업무·자격 요건)을 찾지 못했어요. 본문이 이미지로 들어 있거나 일부만 저장된 파일일 수 있어요. "
    "결과가 이상하면 공고 내용을 복사해 붙여넣어 주세요."
)
NO_BODY_HINT_URL = (
    "이 주소에서 공고 본문(주요 업무·자격 요건)을 찾지 못했어요. "
    "공고 본문 글자 위를 한 번 클릭한 뒤 Ctrl+A(맥은 ⌘A)로 복사해 붙여넣어 주세요. "
    + CAPTURE_TIP
)
_NO_BODY = {"paste": NO_BODY_HINT, "url": NO_BODY_HINT_URL, "file": NO_BODY_HINT_FILE}


SUMMARY_VALUE_CHARS = 12  # 요약 칸 값("경력", "5년 이상", "대졸")의 길이. 실제 자격 요건 문장은 보통 20자를 넘는다


def _missing_body(posting: Posting, cap: Capture) -> bool:
    """본문을 못 받은 것 같은가 (A37). 주요 업무가 없고, 자격 요건이 3문장 미만이거나
    요약 칸 값처럼 짧은 줄뿐(중간 길이 12자 미만)이거나, 본문 범위를 아예 못 찾았으면 그렇다고 본다."""
    if any(sn.section == "duties" for sn in posting.sentences):
        return False
    req = sorted(len(sn.text) for sn in posting.sentences if sn.section == "required")
    if len(req) < 3 or cap.trimmed_by == "none":
        return True
    return req[len(req) // 2] < SUMMARY_VALUE_CHARS


def intake_paste(
    text: str,
    provider: LLMProvider | None = None,
    source_url: str | None = None,
    *,
    provider_factory: Callable[[], LLMProvider | None] | None = None,
    origin: str = "paste",
    title: str | None = None,
) -> tuple[Posting, list[str]]:
    """공고 페이지 전체 복붙 → 정제 → 문장 (A34). (공고, 안내)를 돌려준다. 예외를 던지지 않는다.

    순서: 가벼운 가림(A35) → 줄 번호 → 규칙 범위 → (깨끗하지 않고 AI가 있으면) AI 범위 → 범위 검사 → 원문 줄 자르기.
    규칙 범위도 쓸 수 없으면 가린 글 전체를 그대로 쓴다 (지금까지와 같은 동작).
    붙여넣은 원문은 이 함수 밖으로 나가지 않는다.
    provider_factory: AI가 필요할 때만(깨끗하지 않은 글) 공급자를 만든다.
    origin: "paste" | "url" | "file". 링크로 읽은 페이지와 올린 파일도 같은 정제를 거친다 (A41). 안내 문구만 다르다.
    title: 페이지·파일에서 알아낸 제목. 있으면 본문에서 고른 제목 줄보다 먼저 쓴다.
    """
    masked_text, masked = mask_light(normalize_paste(text))
    lines = number_lines(masked_text)
    notices: list[str] = []
    bounds = engine_bounds(lines)
    by = "engine"
    if needs_trim(lines, bounds) and provider is None and provider_factory is not None:
        try:
            provider = provider_factory()
        except Exception:  # noqa: BLE001 — 공급자를 못 만들면 규칙으로만 자른다
            provider = None
    if needs_trim(lines, bounds) and _is_ai(provider):
        try:
            got = enrich.ai_trim_posting(provider, lines, bounds)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 — 정제 실패로 분석을 멈추지 않는다
            got = enrich.Enriched(bounds, notices=[CRASH_NOTICE.format(step="공고 본문 고르기")])
        bounds, by = got.value, ("ai" if got.used_ai else "engine")
        notices += got.notices
    if check_bounds(lines, bounds) is None:
        cap = apply_bounds(lines, bounds, masked=masked, by=by)
    else:
        cap = Capture(body="\n".join(ln.text for ln in lines), body_lines=len(lines), dropped_lines=0,
                      masked=masked, trimmed_by="none")
    posting = parse_posting(cap.body, source_url=source_url, title=title or cap.title)
    posting.meta = PostingMeta(
        company=cap.company, highlights=cap.highlights, tags=cap.tags, body_lines=cap.body_lines,
        dropped_lines=cap.dropped_lines, masked=cap.masked, trimmed_by=cap.trimmed_by,  # type: ignore[arg-type]
    )
    if cap.dropped_lines:
        notices.append(TRIM_NOTICE.format(origin=ORIGIN_LABEL[origin], dropped=cap.dropped_lines, kept=cap.body_lines))
    if _missing_body(posting, cap):
        notices.append(_NO_BODY[origin])  # A37: 본문이 iframe·이미지라 복사에 안 담긴 경우
    return posting, notices


def page_lacks_posting(posting: Posting, notices: list[str]) -> bool:
    """링크로 연 페이지에 공고 본문이 없다고 볼까 (A41). 제목 없이 글만 있는 공고는 본문이 있는 것으로 본다."""
    if NO_BODY_HINT_URL not in notices:
        return False
    if any(sn.section != "intro" for sn in posting.sentences):
        return True  # 요약 칸(경력·학력)만 있고 본문은 없는 페이지
    baseline = baseline_for(posting)
    return not looks_like_posting(posting, classify(posting, baseline), baseline)


def analyze_text(
    text: str,
    source_url: str | None = None,
    title: str | None = None,
    materials_text: str | None = None,
    options: AnalyzeOptions | None = None,
    provider: LLMProvider | None = None,
    web: WebTools | None = None,
    today: date | None = None,
) -> Report:
    posting = parse_posting(text, source_url=source_url, title=title)
    return analyze(posting, materials_text, options or AnalyzeOptions(), provider, web, today)


# ---------------------------------------------------------------- 다시 검사 (클라이언트가 보낸 리포트)


def reverify(report: Report, *, baseline: Baseline | None = None) -> Report:
    """클라이언트가 돌려보낸 리포트(예: /api/report.md 입력)를 렌더링 전에 다시 검사한다.

    report_md는 순수 렌더러라 받은 리포트를 그대로 그린다. 웹 층은 그리기 전에 이 함수를 불러야 한다.
    - 판정(judgements)은 믿지 않고 리포트의 공고로 **다시 분류**해 바꾼다 (같은 입력 → 같은 판정).
    - 신호 점수·강도는 PRD §5.1 규칙으로 다시 계산한다 (고유 문장만). 2점 이하가 되면 V4로 뺀다.
    - 증거 깊이(줄·진단)는 리포트의 내 자료로 다시 계산한다 (F14).
    - V1·V3·V4·V5·V6·V7을 리포트 자신(공고·내 자료·준비 기간, 기준일 = generated_at 날짜)으로 검사한다.
    - **V2는 건너뛴다**: 이번 실행에서 연 페이지 본문이 없어 동향 인용을 다시 증명할 수 없다.
      (동향 사실은 분석 때 V2를 통과한 것이며, 클라이언트가 바꿨는지는 여기서 알 수 없다.)
    """
    baseline = baseline or baseline_for(report.posting)
    r = report.model_copy(deep=True)
    r.judgements = classify(r.posting, baseline)
    extra: list[Violation] = []
    kept: list[Signal] = []
    for sg in r.signals:
        score, bd = score_group(r.posting, r.judgements, list(sg.sent_ids), baseline)
        level = "strong" if score >= enrich.STRONG_MIN else "medium" if score >= enrich.MEDIUM_MIN else None
        if level is None:
            extra.append(Violation(rule="V4", item_id=f"신호:{sg.signal_id}",
                                   reason=f"고유 근거로 다시 계산한 강도 점수 {score}점 (2점 이하 제외)"))
        sg.score, sg.breakdown = score, bd
        if level is not None:
            sg.level = level  # type: ignore[assignment]
        kept.append(sg)
    r.signals = assign_tiers(fill_guides(kept, r.posting), r.posting)
    r.line_depths = engine_depths(r.materials)  # 깊이도 믿지 않고 내 자료로 다시 정한다 (F14)
    r.diagnoses = with_depth(r.diagnoses, r.line_depths)
    ctx = VerifyContext(
        posting=r.posting,
        judgements=r.judgements,
        materials=r.materials,
        today=r.generated_at.date(),
        fetched_pages={},
    )
    found = verify(r, ctx, check_external=False)
    flagged = {v.item_id for v in found}
    violations = found + [v for v in extra if v.item_id not in flagged]
    before = len(r.excluded)
    r = apply(r, violations)
    if r.coverage is not None:
        r.coverage = engine_coverage(r.signals, r.diagnoses)
    added = len(r.excluded) - before
    if added:
        r.notices = _dedupe([*r.notices, REVERIFY_NOTICE.format(n=added)])
    r.brief = make_brief(r)  # 클라이언트가 보낸 요약은 믿지 않고 다시 만든다
    r.chat_starters = _starters(r)
    return r


# ---------------------------------------------------------------- 대화 (F6)
def _starters(report: Report) -> list[str]:
    """시작 질문은 신호·진단이 다 나온 뒤에만 만든다 (중간 결과에서 바뀌며 깜빡이지 않게)."""
    if "signals" in report.pending or "materials" in report.pending:
        return []
    return starter_questions(report.posting, report.judgements, report.signals, report.diagnoses, report.gates)




def chat(
    question: str,
    report_or_posting: Report | Posting,
    provider: LLMProvider | None = None,
    *,
    judgements: list[SentenceJudgement] | None = None,
) -> ChatAnswer:
    """엔진 답(근거 문장 발췌) → 공급자가 있으면 AI 답. 근거 ID는 마지막에 다시 검사한다."""
    from jdlens.engine.chat import answer, retrieve

    if isinstance(report_or_posting, Report):
        posting = report_or_posting.posting
        judgements = judgements or report_or_posting.judgements
    else:
        posting = report_or_posting
        if judgements is None:
            judgements = classify(posting, baseline_for(posting))

    base = answer(question, posting, judgements)
    if verify_chat(base, posting):  # 엔진 계약 위반 방어: 없는 ID는 지운다
        known = posting.ids()
        ids = [s for s in base.sent_ids if s in known]
        base = base.model_copy(update={"sent_ids": ids, "found": base.found and bool(ids)})

    if not _is_ai(provider):
        return base
    try:
        retrieved = retrieve(question, posting, judgements)
        res = enrich.ai_chat(provider, question, posting, retrieved, base)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001
        return base
    ans = res.value
    if verify_chat(ans, posting):  # 마지막 관문에서 걸리면 엔진 답 + 왜 기본 답인지 한 줄
        return base.model_copy(update={"notices": _dedupe(list(res.notices) + [enrich.CHAT_FALLBACK_NOTICE])})
    if res.notices and ans is not base:
        ans = ans.model_copy(update={"notices": _dedupe(list(ans.notices) + list(res.notices))})
    elif res.notices:
        ans = ans.model_copy(update={"notices": list(res.notices)})
    return ans


__all__ = ["analyze", "analyze_text", "chat", "infer_company", "reverify"]
