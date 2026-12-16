"""회사 알아보기 (A51): 사이트·블로그 찾기, 글 고르기, 근거 검사, 새 글 목록과 큰 페이지 읽기."""
from __future__ import annotations

import copy
import threading
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from jdlens.ai.company import CompanyCache, ai_company
from jdlens.ai.provider import AnthropicProvider, ReplayProvider, ReplayWebTools
from jdlens.ai.site import blog_home, label_date, mentions, normalize_site, official_results, post_candidates, posting_sites, sort_links
from jdlens.config import Settings
from jdlens.intake.fetch import fetch_url, parse_feed
from jdlens.models import CompanyPost, CompanyProfile, Signal
from jdlens.pipeline import analyze_text, reverify
from jdlens.report_md import to_markdown
from jdlens.verify import new_numbers
from jdlens.web.app import create_app

TODAY = date(2026, 12, 16)
SITE, BLOG = "https://gana.example", "https://blog.gana.example"
SIGNALS = [Signal(signal_id="S1", name="장애 자동화", sent_ids=["duties-1"], score=6, level="strong")]
BODY = "가나는 장애를 스스로 고치는 배포 도구를 만들었습니다. " + "대기열을 하나로 모으고 실패한 작업을 다시 올립니다. " * 10
QUOTE = "가나는 장애를 스스로 고치는 배포 도구를 만들었습니다."


def page(text: str, **kw) -> dict:
    return {"title": "가나", "text": text, "published_at": None, **kw}


PAGES = {
    SITE + "/": page("가나는 공장에서 쓰는 검사 장비를 만듭니다.", links=[
        {"url": SITE + "/company", "label": "회사 소개"}, {"url": BLOG + "/", "label": "기술 블로그"}]),
    SITE + "/company": page("모든 결정을 글로 남기고 함께 검토합니다."),
    BLOG + "/": page("가나 기술 블로그", feed_url=BLOG + "/rss"),
    BLOG + "/rss": {"text": "목록", "entries": [
        {"url": f"{BLOG}/p{i}", "title": f"{i}번째 개발 이야기", "published_at": f"2026-11-{i:02d}"} for i in range(1, 7)]},
    **{f"{BLOG}/p{i}": page(BODY) for i in range(1, 7)},
}
SEARCH = [{"title": "가나 채용", "url": "https://www.wanted.co.kr/wd/1"}, {"title": "가나", "url": SITE + "/product"}]
DRAFT = {
    "notes": [{"kind": "business", "url": SITE + "/", "summary": "공장 검사 장비를 만듭니다.", "quote": "가나는 공장에서 쓰는 검사 장비를 만듭니다."}],
    "posts": [{"url": BLOG + "/p2", "summary": "배포 도구를 만든 이야기입니다.", "quote": QUOTE, "signal_ids": ["S1"],
               "guess": "자동화를 중요하게 보는 것으로 보입니다.", "question": "무엇부터 자동화하시겠어요?"}],
}


def _part(draft, key):
    """고정 응답 하나를 사이트 요약(notes)과 블로그 요약(posts)으로 나눈다 (A53)."""
    return draft if "__error__" in draft else {key: draft.get(key, [])}


def run(pages=None, search=SEARCH, *, signals=SIGNALS, cache=None, company="가나", **kw):
    over = {k: kw.pop(k) for k in ("company_pick", "company_posts", "draft") if k in kw}
    p = ReplayProvider({
        "company_pick": over.get("company_pick", [{"site": SITE + "/product", "blog": None}, {"site": None, "blog": None}]),
        "company_posts": over.get("company_posts", {"numbers": [5, 99, 5]}), "company_notes": _part(over.get("draft", DRAFT), "notes"), "company_stories": _part(over.get("draft", DRAFT), "posts")})
    web = ReplayWebTools(search, copy.deepcopy(PAGES if pages is None else pages))
    return ai_company(p, web, company, signals, TODAY, cache=cache, **kw), p, web


