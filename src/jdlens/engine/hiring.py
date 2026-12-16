"""지원 자격·고용 형태 안내 (DECISION A42): "신입 지원 가능", "인턴 6개월 · 전환형".

걸림 조건(gates)과 반대로 문을 열어 주는 조건과, 무엇으로 채용하는지를 공고 원문에서 찾는다. 결정적 규칙만 쓴다.
- 회사의 속뜻("키워 보겠다")은 짐작하지 않는다. 원문에 적힌 것만 이름으로 쓰고 근거 문장을 붙인다.
- 신호 점수·판정에는 쓰지 않는다.
- 대상: 공고 제목, 자격 요건·기타·소개. 주요 업무·우대 사항("인턴 경험 우대")은 보지 않는다.
"""
from __future__ import annotations

import re

from jdlens.engine.gates import ANY_YEARS, ENTRY_EXPLICIT
from jdlens.models import Gate, HiringNote, Posting

_SECTIONS = ("required", "etc", "intro")
_PREFERRED = re.compile(r"우대|preferred|\bplus\b", re.IGNORECASE)

# "신입/경력", "신입·인턴", "신입 ~ 4년": 함께 뽑는다는 표기. 경력 걸림 조건이 있으면 믿지 않는다.
# 기타(etc)에는 사이트의 다른 공고 목록이 섞일 수 있어 제목·소개·자격 요건에서만 본다.
_ENTRY_RANGE = re.compile(r"신입\s{0,3}[/·∙,~∼\-–]\s{0,3}(?:경력|인턴|\d{1,2}\s{0,3}년)|경력\s{0,3}[/·∙,]\s{0,3}신입")
_PROJECT_OK = re.compile(r"(?:프로젝트|부트캠프|수업|과제|동아리|오픈\s{0,2}소스)[^.!?]{0,40}(?:도|이라도|라도)\s{0,3}(?:좋|괜찮|환영|인정|포함)")

_INTERN_TITLE = re.compile(r"인턴|\bintern(?:ship)?\b", re.IGNORECASE)
_CONTRACT_TITLE = re.compile(r"계약직|기간제")
# 본문에서는 이 자리를 뽑는 말일 때만 ("인턴 경험", "계약직 경력"은 아니다)
_INTERN_BODY = re.compile(
    r"전환형\s{0,3}인턴|인턴\S{0,2}\s{0,3}(?:\d{1,3}\s{0,3}명|모집|채용|근무)|(?:고용|근무|채용)\s{0,3}(?:형태|유형)\s{0,3}[:：]?\s{0,3}(?:\S{1,8}\s{0,3}){0,2}인턴")
_CONTRACT_BODY = re.compile(
    r"계약직\s{0,3}(?:\(|\d|으로|입니다|모집|채용|근무)|(?:고용|근무|채용)\s{0,3}(?:형태|유형)\s{0,3}[:：]?\s{0,3}계약직")
_PERIOD = re.compile(r"(?:계약|인턴|근무)\s{0,3}기간\S{0,2}\s{0,3}[:：]?\s{0,3}(?:총\s{0,2}|약\s{0,2})?(\d{1,2})\s{0,3}(개월|년)")
_PERIOD_TITLE = re.compile(r"(?<!\d)(\d{1,2})\s{0,3}개월")
_CONVERT_TYPE = re.compile(r"전환형")
_CONVERT = re.compile(r"(?:정규직|채용)\s{0,3}전환")
_NO_CONVERT = re.compile(r"전환\S{0,6}\s{0,3}(?:없|불가|않|아니|아닙)")


def _entry(posting: Posting, gates: list[Gate]) -> HiringNote | None:
    sents = [s for s in posting.sentences if s.section in _SECTIONS and not _PREFERRED.search(s.text)]
    title = posting.title or ""
    ids = [s.sent_id for s in sents if ENTRY_EXPLICIT.search(s.text)]
    in_title = bool(ENTRY_EXPLICIT.search(title))
    label = "신입 지원 가능"
    if not ids and not in_title:
        if any(g.kind == "experience" for g in gates):
            return None
        ids = [s.sent_id for s in sents if s.section != "etc" and _ENTRY_RANGE.search(s.text)]
        in_title = bool(_ENTRY_RANGE.search(title))
    if not ids and not in_title:
        ids = [s.sent_id for s in sents if ANY_YEARS.search(s.text)]
        in_title = bool(ANY_YEARS.search(title))
        label = "경력 연차 무관"
    if not ids and not in_title:
        return None
    project = [s.sent_id for s in sents if _PROJECT_OK.search(s.text) and s.sent_id not in ids]
    if project:
        action = "공고가 수업·프로젝트 같은 경험도 좋다고 적었어요. 연차 대신 직접 만든 것을 이력서 앞쪽에 두세요."
    else:
        action = "연차를 채우지 못해도 지원할 수 있어요. 이 공고만의 신호에 맞는 경험을 이력서 앞쪽에 두세요."
    return HiringNote(kind="entry", label=label, sent_ids=ids + project, from_title=in_title, action=action)


def _employment(posting: Posting) -> HiringNote | None:
    title = posting.title or ""
    sents = [s for s in posting.sentences if s.section in _SECTIONS and not _PREFERRED.search(s.text)]
    ids: list[str] = []
    periods: list[str] = []
    intern = bool(_INTERN_TITLE.search(title))
    contract = bool(_CONTRACT_TITLE.search(title))
    typed = intern or contract
    convert_type = bool(_CONVERT_TYPE.search(title))
    no_convert = convert = False
    for s in sents:
        i, c = bool(_INTERN_BODY.search(s.text)), bool(_CONTRACT_BODY.search(s.text))
        m = _PERIOD.search(s.text)
        if i or c or m:
            ids.append(s.sent_id)
        intern, contract = intern or i, contract or c
        if m:
            periods.append(f"{int(m.group(1))}{m.group(2)}")
        if _NO_CONVERT.search(s.text):
            no_convert = True
        elif _CONVERT_TYPE.search(s.text) or _CONVERT.search(s.text):
            convert_type = convert_type or bool(_CONVERT_TYPE.search(s.text))
            convert = True
            if s.sent_id not in ids:
                ids.append(s.sent_id)
    if not (intern or contract or periods):
        return None  # 정규직이거나 적혀 있지 않다: 알리지 않는다
    name = "인턴" if intern else "계약직"
    if not periods and typed:
        m = _PERIOD_TITLE.search(title)
        if m:
            periods.append(f"{int(m.group(1))}개월")
    # 기간이 서로 다르게 적혀 있으면 어느 쪽인지 정하지 않고 뺀다 (근거 문장은 그대로 보인다)
    if len(set(periods)) == 1:
        name += f" {periods[0]}"
    converts = (convert_type or convert) and not no_convert
    if converts:
        name += " · 전환형" if convert_type else " · 정규직 전환 검토"
        action = "정규직 전환 기준과 시점을 면접에서 확인해 보세요."
    else:
        action = "기간이 끝난 뒤에 이어서 일할 수 있는지 지원 전에 확인해 보세요."
    return HiringNote(kind="employment", label=name, sent_ids=ids, from_title=typed, action=action)


def find_hiring(posting: Posting, gates: list[Gate]) -> list[HiringNote]:
    """공고에서 지원 자격(신입 가능)과 고용 형태를 찾는다. 원문에 없으면 빈 목록."""
    return [n for n in (_entry(posting, gates), _employment(posting)) if n is not None]


__all__ = ["find_hiring"]
