"""Markdown 리포트 (PRD §4-5, C6).

- 공고·내 자료 인용은 모두 `Posting.text_of()` / `Materials.text_of()`로 원문에서 꺼낸다.
- 점수 숫자·합격 가능성은 보이지 않는다 (DECISION A1: 커버리지만).
"""
from __future__ import annotations

from jdlens.models import SECTION_LABELS, Report

DISCLAIMER = "회사 공식 입장이 아니며, 기준일 기준의 공개 자료 분석입니다."
LEVEL_LABELS = {"strong": "강함", "medium": "보통"}
VERDICT_LABELS = {"proven": "증명됨", "partial": "일부", "missing": "없음"}
KIND_LABELS = {"new": "새 프로젝트", "reinforce": "기존 자료 보강"}
GATE_KIND_LABELS = {"experience": "경력", "education": "학력", "other": "그 밖의 조건"}
REQ_STATUS_LABELS = {"found": "내 자료에 보임", "not_found": "내 자료에 안 보임"}
NOT_POSTING_WARNING = "입력한 글이 채용공고처럼 보이지 않아요. 아래 결과는 참고만 해 주세요."
MODE_LABELS = {"basic": "기본 모드 (LLM 없이 규칙으로 분석)", "ai": "AI 모드 (규칙 분석 + AI 보강)"}
RULE_LABELS = {
    "V1": "공고 근거",
    "V2": "외부 근거",
    "V3": "날짜",
    "V4": "공통 위장",
    "V5": "내 자료 근거",
    "V6": "지어내기",
    "V7": "연결·기간",
}
# 점수 항목을 말로 (숫자 없이)
BREAKDOWN_WORDS = {
    "emphasis": "강조 표현",
    "position": "회사 소개·주요 업무에 있음",
    "making": "산출물을 만드는 일",
    "repeat": "여러 섹션에 반복",
    "specific": "회사 환경·기준선 밖 기술",
    "preferred_only": "우대 사항에만 있음",
}


def _html(text: str) -> str:
    """사용자·웹에서 온 글자의 `<`, `>`를 엔티티로 바꾼다. Markdown 뷰어가 HTML 태그(<script>,
    <img onerror=…>, </details> 등)로 해석하지 못하게 한다. 일부러 넣는 <details> 틀은 이 함수를 거치지 않는다."""
    return str(text).replace("<", "&lt;").replace(">", "&gt;")


def _esc(text: str) -> str:
    """한 줄 안에 넣을 값: 줄바꿈을 정리하고(Markdown 구조 보호) `<`, `>`를 이스케이프한다."""
    return _html(" ".join(str(text).splitlines()))


def _quote_sent(report: Report, sent_id: str) -> str | None:
    text = report.posting.text_of(sent_id)
    if text is None:
        return None
    return f"> {_esc(text)} `[{sent_id}]`"


def _quote_line(report: Report, line_id: int) -> str | None:
    if report.materials is None:
        return None
    text = report.materials.text_of(line_id)
    if text is None:
        return None
    return f"> {_esc(text)} `[줄 {line_id}]`"


def coverage_line(report: Report) -> str:
    """커버리지 한 줄. 강한 신호가 없으면 "0개 중 0개" 대신 보통 신호 기준으로 말한다."""
    c = report.coverage
    if c is None:
        return ""
    if c.strong_total:
        return f"강한 신호 {c.strong_total}개 중 증명됨 {c.strong_proven}개, 일부 {c.strong_partial}개입니다."
    verdict = {d.signal_id: d.verdict for d in report.diagnoses}
    medium = [s.signal_id for s in report.signals if s.level == "medium"]
    if not medium:
        return "이 공고에는 고유 신호가 없어 신호 기준 요약은 없어요. 아래 공통 요건 확인을 참고해 주세요."
    proven = sum(1 for sid in medium if verdict.get(sid) == "proven")
    partial = sum(1 for sid in medium if verdict.get(sid) == "partial")
    return (f"강한 신호가 없어 보통 신호 기준으로 요약해요: 보통 신호 {len(medium)}개 중 "
            f"증명됨 {proven}개, 일부 {partial}개입니다.")


