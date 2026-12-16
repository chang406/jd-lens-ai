"""지원 걸림 조건 (검토 반영): 경력 연차·학력·자격처럼 못 채우면 지원 자체가 어려운 조건을 찾는다.

결정적 규칙 (LLM 없음, 같은 입력 → 같은 출력)
- 대상 문장: 자격 요건(required) 전부, 기타(etc) 전부, 회사·팀 소개(intro)는 경력 연차만
  (소개의 "10년 이상"은 회사 업력일 수 있어 경력·경험 낱말이 함께 있을 때만).
  주요 업무·우대 사항은 보지 않는다. 문장에 "우대"·"plus"·"preferred"가 있으면 건너뛴다.
- 경력(experience): "N년 이상", "경력 N년", "N+ years", "N~M년" (연차 하한 N을 years 로, 이름은 "경력 N~M년")
  신입이 지원할 수 있으면 걸림이 아니다 (A39): "신입-경력 4년"·"신입~3년"처럼 신입이 범위에 들거나,
  "연차 무관"·"경력 무관"·"신입 지원 가능"이 같은 문장에 있으면 그 문장에서 경력 조건을 뽑지 않는다.
  공고의 자격 요건·기타·소개 어디에든 "연차/경력 무관"·"신입 (지원) 가능"이 있으면 경력 조건을 모두 뺀다.
  "신입도 지원할 수 있습니다" 같은 문장형 표현과 공고 제목도 본다 (A42).
  "N년 이하/미만"만 있는 문장(상한)과 "N년 안팎/내외/정도"(어림)도 걸림이 아니다.
- 학력(education): 학사·석사·박사 이상, 학위 소지, 대졸 이상, Bachelor's/Master's/PhD/degree.
  "학력 무관"은 걸림이 아니다.
- 그 밖(other): 자격증, 비자·취업 자격, 병역, "~ 가능하신 분/가능자"(근무·출장·입사 조건),
  "N개 이상 충족", 명시적 "필수"·"반드시".
- 같은 종류·같은 이름의 조건은 하나로 합치고 문장 ID를 모은다. 순서는 공고 순서.
"""
from __future__ import annotations

import re

from jdlens.engine.classify import strip_bullet
from jdlens.models import Gate, Posting, SentenceJudgement

MAX_GATES = 8

_PREFERRED = re.compile(r"우대|preferred|nice to have|\bplus\b|\bbonus\b", re.IGNORECASE)

# 경력 연차. 숫자는 1~2자리 (회사 연혁 "2015년"을 피한다).
_YEARS_PATTERNS = (
    re.compile(r"(?<!\d)(\d{1,2})\s{0,3}(?:년|years?|yrs?)\s{0,3}(?:이상|차\s{0,2}이상|以上)", re.IGNORECASE),
    re.compile(r"경력\s{0,3}(\d{1,2})\s{0,3}년"),
    re.compile(r"(?<!\d)(\d{1,2})\s{0,3}[~∼〜\-–]\s{0,3}\d{1,2}\s{0,3}년"),
    re.compile(r"(?<!\d)(\d{1,2})\s{0,3}\+\s{0,3}(?:years?|yrs?|년)", re.IGNORECASE),
    re.compile(r"(?:at least|minimum(?: of)?)\s{1,3}(\d{1,2})\s{1,3}(?:years?|yrs?)", re.IGNORECASE),
    re.compile(r"(?<!\d)(\d{1,2})\s{1,3}(?:years?|yrs?)\s{1,3}(?:of\s{1,3})?(?:\w+\s{1,3}){0,3}?experience", re.IGNORECASE),
)
_EXPERIENCE_WORD = re.compile(r"경력|경험|실무|연차|근무|experience", re.IGNORECASE)
_INTRO_EXPERIENCE_WORD = re.compile(r"경력|실무\s{0,3}경험|experience", re.IGNORECASE)
_DURATION_ONLY = re.compile(r"(?:\d{1,2}\s{0,3}년\s{0,3}이상\s{0,3}(?:근무\s{0,3}가능|재직))")
# 신입도 지원 가능: 이 표현이 있으면 경력 연차는 걸림이 아니다 (A39). "신입 불가/제외"는 예외.
_ENTRY_OK = re.compile(
    r"신입(?!\s{0,3}(?:불가|제외|은\s{0,3}(?:불가|제외)))|(?:연차|경력|년수|연수)\s{0,3}(?:무관|상관\s{0,3}없|제한\s{0,3}없)|"
    r"no (?:prior )?experience (?:required|needed)|entry[- ]level|new grad", re.IGNORECASE)
