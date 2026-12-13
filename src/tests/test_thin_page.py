"""스크립트로 그리는 페이지(인터랙티브 웹 포트폴리오)에서 글 모으기 (DECISION A25). 합성 페이지만 쓴다."""
from __future__ import annotations

from jdlens.intake.fetch import THIN_PAGE_CHARS, html_to_text

SPA = (
    '<html><head><title>Portfolio</title>'
    '<meta name="description" content="데이터 엔지니어 지망생의 인터랙티브 포트폴리오입니다."></head>'
    '<body><div id="root"></div>'
    '<script>self.__next_f.push([1,"{\\"title\\":\\"합성 프로젝트 알파\\",'
    '\\"desc\\":\\"합성 데이터로 배치 파이프라인을 만들어 처리 시간을 줄였습니다.\\",'
    '\\"cls\\":\\"flex items-center gap-2\\"}"])</script>'
    '<script>self.__next_f.push([1,"5:[\\"$\\",\\"p\\",null,{\\"className\\":\\"text-lg\\",'
    '\\"children\\":\\"합성 대시보드로 지표 알림을 붙였습니다.\\"}]\\n"])</script>'
    '<script id="__NEXT_DATA__" type="application/json">'
    '{"props":{"pageProps":{"projects":[{"name":"합성 프로젝트 베타","summary":"합성 로그로 장애 원인을 분류하는 도구를 만들었습니다."}]}}}'
    '</script><a href="https://code.example/me">Code</a>'
    '<img alt="합성 프로젝트 베타 화면 캡처"></body></html>'
)


def test_spa_text_harvested() -> None:
    text, title, _ = html_to_text(SPA)
    assert title == "Portfolio"
    for want in ("인터랙티브 포트폴리오", "합성 프로젝트 알파", "배치 파이프라인", "지표 알림", "장애 원인을 분류", "화면 캡처",
                 "링크 Code: https://code.example/me"):
        assert want in text
    assert "items-center" not in text and "text-lg" not in text


def test_normal_page_untouched() -> None:
    body = "<p>" + "정상적인 본문 문장입니다. " * 60 + "</p>"
    html = f'<html><head><meta name="description" content="소개 문구가 여기에 있습니다 길게"></head><body>{body}</body></html>'
    text, _, _ = html_to_text(html)
    assert len(text) >= THIN_PAGE_CHARS and "소개 문구" not in text


# ------------------------------------------------------------------ 스크립트 번들 (A26)

import httpx  # noqa: E402

from jdlens.intake.fetch import bundle_strings, fetch_url  # noqa: E402

SHELL = ('<html><head><title>합성 포트폴리오</title><meta name="description" content="합성 개발자의 포트폴리오입니다.">'
         '<script type="module" src="/assets/index-abc.js"></script>'
         '<script src="https://cdn.other.example/lib.js"></script></head><body><div id="root"></div></body></html>')
BUNDLE = (
    'const a="flex items-center",b=e("h3",{className:"x"},"합성 일정 관리 봇");'
    "const c='합성 데이터로 알림 기능을 붙여 사용자 30명이 매일 씁니다.';"
    'const d=`처리 시간을 ${n}초에서 줄이도록 캐시를 넣었습니다.`;'
    'const u="\\uc720\\ub2c8\\ucf54\\ub4dc \\ubb38\\uc7a5\\uc785\\ub2c8\\ub2e4";'
    'const g="https://github.com/synthetic/bot",h="https://cdn.other.example/x.png";'
)


def test_bundle_strings_extracts_korean_and_links() -> None:
    out = bundle_strings(BUNDLE)
    for want in ("합성 일정 관리 봇", "사용자 30명이 매일", "캐시를 넣었습니다", "유니코드 문장입니다",
                 "링크 https://github.com/synthetic/bot"):
        assert want in out
    assert "items-center" not in out and "cdn.other" not in out


def _mapping(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(404)
    if request.url.path == "/assets/index-abc.js":
        return httpx.Response(200, headers={"content-type": "text/javascript"}, content=BUNDLE.encode())
    if request.url.host == "cdn.other.example":
        raise AssertionError("다른 사이트 스크립트는 받지 않는다")
    return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=SHELL.encode())


def test_fetch_reads_same_site_bundle_for_spa() -> None:
    r = fetch_url("https://portfolio.example/projects", transport=httpx.MockTransport(_mapping),
                  resolver=lambda h: ["93.184.216.34"])
    assert r.error is None
    assert "합성 일정 관리 봇" in r.text and "포트폴리오입니다" in r.text


def test_bundle_to_private_ip_blocked() -> None:
    seen: list[str] = []
    state = {"page_served": False}

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        resp = _mapping(req)
        if req.url.path not in ("/robots.txt", "/assets/index-abc.js"):
            state["page_served"] = True
        return resp

    def resolver(host: str) -> list[str]:
        # 페이지를 받은 뒤 같은 호스트가 사설 IP로 바뀌면(DNS 리바인딩) 번들은 받지 않는다.
        return ["10.0.0.5"] if state["page_served"] else ["93.184.216.34"]

    r = fetch_url("https://portfolio.example/", transport=httpx.MockTransport(h), resolver=resolver)
    assert "/assets/index-abc.js" not in seen
    assert "포트폴리오입니다" in r.text and "합성 일정 관리 봇" not in r.text