def to_markdown(report: Report) -> str:
    out: list[str] = []
    w = out.append
    title = report.posting.title or "채용공고"
    w(f"# JD-Lens 분석: {_esc(title)}")
    w("")
    w(f"- 모드: {MODE_LABELS.get(report.mode, report.mode)}")
    w(f"- 기준일: {report.generated_at.date().isoformat()}")
    if report.posting.source_url:
        w(f"- 공고 출처: {_esc(report.posting.source_url)}")
    w(f"- {DISCLAIMER}")
    w("")

    if not report.looks_like_posting:
        w(f"> **주의**: {NOT_POSTING_WARNING}")
        w("")

    # ---- 지원 걸림 조건 (맨 위)
    if report.gates:
        w("## 지원 전에 확인할 조건")
        w("")
        w("못 채우면 지원 자체가 어려울 수 있는 조건이에요. 근거 문장을 직접 확인해 주세요.")
        w("")
        for g in report.gates:
            w(f"- **{_esc(g.label)}** ({GATE_KIND_LABELS.get(g.kind, g.kind)})")
            for sid in g.sent_ids:
                q = _quote_sent(report, sid)
                if q:
                    w(f"  {q}")
        w("")

    sig_name = {s.signal_id: s.name for s in report.signals}

    # ---- 신호
    w("## 이 공고만의 신호")
    w("")
    if not report.signals:
        w("이 공고에서 다른 공고와 뚜렷이 다른 신호를 찾지 못했습니다.")
        w("")
    for s in report.signals:
        w(f"### {_esc(s.signal_id)}. {_esc(s.name)} — {LEVEL_LABELS.get(s.level, s.level)}")
        w("")
        reasons = [BREAKDOWN_WORDS.get(k, k) for k in s.breakdown]
        if reasons:
            w(f"이유: {_esc(', '.join(reasons))}")
            w("")
        for sid in s.sent_ids:
            q = _quote_sent(report, sid)
            if q:
                w(q)
                w("")

    # ---- 진단
    if report.coverage is not None or report.diagnoses:
        w("## 내 자료 진단")
        w("")
        line = coverage_line(report)
        if line:
            w(line)
            w("")
        for d in report.diagnoses:
            name = sig_name.get(d.signal_id, d.signal_id)
            w(f"### {_esc(d.signal_id)}. {_esc(name)} — {VERDICT_LABELS.get(d.verdict, d.verdict)}")
            w("")
            if d.note:
                w(_html(d.note))
                w("")
            for lid in d.line_ids:
                q = _quote_line(report, lid)
                if q:
                    w(q)
                    w("")

    # ---- 공통 요건 확인
    if report.requirement_checks:
        found = [c for c in report.requirement_checks if c.status == "found"]
        w("## 공통 요건과 내 자료")
        w("")
        w(f"자격 요건·주요 업무의 공통 요건 {len(report.requirement_checks)}개 중 {len(found)}개가 내 자료에 보여요. "
          "(판정이 아니라 관련 말이 보이는지만 확인했어요.)")
        w("")
        for c in report.requirement_checks:
            text = report.posting.text_of(c.sent_id)
            if text is None:
                continue
            lines = f" — 내 자료 줄 {', '.join(map(str, c.line_ids))}" if c.line_ids else ""
            w(f"- [{REQ_STATUS_LABELS.get(c.status, c.status)}] {_esc(c.item)}: {_esc(text)} `[{c.sent_id}]`{lines}")
        w("")

    # ---- 제안
    if report.proposals:
        w("## 포트폴리오 제안")
        w("")
        for p in report.proposals:
            w(f"### {_esc(p.proposal_id)}. {_esc(p.title)} ({KIND_LABELS.get(p.kind, p.kind)}, {p.weeks}주)")
            w("")
            w(_html(p.one_liner))
            w("")
            links = ", ".join(f"{sid} {sig_name.get(sid, '')}".strip() for sid in p.signal_ids)
            w(f"- 연결된 신호: {_esc(links)}")
            if p.fact_ids:
                w(f"- 참고한 동향: {_esc(', '.join(p.fact_ids))}")
            w(f"- 왜 이 공고에: {_esc(p.why)}")
            w("- 결과물: " + _esc(", ".join(p.deliverables)))
            w("- 주차 계획:")
            for i, step in enumerate(p.weekly_plan, 1):
                w(f"  {i}. {_esc(step)}")
            w("- 완료 기준:")
            for crit in p.done_criteria:
                w(f"  - [ ] {_esc(crit)}")
            w("")

    # ---- 고쳐 쓰기
    if report.rewrites:
        w("## 이력서 고쳐 쓰기")
        w("")
        w("`[채워 넣기: …]` 칸은 본인의 실제 경험으로 채워 주세요.")
        w("")
        for r in report.rewrites:
            before = report.materials.text_of(r.line_id) if report.materials else None
            if before is None:
                continue
            w(f"- Before `[줄 {r.line_id}]`: {_esc(before)}")
            w(f"- After: {_esc(r.after)}")
            w("")

    # ---- 동향
    if report.facts:
        w("## 회사 최근 동향")
        w("")
        for f in report.facts:
            tag = " (지난 소식)" if f.stale else ""
            w(f"- **{_esc(f.fact_id)}** {f.published_at.isoformat()}{tag}: {_esc(f.summary)}")
            w(f"  > {_esc(f.quote)}")
            w(f"  출처: {_esc(f.url)}")
        w("")
    if report.hypotheses:
        w("## 가설 (확인되지 않은 추측)")
        w("")
        for h in report.hypotheses:
            w(f"- 가설 {_esc(h.hypothesis_id)}: {_esc(h.text)} (근거: {_esc(', '.join(h.based_on))})")
        w("")

    # ---- 공통 요구
    commons = [j.sent_id for j in report.judgements if j.cls == "common"]
    if commons:
        w("## 공통 요구")
        w("")
        w("<details>")
        w(f"<summary>같은 직무 공고에 흔히 나오는 문장 {len(commons)}개</summary>")
        w("")
        for sid in commons:
            text = report.posting.text_of(sid)
            if text is None:
                continue
            sec = sid.split("-", 1)[0]
            w(f"- {_esc(text)} `[{sid}]` ({SECTION_LABELS.get(sec, sec)})")
        w("")
        w("</details>")
        w("")

    # ---- 제외
    if report.excluded:
        w(f"## 제외 {len(report.excluded)}건")
        w("")
        w("검증을 통과하지 못해 결과에서 뺀 항목입니다.")
        w("")
        for v in report.excluded:
            w(f"- [{_esc(v.rule)} {RULE_LABELS.get(v.rule, '')}] {_esc(v.item_id)}: {_esc(v.reason)}")
        w("")

    # ---- 안내
    if report.notices:
        w("## 안내")
        w("")
        for n in report.notices:
            w(f"- {_esc(n)}")
        w("")

    # ---- 사용량 (AI 모드만)
    if report.mode == "ai":
        u = report.usage
        w("## 사용량")
        w("")
        w(f"- LLM 호출: {u.llm_calls}회")
        w(f"- 토큰: 입력 {u.input_tokens:,} / 출력 {u.output_tokens:,}"
          + (f" / 캐시 읽기 {u.cache_read_tokens:,}" if u.cache_read_tokens else "")
          + (f" / 캐시 쓰기 {u.cache_write_tokens:,}" if u.cache_write_tokens else ""))
        if u.web_searches or u.pages_fetched:
            w(f"- 웹 검색 {u.web_searches}회, 연 페이지 {u.pages_fetched}개")
        w(f"- 비용: 약 ${u.cost_usd:.4f} (상한 ${u.budget_usd:.2f})"
          + (" — 상한에 닿음" if u.budget_exhausted else ""))
        w("")

    return "\n".join(out).rstrip() + "\n"


__all__ = ["coverage_line", "to_markdown"]