# 공고 전체에 걸리는 표현 (A39·A42). 문장형도 본다: "신입도 지원할 수 있습니다", "신입분들의 지원을 환영합니다".
ENTRY_EXPLICIT = re.compile(
    r"신입\S{0,4}\s{0,3}(?:(?:지원|합류|입사|도전)\S{0,2}\s{0,3})?"
    r"(?:(?:가능|환영)(?!\S{0,3}\s{0,3}(?:않|아니|아닙))|할\s{0,3}수\s{0,3}있)|new grads?\s{1,3}(?:are\s{1,3})?welcome", re.IGNORECASE)
ANY_YEARS = re.compile(r"(?:연차|경력)\s{0,3}(?:무관|상관\s{0,3}없|제한\s{0,3}없)")
# "2년 안팎", "3년 내외": 어림한 연차는 최소 조건이 아니다 (A42). "최소 3년 정도"처럼 하한 말이 있으면 조건으로 본다.
_APPROX = re.compile(r"\d{1,2}\s{0,3}년\s{0,3}(?:차\s{0,3})?(?:안팎|내외|정도|전후|가량)")
_FLOOR = re.compile(r"이상|최소|적어도|以上|\d\s{0,3}\+|at least|minimum", re.IGNORECASE)
_MAX_ONLY = re.compile(r"\d{1,2}\s{0,3}(?:년|years?)\s{0,3}(?:이하|미만|以下)|(?:up to|under|less than)\s{1,3}\d{1,2}\s{1,3}years?", re.IGNORECASE)
_MIN_WORD = re.compile(r"이상|以上|\+|at least|minimum", re.IGNORECASE)
_RANGE = re.compile(r"(?<!\d)(\d{1,2})\s{0,3}[~∼〜\-–]\s{0,3}(\d{1,2})\s{0,3}년")

_EDU: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"박사|ph\.?\s?d|doctor(?:al|ate)", re.IGNORECASE), "박사 학위"),
    (re.compile(r"석사|master'?s|m\.s\.|\bmsc?\b", re.IGNORECASE), "석사 이상 학위"),
    (re.compile(r"학사|대졸|4년제|bachelor'?s|b\.s\.|\bbsc?\b|학위\s{0,3}(?:소지|보유)|degree in", re.IGNORECASE),
     "학사 이상 학위"),
)
_EDU_FREE = re.compile(r"학력\s{0,3}(?:무관|제한\s{0,3}없)|degree not required|no degree", re.IGNORECASE)

_OTHER: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\d)(\d)\s{0,3}개\s{0,3}이상\s{0,10}(?:보유|충족|해당|만족)|(?:요건|조건|항목)\s{0,3}중\s{0,3}(\d)\s{0,3}개\s{0,3}이상"),
     "요건 중 {n}개 이상 충족"),
    (re.compile(r"자격증|certificat|license|면허", re.IGNORECASE), "자격증·면허 필요"),
    (re.compile(r"비자|visa|취업\s{0,3}(?:허가|자격)|work (?:authori[sz]ation|permit)|right to work", re.IGNORECASE),
     "취업 비자·근무 자격 필요"),
    (re.compile(r"병역|군필|military service", re.IGNORECASE), "병역 조건"),
    # 연구 실적 (A20): "국제 학회에 논문을 게재한 경험", "first-author publication", "특허 출원"
    (re.compile(r"논문\S{0,3}\s{0,3}(?:\S{0,10}\s{0,3})?(?:게재|출판|발표|accepted)|"
                r"publications?\b|published\s{1,3}(?:papers?|at|in)|first[- ]author|제1\s{0,2}저자|"
                r"특허\S{0,3}\s{0,3}(?:출원|등록|보유)", re.IGNORECASE),
     "논문·특허 실적"),
    (re.compile(r"(?:근무|출근|입사|출장|상주|야간|교대|주말)\S{0,6}\s{0,3}가능(?:하신|한|자)", re.IGNORECASE), "근무 조건 충족 필요"),
    (re.compile(r"(?<![가-힣])필수(?!\s{0,3}(?:는\s{0,3})?아니|\s{0,3}아님)|반드시|\bmust\b|\brequired\b", re.IGNORECASE),
     "필수 조건"),
)


