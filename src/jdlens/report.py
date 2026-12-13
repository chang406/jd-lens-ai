"""리포트 → 화면 섹션과 Markdown (F8, CLAUDE.md §7).

화면(app.py)과 내려받기(Markdown)가 같은 글을 쓰도록 섹션 단위로 만든다.
- 점수·합격 확률은 쓰지 않는다. 진단 요약은 커버리지로만.
- 가설은 항상 "가설" 라벨을 단다.
- 검증을 통과하지 않은 리포트는 인용에 "확인됨"을 붙이지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from jdlens.models import HOURS_PER_WEEK, PREP_SCOPES, Report
from jdlens.tools.verify import RECENT_MONTHS, STALE_AFTER

LEVEL_LABELS = {"strong": "강함", "medium": "보통"}
VERDICT_LABELS = {"proven": "증명됨", "partial": "일부", "missing": "없음"}
KIND_LABELS = {"new": "새 포트폴리오", "reinforce": "기존 프로젝트 보강"}
REASON_LABELS = {
    "강조어": "공고가 강조함",
    "위치": "팀 소개·주요 업무에 나옴",
    "산출물": "만들 결과물이 구체적임",
    "반복": "여러 섹션에서 반복됨",
    "우대만": "우대사항에만 있음",
}
DISCLAIMER = "회사의 공식 입장이 아니며, 공개 자료를 바탕으로 {as_of} 기준으로 정리한 참고 정보입니다."
RECENCY_REASON = (
    "채용공고는 보통 1~2개월 게시되고 작성 직전의 회사 상황을 담습니다. "
    "AI 회사는 모델·제품·투자 발표가 몇 달 간격으로 이어져, 반년이 지난 소식은 다음 발표로 바뀌었을 수 있습니다. "
    "면접에서 '최근 소식'으로 말하기에도 반년 안쪽이 자연스럽습니다."
)


def months_ago(when: date, today: date) -> int:
    return max(0, (today.year - when.year) * 12 + today.month - when.month - (today.day < when.day))


@dataclass
class Section:
    key: str  # signals | common | facts | hypotheses | diagnosis | rewrites | proposals
    title: str
    body: str
    folded: bool = False


def _mark(report: Report, source: str) -> str:
    return f"✓ {source} 원문과 일치" if report.verified else "⚠ 원문 대조를 마치지 못함"


def _quote(text: str) -> str:
    return "> " + " ".join(text.split())


def header(report: Report) -> str:
    source = report.posting_url or "붙여넣은 공고 텍스트"
    lines = [
        f"- 공고: {source}",
        f"- 기준일: {report.as_of.isoformat()}",
        f"- {DISCLAIMER.format(as_of=report.as_of.isoformat())}",
    ]
    if report.include_proposals:  # 준비 기간은 포폴 제안에만 쓰인다 (D35)
        lines.insert(2, f"- 준비 기간: {report.prep_weeks}주 (주당 약 {HOURS_PER_WEEK}시간 가정) · "
                        f"{PREP_SCOPES.get(report.prep_weeks, '')}")
    if report.verified:
        lines.append("- 화면의 모든 인용은 코드가 원문과 글자 그대로 대조했습니다.")
    else:
        lines.append("- ⚠ 검증을 끝까지 마치지 못했습니다. 아래 인용은 확인된 것으로 보지 마세요.")
    if report.excluded_count:
        lines.append(f"- 검증에서 빠진 항목: **제외 {report.excluded_count}건**")
    return "\n".join(lines)


def _signals(report: Report) -> str:
    if not report.signals:
        return "이 공고만의 신호를 찾지 못했습니다."
    ordered = sorted(report.signals, key=lambda s: (s.level != "strong", s.signal_id))
    blocks = []
    for s in ordered:
        reasons = " · ".join(REASON_LABELS.get(k, k) for k in s.breakdown)
        blocks.append(
            f"### {s.signal_id} · {s.name} ({LEVEL_LABELS[s.level]})\n"
            f"{_quote(s.quote)}\n\n"
            f"{_mark(report, '공고')}" + (f" · 근거: {reasons}" if reasons else "")
        )
    return "\n\n".join(blocks)


def _common(report: Report) -> str:
    return "\n".join(f"- {text}" for text in report.common)


def _recency_note(report: Report) -> str:
    cutoff = report.as_of - STALE_AFTER
    lines = [
        f"**'최근'의 기준: 기준일로부터 {RECENT_MONTHS}개월 이내 ({cutoff.isoformat()} 이후).** "
        f"{RECENT_MONTHS}개월이 지난 자료는 '지난 소식'으로 표시하고, 12개월이 지난 자료는 넣지 않습니다.",
        f"_왜 {RECENT_MONTHS}개월인가: {RECENCY_REASON}_",
    ]
    dates = [f.published_at for f in report.facts if f.published_at]
    if dates:
        newest = max(dates)
        ago = months_ago(newest, report.as_of)
        lines.append(f"가장 최근 자료: {newest.isoformat()} ({ago}개월 전).")
        if report.as_of - newest > timedelta(days=92):
            lines.append("최근 3개월 안의 공개 자료는 찾지 못했습니다. 더 새 소식이 있는지 회사 블로그·보도자료를 직접 확인해 보세요.")
    return "\n\n".join(lines)


def _facts(report: Report) -> str:
    if not report.facts:
        return _recency_note(report) + "\n\n출처와 날짜를 확인한 동향을 찾지 못했습니다."
    blocks = [_recency_note(report)]
    for f in report.facts:
        when = f.published_at.isoformat() if f.published_at else "날짜 없음"
        stale = f" · **지난 소식 ({RECENT_MONTHS}개월 넘음)**" if f.stale else ""
        blocks.append(
            f"### {f.fact_id} · {f.summary}\n"
            f"{_quote(f.quote)}\n\n"
            f"{_mark(report, '기사')} · {when}{stale} · [출처]({f.url})"
        )
    return "\n\n".join(blocks)


def _hypotheses(report: Report) -> str:
    lines = ["아래는 확인된 사실이 아니라 신호와 동향을 바탕으로 한 **가설**입니다."]
    for h in report.hypotheses:
        basis = f" (근거: {', '.join(h.based_on)})" if h.based_on else ""
        lines.append(f"- **[가설]** {h.text}{basis}")
    return "\n".join(lines)


def _diagnosis(report: Report) -> str:
    lines = []
    if report.coverage:
        c = report.coverage
        lines.append(f"**강한 신호 {c.strong_total}개 중 {c.proven}개를 내 자료로 증명했습니다.**\n")
    names = {s.signal_id: s.name for s in report.signals}
    for d in report.diagnoses:
        lines.append(f"### {d.signal_id} · {names.get(d.signal_id, '')}: {VERDICT_LABELS[d.verdict]}")
        for e in d.evidence:
            lines.append(f"- {e.line_id}번 줄: “{e.quote}” {_mark(report, '내 자료')}")
        if d.comment:
            lines.append(f"\n{d.comment}")
        lines.append("")
    return "\n".join(lines).strip()


def _rewrites(report: Report) -> str:
    blocks = []
    for r in report.rewrites:
        blocks.append(
            f"### {r.rewrite_id} ({r.line_id}번 줄 → {r.signal_id})\n"
            f"- Before: {r.before}\n- After: {r.after}"
        )
    blocks.append("`[채워 넣기: …]`는 원래 자료에 없는 내용입니다. 사실인 경우에만 직접 채우세요.")
    return "\n\n".join(blocks)


def _proposals(report: Report) -> str:
    if not report.proposals:
        return "검증을 통과한 제안이 없습니다."
    names = {s.signal_id: s.name for s in report.signals}
    facts = {f.fact_id: f.summary for f in report.facts}
    blocks = [f"준비 기간 {report.prep_weeks}주 기준의 선택지 {len(report.proposals)}개입니다. 하나를 골라 시작하세요."]
    for p in report.proposals:
        signals = ", ".join(f"{sid} {names.get(sid, '')}".strip() for sid in p.signal_ids)
        lines = [f"### {p.proposal_id} · {p.name} ({KIND_LABELS[p.kind]}, {p.weeks}주)", p.summary, ""]
        if p.why_this_company:
            lines.append(f"**왜 이 회사에:** {p.why_this_company}\n")
        lines.append(f"- 연결 신호: {signals}")
        if p.fact_ids:
            lines.append("- 연결 동향: " + ", ".join(f"{fid} {facts.get(fid, '')}".strip() for fid in p.fact_ids))
        lines.append("- 만들 것:\n" + "\n".join(f"  - {d}" for d in p.deliverables))
        if p.weekly_plan:
            lines.append("- 주차별 계획:\n" + "\n".join(f"  {i}. {step}" for i, step in enumerate(p.weekly_plan, 1)))
        lines.append("- 완료 기준:\n" + "\n".join(f"  - [ ] {d}" for d in p.done_criteria))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def sections(report: Report) -> list[Section]:
    """화면 순서: 이 공고만의 신호 → 공통 요구(접힘) → 동향 → 가설 → 진단 → 고쳐 쓰기 → 제안 (D23)."""
    result = [Section("signals", "이 공고만의 신호", _signals(report))]
    if report.common:
        result.append(Section("common", f"공통 요구 {len(report.common)}개 (어느 공고에나 있는 요구)",
                              _common(report), folded=True))
    if report.include_trends:
        result.append(Section("facts", "회사의 최근 동향", _facts(report)))
    if report.hypotheses:
        result.append(Section("hypotheses", "가설: 왜 지금 이런 사람을 뽑을까", _hypotheses(report)))
    if report.coverage or report.diagnoses:
        result.append(Section("diagnosis", "내 자료 진단", _diagnosis(report)))
    if report.rewrites:
        result.append(Section("rewrites", "이력서 고쳐 쓰기", _rewrites(report)))
    if report.include_proposals:
        result.append(Section("proposals", "포트폴리오 제안", _proposals(report)))
    return result


def to_markdown(report: Report) -> str:
    parts = ["# JD Lens 리포트", header(report)]
    for s in sections(report):
        if s.folded:
            parts.append(f"<details>\n<summary>{s.title}</summary>\n\n{s.body}\n\n</details>")
        else:
            parts.append(f"## {s.title}\n\n{s.body}")
    return "\n\n".join(parts) + "\n"
