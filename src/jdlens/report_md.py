"""Markdown 리포트 (PRD §4-5, C6).

- 공고·내 자료 인용은 모두 `Posting.text_of()` / `Materials.text_of()`로 원문에서 꺼낸다.
- 점수 숫자·합격 가능성은 보이지 않는다 (DECISION A1: 커버리지만).
"""
from __future__ import annotations

from jdlens.brief import make_brief
from jdlens.engine.depth import depth_note
from jdlens.engine.framework import load_framework
from jdlens.engine.tier import TIER_ORDER, tier_rank
from jdlens.models import SECTION_LABELS, Brief, Report

DISCLAIMER = "회사 공식 입장이 아니며, 기준일 기준의 공개 자료 분석입니다."
LEVEL_LABELS = {"strong": "강함", "medium": "보통"}
VERDICT_LABELS = {"proven": "내 자료에 있음", "partial": "일부만 있음", "missing": "내 자료에 없음"}
KIND_LABELS = {"new": "새 프로젝트", "reinforce": "기존 자료 보강"}
GATE_KIND_LABELS = {"experience": "경력", "education": "학력", "other": "그 밖의 조건"}
REQ_STATUS_LABELS = {"found": "내 자료에 있음", "not_found": "내 자료에 없음"}
NOT_POSTING_WARNING = "입력한 글이 채용공고처럼 보이지 않아요. 아래 결과는 참고만 해 주세요."
MODE_LABELS = {"basic": "기본 모드 (LLM 없이 규칙으로 분석)", "ai": "AI 모드 (규칙 분석 + AI 보강)"}
RULE_LABELS = {
    "V1": "공고 근거",
    "V2": "외부 근거",
    "V3": "날짜",
    "V4": "공통 위장",
    "V5": "내 자료 근거",
    "V6": "지어내기",
    "V7": "연결·완료 기준",
}
# 섹션마다 한 문장 소개: 무엇을 다루고 어떻게 읽으면 되는지 (DECISION A18). 웹 화면(app.js)과 같은 문장이다.
HIRING_KIND_LABELS = {"entry": "지원 자격", "employment": "고용 형태"}

COMPANY_KIND_LABELS = {"business": "하는 일", "culture": "일하는 방식", "team": "팀"}
NO_TEAM_INFO = "공개된 팀 정보를 찾지 못했어요."
NO_SITE = "회사 공식 사이트를 찾지 못했어요. 회사 홈페이지 주소를 적고 다시 분석하면 읽어 볼게요."
NO_BLOG = "공개된 회사 블로그를 찾지 못했어요."
NO_POSTS = "회사 블로그에서 이 공고와 이어지는 최근 2년 글을 찾지 못했어요."