# ------------------------------------------------------------------ 전 경로


def test_finds_site_then_blog_then_related_posts():
    r, p, web = run()
    prof = r.value
    assert web.searches == ["가나 공식 홈페이지"]  # 블로그는 사이트 링크로 찾아 검색을 아낀다
    assert "wanted" not in p.calls[0]["user"]
    assert prof.site_url == SITE + "/" and prof.blog_url == BLOG + "/"
    # 새 글부터 번호를 매긴다: 5번 = p2. 없는 번호와 겹친 번호는 버리고, 고른 글만 연다
    assert [u for u in web.fetched if "/p" in u.replace(SITE, "")] == [BLOG + "/p2"]
    assert [n.note_id for n in prof.notes] == ["C1"] and prof.notes[0].checked_on == TODAY
    post = prof.posts[0]
    assert (post.post_id, post.title, post.published_at, post.signal_ids) == ("B1", "2번째 개발 이야기", date(2026, 11, 2), ["S1"])
    assert r.used_ai and r.violations == [] and r.notices == []


def test_user_url_skips_search_and_name_check():
    r, p, web = run(company="이름이 다른 회사", site_url=SITE + "/")
    assert web.searches == [] and "company_pick" not in p.tasks_called() and r.value.site_url == SITE + "/"


def test_broken_user_url_falls_back_to_search_and_is_not_cached():
    cache = CompanyCache()
    r, _, web = run(site_url="https://broken.example/", cache=cache)
    assert web.searches and r.value.site_url == SITE + "/" and "열지 못해" in r.notices[0]
    _, _, again = run(site_url="https://broken.example/", cache=cache)
    assert again.searches


def test_posting_url_is_used_only_if_it_is_about_the_company():
    r, _, web = run(posting_urls=[SITE + "/"])
    assert web.searches == [] and r.value.site_url == SITE + "/"
    other = {**PAGES, "https://other.example/": page("전혀 다른 회사입니다.", title="다른 회사")}
    r, _, web = run(other, posting_urls=["https://other.example/"])
    assert web.searches and r.value.site_url == SITE + "/"


def test_similar_name_site_is_rejected():
    """검색이 이름이 비슷한 다른 회사를 돌려줘도 쓰지 않는다."""
    r, p, _ = run(company="가나다라")
    assert r.value == CompanyProfile() and not {"company_notes", "company_stories"} & set(p.tasks_called()) and "회사 홈페이지" in r.notices[0]


def test_blog_without_site():
    """공식 사이트를 못 열어도 블로그 글은 보여 준다."""
    pages = {k: v for k, v in PAGES.items() if not k.startswith(SITE)}
    r, p, web = run(pages, SEARCH + [{"title": "글", "url": BLOG + "/p1"}],
                    company_pick=[{"site": SITE + "/product", "blog": BLOG + "/p1"}])
    assert len(web.searches) == 1 and r.value.site_url is None and r.value.blog_url == BLOG + "/"
    assert [b.url for b in r.value.posts] == [BLOG + "/p2"]
    assert "company_notes" not in p.tasks_called() and r.violations == []  # 읽은 사이트가 없으면 소개를 묻지 않는다


def test_blog_on_company_domain_leads_to_the_site():
    """검색이 블로그만 찾아도 같은 도메인의 공식 사이트를 열어 본다."""
    pages = copy.deepcopy(PAGES)
    r, _, web = run(pages, [{"title": "가나 블로그", "url": BLOG + "/"}], company_pick=[{"site": None, "blog": BLOG + "/"}])
    assert len(web.searches) == 1 and r.value.site_url == SITE + "/" and r.value.notes and r.value.posts


def test_summary_failure_keeps_links():
    r, _, _ = run(draft={"__error__": "x"})
    assert r.value.site_url and r.value.blog_url and not r.value.notes and not r.value.posts and not r.used_ai
    assert "회사 알아보기" in r.notices[0]


