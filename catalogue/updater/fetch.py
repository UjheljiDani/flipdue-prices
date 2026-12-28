"""Fetching pages politely: one at a time, slowly, under our own name, robots.txt obeyed.

A site that says no (401, 403, 429, a bot check, or its robots.txt) is left alone for the rest
of the run. Nothing here tries to get around that. Failure reasons are our own words and never
carry an exception's text, which could hold the proxy address.
"""
import gzip
import http.client
import io
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass

ROBOT_NAME = "price-list-check"
USER_AGENT = ROBOT_NAME + "/1.0 (weekly check of public price pages)"
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
PAUSE = 3.0
TIMEOUT = 30.0
REFUSALS = (401, 403, 429, 451, 511)
CHALLENGE_HEADERS = (("cf-mitigated", "challenge"), ("x-amzn-waf-action", "challenge"),
                     ("x-amzn-waf-action", "captcha"))
CHALLENGE_MARKS = ("<title>just a moment", "_cf_chl_opt", "<title>attention required! | cloudflare",
                   "<title>access denied</title>", "<title>robot check</title>", "px-captcha",
                   "geo.captcha-delivery.com", "<title>pardon our interruption")


@dataclass(frozen=True)
class Page:
    url: str
    status: int | None
    text: str
    blocked: bool
    reason: str | None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # each hop is checked by us before it is asked for


class _Failure(Exception):
    pass


def _rule_pattern(path):
    end = path.endswith("$")
    path = path[:-1] if end else path
    return ".*".join(map(re.escape, path.split("*"))) + ("$" if end else "")


def robots_allows(text, path):
    """RFC 9309: our own group, else "*"; the longest matching rule wins, Allow wins a tie."""
    groups, agents, rules_started = {}, [], False
    for line in text.lstrip("\ufeff").splitlines():
        key, colon, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if not colon:
            continue
        if key == "user-agent":
            if rules_started:
                agents, rules_started = [], False
            agents.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif key in ("allow", "disallow"):
            rules_started = True
            if value:
                for agent in agents:
                    groups[agent].append((len(value), key == "allow", value))
    rules = groups.get(ROBOT_NAME, groups.get("*", []))
    matching = [(length, allow) for length, allow, rule in rules
                if re.match(_rule_pattern(urllib.parse.unquote(rule)), urllib.parse.unquote(path))]
    return max(matching)[1] if matching else True