def _years(text: str) -> int | None:
    best: int | None = None
    for rx in _YEARS_PATTERNS:
        for m in rx.finditer(text):
            n = int(m.group(1))
            if 1 <= n <= 30 and (best is None or n < best):
                best = n
    return best


def _experience_label(text: str, years: int) -> str:
    m = _RANGE.search(text)
    if m and int(m.group(1)) == years and int(m.group(2)) > years:
        return f"경력 {years}~{int(m.group(2))}년"
    return f"경력 {years}년 이상"


def _no_experience_gate(text: str) -> bool:
    """이 문장에서는 경력 조건을 뽑지 않는다: 신입 가능·연차 무관, 상한만 있는 문장(A39), 어림한 연차(A42)."""
    if _ENTRY_OK.search(text) or (_APPROX.search(text) and not _FLOOR.search(text)):
        return True
    return bool(_MAX_ONLY.search(text)) and not _MIN_WORD.search(text)


def _add(out: list[Gate], kind: str, label: str, sid: str, years: int | None = None) -> None:
    for g in out:
        if g.kind == kind and g.label == label:
            if sid not in g.sent_ids:
                g.sent_ids.append(sid)
            return
    out.append(Gate(kind=kind, label=label, sent_ids=[sid], years=years))  # type: ignore[arg-type]


def find_gates(posting: Posting, judgements: list[SentenceJudgement] | None = None) -> list[Gate]:
    """공고에서 지원 걸림 조건을 찾는다 (공고 순서, 최대 MAX_GATES개)."""
    jmap = {j.sent_id: j for j in (judgements or [])}
    out: list[Gate] = []
    entry_ok = any(ENTRY_EXPLICIT.search(t) or ANY_YEARS.search(t) for t in [
        posting.title or "", *(s.text for s in posting.sentences if s.section in ("required", "etc", "intro"))])
    for s in posting.sentences:
        if s.section not in ("required", "etc", "intro"):
            continue
        j = jmap.get(s.sent_id)
        text = strip_bullet(s.text)
        if not text or _PREFERRED.search(text):
            continue
        # 제목 줄("자격 요건", "필수 사항")은 조건이 아니다
        if j is not None and j.cls == "info" and j.reason.startswith("정보: 제목"):
            continue
        years = None if entry_ok or _no_experience_gate(text) else _years(text)
        exp_word = _INTRO_EXPERIENCE_WORD if s.section == "intro" else _EXPERIENCE_WORD
        if years is not None and exp_word.search(text) and not _DURATION_ONLY.search(text):
            _add(out, "experience", _experience_label(text, years), s.sent_id, years)
        elif years is not None and s.section == "required" and not _DURATION_ONLY.search(text):
            _add(out, "experience", _experience_label(text, years), s.sent_id, years)
        if s.section == "intro":
            continue
        if not _EDU_FREE.search(text):
            for rx, label in _EDU:
                if rx.search(text):
                    _add(out, "education", label, s.sent_id)
                    break
        for rx, label in _OTHER:
            m = rx.search(text)
            if not m:
                continue
            if "{n}" in label:
                n = next((g for g in m.groups() if g), None)
                if n is None:
                    continue
                label = label.format(n=n)
            _add(out, "other", label, s.sent_id)
            break
    # 경력 조건이 여러 문장이면 가장 높은 연차가 실제 걸림이다: 같은 이름끼리만 합쳤으므로 그대로 둔다.
    # "A ... / 또는 B ..."로 이어진 같은 이름의 조건은 이미 한 걸림 조건으로 묶였다. 둘 중 하나면 된다는 것을 이름에 적는다.
    smap = {s.sent_id: s.text for s in posting.sentences}
    for g in out:
        if len(g.sent_ids) > 1 and any(re.match(r"^\s*(?:[-*•·]\s*)?(?:또는|혹은|or)\b", smap.get(sid, ""), re.I)
                                       for sid in g.sent_ids[1:]):
            g.label = f"{g.label} (둘 중 하나)" if len(g.sent_ids) == 2 else f"{g.label} (여러 조건 중 하나)"
    return out[:MAX_GATES]


__all__ = ["find_gates"]
