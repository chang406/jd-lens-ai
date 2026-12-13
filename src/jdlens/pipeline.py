"""분석 파이프라인 (PRD §7): 엔진 단계를 차례로 돌리고, 공급자가 있으면 AI 단계로 보강한 뒤
검증 하네스(verify)를 마지막 관문으로 통과시킨다.

순서
  classify → build_signals → (AI) 신호 이름 → 내 자료 → diagnose → (AI) 진단 → coverage
  → propose → (AI) 제안 → (AI) 회사 동향 → (AI) 고쳐 쓰기 → verify + apply → Report

- AI 단계는 값이 큰 것부터 돈다 (신호 → 진단 → 제안 → 동향 → 고쳐 쓰기). 비용 상한에 닿으면
  남은 AI 단계는 건너뛰고 안내 1개를 남긴다.
- AI 문제(공급자 오류, 형식 오류, 예산 초과, 예외)로 analyze가 예외를 던지는 일은 없다.
  엔진 결과로 마감한다.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from jdlens.ai import enrich
from jdlens.ai.provider import LLMProvider, NullProvider, WebTools
from jdlens.engine.baseline import Baseline, load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.diagnose import coverage as engine_coverage
from jdlens.engine.diagnose import diagnose as engine_diagnose
from jdlens.engine.materials import load_materials
from jdlens.engine.propose import propose as engine_propose
from jdlens.engine.signals import build_signals, score_group
from jdlens.intake.posting import parse_posting
from jdlens.models import (
    AnalyzeOptions,
    ChatAnswer,
    Diagnosis,
    Fact,
    Hypothesis,
    Materials,
    Posting,
    Proposal,
    Report,
    Rewrite,
    SentenceJudgement,
    Signal,
    Violation,
)
from jdlens.verify import VerifyContext, apply, verify, verify_chat

AI_ONLY_NOTICE = "회사 동향은 AI 모드에서만 제공됩니다."
NO_COMPANY_NOTICE = "회사 동향: 회사 이름을 알 수 없어 건너뛰었습니다 (회사 이름을 직접 넣어 주세요)."
SKIPPED_NOTICE = "비용 상한에 닿아 남은 AI 단계({steps})를 건너뛰고 기본 결과를 썼습니다."
CRASH_NOTICE = "{step}: AI 단계에서 예기치 않은 오류가 나 기본 결과를 썼습니다."

_TITLE_COMPANY_RE = re.compile(r"^\s*[\[【(<「]\s*([^\]】)>」]{1,40}?)\s*[\]】)>」]")


# ---------------------------------------------------------------- 보조


def infer_company(posting: Posting, options: AnalyzeOptions) -> str | None:
    """동향 검색용 회사 이름: options.company → 공고 제목의 "[회사] …" → 없음."""
    if options.company and options.company.strip():
        return options.company.strip()
    if posting.title:
        m = _TITLE_COMPANY_RE.match(posting.title)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


class _RecordingWeb:
    """WebTools를 감싸 이번 실행에서 실제로 연 페이지 본문을 모은다 (V2의 기준)."""

    def __init__(self, inner: WebTools) -> None:
        self.inner = inner
        self.pages: dict[str, str] = {}
        self.searches = 0

    def web_search(self, query: str) -> list[dict]:
        self.searches += 1
        return self.inner.web_search(query)

    def fetch_page(self, url: str) -> dict:
        page = self.inner.fetch_page(url)
        if isinstance(page, dict) and page.get("text"):
            self.pages[url] = str(page["text"])
        return page


def _is_ai(provider: LLMProvider | None) -> bool:
    return provider is not None and not isinstance(provider, NullProvider)


class _AIRunner:
    """AI 단계 실행기: 예산 확인, 예외 차단, 안내·위반 수집."""

    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider
        self.notices: list[str] = []
        self.violations: list[Violation] = []
        self.skipped: list[str] = []

    @property
    def exhausted(self) -> bool:
        usage = getattr(self.provider, "usage", None)
        return bool(usage is not None and usage.budget_exhausted)

    def run(self, step: str, fn: Callable[[], enrich.Enriched[Any]], fallback: Any) -> Any:
        label = enrich.STEP_LABELS.get(step, step)
        if self.exhausted:
            self.skipped.append(label)
            return fallback
        try:
            res = fn()
        except Exception:  # noqa: BLE001 — AI 문제로 분석이 멈추지 않는다
            self.notices.append(CRASH_NOTICE.format(step=label))
            return fallback
        self.notices.extend(res.notices)
        self.violations.extend(res.violations)
        return res.value

    def final_notices(self) -> list[str]:
        out = list(self.notices)
        if self.skipped:
            out.append(SKIPPED_NOTICE.format(steps=", ".join(self.skipped)))
        return out


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


# ---------------------------------------------------------------- analyze


def analyze(
    posting: Posting,
    materials_text: str | None,
    options: AnalyzeOptions,
    provider: LLMProvider | None = None,
    web: WebTools | None = None,
    today: date | None = None,
    *,
    baseline: Baseline | None = None,
) -> Report:
    today = today or date.today()
    baseline = baseline or load_baseline()
    ai_mode = _is_ai(provider)
    runner = _AIRunner(provider) if ai_mode else None  # type: ignore[arg-type]
    notices: list[str] = []

    # F2·F3 엔진
    judgements = classify(posting, baseline)
    signals = build_signals(posting, judgements, baseline)
    if runner is not None and signals:
        signals = runner.run(
            "name_signals",
            lambda: enrich.ai_name_signals(
                provider, posting, judgements, signals,  # type: ignore[arg-type]
                score_fn=lambda ids: score_group(posting, judgements, ids, baseline),
            ),
            signals,
        )

    # F4 내 자료
    materials: Materials | None = None
    if materials_text and materials_text.strip():
        materials = load_materials(materials_text)
        if not materials.lines:
            materials = None
    diagnoses: list[Diagnosis] = []
    cov = None
    if materials is not None:
        diagnoses = engine_diagnose(signals, posting, materials, baseline)
        if runner is not None and signals:
            diagnoses = runner.run(
                "diagnose",
                lambda: enrich.ai_diagnose(provider, signals, posting, materials, diagnoses),  # type: ignore[arg-type]
                diagnoses,
            )
        cov = engine_coverage(signals, diagnoses)

    # F5 제안
    proposals: list[Proposal] = []
    facts: list[Fact] = []
    hypotheses: list[Hypothesis] = []
    if options.want_proposals and signals:
        proposals = engine_propose(signals, posting, diagnoses, options.prep_weeks, baseline)
        if runner is not None:
            proposals = runner.run(
                "propose",
                lambda: enrich.ai_propose(
                    provider, signals, diagnoses, options.prep_weeks, facts, proposals,  # type: ignore[arg-type]
                    has_materials=materials is not None,
                ),
                proposals,
            )

    # F7 회사 동향 (AI 전용)
    recorder: _RecordingWeb | None = None
    if options.want_trends:
        if runner is None:
            notices.append(AI_ONLY_NOTICE)
        else:
            company = infer_company(posting, options)
            if company is None:
                notices.append(NO_COMPANY_NOTICE)
            else:
                recorder = _RecordingWeb(web) if web is not None else None
                trends = runner.run(
                    "trends",
                    lambda: enrich.ai_trends(provider, recorder, company, signals, today),  # type: ignore[arg-type]
                    enrich.Trends(),
                )
                facts, hypotheses = list(trends.facts), list(trends.hypotheses)

    # F8 고쳐 쓰기 (AI 전용)
    rewrites: list[Rewrite] = []
    if runner is not None and materials is not None and signals:
        rewrites = runner.run(
            "rewrite",
            lambda: enrich.ai_rewrite(provider, signals, materials),  # type: ignore[arg-type]
            [],
        )

    report = Report(
        mode="ai" if ai_mode else "basic",
        generated_at=datetime.combine(today, datetime.now().time()),
        posting=posting,
        judgements=judgements,
        signals=signals,
        materials=materials,
        diagnoses=diagnoses,
        coverage=cov,
        proposals=proposals,
        rewrites=rewrites,
        facts=facts,
        hypotheses=hypotheses,
        options=options,
    )
    if runner is not None:
        report.excluded = list(runner.violations)
        notices.extend(runner.final_notices())

    # F9 마지막 관문
    ctx = VerifyContext(
        posting=posting,
        judgements=judgements,
        materials=materials,
        prep_weeks=options.prep_weeks,
        today=today,
        fetched_pages=dict(recorder.pages) if recorder else {},
    )
    report = apply(report, verify(report, ctx))
    report.notices = _dedupe(notices)

    # F11 사용량
    if ai_mode:
        usage = getattr(provider, "usage", None)
        if usage is not None:
            report.usage = usage.model_copy()
            if recorder is not None:
                report.usage.pages_fetched = max(report.usage.pages_fetched, len(recorder.pages))
                report.usage.web_searches = max(report.usage.web_searches, recorder.searches)
    return report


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


# ---------------------------------------------------------------- 대화 (F6)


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
            judgements = classify(posting, load_baseline())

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
    if verify_chat(ans, posting):
        return base
    return ans


__all__ = ["analyze", "analyze_text", "chat", "infer_company"]
