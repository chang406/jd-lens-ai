from datetime import date

import httpx
import pytest

from jdlens.intake.fetch import MAX_BYTES, fetch_url, html_to_text

PUBLIC = "93.184.216.34"


def resolver_for(mapping=None, default=PUBLIC):
    mapping = mapping or {}

    def r(host: str) -> list[str]:
        return [mapping.get(host, default)]

    return r


def make(handler, mapping=None):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return client, resolver_for(mapping)


def run(url, handler, mapping=None):
    client, res = make(handler, mapping)
    return fetch_url(url, client=client, resolver=res)


HTML = """<html><head><title>Fallback</title>
<meta property="og:title" content="한빛 ML 엔지니어">
<meta property="article:published_time" content="2026-11-30T09:00:00+09:00">
<script type="application/ld+json">{"datePublished":"2020-01-01"}</script></head>
<body><header>HEAD</header><nav>NAV</nav>
<h2>주요업무</h2><ul><li>도구 개발</li><li>배포 자동화</li></ul>
<h2>자격요건</h2><p>Python 경험<br>Docker 경험</p>
<script>var x=1;</script><style>.a{}</style><form>FORM</form><aside>ASIDE</aside><footer>FOOT</footer>
</body></html>"""


def ok_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(404)
    return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=HTML.encode())


def test_html_to_text():
    text, title, pub = html_to_text(HTML)
    assert title == "한빛 ML 엔지니어"
    assert pub == date(2026, 11, 30)
    assert text.split("\n") == ["주요업무", "도구 개발", "배포 자동화", "자격요건", "Python 경험", "Docker 경험"]


def test_published_fallbacks():
    assert html_to_text('<script type="application/ld+json">{"@graph":[{"datePublished":"2025-03-04"}]}</script><p>x</p>')[2] == date(2025, 3, 4)
    assert html_to_text('<title>T</title><time datetime="2024-05-06">x</time><p>y</p>')[2:] == (date(2024, 5, 6),)
    assert html_to_text("<title>T</title><p>y</p>")[1:] == ("T", None)


def test_fetch_ok_feeds_parse_posting():
    from jdlens.intake.posting import parse_posting

    r = run("https://jobs.example.com/p/1", ok_handler)
    assert r.error is None
    assert r.final_url == "https://jobs.example.com/p/1"
    assert r.published_at == date(2026, 11, 30)
    p = parse_posting(r.text, source_url=r.url, title=r.title)
    assert [s.text for s in p.sentences if s.section == "duties"] == ["도구 개발", "배포 자동화"]
    assert [s.text for s in p.sentences if s.section == "required"] == ["Python 경험", "Docker 경험"]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/x", "http://10.1.2.3/x", "http://169.254.169.254/latest/meta-data",
    "http://[::1]/x", "http://192.168.0.1/", "http://172.16.5.5/", "http://0.0.0.0/", "http://224.0.0.1/",
    "http://[fe80::1]/", "http://[::ffff:127.0.0.1]/", "http://[fc00::1]/",
])
def test_ip_literals_blocked(url):
    called = []
    r = run(url, lambda req: called.append(req) or httpx.Response(200))
    assert r.error and "차단" in r.error
    assert called == []


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/a", "gopher://x", "javascript:alert(1)", "//example.com"])
def test_bad_schemes(url):
    r = run(url, lambda req: httpx.Response(200))
    assert r.error


def test_hostname_resolving_to_private_blocked():
    called = []
    client = httpx.Client(transport=httpx.MockTransport(lambda req: called.append(1) or httpx.Response(200)))
    r = fetch_url("https://evil.example.com/", client=client, resolver=resolver_for({"evil.example.com": "10.0.0.5"}))
    assert r.error and "차단" in r.error and not called


def test_resolver_failure_returns_error():
    def bad(host):
        raise OSError("nxdomain")

    r = fetch_url("https://nx.example.com/", client=httpx.Client(transport=httpx.MockTransport(ok_handler)), resolver=bad)
    assert r.error


def test_redirect_to_private_ip_blocked():
    seen = []

    def h(req):
        seen.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    r = run("https://jobs.example.com/a", h)
    assert r.error and "차단" in r.error
    assert not any("169.254" in u for u in seen)


def test_redirect_to_hostname_resolving_private_blocked():
    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(301, headers={"location": "https://internal.example.com/x"})

    r = run("https://jobs.example.com/a", h, {"internal.example.com": "127.0.0.1"})
    assert r.error and "차단" in r.error


def test_redirect_follow_ok_and_limit():
    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        return httpx.Response(200, headers={"content-type": "text/plain"}, content="본문입니다.".encode())

    r = run("https://jobs.example.com/a", h)
    assert r.error is None and r.final_url == "https://jobs.example.com/b" and r.text == "본문입니다."

    def loop(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": str(req.url) + "x"})

    r = run("https://jobs.example.com/a", loop)
    assert r.error and "리다이렉트" in r.error


def test_size_limit_stream():
    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"a" * (MAX_BYTES + 1))

    r = run("https://jobs.example.com/big", h)
    assert r.error and "2MB" in r.error

    def exact(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"a" * MAX_BYTES)

    assert run("https://jobs.example.com/ok", exact).error is None


@pytest.mark.parametrize("ctype", ["application/pdf", "image/png", "application/json", ""])
def test_content_type_rejected(ctype):
    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        headers = {"content-type": ctype} if ctype else {}
        return httpx.Response(200, headers=headers, content=b"x")

    r = run("https://jobs.example.com/f", h)
    assert r.error and "콘텐츠" in r.error


def test_robots_disallow():
    hits = []

    def h(req):
        hits.append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(200, content=b"User-agent: *\nDisallow: /private/\n")
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"hello world")

    r = run("https://jobs.example.com/private/1", h)
    assert r.error and "robots" in r.error
    assert hits == ["/robots.txt"]
    assert run("https://jobs.example.com/public/1", h).error is None


def test_robots_specific_agent_disallow():
    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, content=b"User-agent: JDLensBot\nDisallow: /\n")
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"x")

    assert "robots" in run("https://jobs.example.com/a", h).error


def test_robots_fetch_failure_allows():
    def h(req):
        if req.url.path == "/robots.txt":
            raise httpx.ConnectError("boom")
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"hello")

    assert run("https://jobs.example.com/a", h).error is None


def test_http_error_and_network_error_never_raise():
    r = run("https://jobs.example.com/a", lambda req: httpx.Response(404 if req.url.path != "/robots.txt" else 404))
    assert r.error and "404" in r.error

    def boom(req):
        raise httpx.ReadTimeout("slow")

    r = run("https://jobs.example.com/a", boom)
    assert r.error