def test_site_and_blog_summaries_run_together_and_fail_apart():
    """사이트 요약은 블로그 글 고르기를 기다리지 않고, 한쪽이 실패해도 다른 쪽은 보인다 (A53)."""
    for broken, left in (("company_notes", "posts"), ("company_stories", "notes")):
        p = ReplayProvider({"company_pick": {"site": SITE + "/product", "blog": None}, "company_posts": {"numbers": [5]},
                            "company_notes": _part(DRAFT, "notes"), "company_stories": _part(DRAFT, "posts"), broken: {"__error__": "x"}})
        r = ai_company(p, ReplayWebTools(SEARCH, copy.deepcopy(PAGES)), "가나", SIGNALS, TODAY)
        assert getattr(r.value, left) and not getattr(r.value, {"posts": "notes", "notes": "posts"}[left])
        assert len(r.notices) == 1 and r.used_ai
    calls = {c["task"]: c["user"] for c in run()[1].calls}
    assert "## 블로그 글" not in calls["company_notes"] and "## 회사 사이트 페이지" not in calls["company_stories"]

    both, waited = threading.Barrier(2, timeout=5), []

    class Slow(ReplayProvider):
        def complete_json(self, **kw):
            if kw["task"] in ("company_notes", "company_posts"):
                waited.append(both.wait())  # 함께 돌지 않으면 여기서 시간이 다 된다
            return super().complete_json(**kw)

    p = Slow({k: v for k, v in (("company_pick", {"site": SITE + "/product", "blog": None}), ("company_posts", {"numbers": [5]}),
                               ("company_notes", _part(DRAFT, "notes")), ("company_stories", _part(DRAFT, "posts")))})
    assert ai_company(p, ReplayWebTools(SEARCH, copy.deepcopy(PAGES)), "가나", SIGNALS, TODAY).value.posts and len(waited) == 2


def test_cache_is_per_company_day_and_given_url():
    cache = CompanyCache()
    run(cache=cache)
    r, p, web = run(cache=cache)
    assert web.searches == [] and "company_pick" not in p.tasks_called() and r.value.posts
    assert run(cache=cache, site_url=SITE + "/company")[0].value.site_url == SITE + "/company"
    assert cache.get("가나 ", date(2026, 12, 17)) is None


def test_no_web_tools():
    assert ai_company(ReplayProvider({}), None, "가나", SIGNALS, TODAY).notices


def test_marketing_blog_is_the_last_choice():
    """사이트가 건 블로그가 기술 블로그가 아니면 채용 페이지의 링크, 검색 순으로 기술 블로그를 먼저 찾는다."""
    pages = copy.deepcopy(PAGES)
    pages[SITE + "/"]["links"] = [{"url": SITE + "/blog", "label": "블로그"}, {"url": SITE + "/careers", "label": "채용"}]
    pages[SITE + "/blog"] = page("고객 이야기")
    r, _, web = run(pages)
    assert len(web.searches) == 2 and r.value.blog_url == SITE + "/blog"
    pages[SITE + "/careers"] = page("함께 일해요", links=[{"url": BLOG + "/", "label": "기술 블로그"}])
    r, _, web = run(pages)
    assert len(web.searches) == 1 and r.value.blog_url == BLOG + "/"


def test_blog_address_given_as_homepage():
    pages = {"https://gana.github.io/": page("가나", links=[
        {"url": "https://gana.github.io/one", "label": "첫 번째 개발 이야기입니다 그리고 긴 소개 문구"}, {"url": "https://inblog.ai", "label": "블로그 만들기"}]),
        "https://gana.github.io/one": page(BODY, title="첫 번째 개발 이야기")}
    draft = {"posts": [{**DRAFT["posts"][0], "url": "https://gana.github.io/one"}]}
    r, _, web = run(pages, site_url="https://gana.github.io/", draft=draft)
    assert web.searches == [] and r.value.site_url is None and r.value.blog_url == "https://gana.github.io/"
    assert [(b.title, b.published_at) for b in r.value.posts] == [("첫 번째 개발 이야기", None)]


