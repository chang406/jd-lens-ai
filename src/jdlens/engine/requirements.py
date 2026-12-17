"""공통 요건 확인 (검토 반영): 자격 요건·주요 업무·우대 사항의 '공통' 문장을 내 자료가 언급하는지 본다.

판정(증명됨/일부)이 아니라 "내 자료에 이 요건의 말이 보이는가"만 본다. 사용자가 이미 가진 강점
(예: Docker·FastAPI)을 보여 주고, 고유 신호가 없는 공고에서도 내 자료를 쓸모 있게 한다.

결정적 규칙
- 대상: 판정이 common 인 required·duties·preferred 문장. 자격 요건 → 주요 업무 → 우대 사항 순,
  각 섹션 안에서는 공고 순서. 항목마다 tier = 그 문장의 섹션 (F13, A54).
- 경력 연차·학력 항목이 걸린 문장은 걸림 조건(gates)으로 보이므로 건너뛴다.
- 문장이 걸린 기준선 공통 항목 가운데 넓은·태도 항목(baseline.soft_items)은 뺀다. 남는 항목이 없으면 건너뛴다.
- 소제목이나 링크·연락처뿐인 줄은 보지 않는다 (깃허브 주소만으로 "Git이 보인다"고 하지 않는다, A47).
- 내 자료 줄마다 baseline.match_common 으로 항목을 구한다. 문장의 항목 가운데 자료 줄에 나온 첫 항목이 있으면
  found (그 항목이 나온 줄 ≤3개), 없으면 not_found (item = 문장의 첫 확인 항목).
"""
from __future__ import annotations

from jdlens.engine.baseline import Baseline
from jdlens.engine.materials import is_label_line
from jdlens.models import Materials, Posting, RequirementCheck, SentenceJudgement

MAX_LINES = 3
SECTIONS = ("required", "duties", "preferred")
# 경력 연차·학력 문장은 '지원 걸림 조건'(gates)으로 따로 보인다
GATE_ITEMS = ("경력 연차", "학력·전공")
# 너무 넓은 키워드: 이것만으로 걸린 항목은 "보인다"고 하지 않는다 (검토 후 수정, A14).
# 예: '데이터·모델 버전 관리' ↔ '데이터 전처리' 는 같은 요건이 아니다.
GENERIC_KEYWORDS = {"데이터", "data", "모델", "model", "시스템", "system", "운영", "개발", "서비스", "플랫폼", "platform"}


def _specific_items(text: str, baseline: Baseline) -> set[str]:
    """넓은 키워드 말고 구체 키워드로 걸린 항목만."""
    return {
        name
        for name, hits in baseline.common_hits(text).items()
        if any(h not in GENERIC_KEYWORDS for h in hits)
    }


def check_requirements(
    posting: Posting,
    judgements: list[SentenceJudgement],
    materials: Materials,
    baseline: Baseline,
) -> list[RequirementCheck]:
    soft = set(baseline.soft_items)
    line_items = [(ln.line_id, _specific_items(ln.text, baseline)) for ln in materials.lines
                  if not is_label_line(ln.text)]
    jmap = {j.sent_id: j for j in judgements}
    out: list[RequirementCheck] = []
    # 자격 요건 → 주요 업무 → 우대 사항 (각 섹션 안에서는 공고 순서)
    for sec in SECTIONS:
        for s in posting.sentences:
            if s.section != sec:
                continue
            j = jmap.get(s.sent_id)
            if j is None or j.cls != "common":
                continue
            if any(i in GATE_ITEMS for i in j.matched_items):
                continue
            specific = _specific_items(s.text, baseline)
            items = [i for i in j.matched_items if i not in soft and i in specific]
            if not items:
                continue
            hit = next((i for i in items if any(i in its for _, its in line_items)), None)
            if hit is None:
                out.append(RequirementCheck(sent_id=s.sent_id, item=items[0], status="not_found", tier=sec))
                continue
            ids = [lid for lid, its in line_items if hit in its][:MAX_LINES]
            out.append(RequirementCheck(sent_id=s.sent_id, item=hit, status="found", line_ids=ids, tier=sec))
    return out


__all__ = ["check_requirements"]
