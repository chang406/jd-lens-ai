"""회사 알아보기 (F7, A51): 공식 사이트와 회사 블로그를 찾아 읽고, 지원자에게 필요한 사실만 정리한다.

순서: 홈페이지(적어 준 주소 → 공고에 적힌 주소 → 검색) → 홈의 링크로 회사 소개·블로그 찾기 → 블로그 새 글 목록
     → 신호와 관련된 글 고르기 → 요약(사이트와 블로그를 따로, 동시에) → 근거 검사(V2).
앞의 찾기(find_company)는 AI가 신호를 정리하는 동안 먼저 돌 수 있다 (A53).
찾은 페이지는 같은 회사면 하루 동안 다시 쓴다. 글 고르기와 요약은 공고마다 새로 한다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import Field

from jdlens.ai.enrich import (
    BUDGET_NOTICE, MIN_QUOTE_CHARS, STEP_LABELS, Enriched, _call, _dedupe, _Draft, _Fallback, _signals_block,
)
from jdlens.ai.news import DayCache, squash
from jdlens.ai.provider import BudgetExceeded, LLMProvider, WebTools, _to_date
from jdlens.ai.site import (
    BLOG_HOSTS, PostCandidate, blog_home, home_candidates, host_of, is_blog, is_careers,
    is_careers_host, is_index, mentions, official_results, on_hosts, post_candidates, recent_enough, site_key, site_root,
    sort_links,
)
from jdlens.models import CompanyNote, CompanyPost, CompanyProfile, Signal, Violation
from jdlens.verify import P_COMPANY, P_POST, new_numbers, normalize_ws

MAX_SITE_PAGES = 3  # 홈 말고 더 여는 회사 페이지
MAX_POSTS = 3
MAX_NOTES_PER_KIND = 2
MIN_POST_CHARS = 200  # 이보다 짧으면 본문을 못 읽은 것으로 본다
SITE_CHARS_FOR_LLM = 3000
POST_CHARS_FOR_LLM = 3500

NO_COMPANY_PAGE = "{step}: 회사 공식 사이트를 찾지 못했어요. 옵션의 '회사 홈페이지'에 주소를 적고 다시 분석하면 읽어 볼게요."
BAD_SITE = "{step}: 적어 주신 홈페이지를 열지 못해 직접 찾아봤어요."


class CompanyPickDraft(_Draft):
    site: str | None = None
    blog: str | None = None


class CompanyPostsDraft(_Draft):
    numbers: list[int] = Field(default_factory=list)


class CompanyNoteDraft(_Draft):
    kind: Literal["business", "culture", "team"]
    url: str
    summary: str = Field(min_length=1, max_length=300)
    quote: str = Field(description="페이지 본문 원문 인용 (V2가 대조)")


class CompanyPostDraft(_Draft):
    url: str
    summary: str = Field(min_length=1, max_length=400)
    problem: str = Field(default="", max_length=300)
    solution: str = Field(default="", max_length=400)
    result: str = Field(default="", max_length=300)
    quote: str = Field(description="글 본문 원문 인용 (V2가 대조)")
    signal_ids: list[str] = Field(default_factory=list)
    guess: str = Field(default="", max_length=300)
    question: str = Field(default="", max_length=200)


class CompanyNotesDraft(_Draft):
    notes: list[CompanyNoteDraft] = Field(default_factory=list)


class CompanyStoriesDraft(_Draft):
    posts: list[CompanyPostDraft] = Field(default_factory=list)


@dataclass
class CompanySources:
    """회사별로 찾은 공개 자료. 공고·신호는 담지 않는다 (하루 동안 다른 공고에도 쓴다)."""

    site_url: str | None = None
    blog_url: str | None = None
    careers_url: str | None = None
    pages: dict[str, dict] = field(default_factory=dict)  # 회사 사이트에서 연 페이지
    posts: list[PostCandidate] = field(default_factory=list)  # 블로그 글 후보 (아직 열지 않음)
    feed: set[str] = field(default_factory=set)  # 새 글 목록에서 온 글 (제목이 정확하다)

    def __bool__(self) -> bool:
        return bool(self.pages or self.posts or self.blog_url)


class CompanyCache(DayCache[CompanySources]):
    """회사 알아보기에서 찾은 사이트와 글 목록 (A51)."""


def _open(web: WebTools, url: str) -> dict:
    try:
        return web.fetch_page(url) or {}
    except Exception:  # noqa: BLE001 — 못 연 페이지는 없는 것으로 본다
        return {}


def _open_all(web: WebTools, urls: Sequence[str]) -> dict[str, dict]:
    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        return dict(zip(urls, pool.map(lambda u: _open(web, u), urls)))


def _url_of(page: Mapping[str, Any], url: str) -> str:
    return str(page.get("final_url") or url)


class _Finder:
    """사이트와 블로그 찾기. 검색은 최대 2번만 한다 (공식 사이트 1번, 기술 블로그 1번)."""

    def __init__(self, provider: LLMProvider, web: WebTools, company: str, sig_text: str) -> None:
        self.provider, self.web, self.company, self.sig_text = provider, web, company, sig_text
        self.picked_blog: str | None = None
        self.user_url_failed = False
        self.careers: str | None = None  # 검색에서 고른 채용 페이지
        self.titles: dict[str, str] = {}  # 검색 결과의 제목
        self.names = [company]  # 블로그를 확인할 때 쓰는 이름. 사이트를 찾으면 도메인 이름(영문)도 넣는다

    def about_us(self, page: Mapping[str, Any]) -> bool:
        title, text = str(page.get("title") or ""), str(page.get("text") or "")
        return any(mentions(n, title, text) for n in self.names)

    def _via_careers(self, url: str) -> tuple[str, dict] | None:
        """채용 페이지(careers.회사.com)에 회사 이름이 나오면 대표 주소를 공식 사이트로 본다.
        대표 사이트가 영문뿐이라 한글 회사 이름이 없는 곳이 있다."""
        root = f"https://{site_key(url)}/"
        got = _open_all(self.web, [url, root])
        if squash(self.company) not in squash(str(got[url].get("text") or "")) or not got[root].get("text"):
            return None
        self.careers = url
        self.names.append(site_key(url).split(".")[0])
        return _url_of(got[root], root), got[root]

    def _search(self, query: str) -> CompanyPickDraft:
        try:
            found = self.web.web_search(query)
        except BudgetExceeded:
            raise _Fallback(BUDGET_NOTICE.format(step=STEP_LABELS["company"])) from None
        except Exception:  # noqa: BLE001 — 검색 실패는 못 찾은 것으로 본다
            return CompanyPickDraft()
        results = official_results(found)
        self.titles.update({u: str(r.get("title") or "") for u, r in results.items()})
        if not results:
            return CompanyPickDraft()
        listing = "\n".join(f"- {u} | {r.get('title', '')}" for u, r in results.items())
        pick = _call(self.provider, "company_pick", "company",
                     f"## 회사\n{self.company}\n\n## 공고 신호\n{self.sig_text}\n\n## 검색 결과\n{listing}",
                     CompanyPickDraft, max_tokens=300)
        return CompanyPickDraft(site=pick.site if pick.site in results else None,
                                blog=pick.blog if pick.blog in results else None)

    def home(self, user_url: str | None, posting_urls: Sequence[str]) -> tuple[str, dict] | None:
        if user_url:
            page = _open(self.web, user_url)
            if page.get("text"):  # 사용자가 고른 주소라 회사 이름이 없어도 믿는다
                return _url_of(page, user_url), page
            self.user_url_failed = True
        for url in posting_urls:
            page = _open(self.web, url)
            if page.get("text") and self.about_us(page):
                return _url_of(page, url), page
        pick = self._search(f"{self.company} 공식 홈페이지")
        self.picked_blog = pick.blog
        if pick.site and not on_hosts(pick.site, BLOG_HOSTS):
            if is_careers(pick.site):
                self.careers = pick.site
            for url in home_candidates(pick.site):
                page = _open(self.web, url)
                if page.get("text") and self.about_us(page):
                    return _url_of(page, url), page
        for url in [u for u in self.titles if is_careers_host(u)][:2]:
            found = self._via_careers(url)
            if found:
                return found
        return None

    def linked_blog(self, url: str | None) -> tuple[str, dict] | None:
        page = _open(self.web, url) if url else {}
        return (_url_of(page, str(url)), page) if page.get("text") else None

    def found_blog(self) -> tuple[str, dict] | None:
        """검색에서 고른 블로그. 공식 사이트가 가리킨 것이 아니라서 회사 이름이 나오는 것만 쓴다."""
        picked = self.picked_blog = self.picked_blog or self._search(f"{self.company} 기술 블로그").blog
        if not picked:
            return None
        # 글 하나를 골랐으면 블로그 첫 화면부터 본다. 여럿이 함께 쓰는 서비스(medium.com/회사)는 고른 주소 그대로 본다
        for url in _dedupe([site_root(picked), blog_home(picked), picked]):
            page = _open(self.web, url)
            if page.get("text") and self.about_us(page):
                return _url_of(page, url), page
        return None


def _read_site(finder: _Finder, out: CompanySources, url: str, page: dict) -> tuple[str | None, str | None]:
    """홈과 회사 소개·채용 페이지를 out에 담는다. (사이트가 가리키는 기술 블로그, 홍보·고객용일 수 있는 블로그)."""
    out.site_url = url
    out.pages[url] = page
    links = sort_links(url, page.get("links") or [])
    tech, other = (links.blog, None) if links.blog_is_tech else (None, links.blog)
    careers = [finder.careers] if finder.careers else links.careers
    out.careers_url = careers[0] if careers else None
    extra = _dedupe([*careers[:1], *links.about[:2], *links.tech[:1]])  # 채용 페이지에 팀과 일하는 방식이 가장 많다
    for u, p in _open_all(finder.web, [u for u in extra if u != url][:MAX_SITE_PAGES]).items():
        if p.get("text"):
            out.pages[u] = p
            more = sort_links(url, p.get("links") or [])  # 채용·회사 소개에만 기술 블로그를 걸어 둔 회사
            if more.blog_is_tech:
                tech = tech or more.blog
            else:
                other = other or more.blog
    return tech, other


def _gather(finder: _Finder, today: date, user_url: str | None, posting_urls: Sequence[str]) -> CompanySources:
    out = CompanySources()
    tech = other = None
    home = finder.home(user_url, posting_urls)
    if home is not None and is_blog(home[0]):
        tech, home = home[0], None  # 홈페이지 대신 블로그 주소를 적어 준 경우
    elif home is not None:
        tech, other = _read_site(finder, out, *home)
    try:
        blog = finder.linked_blog(tech) or finder.found_blog() or finder.linked_blog(other)
    except _Fallback:
        if not out.pages:
            raise
        blog = finder.linked_blog(other)  # 검색을 못 해도 사이트에서 찾은 것으로 마친다
    if blog is not None:
        out.blog_url, page = blog
        feed = _open(finder.web, page["feed_url"]) if page.get("feed_url") else {}
        out.feed = {str(e.get("url")) for e in feed.get("entries") or []}
        out.posts = post_candidates(out.blog_url, feed.get("entries") or [], page.get("links") or [], today)
        post = finder.picked_blog
        if post and host_of(post) == host_of(out.blog_url) and finder.titles.get(post) \
                and not is_index(post) and all(p.url != post for p in out.posts):
            out.posts.append(PostCandidate(post, finder.titles[post][:200]))  # 새 글 목록에 없는, 검색이 찾은 글
        if home is None and not on_hosts(out.blog_url, BLOG_HOSTS):  # 블로그 주소(blog.회사.com)로 공식 사이트를 찾는다
            root = f"https://{site_key(out.blog_url)}/"
            page = _open(finder.web, root)
            if page.get("text") and finder.about_us(page) and _url_of(page, root) != out.blog_url:
                _read_site(finder, out, _url_of(page, root), page)
    return out


def _pick_posts(provider: LLMProvider, posts: list[PostCandidate], signals: Sequence[Signal], sig_text: str) -> list[PostCandidate]:
    """신호와 관련된 글 최대 3개. 고를 것이 3개 이하이거나 신호가 없으면 새 글부터 쓴다."""
    if len(posts) <= MAX_POSTS or not signals:
        return posts[:MAX_POSTS]
    listing = "\n".join(f"{i}. {p.published_at or '날짜 모름'} | {p.title}" for i, p in enumerate(posts, 1))
    pick = _call(provider, "company_posts", "company", f"## 공고 신호\n{sig_text}\n\n## 글 목록\n{listing}",
                 CompanyPostsDraft, max_tokens=200)
    return [posts[n - 1] for n in _dedupe(pick.numbers) if 1 <= n <= len(posts)][:MAX_POSTS]


def find_company(
    provider: LLMProvider, web: WebTools, company: str, signals: Sequence[Signal], today: date, *,
    site_url: str | None = None, posting_urls: Sequence[str] = (), cache: CompanyCache | None = None,
) -> tuple[CompanySources, list[str]]:
    """회사 사이트와 블로그 글 목록 찾기. (찾은 것, 안내)를 돌려주고, 비용 상한 등으로 막히면 _Fallback.
    신호는 검색 결과에서 블로그를 고르는 데만 쓴다."""
    key = f"{company} {site_url or ''}"  # 적어 준 주소가 다르면 따로 기억한다 (남의 입력이 섞이지 않게)
    src = cache.get(key, today) if cache is not None else None
    if src:
        reuse = getattr(web, "reuse", None)
        if reuse is not None:
            reuse(src.pages)
        return src, []
    finder = _Finder(provider, web, company, _signals_block(signals) or "(없음)")
    src = _gather(finder, today, site_url, posting_urls)
    if finder.user_url_failed:  # 적어 준 주소를 잠깐 못 연 결과는 기억하지 않는다
        return src, [BAD_SITE.format(step=STEP_LABELS["company"])]
    if cache is not None:
        cache.put(key, today, src)
    return src, []


def _read_posts(provider: LLMProvider, web: WebTools, src: CompanySources, signals: Sequence[Signal],
                sig_text: str, today: date) -> dict[str, dict]:
    """신호와 관련된 글을 골라 연다. 본문을 못 읽었거나 오래된 글은 뺀다."""
    chosen = {p.url: p for p in _pick_posts(provider, src.posts, signals, sig_text)}
    opened = {}
    for url, p in _open_all(web, list(chosen)).items():
        when = chosen[url].published_at or _to_date(p.get("published_at"))
        if len(str(p.get("text") or "")) >= MIN_POST_CHARS and recent_enough(when, today):
            title = chosen[url].title
            if url not in src.feed and p.get("title"):  # 첫 화면의 링크 글자에는 소개 문구가 섞여 있다
                title = str(p["title"])[:200]
            opened[url] = {**p, "published_at": when, "title": title}
    return opened


def ai_company(
    provider: LLMProvider,
    web: WebTools | None,
    company: str,
    signals: Sequence[Signal],
    today: date,
    *,
    site_url: str | None = None,
    posting_urls: Sequence[str] = (),
    role: str | None = None,
    cache: CompanyCache | None = None,
    found: Callable[[], tuple[CompanySources, list[str]]] | None = None,
) -> Enriched[CompanyProfile | None]:
    """AI 전용 단계. 요약을 못 쓰면 찾은 링크만이라도 돌려준다.

    found: 먼저 시작해 둔 find_company의 결과를 기다려 돌려준다 (A53). 없으면 여기서 찾는다."""
    label = STEP_LABELS["company"]
    if web is None:
        return Enriched(None, notices=[f"{label}: 웹 도구 없음으로 건너뛰었습니다."])
    sig_text = _signals_block(signals) or "(없음)"
    try:
        src, notices = found() if found is not None else find_company(
            provider, web, company, signals, today, site_url=site_url, posting_urls=posting_urls, cache=cache)
    except _Fallback as f:
        return Enriched(None, notices=[f.notice])
    if not src:
        return Enriched(CompanyProfile(), notices=[*notices, NO_COMPANY_PAGE.format(step=label)])  # 카드에도 못 찾았다고 보인다

    profile = CompanyProfile(site_url=src.site_url, blog_url=src.blog_url, careers_url=src.careers_url)
    head = f"## 회사\n{company}\n\n## 지원 직무\n{(role or '모름')[:200]}\n\n## 공고 신호\n{sig_text}\n\n"

    def site_notes() -> list[CompanyNoteDraft]:
        if not src.pages:
            return []
        block = "\n\n".join(f"### URL: {u}\n{normalize_ws(p['text'])[:SITE_CHARS_FOR_LLM]}" for u, p in src.pages.items())
        try:
            return _call(provider, "company_notes", "company", f"{head}## 회사 사이트 페이지\n{block}",
                         CompanyNotesDraft, max_tokens=1500).notes
        finally:
            release = getattr(getattr(provider, "meter", None), "release", None)
            if release is not None:
                release()  # 따로 만든 스레드에서 돈다: 실패한 호출의 예약이 남지 않게 (A46)

    notes: list[CompanyNoteDraft] = []
    posts: list[CompanyPostDraft] = []
    opened: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=1) as pool:  # 사이트 요약은 블로그 글을 고르고 여는 것을 기다리지 않는다
        notes_job = pool.submit(site_notes)
        try:
            opened = _read_posts(provider, web, src, signals, sig_text, today)
            if opened:
                block = "\n\n".join(f"### URL: {u}\n제목: {p['title']}\n{normalize_ws(p['text'])[:POST_CHARS_FOR_LLM]}"
                                    for u, p in opened.items())
                posts = _call(provider, "company_stories", "company", f"{head}## 블로그 글\n{block}",
                              CompanyStoriesDraft, max_tokens=3000).posts
        except _Fallback as f:
            notices = [*notices, f.notice]
        try:
            notes = notes_job.result()
        except _Fallback as f:
            notices = _dedupe([*notices, f.notice])
    res = _check(notes, posts, profile, src.pages, opened, signals, today)
    res.notices = notices
    return res


def _quote_problem(url: str, quote: str, summary: str, pages: Mapping[str, Mapping[str, Any]]) -> str | None:
    page = pages.get(url)
    if page is None:
        return "이번 분석에서 읽은 페이지가 아님"
    text = normalize_ws(str(page.get("text") or ""))
    if len(quote) < MIN_QUOTE_CHARS:
        return f"인용이 {MIN_QUOTE_CHARS}자 미만"
    if quote not in text:
        return "인용이 페이지 본문에 없음"
    bad = new_numbers(summary, text)
    return f"요약의 숫자가 페이지에 없음: {', '.join(bad)}" if bad else None


def _check(
    note_drafts: Sequence[CompanyNoteDraft], post_drafts: Sequence[CompanyPostDraft], profile: CompanyProfile, pages: Mapping[str, dict], opened: Mapping[str, dict],
    signals: Sequence[Signal], today: date,
) -> Enriched[CompanyProfile | None]:
    violations: list[Violation] = []
    notes: list[CompanyNote] = []
    per_kind: dict[str, int] = {}
    for i, n in enumerate(note_drafts, 1):
        quote = normalize_ws(n.quote)
        problem = _quote_problem(n.url, quote, n.summary, pages)
        if problem:
            violations.append(Violation(rule="V2", item_id=f"{P_COMPANY}AI{i}", reason=problem))
            continue
        if per_kind.get(n.kind, 0) >= MAX_NOTES_PER_KIND:
            continue
        per_kind[n.kind] = per_kind.get(n.kind, 0) + 1
        notes.append(CompanyNote(note_id=f"C{len(notes) + 1}", kind=n.kind, summary=n.summary.strip(), url=n.url,
                                 quote=quote, checked_on=today))
    about = normalize_ws(str((pages.get(profile.site_url or "") or {}).get("description") or ""))
    if not per_kind.get("business") and len(about) >= MIN_QUOTE_CHARS:
        # 하는 일은 카드의 첫 문장이라 비워 두지 않는다: 회사가 첫 화면에 스스로 적은 소개를 그대로 쓴다
        notes.insert(0, CompanyNote(note_id="C0", kind="business", summary=about, url=str(profile.site_url), quote=about,
                                    checked_on=today))
    posts: list[CompanyPost] = []
    known = {s.signal_id for s in signals}
    for i, d in enumerate(post_drafts, 1):
        quote = normalize_ws(d.quote)
        problem = _quote_problem(d.url, quote, " ".join((d.summary, d.problem, d.solution, d.result)), opened)
        if problem:
            violations.append(Violation(rule="V2", item_id=f"{P_POST}AI{i}", reason=problem))
            continue
        if len(posts) >= MAX_POSTS or any(p.url == d.url for p in posts):
            continue
        ids = [s for s in _dedupe(d.signal_ids) if s in known]
        story = d.problem.strip() and d.solution.strip()  # 둘 다 있어야 문제 → 해결로 보인다
        posts.append(CompanyPost(
            post_id=f"B{len(posts) + 1}", title=opened[d.url]["title"], url=d.url, summary=d.summary.strip(), quote=quote,
            problem=d.problem.strip() if story else "", solution=d.solution.strip() if story else "",
            result=d.result.strip() if story else "", published_at=opened[d.url]["published_at"], checked_on=today, signal_ids=ids,
            guess=d.guess.strip() if ids else "", question=d.question.strip()))
    out = profile.model_copy(update={"notes": notes, "posts": posts})
    return Enriched(out, used_ai=bool(notes or posts), violations=violations)


__all__ = ["CompanyCache", "CompanySources", "ai_company", "find_company", "CompanyNotesDraft", "CompanyStoriesDraft",
           "CompanyPickDraft", "CompanyPostsDraft"]