def test_careers_page_from_search_leads_to_the_main_site():
    """검색이 채용 페이지만 찾아도 대표 주소를 공식 사이트로 쓰고, 채용 페이지는 따로 읽는다."""
    jobs = "https://careers.gana.example/"
    pages = {**PAGES, jobs: page("ML 엔지니어는 검사 모델을 만듭니다.")}
    draft = {"notes": [{"kind": "team", "url": jobs, "summary": "검사 모델을 만듭니다.", "quote": "ML 엔지니어는 검사 모델을 만듭니다."}]}
    r, p, _ = run(pages, [{"title": "가나 채용", "url": jobs}], company_pick=[{"site": jobs, "blog": None}], draft=draft, role="ML 엔지니어")
    assert (r.value.site_url, r.value.careers_url) == (SITE + "/", jobs)
    assert [n.kind for n in r.value.notes] == ["team"] and "## 지원 직무\nML 엔지니어" in p.calls[p.tasks_called().index("company_notes")]["user"]


def test_english_only_site_is_found_through_the_careers_page():
    """대표 사이트에 한글 이름이 없어도, 이름이 나오는 채용 페이지와 같은 도메인이면 쓴다. 다른 곳을 잘못 골라도 된다."""
    jobs = "https://careers.gana.example/"
    pages = {**PAGES, SITE + "/": page("We build inspection tools.", title="Gana", links=PAGES[SITE + "/"]["links"]),
             jobs: page("가나에서 함께 일해요", title="Careers")}
    found = [{"title": "다른 회사", "url": "https://gana-other.example/"}, {"title": "채용", "url": jobs}]
    r, _, web = run(pages, found, company_pick=[{"site": "https://gana-other.example/", "blog": None}], draft={"posts": DRAFT["posts"]})
    assert len(web.searches) == 1 and (r.value.site_url, r.value.careers_url) == (SITE + "/", jobs) and r.value.posts
    pages[jobs] = page("다른 회사의 채용 페이지")
    assert run(pages, found, company_pick=[{"site": None, "blog": None}] * 2)[0].value.site_url is None


def test_post_found_by_search_joins_the_candidates():
    """새 글 목록에 없어도 검색이 찾은 기술 글은 고를 수 있다. 태그 목록 주소는 글이 아니다."""
    pages = {**copy.deepcopy(PAGES), BLOG + "/deep": page(BODY)}
    pages[SITE + "/"]["links"] = []
    for url, shown in ((BLOG + "/deep", True), (BLOG + "/tag/tech", False)):
        _, p, _ = run(pages, SEARCH + [{"title": "깊은 기술 이야기", "url": url}], company_pick=[{"site": SITE + "/product", "blog": url}])
        assert ("깊은 기술 이야기" in p.calls[p.tasks_called().index("company_posts")]["user"]) is shown


def test_company_blog_address_given_as_homepage_still_finds_the_site():
    r, _, web = run(site_url=BLOG + "/")
    assert web.searches == [] and (r.value.site_url, r.value.blog_url) == (SITE + "/", BLOG + "/")


# ------------------------------------------------------------------ 근거 검사


@pytest.mark.parametrize("change,reason", [
    ({"quote": "페이지에 없는 문장을 지어냈습니다."}, "본문에 없음"),
    ({"quote": "가나는"}, "10자 미만"),
    ({"url": BLOG + "/p1"}, "읽은 페이지가 아님"),
    ({"summary": "배포 시간을 73% 줄였습니다."}, "숫자가 페이지에 없음: 73"),
])
def test_ungrounded_posts_are_dropped(change, reason):
    draft = copy.deepcopy(DRAFT)
    draft["posts"][0].update(change)
    r, _, _ = run(draft=draft)
    assert r.value.posts == [] and r.value.notes and [v.rule for v in r.violations] == ["V2"] and reason in r.violations[0].reason


