"""포트폴리오 제안 (PRD F5): 신호를 증명하는 작은 프로젝트를 결정적으로 제안한다.

전략
1. 신호 선택: 점수 높은 순(강함 우선). 서로 다른 원형(archetype)을 우선하고, 모자라면 같은 원형도 허용.
   개수는 min(3, max(2, 신호 수)). 신호가 1개여도 같은 신호의 다른 각도(도구 / 측정·리포트)로 2개.
2. 원형 매핑: 신호 자신의 개념으로 고른다 (archetype_ranking: 이름에 걸린 낱말 × 3 + 근거 문장마다 1,
   같으면 아래 순서). 곁가지 문장의 낱말 하나가 원형을 정하지 않는다.
   폐쇄망·고객사 → 오프라인 설치/사전점검 도구 / 멀티테넌트 → 격리 데모 / 스케줄링 → 스케줄러 시뮬레이터 /
   대시보드 → 대시보드 / 비용 → 비용 리포트 / 리포트·평가 → 리포트 자동 생성기 /
   문서·가이드·런북·문제 해결 → 플레이북+자동화 / 데이터 파이프라인·멀티모달 → 파이프라인 데모 / 도구·스크립트 → CLI 도구 / 그 밖 → 신호 증명 미니 프로젝트.
3. 보강안: 보강할 자료 줄이 있을 때만 1개를 kind="reinforce" 로. 대상은 partial 중 가장 강한 신호,
   없으면 proven 중 가장 강한 신호를 더 깊게. 모두 missing 이면 보강안 없이 전부 "new".
   보강안 제목은 신호 이름으로 짓는다 (원형 제목의 낱말이 신호에 없을 수 있다). why 에는 자료 줄 번호만 적는다.
4. 기간: weeks = prep_weeks. weekly_plan 길이 = weeks, 범위는 models.PREP_SCOPES 를 따른다.
   1주 = 핵심 도구 + README / 2주 = + 사용 문서 + 전후 비교 1건 / 3주 = + 확장 1개 + 회고 글.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from jdlens.engine.baseline import Baseline
from jdlens.models import (
    HOURS_PER_WEEK,
    SECTION_LABELS,
    Diagnosis,
    Posting,
    Proposal,
    Signal,
)

MAX_PROPOSALS = 3
MIN_PROPOSALS = 2


@dataclass(frozen=True)
class Archetype:
    key: str
    pattern: re.Pattern[str] | None
    title: str
    one_liner: str
    build: str
    measure: str
    extension: str
    core: tuple[str, ...]
    criteria: tuple[str, ...]


def _re(p: str) -> re.Pattern[str]:
    return re.compile(p, re.IGNORECASE)


ARCHETYPES: tuple[Archetype, ...] = (
    Archetype(
        "offline", _re(r"폐쇄망|고객사|온프레미스|on-?prem|air-?gap|상주"),
        "폐쇄망 설치·사전점검 도구",
        "인터넷이 막힌 환경에서도 한 번에 설치하고, 설치 전 문제를 미리 잡아 주는 도구",
        "오프라인 설치 번들(이미지·패키지 묶음)과 설치 전 점검 스크립트(preflight) 만들기",
        "점검이 잡아낸 실패 사례 3건을 정리하고, 수동 설치와 소요 시간 비교",
        "버전 호환 검사와 롤백 절차 추가",
        ("설치 번들 + 사전점검(preflight) 스크립트", "README(설치 순서, 점검 항목표)"),
        ("사전점검이 의도적으로 깨뜨린 환경 3종 이상에서 원인을 알려 준다", "인터넷 연결 없이 설치가 끝까지 되는 것을 기록(로그·화면)으로 남긴다"),
    ),
    Archetype(
        "tenant", _re(r"멀티 ?테넌|multi-?tenan|tenant|격리"),
        "멀티테넌트 격리 데모",
        "여러 팀이 한 클러스터를 쓸 때 자원과 권한이 섞이지 않음을 보여 주는 데모",
        "팀 2개 이상의 네임스페이스·쿼터·권한을 코드로 구성하고 격리 확인 스크립트 만들기",
        "한 팀이 자원을 과다 사용할 때 다른 팀이 받는 영향을 측정(쿼터 전/후)",
        "쿼터 사용량 알림 또는 대시보드 추가",
        ("격리 구성 코드(네임스페이스·쿼터·권한)", "격리 확인 스크립트"),
        ("팀 간 침범 시도 3가지가 모두 차단되는 결과를 보여 준다", "쿼터 초과 시 동작을 수치로 기록한다"),
    ),
    Archetype(
        "scheduler", _re(r"스케줄|scheduler|scheduling|kueue|volcano|큐잉|queue"),
        "GPU 스케줄러 시뮬레이터",
        "작업 큐와 GPU 자원 정책을 바꿔 가며 활용률·대기 시간을 비교해 보는 시뮬레이터",
        "작업 도착·자원 모델과 정책 2개(예: FIFO, 우선순위)를 구현한 시뮬레이터 만들기",
        "같은 작업 로그로 정책별 GPU 활용률과 평균 대기 시간 비교표 만들기",
        "공정성·선점 정책 추가와 결과 그래프",
        ("시뮬레이터 코드와 작업 로그 샘플", "정책 비교표"),
        ("정책 2개 이상의 GPU 활용률(%)과 평균 대기 시간을 같은 입력으로 비교해 표로 남긴다", "같은 입력이면 같은 결과가 나오는 재현 명령 1줄을 README에 적는다"),
    ),
    Archetype(
        "dashboard", _re(r"대시보드|dashboard|모니터링|monitoring|관측|observab"),
        "운영 지표 대시보드",
        "운영하는 사람이 한눈에 상태와 이상을 확인하는 지표 대시보드",
        "지표 수집(샘플 데이터 가능)과 핵심 패널 4개 이상의 대시보드 만들기",
        "대시보드 도입 전후로 이상 징후를 찾는 시간을 비교",
        "임계치 알림 규칙과 알림 채널 연결",
        ("대시보드 정의 파일(코드로 재현 가능)", "지표 설명 문서"),
        ("패널 4개 이상이 샘플 데이터로 실제로 그려진다", "이상 상황 1건을 재현해 대시보드에서 찾는 데 걸린 시간을 기록한다"),
    ),
    Archetype(
        "cost", _re(r"비용|cost|과금|예산"),
        "GPU·서빙 비용 리포트 도구",
        "비용이 어디서 새는지 잡아내고 줄일 후보를 알려 주는 리포트 도구",
        "사용량 로그(샘플 가능)를 읽어 모델·팀별 비용을 계산하는 리포트 생성기 만들기",
        "비용 절감 후보 2개를 골라 적용 전후 비용을 비교",
        "주간 자동 실행과 비용 급증 알림",
        ("비용 계산·리포트 도구", "샘플 데이터와 결과 리포트 1건"),
        ("모델·팀별 비용 합계가 샘플 데이터 기준 계산과 일치함을 테스트로 보인다", "절감 후보 적용 전후 비용 차이를 %로 적는다"),
    ),
    Archetype(
        "report", _re(r"리포트|report|평가|evaluat|benchmark|벤치마크"),
        "평가·리포트 자동 생성기",
        "반복하던 결과 정리를 명령 한 번으로 리포트로 만들어 주는 도구",
        "결과 파일을 읽어 표·요약이 담긴 리포트(Markdown/HTML)를 만드는 스크립트 만들기",
        "수작업으로 정리할 때와 자동 생성의 소요 시간 비교",
        "정기 실행과 공유 채널 전송",
        ("리포트 생성 스크립트", "샘플 입력과 생성된 리포트"),
        ("명령 한 번으로 리포트가 생성되고 샘플 3건에서 모두 성공한다", "수작업 대비 소요 시간을 분 단위로 비교해 적는다"),
    ),
    Archetype(
        "playbook", _re(r"문서|가이드|런북|runbook|postmortem|회고|매뉴얼|교육 자료|표준화|playbook|guide|documentation|"
                        r"문제 해결|장애|재발|트러블슈팅|incident"),
        "장애 대응 플레이북 + 자동화",
        "반복되는 문제를 문서로 표준화하고, 그 절차 일부를 스크립트로 자동화한 묶음",
        "반복되는 문제 1가지를 골라 대응 절차 문서(런북)와 자동화 스크립트 1개 만들기",
        "자동화 전후 대응 단계 수와 소요 시간을 비교",
        "문서에서 자동화로 연결되는 링크와 점검 테스트 추가",
        ("대응 절차 문서(런북)", "자동화 스크립트"),
        ("런북 단계 중 1개 이상이 스크립트로 자동 실행되어 결과가 기록된다", "처음 보는 사람이 문서만 보고 따라 했을 때 막힌 곳 수를 기록한다"),
    ),
    Archetype(
        "pipeline", _re(r"데이터 파이프라인|파이프라인|pipeline|멀티모달|multimodal|수집|적재|ingest|etl|elt|라벨링|데이터 버전"),
        "데이터 수집·가공 파이프라인 데모",
        "여러 형태의 원천 데이터를 모아 정리하고, 버전과 품질을 확인할 수 있게 만드는 작은 파이프라인",
        "샘플 데이터 2종 이상(예: 이미지·로그)을 수집·변환·적재하는 파이프라인과 데이터 버전 기록 만들기",
        "처리 건수·실패 건수·소요 시간을 재실행마다 기록해 수작업 정리와 비교",
        "데이터 품질 검사(스키마·누락) 자동 실행과 결과 리포트",
        ("수집·변환·적재 파이프라인 코드", "데이터 버전·처리 기록 예시"),
        ("명령 한 번으로 샘플 데이터 전체가 처리되고 같은 입력이면 같은 결과가 나온다", "처리 건수·실패 건수·소요 시간을 표로 남긴다"),
    ),
    Archetype(
        "cli", _re(r"도구|스크립트|자동화|cli|tool|script|automat"),
        "반복 업무 자동화 CLI 도구",
        "손으로 하던 반복 작업을 한 줄 명령으로 바꾸는 작은 CLI 도구",
        "반복 작업 1가지를 골라 옵션이 있는 CLI와 테스트 만들기",
        "수작업 대비 소요 시간과 실수 횟수를 비교",
        "설정 파일 지원과 패키지 배포(pip/컨테이너)",
        ("CLI 도구와 테스트", "README(설치·사용 예)"),
        ("핵심 명령이 테스트 3개 이상으로 검증된다", "수작업 대비 소요 시간 단축을 분 또는 % 로 적는다"),
    ),
    Archetype(
        "generic", None,
        "신호 증명 미니 프로젝트",
        "공고가 강조한 일을 작게 직접 해 보고 결과를 남기는 프로젝트",
        "신호가 말하는 일을 작은 문제 1개로 줄여 직접 구현하기",
        "구현 전후 차이를 수치 1개로 측정",
        "자동 테스트와 배포 스크립트 추가",
        ("동작하는 결과물과 README", "문제 정의·해결 과정 기록"),
        ("결과물이 README의 명령만으로 재현된다", "전후 차이를 수치 1개 이상으로 적는다"),
    ),
)
_ARCH = {a.key: a for a in ARCHETYPES}

_LEVEL_KO = {"strong": "강함", "medium": "보통"}


def _signal_text(signal: Signal, posting: Posting) -> str:
    parts = [signal.name]
    for sid in signal.sent_ids:
        t = posting.text_of(sid)
        if t:
            parts.append(t)
    return " ".join(parts).lower()


def archetype_ranking(signal: Signal, posting: Posting) -> list[Archetype]:
    """신호 자신의 개념으로 원형 순위를 매긴다 (점수 > 0 인 것만, 높은 순, 같으면 ARCHETYPES 순서).

    점수 = 신호 이름에서 원형 패턴에 걸린 서로 다른 낱말 수 × 3 + 근거 문장마다 걸리면 1.
    이름은 신호의 핵심을 요약한 것이라 크게 친다. 곁가지 문장의 낱말(예: 멀티테넌트 서빙 신호에 함께 묶인
    '온프레미스')이 원형을 정하지 못하게 한다.
    """
    name = signal.name.lower()
    texts = [t.lower() for t in (posting.text_of(sid) for sid in signal.sent_ids) if t]
    scored: list[tuple[int, int, Archetype]] = []
    for idx, a in enumerate(ARCHETYPES):
        if a.pattern is None:
            continue
        sc = 3 * len({m.group(0) for m in a.pattern.finditer(name)})
        sc += sum(1 for t in texts if a.pattern.search(t))
        if sc > 0:
            scored.append((-sc, idx, a))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [a for _, _, a in scored]


def archetype_for(signal: Signal, posting: Posting) -> Archetype:
    ranked = archetype_ranking(signal, posting)
    return ranked[0] if ranked else _ARCH["generic"]


def _sections_text(signal: Signal, posting: Posting) -> str:
    smap = {s.sent_id: s.section for s in posting.sentences}
    seen: list[str] = []
    for sid in signal.sent_ids:
        sec = smap.get(sid)
        if sec and sec not in seen:
            seen.append(sec)
    return "·".join(f"[{SECTION_LABELS[s]}]" for s in seen) or "공고"


def _weekly_plan(a: Archetype, weeks: int) -> list[str]:
    h = HOURS_PER_WEEK
    if weeks == 1:
        return [f"1주차(약 {h}시간): {a.build}. README에 실행 방법과 결과 1개를 정리"]
    if weeks == 2:
        return [
            f"1주차(약 {h}시간): {a.build}",
            f"2주차(약 {h}시간): {a.measure}. 사용 문서(README) 정리",
        ]
    return [
        f"1주차(약 {h}시간): {a.build}",
        f"2주차(약 {h}시간): {a.measure}. 사용 문서(README) 정리",
        f"3주차(약 {h}시간): 확장 1개({a.extension}), 만든 과정과 배운 점을 회고 글로 쓰기",
    ]


def _deliverables(a: Archetype, weeks: int) -> list[str]:
    out = list(a.core)
    if weeks >= 2:
        out += ["사용 문서", "도입 전후 비교 1건(수치)"]
    if weeks >= 3:
        out += [f"확장 1개: {a.extension}", "회고 글"]
    return out


def _criteria(a: Archetype, weeks: int) -> list[str]:
    out = list(a.criteria)
    if weeks >= 2:
        out.append("처음 보는 사람이 README만 보고 10분 안에 실행해 본다")
    return out


def _why_new(signal: Signal, posting: Posting, a: Archetype) -> str:
    secs = _sections_text(signal, posting)
    lvl = _LEVEL_KO[signal.level]
    return (
        f"신호 '{signal.name}'({lvl})는 공고의 {secs}에 나온 내용이에요. "
        f"이 일을 말로만 쓰기보다 {a.title} 형태로 직접 만들어 보이면 '해 본 사람'으로 읽혀요."
    )


def _line_ref(ids: list[int]) -> str:
    return f" (내 자료 줄 {','.join(str(i) for i in ids)})" if ids else ""


def _why_reinforce(
    signal: Signal, posting: Posting, a: Archetype, diag: Diagnosis,
    base: Signal | None, base_diag: Diagnosis | None,
) -> str:
    secs = _sections_text(signal, posting)
    if diag.verdict == "proven":
        return (
            f"신호 '{signal.name}'은 공고의 {secs}에 나온 내용이고 내 자료에서 이미 증명되어 있어요{_line_ref(diag.line_ids)}. "
            f"그 작업을 {a.title} 형태로 한 단계 더 깊게 키우면 같은 신호를 더 믿을 만하게 보일 수 있어요."
        )
    verdict_ko = {"partial": "일부만 보여요", "missing": "아직 보이지 않아요"}[diag.verdict]
    own = _line_ref(diag.line_ids)
    head = f"신호 '{signal.name}'은 공고의 {secs}에 나온 내용인데 내 자료에서는 {verdict_ko}{own}. "
    if base is not None and base_diag is not None:
        base_ko = {"proven": "이미 증명되어 있고", "partial": "일부 보이고"}[base_diag.verdict]
        return (
            head + f"반면 '{base.name}' 쪽은 {base_ko}{_line_ref(base_diag.line_ids)}, 그 작업을 이 빈틈 쪽으로 넓혀 "
            f"{a.title} 형태로 보강하면 가장 적은 노력으로 간격을 메울 수 있어요."
        )
    return head + f"기존 자료를 {a.title} 형태로 키워 이 빈틈을 메우는 안이에요."


# 같은 신호를 다른 각도로 한 번 더 제안할 때: 신호 개념으로 두 번째로 맞는 원형, 없으면 측정·리포트 / 도구
def _alt_archetype(signal: Signal, posting: Posting) -> Archetype:
    ranked = archetype_ranking(signal, posting)
    if len(ranked) >= 2:
        return ranked[1]
    a = ranked[0] if ranked else _ARCH["generic"]
    return _ARCH["cli"] if a.key == "report" else _ARCH["report"]


def _signal_num(signal_id: str) -> tuple[int, str]:
    """S2 < S10 이 되도록 숫자로 비교한다 (문자열 비교면 "S10" < "S2")."""
    digits = "".join(ch for ch in signal_id if ch.isdigit())
    return (int(digits) if digits else 10**9, signal_id)


def propose(
    signals: list[Signal],
    posting: Posting,
    diagnoses: list[Diagnosis],
    prep_weeks: int,
    baseline: Baseline,
) -> list[Proposal]:
    if not signals:
        return []
    weeks = max(1, min(3, prep_weeks))
    ranked = sorted(
        signals, key=lambda s: (s.level != "strong", -s.score, _signal_num(s.signal_id))
    )
    dmap = {d.signal_id: d for d in diagnoses}
    target = min(MAX_PROPOSALS, max(MIN_PROPOSALS, len(ranked)))

    # 보강할 줄이 있어야 보강안이다: 일부(partial) 중 가장 강한 신호, 없으면 증명(proven) 중 가장 강한 신호.
    # 모두 '없음'이면 보강할 자료가 없으므로 보강안을 만들지 않고 전부 새 프로젝트로 제안한다.
    gap: Signal | None = None
    if diagnoses:
        for want in ("partial", "proven"):
            for s in ranked:
                d = dmap.get(s.signal_id)
                if d and d.verdict == want and d.line_ids:
                    gap = s
                    break
            if gap is not None:
                break
    base: Signal | None = None
    if gap is not None:
        for o in ranked:
            od = dmap.get(o.signal_id)
            if o.signal_id != gap.signal_id and od and od.verdict in ("proven", "partial"):
                base = o
                break

    # (신호, 원형) 후보를 만들되 같은 쌍은 한 번만
    chosen: list[tuple[Signal, Archetype, bool]] = []
    seen: set[tuple[str, str]] = set()

    def add(sig: Signal, arch: Archetype, reinforce: bool = False) -> bool:
        key = (sig.signal_id, arch.key)
        if key in seen or len(chosen) >= target:
            return False
        seen.add(key)
        chosen.append((sig, arch, reinforce))
        return True

    if gap is not None:
        add(gap, archetype_for(gap, posting), True)
    used = {a.key for _, a, _ in chosen}
    for s in ranked:  # 1) 서로 다른 신호·원형
        if s is gap or any(c[0] is s for c in chosen):
            continue
        a = archetype_for(s, posting)
        if a.key in used and a.key != "generic":
            continue
        if add(s, a):
            used.add(a.key)
    for s in ranked:  # 2) 원형이 겹쳐도 다른 신호
        if not any(c[0] is s for c in chosen):
            add(s, archetype_for(s, posting))
    for s in ranked:  # 3) 같은 신호의 다른 각도 (신호 개념으로 두 번째 원형)
        add(s, _alt_archetype(s, posting))
    for s in ranked:  # 4) 그래도 모자라면 원형 하나 더
        for alt in (_ARCH["cli"], _ARCH["generic"], _ARCH["playbook"]):
            add(s, alt)
    chosen.sort(key=lambda c: (ranked.index(c[0]), c[2] is False))

    out: list[Proposal] = []
    title_count: dict[str, int] = {}
    for n, (s, a, reinforce) in enumerate(chosen, start=1):
        title = a.title if a.key != "generic" else f"'{s.name}' 증명 미니 프로젝트"
        title_count[title] = title_count.get(title, 0) + 1
        if title_count[title] > 1:
            title = f"{title} ({s.signal_id})"
        if reinforce:
            # 제목은 신호 자신의 이름으로: 원형 제목의 낱말(예: 폐쇄망)이 신호에 없을 수 있다
            title = f"{s.name} — 내 자료 보강"
            bd = dmap.get(base.signal_id) if base is not None else None
            why = _why_reinforce(s, posting, a, dmap[s.signal_id], base, bd)
            one = f"내 자료의 빈틈을 메우도록 기존 작업을 넓히는 안: {a.one_liner}"
        else:
            why = _why_new(s, posting, a)
            one = a.one_liner
        out.append(
            Proposal(
                proposal_id=f"P{n}",
                kind="reinforce" if reinforce else "new",
                title=title,
                one_liner=one,
                why=why,
                signal_ids=[s.signal_id],
                deliverables=_deliverables(a, weeks)
                + (["기존 자료 줄을 새 결과로 고쳐 쓰기"] if reinforce else []),
                weekly_plan=_weekly_plan(a, weeks),
                done_criteria=_criteria(a, weeks),
                weeks=weeks,
            )
        )
    return out