SECTION_INTROS = {
    "brief": "흔한 요건은 걸러 내고 이 공고만의 신호를 원문 근거와 함께 모았어요. 신호를 누르면 근거 문장이 펼쳐져요.",
    "gates": "지원 자격을 가르는 조건이니, 원문 문장이 내 상황과 맞는지만 확인하세요.",
    "signals": "이 공고가 특히 강조하는 요구예요. 카드마다 무슨 뜻인지와 할 일을 먼저 보고, 근거 문장은 필요할 때 펼쳐 보세요.",
    "materials": "내 자료에 신호마다 관련 문장이 보이는지 본 결과로, '내 자료에 없음'은 실력이 없다는 말이 아니라 보강할 곳이라는 뜻이에요.",
    "requirements": "자격 요건·주요 업무·우대 사항의 흔한 항목이 내 자료에 언급되는지만 본 것이니, 안 보이는 항목은 자료에 한 줄 더할지 판단하세요.",
    "proposals": "신호를 직접 보여 줄 프로젝트 2개로, 최소 버전부터 만들고 시간이 되면 확장하세요.",
    "rewrites": "내 자료 문장을 이 공고의 신호에 맞게 고친 예시이니, [채워 넣기]는 실제 사실로만 채우세요.",
    "trends": "회사 사이트와 블로그, 기사를 대신 읽고 지원에 필요한 것만 정리했어요. '가설' 표시가 붙은 것은 짐작이니 사실과 구분해 주세요.",
    "map": "신호와 걸림 조건마다 근거가 된 공고 문장만 모았어요. 공고 전체는 맨 아래 '원문 전체 보기'를 펼치면 보여요.",
    "chat": "공고에 대해 물으면 근거 문장과 함께 답하고, 공고에 없는 내용은 없다고 답해요.",
    "excluded": "검증 규칙에 걸려 결과에서 뺀 항목이라 보통은 읽지 않아도 돼요.",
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


def _intro(brief: Brief, key: str) -> str:
    """섹션 머리말: 결과 숫자를 넣은 문장이 있으면 그것을, 없으면 고정 문장을 쓴다 (A36)."""
    return brief.intros.get(key) or SECTION_INTROS[key]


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


# 진단 절 끝의 한계 한 줄 (F14): 깊이는 적힌 글, 그것도 한 줄씩만 본 것이다
DEPTH_GUIDE_TITLE = "증거 깊이 보는 법"
DEPTH_GUIDE_LEAD = "근거 줄이 어떤 종류의 경험인지 알려 주는 이름표예요. 숫자는 순서일 뿐, 더하거나 견주는 값이 아니에요."
DEPTH_LIMIT_NOTE = "증거 깊이는 적힌 글을 한 줄씩만 보고 정해요. 해 봤지만 적지 않은 경험은 알 수 없어요."


# 공통 요건 묶음 이름 (F13): 섹션 이름과 같다
REQ_GROUP_LABELS = {"required": "필수 요건", "duties": "주요 업무", "preferred": "우대 사항"}


def group_of(tier: str) -> str:
    """진단 묶음 이름 (F13). 소개·기타는 '그 밖의 내용'."""
    return REQ_GROUP_LABELS.get(tier, "그 밖의 내용")


def coverage_line(report: Report) -> str:
    """커버리지 한 줄. 강한 신호가 없으면 "0개 중 0개" 대신 보통 신호 기준으로 말한다."""
    c = report.coverage
    if c is None:
        return ""
    if c.strong_total:
        return f"강한 신호 {c.strong_total}개 중 내 자료에 있음 {c.strong_proven}개, 일부만 있음 {c.strong_partial}개입니다."
    verdict = {d.signal_id: d.verdict for d in report.diagnoses}
    medium = [s.signal_id for s in report.signals if s.level == "medium"]
    if not medium:
        return "이 공고에는 고유 신호가 없어 신호 기준 요약은 없어요. 아래 공통 요건 확인을 참고해 주세요."
    proven = sum(1 for sid in medium if verdict.get(sid) == "proven")
    partial = sum(1 for sid in medium if verdict.get(sid) == "partial")
    return (f"강한 신호가 없어 보통 신호 기준으로 요약해요: 보통 신호 {len(medium)}개 중 "
            f"내 자료에 있음 {proven}개, 일부만 있음 {partial}개입니다.")


def to_markdown(report: Report, *, include_usage: bool = False) -> str:
    """include_usage: 사용량·비용 표 (개발 모드에서만, DECISION A18)."""
    out: list[str] = []
    w = out.append
    title = report.posting.title or "채용공고"
    w(f"# JD-Lens 분석: {_esc(title)}")
    w("")
    if include_usage:  # 모드는 개발자용 정보다 (A45)
        w(f"- 모드: {MODE_LABELS.get(report.mode, report.mode)}")
    w(f"- 기준일: {report.generated_at.date().isoformat()}")
    if report.posting.source_url:
        w(f"- 공고 출처: {_esc(report.posting.source_url)}")
    w(f"- {DISCLAIMER}")
    w("")

    if not report.looks_like_posting:
        w(f"> **주의**: {NOT_POSTING_WARNING}")
        w("")

    # ---- 한눈에 보기 (웹 첫 화면과 같은 요약, DECISION A17·A18)
    b = make_brief(report)
    w("## 한눈에 보기")
    w("")
    w(_intro(b, "brief"))
    w("")
    w(f"**{_esc(b.headline)}**")
    w("")
    for pt in b.points:
        line = f"- {LEVEL_LABELS.get(pt.level, pt.level)} · **{_esc(pt.name)}** — {_esc(pt.reason)}"
        if pt.verdict:
            line += f" (내 자료: {VERDICT_LABELS.get(pt.verdict, pt.verdict)})"
        w(line)
    for note in b.notes:
        w(f"- {_esc(note)}")
    common: dict[str, int] = {}
    for j in report.judgements:
        if j.cls == "common":
            for it in j.matched_items:
                common[it] = common.get(it, 0) + 1
    if common:
        top = sorted(common, key=lambda k: (-common[k], k))[:10]
        w(f"- 같은 직무 공고에 흔한 것(차별점 아님): {_esc(', '.join(top))}")
    w("")
    w(f"**지금 할 일**: {_esc(b.next_action)}")
    w("")

    # ---- 지원 걸림 조건 (맨 위)
    if report.gates or report.hiring:
        w("## 지원 전에 확인할 조건")
        w("")
        w(_intro(b, "gates"))
        w("")
        for g in report.gates:
            w(f"- **{_esc(g.label)}** ({GATE_KIND_LABELS.get(g.kind, g.kind)})")
            for sid in g.sent_ids:
                q = _quote_sent(report, sid)
                if q:
                    w(f"  {q}")
        for h in report.hiring:
            w(f"- **{_esc(h.label)}** ({HIRING_KIND_LABELS.get(h.kind, h.kind)}) — {_esc(h.action)}")
            if h.from_title and report.posting.title:
                w(f"  > {_esc(report.posting.title)} `[공고 제목]`")
            for sid in h.sent_ids:
                q = _quote_sent(report, sid)
                if q:
                    w(f"  {q}")
        w("")

    sig_name = {s.signal_id: s.name for s in report.signals}
    sig_tier = {s.signal_id: s.tier for s in report.signals}

    # ---- 신호
    w("## 이 공고만의 신호")
    w("")
    w(_intro(b, "signals"))
    w("")
    if not report.signals:
        w("이 공고에서 다른 공고와 뚜렷이 다른 신호를 찾지 못했습니다.")
        w("")
    for s in report.signals:
        w(f"### {_esc(s.signal_id)}. {_esc(s.name)} — {LEVEL_LABELS.get(s.level, s.level)}")
        w("")
        if s.meaning:
            w(f"- **의미**: {_esc(s.meaning)}")
        if s.action:
            w(f"- **할 일**: {_esc(s.action)}")
        if s.meaning or s.action:
            w("")
        w("근거 문장:")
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
        w(_intro(b, "materials"))
        w("")
        line = coverage_line(report)
        if line:
            w(line)
            w("")
        # 필수 요건 → 주요 업무 → 우대 사항 묶음 (F13). 같은 묶음 안에서는 원래 순서.
        # 배지 대신 묶음 제목: 신호의 강도 표시와 한 줄에 섞지 않는다 (A54).
        depth_of = {ld.line_id: ld for ld in report.line_depths}
        diags = sorted(report.diagnoses, key=lambda d: tier_rank(sig_tier.get(d.signal_id, "etc")))
        keys = [group_of(sig_tier.get(d.signal_id, "etc")) for d in diags]
        last, step = None, 0
        for d, key in zip(diags, keys):
            if len(set(keys)) > 1 and key != last:
                step += 1  # 채울 순서 번호 (화면의 ①②③과 같다)
                w(f"**{step}. {key}에서 나온 신호 {keys.count(key)}개**")
                w("")
            last = key
            name = sig_name.get(d.signal_id, d.signal_id)
            w(f"### {_esc(d.signal_id)}. {_esc(name)} — {VERDICT_LABELS.get(d.verdict, d.verdict)}")
            w("")
            if d.note:
                w(_html(d.note))
                w("")
            if d.gap:
                w(f"보강할 점: {_html(d.gap)}")
                w("")
            for lid in d.line_ids:
                q = _quote_line(report, lid)
                if q:
                    note = depth_note(depth_of.get(lid))
                    w(q)
                    w("")
                    if note:
                        w(f"증거 깊이: {_esc(note)}")
                        w("")
        if any(d.depth is not None for d in diags):
            w(f"**{DEPTH_GUIDE_TITLE}**: {DEPTH_GUIDE_LEAD}")
            w("")
            for label, meaning in load_framework().depth_guide():
                w(f"- {label}: {meaning}")
            w("")
            w(f"_{DEPTH_LIMIT_NOTE}_")
            w("")

    # ---- 공통 요건 확인
    if report.requirement_checks:
        found = [c for c in report.requirement_checks if c.status == "found"]
        w("## 공통 요건과 내 자료")
        w("")
        w(_intro(b, "requirements"))
        w("")
        w(f"공통 요건 {len(report.requirement_checks)}개 중 {len(found)}개가 내 자료에 보여요.")
        w("")
        # 필수 요건 → 주요 업무 → 우대 사항 묶음 (F13). 묶음 안에서는 있음 → 없음.
        tiers = [t for t in TIER_ORDER if any(c.tier == t for c in report.requirement_checks)]
        for step, tier in enumerate(tiers, 1):
            group = [c for c in report.requirement_checks if c.tier == tier]
            seen = sum(1 for c in group if c.status == "found")
            num = f"{step}. " if len(tiers) > 1 else ""
            w(f"### {num}{REQ_GROUP_LABELS.get(tier, SECTION_LABELS.get(tier, tier))} ({len(group)}개 중 {seen}개 있음)")
            w("")
            for c in sorted(group, key=lambda c: c.status != "found"):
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
        w(_intro(b, "proposals"))
        w("")
        for p in report.proposals:
            w(f"### {_esc(p.proposal_id)}. {_esc(p.title)} ({KIND_LABELS.get(p.kind, p.kind)})")
            w("")
            w(_html(p.one_liner))
            w("")
            links = ", ".join(f"{sid} {sig_name.get(sid, '')}".strip() for sid in p.signal_ids)
            w(f"- 연결된 신호: {_esc(links)}")
            if p.fact_ids:
                w(f"- 참고한 동향: {_esc(', '.join(p.fact_ids))}")
            w(f"- 왜 이 공고에: {_esc(p.why)}")
            w("- 결과물: " + _esc(", ".join(p.deliverables)))
            w("- 최소 버전 (여기까지면 지원서에 쓸 수 있어요):")
            for crit in p.minimum:
                w(f"  - [ ] {_esc(crit)}")
            w("- 확장 (시간이 되면):")
            for crit in p.extension:
                w(f"  - [ ] {_esc(crit)}")
            w("")

    # ---- 고쳐 쓰기
    if report.rewrites:
        w("## 이력서 고쳐 쓰기")
        w("")
        w(_intro(b, "rewrites"))
        w("")
        for r in report.rewrites:
            before = report.materials.text_of(r.line_id) if report.materials else None
            if before is None:
                continue
            w(f"- Before `[줄 {r.line_id}]`: {_esc(before)}")
            w(f"- After: {_esc(r.after)}")
            w("")

    # ---- 회사 알아보기 (사이트·블로그 A51, 최근 소식 A48)
    prof = report.company_profile
    if prof is not None or report.facts:
        w("## 회사 알아보기")
        w("")
        w(_intro(b, "trends"))
        w("")
    if prof is not None:
        for name, link in (("공식 사이트", prof.site_url), ("회사 블로그", prof.blog_url), ("채용 페이지", prof.careers_url)):
            if link:
                w(f"- {name}: {_esc(link)}")
        if not prof.site_url:
            w(NO_SITE)
        w("")
        for kind, label in COMPANY_KIND_LABELS.items():
            notes = [n for n in prof.notes if n.kind == kind]
            if not notes and (kind != "team" or not prof.site_url):
                continue
            w(f"### {label}")
            w("")
            for n in notes:
                w(f"- {_esc(n.summary)}")
                w(f"  > {_esc(n.quote)}")
                w(f"  출처: {_esc(n.url)} ({n.checked_on.isoformat()} 확인)")
            if not notes:
                w(NO_TEAM_INFO)
            w("")
        w("### 테크 블로그")
        w("")
        names = {s.signal_id: s.name for s in report.signals}
        for p in prof.posts:
            when = p.published_at.isoformat() if p.published_at else f"날짜 표시 없음, {p.checked_on.isoformat()} 확인"
            w(f"- **{_esc(p.title)}** ({when}): {_esc(p.summary)}")
            for name, text in (("문제", p.problem), ("해결", p.solution), ("결과", p.result)):
                if text:
                    w(f"  - {name}: {_esc(text)}")
            w(f"  > {_esc(p.quote)}")
            if p.signal_ids:
                w(f"  이어지는 신호: {_esc(', '.join(names.get(s, s) for s in p.signal_ids))}")
            if p.guess:
                w(f"  가설: {_esc(p.guess)}")
            if p.question:
                w(f"  가설 · 면접에서 나올 만한 질문: {_esc(p.question)}")
            w(f"  출처: {_esc(p.url)}")
        if not prof.posts:
            w(NO_POSTS if prof.blog_url else NO_BLOG)
        w("")
    if report.facts:
        w("### 최근 소식")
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
        w(_intro(b, "excluded"))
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

    # ---- 사용량 (개발 모드 + AI 모드만)
    if include_usage and report.mode == "ai":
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
