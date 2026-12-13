"""첫 화면 요약 (DECISION A17·A18). 결정적, LLM 없음.

"자세히 보기"의 앞부분을 자른 것이 아니라 따로 쓴 문장이다. 자세히 보기는 근거와 설명만 둔다.
- 한 줄 요약: 가장 강한 신호 1~3개를 이어 쓴 문장 ("이 공고가 가장 강조하는 건 A이고, B와 C도 눈에 띄어요.")
- 핵심 신호 최대 3개: 이름 + 왜 신호인지 한 줄(근거 문장 수, 가장 앞선 판단 이유) + 내 자료 판정
- 걸림 조건·내 자료 한 문장씩
- 지금 할 일 1개 (제안 > 내 자료 보강 > 이력서 첫 줄 > 공고 원문)
새 사실을 만들지 않는다: 모든 낱말은 신호 이름·제안 제목·걸림 조건 이름·점수 항목 이름에서 온다.
웹 화면과 Markdown 내보내기가 같은 함수를 쓴다.
"""
from __future__ import annotations

from jdlens.models import Brief, BriefPoint, Report, Signal

MAX_POINTS = 3

# 점수 항목 → 한 줄 이유 (숫자 없이). 앞에 있을수록 먼저 말한다.
REASON_WORDS: tuple[tuple[str, str], ...] = (
    ("emphasis", "강조 표현과 함께 나와요"),
    ("repeat", "여러 항목에 반복돼요"),
    ("specific", "이 회사 환경에만 있는 내용이에요"),
    ("making", "직접 만드는 일이에요"),
    ("position", "회사 소개·주요 업무에 나와요"),
    ("preferred_only", "우대 사항에만 나와요"),
)

# 받침 없는 로마자 끝소리 (영어로 읽을 때). 나머지 로마자는 받침 있음으로 본다.
_LATIN_OPEN = set("aeiouyw")


def _has_batchim(word: str) -> bool:
    w = word.strip().strip("'\"()[]").rstrip(".")
    if not w:
        return False
    ch = w[-1]
    if "가" <= ch <= "힣":
        return (ord(ch) - 0xAC00) % 28 != 0
    if ch.isdigit():
        return ch in "013678"  # 영, 일, 삼, 육, 칠, 팔
    return ch.lower() not in _LATIN_OPEN


def josa(word: str, with_batchim: str, without: str) -> str:
    """'A'이고/'A'고, 'A'과/'A'와처럼 앞말 받침에 맞는 조사."""
    return with_batchim if _has_batchim(word) else without


def _rank(signals: list[Signal]) -> list[Signal]:
    def num(s: Signal) -> int:
        digits = "".join(c for c in s.signal_id if c.isdigit())
        return int(digits) if digits else 0

    return sorted(signals, key=lambda s: (s.level != "strong", -s.score, num(s)))


def _reason(sig: Signal) -> str:
    n = len(sig.sent_ids)
    why = next((w for k, w in REASON_WORDS if sig.breakdown.get(k)), "다른 공고에는 잘 없는 내용이에요")
    return f"공고 문장 {n}개에 나오고, {why}"


def _headline(ranked: list[Signal]) -> str:
    a = ranked[0].name
    first = f"이 공고가 가장 강조하는 건 '{a}'"
    rest = [s.name for s in ranked[1:3]]
    if not rest:
        return f"{first}{josa(a, '이에요', '예요')}."
    if len(rest) == 1:
        return f"{first}{josa(a, '이고', '고')}, '{rest[0]}'도 눈에 띄어요."
    b, c = rest
    return f"{first}{josa(a, '이고', '고')}, '{b}'{josa(b, '과', '와')} '{c}'도 눈에 띄어요."


def make_brief(report: Report) -> Brief:
    ranked = _rank(list(report.signals))
    verdict = {d.signal_id: d.verdict for d in report.diagnoses}
    points = [
        BriefPoint(signal_id=s.signal_id, name=s.name, level=s.level,
                   reason=_reason(s), verdict=verdict.get(s.signal_id))
        for s in ranked[:MAX_POINTS]
    ]
    if ranked:
        headline = _headline(ranked)
    elif not report.looks_like_posting:
        headline = "입력한 글이 채용공고처럼 보이지 않아 요약하지 않았어요."
    else:
        headline = "이 공고에서는 다른 공고와 뚜렷이 다른 점을 찾지 못했어요. 흔한 요건 위주의 공고예요."

    notes: list[str] = []
    if report.gates:
        g = report.gates[0].label
        more = f" 외 {len(report.gates) - 1}건" if len(report.gates) > 1 else ""
        notes.append(f"지원 전에 '{g}'{more} 조건을 확인하세요.")
    cov = report.coverage
    if report.materials is not None and report.diagnoses and cov is not None:
        if cov.strong_total:
            notes.append(f"내 자료에는 강한 신호 {cov.strong_total}개 중 {cov.strong_proven}개의 근거가 보여요.")
        else:
            seen = sum(1 for d in report.diagnoses if d.verdict != "missing")
            notes.append(f"내 자료에는 신호 {len(report.diagnoses)}개 중 {seen}개의 근거가 보여요.")

    if report.proposals:
        p = report.proposals[0]
        action = f"'{p.title}'{josa(p.title, '을', '를')} 최소 버전까지 만들어 보세요."
        target = "proposals-card"
    else:
        missing = next((s for s in ranked if verdict.get(s.signal_id) == "missing"), None)
        if missing is not None:
            action, target = f"내 자료에 '{missing.name}' 관련 경험을 한 줄 더하세요.", "materials-card"
        elif ranked:
            action, target = f"이력서 첫 줄에 '{ranked[0].name}' 관련 경험을 드러내세요.", "signals-card"
        else:
            action, target = "공고 원문에서 자격 요건을 직접 확인하세요.", "map-card"

    return Brief(headline=headline, points=points, notes=notes, gate_count=len(report.gates),
                 next_action=action, next_target=target)


__all__ = ["josa", "make_brief"]