def test_business_line_falls_back_to_the_sites_own_description():
    """하는 일이 검증에서 빠져도 카드 첫 문장은 비지 않는다: 회사가 첫 화면에 적은 소개를 그대로 쓴다."""
    pages = copy.deepcopy(PAGES)
    pages[SITE + "/"].update(description="We build inspection tools.", text="We build inspection tools.\n가나")
    r, _, _ = run(pages, site_url=SITE + "/", draft={"notes": [{**DRAFT["notes"][0], "quote": "지어낸 소개 문장입니다."}]})
    assert [(n.kind, n.summary, n.quote) for n in r.value.notes] == [("business", "We build inspection tools.", "We build inspection tools.")]


def test_story_needs_both_problem_and_solution():
    draft = copy.deepcopy(DRAFT)
    draft["posts"][0].update(problem="작업이 자주 실패했습니다.", solution="", result="편해졌습니다.")
    post = run(draft=draft)[0].value.posts[0]
    assert (post.problem, post.solution, post.result) == ("", "", "")
    draft["posts"][0].update(solution="다시 올라가게 했습니다.", result="실패가 90% 줄었습니다.")
    assert run(draft=draft)[0].value.posts == []  # 나눠 쓴 글의 숫자도 검사한다
    draft["posts"][0]["result"] = ""
    assert run(draft=draft)[0].value.posts[0].solution


def test_unknown_signal_drops_the_guess():
    draft = copy.deepcopy(DRAFT)
    draft["posts"][0]["signal_ids"] = ["S7"]
    post = run(draft=draft)[0].value.posts[0]
    assert post.signal_ids == [] and post.guess == "" and post.question


def test_new_numbers_ignores_commas():
    assert new_numbers("8700만 명, 3배", "약 8,700만 명이 다녀갔습니다") == ["3"]


def _report(**post):
    r = analyze_text("주요 업무\n- 멀티테넌트 추론 서빙 계층에서 테넌트 간 격리를 설계합니다\n자격 요건\n- Python 경험", today=TODAY)
    base = {"post_id": "B1", "title": "글", "url": BLOG + "/p1", "summary": "요약", "quote": QUOTE, "checked_on": TODAY,
            "signal_ids": [r.signals[0].signal_id], "guess": "추측", "question": "질문?"}
    r.company_profile = CompanyProfile(site_url=SITE, blog_url=BLOG, posts=[CompanyPost(**{**base, **post})])
    return r


def test_reverify_checks_client_report():
    assert len(reverify(_report()).company_profile.posts) == 1
    assert reverify(_report(signal_ids=["S99"])).company_profile.posts == []
    assert reverify(_report(published_at=date(2027, 1, 1))).company_profile.posts == []


def test_markdown_marks_guesses_and_missing_parts():
    md = to_markdown(_report())
    assert "가설: 추측" in md and "가설 · 면접에서 나올 만한 질문: 질문?" in md
    assert "날짜 표시 없음, 2026-12-16 확인" in md and "공개된 팀 정보를 찾지 못했어요." in md


# ------------------------------------------------------------------ 규칙


def test_sort_links():
    got = sort_links("https://www.gana.co.kr/", [
        {"url": "https://www.gana.co.kr/", "label": "홈"},
        {"url": "https://www.gana.co.kr/service", "label": "서비스 소개"},
        {"url": "https://www.gana.co.kr/about", "label": ""},
        {"url": "https://www.gana.co.kr/tech", "label": "기술 소개"},
        {"url": "https://blog.naver.com/gana", "label": "블로그"},
        {"url": "https://blog.gana.co.kr/tag/customer/", "label": "고객 사례"},
        {"url": "https://blog.gana.co.kr/", "label": "블로그"},
        {"url": "https://gana.github.io/", "label": "Tech Blog"},
        {"url": "https://gana.career.example/", "label": "채용"},
        {"url": "https://www.linkedin.com/company/gana/jobs", "label": "채용"},
    ])
    assert got.about == ["https://www.gana.co.kr/about"] and got.tech == ["https://www.gana.co.kr/tech"]
    assert got.blog == "https://gana.github.io/" and got.careers == ["https://gana.career.example/"]


