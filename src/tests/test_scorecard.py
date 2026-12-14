"""평가 성적표 도구 (A32): kappa 계산과 인용 감사가 맞게 세는지."""
import pytest

from jdlens.eval.scorecard import cohen_kappa, quote_audit

POSTING = "[주요 업무]\n- 폐쇄망 환경에 AI 서비스를 설치하고 점검 스크립트로 표준화합니다.\n"


def test_kappa_known_value():
    assert cohen_kappa(["u", "u", "c", "c"], ["u", "c", "c", "c"]) == pytest.approx(0.5)
    assert cohen_kappa(["u", "c", "s"], ["u", "c", "s"]) == pytest.approx(1.0)
    assert cohen_kappa(["u", "u"], ["u", "u"]) is None  # 기대 일치 1 → 정의 안 됨


def test_kappa_rejects_bad_input():
    with pytest.raises(ValueError):
        cohen_kappa(["u"], ["u", "c"])


def test_quote_audit_passes_real_quotes_and_names():
    report = {
        "posting": {"text": "무시"},
        "signals": [{"name": "설치 표준화 신호", "sent_ids": ["duties-1"],
                     "meaning": "공고의 '점검 스크립트로 표준화합니다'는 구체적입니다. '설치 표준화 신호'"}],
        "proposals": [],
        "gates": [],
    }
    a = quote_audit(report, POSTING, {"duties-1"})
    assert a["pointers"] == 1 and a["dangling_pointers"] == 0
    assert a["quotes"] == 2 and a["fabricated_quotes"] == 0


def test_quote_audit_flags_fabricated_quote_and_dangling_id():
    report = {
        "signals": [{"name": "x", "sent_ids": ["duties-9"],
                     "meaning": "공고는 '대규모 GPU 클러스터를 직접 운영합니다'라고 합니다"}],
    }
    a = quote_audit(report, POSTING, {"duties-1"})
    assert a["dangling_pointers"] == 1
    assert a["fabricated_quotes"] == 1 and a["fabricated_at"][0].startswith("signals.meaning")
