"""첫 화면 요약 (DECISION A17·A18). 결정적, LLM 없음.

"자세히 보기"의 앞부분을 자른 것이 아니라 따로 쓴 문장이다. 자세히 보기는 근거와 설명만 둔다.
- 한 줄 요약: 가장 강한 신호 1~3개를 이어 쓴 문장 ("이 공고가 가장 강조하는 건 A이고, B와 C도 눈에 띄어요.")
- 핵심 신호 최대 3개: 이름 + 왜 신호인지 한 줄(근거 문장 수, 가장 앞선 판단 이유) + 내 자료 판정
- 걸림 조건·내 자료 한 문장씩
- 지금 할 일 1개 (제안 > 내 자료 보강(필수 → 업무 → 우대 순) > 이력서 첫 줄 > 공고 원문)
새 사실을 만들지 않는다: 모든 낱말은 신호 이름·제안 제목·걸림 조건 이름·점수 항목 이름에서 온다.
웹 화면과 Markdown 내보내기가 같은 함수를 쓴다.
"""
from __future__ import annotations

from jdlens.engine.tier import tier_rank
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


def section_intros(report: Report) -> dict[str, str]:
    """섹션 머리말을 결과 숫자로 채운다 (DECISION A36). 새 사실 없이 이미 검증된 결과의 개수만 쓴다.

    각 문장은 "지원 준비에서 막히는 점 → 이 기능이 하는 일" 순서다. 개수가 0이라 말이 안 되는 섹션은
    넣지 않고, 화면·Markdown은 고정 문장(SECTION_INTROS)을 그대로 쓴다.
    """
    out: dict[str, str] = {}
    n_common = sum(1 for j in report.judgements if j.cls == "common")
    n_signals = len(report.signals)
    if n_signals:
        out["brief"] = (f"공고마다 요건이 비슷해 보이면 무엇을 준비할지 정하기 어려워요. 흔한 요건 {n_common}문장은 "
                        f"걸러 내고, 원문과 맞춰 본 이 공고만의 신호 {n_signals}개만 모았어요.")
        out["signals"] = (f"이력서에 무엇을 앞세울지는 회사가 따로 강조한 요구에서 정해져요. 신호 {n_signals}개마다 "
                          "뜻과 할 일을 먼저 보고, 근거 문장은 필요할 때 펼쳐 보세요.")
    elif n_common:
        out["brief"] = (f"공고마다 요건이 비슷해 보이면 무엇을 준비할지 정하기 어려워요. 흔한 요건 {n_common}문장을 "
                        "걸러 보니, 이 공고는 흔한 요건 위주예요.")
    if report.gates:
        out["gates"] = (f"자격이 안 맞는 공고에 시간을 쓰지 않도록, 지원을 가르는 조건 {len(report.gates)}개를 "
                        "먼저 보여 드려요. 원문 문장이 내 상황과 맞는지만 확인하세요.")
    elif report.hiring:
        out["gates"] = ("지원해도 되는 자리인지 망설이기 쉬워요. 누가 지원할 수 있고 어떤 형태로 일하는지 "
                        "공고에 적힌 것만 모았으니, 원문 문장이 내 상황과 맞는지 확인하세요.")
    if report.materials is not None and report.diagnoses:
        seen = sum(1 for d in report.diagnoses if d.verdict != "missing")
        out["materials"] = (f"내 자료가 이 회사에 맞는지는 감으로 알기 어려워서, 신호 {len(report.diagnoses)}개마다 "
                            f"관련 문장이 보이는지 짚었고 {seen}개에서 보였어요. '내 자료에 없음'은 실력이 "
                            "없다는 말이 아니라 보강할 곳이라는 뜻이에요.")
    if report.proposals:
        out["proposals"] = (f"어디에나 내는 포트폴리오로는 이 공고의 신호가 드러나지 않아요. 신호를 직접 보여 줄 "
                            f"프로젝트 {len(report.proposals)}개를 골랐으니, 최소 버전부터 만들고 시간이 되면 확장하세요.")
    return out


def make_brief(report: Report) -> Brief:
    ranked = _rank(list(report.signals))
    verdict = {d.signal_id: d.verdict for d in report.diagnoses}
    points = [
        BriefPoint(signal_id=s.signal_id, name=s.name, level=s.level,
                   reason=_reason(s), verdict=verdict.get(s.signal_id), tier=s.tier)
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
        # 필수 → 업무 → 우대 순으로 채운다 (F13, A54). 같은 구분 안에서는 신호 순위.
        by_tier = sorted(ranked, key=lambda s: tier_rank(s.tier))
        missing = next((s for s in by_tier if verdict.get(s.signal_id) == "missing"), None)
        if missing is not None:
            action, target = f"내 자료에 '{missing.name}' 관련 경험을 한 줄 더하세요.", "materials-card"
        elif ranked:
            action, target = f"이력서 첫 줄에 '{ranked[0].name}' 관련 경험을 드러내세요.", "signals-card"
        else:
            action, target = "공고 원문에서 자격 요건을 직접 확인하세요.", "map-card"

    return Brief(headline=headline, points=points, notes=notes, gate_count=len(report.gates),
                 next_action=action, next_target=target, intros=section_intros(report))


__all__ = ["josa", "make_brief", "section_intros"]