def test_post_candidates_from_links_and_age():
    old = [{"url": BLOG + "/a", "title": "오래된 글", "published_at": date(2024, 1, 1)},
           {"url": BLOG + "/b", "title": "날짜 없는 글", "published_at": None}]
    assert [c.url for c in post_candidates(BLOG + "/", old, [], TODAY)] == [BLOG + "/b"]
    links = [{"url": BLOG + "/post-1", "label": "첫 번째 개발 이야기입니다"}, {"url": BLOG + "/tags/ai", "label": "인공지능 태그 모아 보기"},
             {"url": "https://else.example/x", "label": "다른 곳의 긴 글 제목입니다"}, {"url": BLOG + "/ko/", "label": "한국어로 보기 링크"}]
    assert [c.url for c in post_candidates(BLOG + "/", [], links, TODAY)] == [BLOG + "/post-1"]


def test_shared_blog_service_addresses():
    assert blog_home("https://medium.com/gana/post-1?source=x") == "https://medium.com/gana" and blog_home(BLOG + "/p1") == BLOG + "/p1"
    assert blog_home(SITE + "/blog/en/post") == SITE + "/blog" and blog_home(SITE + "/tech-blog/ko/") == SITE + "/tech-blog/ko/"
    inside = [{"url": SITE + "/products/studio", "label": "제품을 소개하는 페이지"}, {"url": SITE + "/blog/en/post", "label": "블로그 글 하나의 제목"}]
    assert [c.url for c in post_candidates(SITE + "/blog", [], inside, TODAY)] == [SITE + "/blog/en/post"]
    links = [{"url": "https://medium.com/gana/post-1?source=x", "label": "첫 번째 개발 이야기입니다"},
             {"url": "https://medium.com/@writer/followers", "label": "팔로워가 많은 글쓴이"}]
    assert [c.url for c in post_candidates("https://medium.com/gana", [], links, TODAY)] == ["https://medium.com/gana/post-1"]


def test_label_date():
    assert label_date("Products 가나팀 December 15, 2026 새 기능") == date(2026, 12, 15) and label_date("2026. 3. 2 글") == date(2026, 3, 2)
    assert label_date("2026-13-40") is None and label_date("날짜 없음") is None
    old = [{"url": BLOG + "/x", "label": "March 1, 2022 아주 오래된 글 제목"}]
    assert post_candidates(BLOG + "/", [], old, TODAY) == []


def test_official_results_and_posting_sites():
    assert list(official_results([{"url": "https://m.etnews.com/1"}, {"url": "https://kr.linkedin.com/x"}, {"url": SITE}])) == [SITE]
    assert posting_sites(["자세히: https://gana.example/about, 지원은 https://www.wanted.co.kr/wd/1 에서"]) == [SITE + "/"]


def test_company_name_with_korea_suffix():
    assert mentions("가나코리아", "가나 | 검사 장비", "") and not mentions("가나코리아", "다라", "다라 소개")


@pytest.mark.parametrize("raw,want", [(None, None), ("  ", None), ("gana.example", "https://gana.example"), (SITE, SITE)])
def test_normalize_site(raw, want):
    assert normalize_site(raw) == want


@pytest.mark.parametrize("raw", ["가나", "ftp://gana.example", "javascript:alert(1)", "https://a b.example", "https://u:p@gana.example"])
def test_normalize_site_rejects(raw):
    with pytest.raises(ValueError):
        normalize_site(raw)