class Fetcher:
    def __init__(self, pause=PAUSE, timeout=TIMEOUT):
        self.pause = pause
        self.timeout = timeout
        self._last = {}     # site -> when its last answer ended
        self._blocked = {}  # host -> why
        self._robots = {}   # (country, scheme, host) -> rules text, or a Page saying why not

    def proxy_for(self, country):
        raise NotImplementedError

    def get(self, url, country):
        for _ in range(MAX_REDIRECTS + 1):
            parts = urllib.parse.urlsplit(url)
            host = parts.netloc.lower()
            if host in self._blocked:
                return Page(url, None, "", True, self._blocked[host])
            rules = self._rules(parts, country)
            if isinstance(rules, Page):
                return Page(url, rules.status, "", rules.blocked, rules.reason)
            path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
            if not robots_allows(rules, path):
                return Page(url, None, "", True, "robots.txt forbids this page")
            page, target = self._request(url, country)
            if target is None:
                return page
            if parts.scheme == "https" and not target.startswith("https://"):
                return Page(url, page.status, "", False, "redirect away from https")
            url = target
        return Page(url, None, "", False, "too many redirects")

    def _rules(self, parts, country):
        key = (country, parts.scheme, parts.netloc.lower())
        if key in self._robots:
            return self._robots[key]
        url = "%s://%s/robots.txt" % (parts.scheme, parts.netloc)
        for _ in range(MAX_REDIRECTS + 1):
            page, target = self._request(url, country)
            if target is None or not target.startswith((parts.scheme + "://", "https://")):
                break
            url = target
        if page.status == 200 and not page.reason:
            rules = page.text
        elif page.blocked:
            rules = Page(url, page.status, "", True, "robots.txt refused: " + page.reason)
        elif page.status is not None and 400 <= page.status < 500:
            rules = ""  # there is none
        else:
            rules = Page(url, page.status, "", False,
                         "robots.txt could not be read: " + (page.reason or "no answer"))
        self._robots[key] = rules
        return rules

    def _request(self, url, country):
        """One request. Returns (page, None), or (page, address) for a redirect."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return Page(url, None, "", False, "not a web address"), None
        host = parts.netloc.lower()
        site = ".".join(parts.hostname.split(".")[-2:])
        if site in self._last:
            time.sleep(max(0.0, self._last[site] + self.pause - time.monotonic()))
        try:
            status, headers, body = self._open(url, country)
        except _Failure as failure:
            return Page(url, None, "", False, str(failure)), None
        finally:
            self._last[site] = time.monotonic()
        return self._judge(url, host, status, headers, body)

    def _judge(self, url, host, status, headers, body):
        if status in (301, 302, 303, 307, 308) and headers.get("Location"):
            target = urllib.parse.urljoin(url, headers["Location"])
            target = urllib.parse.quote(target, safe=":/?#[]@!$&'()*+,;=%-._~")
            return Page(url, status, "", False, None), target
        text = None if body is None else _decode(body, headers)
        refusal = None
        if status in REFUSALS:
            refusal = "the site answered %d" % status
        elif any(mark in headers.get(name, "").lower() for name, mark in CHALLENGE_HEADERS) or (
                text is not None and any(mark in text[:20000].lower() for mark in CHALLENGE_MARKS)):
            refusal = "bot check"
        if refusal:
            self._blocked[host] = refusal
            return Page(url, status, "", True, refusal), None
        if status != 200:
            return Page(url, status, "", False, "the site answered %d" % status), None
        if text is None:
            return Page(url, status, "", False, "page over 5 MB"), None
        return Page(url, status, text, False, None), None

    def _open(self, url, country):
        """(status, headers, body); body is None if it is over MAX_BYTES."""
        proxy = self.proxy_for(country)
        handlers = [_NoRedirect()]
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        request = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
            "Accept-Language": "%s,en;q=0.8" % ("hu-HU,hu;q=0.9" if country == "HU" else "en"),
        })
        deadline = time.monotonic() + 3 * self.timeout
        try:
            try:
                answer = urllib.request.build_opener(*handlers).open(request, timeout=self.timeout)
            except urllib.error.HTTPError as error:
                answer = error
            with answer:
                body = bytearray()
                while len(body) <= MAX_BYTES:
                    if time.monotonic() > deadline:
                        raise _Failure("timed out")
                    chunk = answer.read1(65536)
                    if not chunk:
                        break
                    body += chunk
                return answer.status, answer.headers, _unpack(bytes(body), answer.headers)
        except TimeoutError:
            raise _Failure("timed out") from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise _Failure("timed out") from None
            raise _Failure("could not connect through the proxy" if proxy
                           else "could not connect") from None
        except (OSError, http.client.HTTPException, ValueError, zlib.error, EOFError):
            raise _Failure("the connection failed") from None


def _unpack(body, headers):
    if len(body) > MAX_BYTES:
        return None
    if headers.get("Content-Encoding", "").lower() in ("gzip", "x-gzip"):
        with gzip.GzipFile(fileobj=io.BytesIO(body)) as packed:
            body = packed.read(MAX_BYTES + 1)
    return None if len(body) > MAX_BYTES else body


def _decode(body, headers):
    named = headers.get_content_charset()
    if not named:
        meta = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
        named = meta.group(1).decode() if meta else "utf-8"
    try:
        return body.decode(named, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


class DirectFetcher(Fetcher):
    """Straight from this machine (through the environment's own proxy settings, if any)."""

    def proxy_for(self, country):
        return None


class ProxyFetcher(Fetcher):
    """Through a connection in the country, from PRICE_PROXY_URL ({country} is replaced)."""

    def __init__(self, pause=PAUSE, timeout=TIMEOUT):
        super().__init__(pause, timeout)
        self._address = os.environ.get("PRICE_PROXY_URL", "")
        if not self._address:
            raise ValueError("PRICE_PROXY_URL is not set")

    def proxy_for(self, country):
        return self._address.replace("{country}", country)

    def __repr__(self):
        return "ProxyFetcher()"  # never the address