# ------------------------------------------------------------------ 페이지 읽기


def _fetch(body: str, ctype: str = "text/html", **kw):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": ctype}, content=body.encode("utf-8"))
    return fetch_url(BLOG + "/", resolver=lambda h: ["93.184.216.34"], transport=httpx.MockTransport(handler), **kw)


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>블로그</title>
<item><title><![CDATA[첫 글 &amp; 이야기]]></title><link>/p1</link><pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>주소 없는 글</title></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title type="html">둘째 글</title>
<link rel="self" href="https://blog.gana.example/x.xml"/><link href="https://blog.gana.example/p2"/>
<updated>2026-12-01T00:00:00Z</updated><published>2026-11-01T00:00:00Z</published></entry></feed>"""


def test_feeds_only_when_browsing():
    assert "허용되지 않는 콘텐츠 유형" in _fetch(RSS, "text/xml").error
    e = _fetch(RSS, "text/xml", browse=True).entries
    assert [(x.url, x.title, x.published_at) for x in e] == [(BLOG + "/p1", "첫 글 & 이야기", date(2026, 12, 15))]
    a = parse_feed(ATOM, BLOG)
    assert [(x.url, x.published_at) for x in a] == [(BLOG + "/p2", date(2026, 11, 1))]


def test_feed_with_entities_is_refused():
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss><channel><item><title>&b;</title><link>/p</link></item></channel></rss>'
    r = _fetch(bomb, "application/xml", browse=True)
    assert r.error and r.entries == []
    assert _fetch("<rss><item>", "text/xml", browse=True).error


def test_links_include_menus_and_feed_address():
    html = ('<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head><body>'
            '<nav><a href="/company#top">회사 소개</a><a href="mailto:a@b.c">메일</a><a href="javascript:void(0)">x</a></nav><p>글</p></body></html>')
    r = _fetch(html.replace("<head>", '<head><meta name="description" content="우리는 장비를 만듭니다">'), browse=True)
    assert r.description == "우리는 장비를 만듭니다" and "우리는 장비를 만듭니다" in r.text
    assert [(x.url, x.label) for x in r.links] == [(BLOG + "/company", "회사 소개")] and r.feed_url == BLOG + "/feed.xml"
    assert _fetch(html).links == []


def test_big_page_keeps_article_after_huge_menu():
    menu = "<nav>" + '<a href="/m">메뉴 항목</a>' * 100_000  # 닫히지 않은 메뉴가 2MB를 넘는다
    html = f"<html><head><title>글 제목</title></head><body>{menu}<article><p>본문 문장이 여기 있습니다.</p></article></body></html>"
    assert "MB를 넘음" in _fetch(html).error
    r = _fetch(html, browse=True)
    assert r.error is None and r.title == "글 제목" and "본문 문장이 여기 있습니다." in r.text
    assert "MB를 넘음" in _fetch("가" * 2_000_000, browse=True).error


def test_provider_passes_links_and_entries():
    p = AnthropicProvider(Settings(anthropic_api_key="x"), client=object(),
                          fetcher=lambda u: _fetch(RSS, "text/xml", browse=True))
    got = p.fetch_page(BLOG + "/rss")
    assert got["entries"][0]["published_at"] == date(2026, 12, 15) and got["links"] == [] and got["feed_url"] is None


# ------------------------------------------------------------------ 웹


def test_bad_company_url_is_reported():
    c = TestClient(create_app(Settings(), provider_factory=lambda s: None))
    r = c.post("/api/analyze", json={"text": "주요 업무\n- 개발", "company_url": "주소 아님"})
    assert r.status_code == 400 and "홈페이지" in r.json()["error"]
    r = c.post("/api/analyze/upload", data={"text": "주요 업무\n- 개발", "company_url": "주소 아님"})
    assert r.status_code == 400
