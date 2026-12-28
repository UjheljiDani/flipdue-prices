import gzip
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from updater import fetch


class Site(BaseHTTPRequestHandler):
    """A small site. `routes` maps a path to (status, headers, body)."""

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("User-Agent"), time.monotonic()))
        if self.path == "/slow":
            time.sleep(1)
        status, headers, body = self.server.routes.get(self.path, (404, {}, b"nothing"))
        try:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the client gave up

    def log_message(self, *args):
        pass


def serve(routes):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    server.routes, server.seen = routes, []
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    return server


HTML = {"Content-Type": "text/html; charset=utf-8"}


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.server = serve({
            "/ok": (200, HTML, "Ár: 2 190 Ft".encode()),
            "/forbidden": (403, HTML, b"no"),
            "/unauthorised": (401, HTML, b"no"),
            "/slow-down": (429, HTML, b"no"),
            "/broken": (500, HTML, b"oops"),
            "/moved": (301, {"Location": "/ok"}, b""),
            "/moved-to-secret": (302, {"Location": "/private/page"}, b""),
            "/loop": (302, {"Location": "/loop"}, b""),
            "/slow": (200, HTML, b"late"),
            "/big": (200, HTML, b"x" * (fetch.MAX_BYTES + 1)),
            "/big-packed": (200, dict(HTML, **{"Content-Encoding": "gzip"}),
                            gzip.compress(b"x" * (fetch.MAX_BYTES + 1))),
            "/packed": (200, dict(HTML, **{"Content-Encoding": "gzip"}), gzip.compress(b"packed page")),
            "/challenge": (200, HTML, b"<html><title>Just a moment...</title></html>"),
            "/challenge-header": (503, {"cf-mitigated": "challenge"}, b"wait"),
            "/private/page": (200, HTML, b"secret"),
        })
        self.base = "http://127.0.0.1:%d" % self.server.server_port
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def robots(self, text, status=200):
        self.server.routes["/robots.txt"] = (status, {"Content-Type": "text/plain"}, text.encode())

    def get(self, path, fetcher=None, **options):
        options.setdefault("pause", 0)
        fetcher = fetcher or fetch.DirectFetcher(**options)
        return fetcher.get(self.base + path, "HU")

    def paths(self):
        return [path for path, _, _ in self.server.seen]

    def test_200(self):
        page = self.get("/ok")
        self.assertEqual((page.status, page.blocked, page.reason), (200, False, None))
        self.assertEqual(page.text, "Ár: 2 190 Ft")
        self.assertEqual(page.url, self.base + "/ok")

    def test_honest_user_agent_everywhere(self):
        self.get("/ok")
        for _, agent, _ in self.server.seen:
            self.assertEqual(agent, fetch.USER_AGENT)
        self.assertNotIn("Mozilla", fetch.USER_AGENT)

    def test_401_403_429_and_bot_checks_are_blocked(self):
        for path in ("/unauthorised", "/forbidden", "/slow-down", "/challenge", "/challenge-header"):
            page = self.get(path)
            self.assertTrue(page.blocked, path)
            self.assertEqual(page.text, "", path)
            self.assertTrue(page.reason, path)

    def test_a_blocked_site_is_not_asked_again(self):
        fetcher = fetch.DirectFetcher(pause=0)
        self.get("/forbidden", fetcher)
        before = len(self.server.seen)
        page = self.get("/ok", fetcher)
        self.assertTrue(page.blocked)
        self.assertEqual(len(self.server.seen), before)

    def test_server_error_is_a_failure_not_a_block(self):
        page = self.get("/broken")
        self.assertEqual((page.status, page.blocked, page.text), (500, False, ""))
        self.assertIn("500", page.reason)

    def test_redirect(self):
        page = self.get("/moved")
        self.assertEqual((page.status, page.text), (200, "Ár: 2 190 Ft"))
        self.assertEqual(page.url, self.base + "/ok")

    def test_redirect_into_a_forbidden_path(self):
        self.robots("User-agent: *\nDisallow: /private/")
        page = self.get("/moved-to-secret")
        self.assertTrue(page.blocked)
        self.assertNotIn("/private/page", self.paths())

    def test_redirect_loop(self):
        page = self.get("/loop")
        self.assertIn("redirect", page.reason)
        self.assertLess(len(self.paths()), 10)

    def test_timeout(self):
        page = self.get("/slow", timeout=0.2)
        self.assertEqual((page.status, page.blocked, page.text), (None, False, ""))
        self.assertIn("timed out", page.reason)

    def test_page_over_5_mb(self):
        for path in ("/big", "/big-packed"):
            page = self.get(path)
            self.assertEqual((page.blocked, page.text), (False, ""), path)
            self.assertIn("5 MB", page.reason, path)

    def test_packed_page(self):
        self.assertEqual(self.get("/packed").text, "packed page")

    def test_robots_forbids_the_path(self):
        self.robots("User-agent: *\nDisallow: /ok")
        page = self.get("/ok")
        self.assertTrue(page.blocked)
        self.assertIn("robots.txt", page.reason)
        self.assertEqual(self.paths(), ["/robots.txt"])

    def test_robots_that_cannot_be_read_stops_the_site(self):
        for status in (403, 500):
            self.robots("no", status)
            self.assertIn("robots.txt", self.get("/ok").reason)
            self.assertNotIn("/ok", self.paths())

    def test_robots_is_read_once_per_site(self):
        fetcher = fetch.DirectFetcher(pause=0)
        self.get("/ok", fetcher)
        self.get("/moved", fetcher)
        self.assertEqual(self.paths().count("/robots.txt"), 1)

    def test_pause_between_requests_to_one_site(self):
        self.get("/ok", pause=0.3)
        times = [at for _, _, at in self.server.seen]
        self.assertGreaterEqual(times[1] - times[0], 0.29)

    def test_the_usual_pause_is_three_seconds_or_more(self):
        self.assertGreaterEqual(fetch.DirectFetcher().pause, 3)

    def test_proxy_address_takes_the_country_and_never_shows(self):
        address = "http://user-{country}:s3cret@127.0.0.1:1"
        with mock.patch.dict(os.environ, {"PRICE_PROXY_URL": address, "no_proxy": "", "NO_PROXY": ""}):
            fetcher = fetch.ProxyFetcher(pause=0, timeout=2)
            self.assertEqual(fetcher.proxy_for("HU"), "http://user-HU:s3cret@127.0.0.1:1")
            page = fetcher.get("http://prices.example/page", "HU")
        self.assertNotIn("s3cret", repr(page))
        self.assertEqual(page.text, "")

    def test_proxy_is_used(self):
        proxy = "http://127.0.0.1:%d" % self.server.server_port
        self.server.routes["http://prices.example/page"] = (200, HTML, b"through the proxy")
        with mock.patch.dict(os.environ, {"PRICE_PROXY_URL": proxy, "no_proxy": "", "NO_PROXY": ""}):
            page = fetch.ProxyFetcher(pause=0).get("http://prices.example/page", "HU")
        self.assertEqual(page.text, "through the proxy")

    def test_proxy_needs_an_address(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                fetch.ProxyFetcher()


class RobotsRulesTest(unittest.TestCase):
    def allowed(self, text, path):
        return fetch.robots_allows(text, path)

    def test_stars_and_end_marks(self):
        rules = "User-agent: *\nDisallow: /*/private\nDisallow: /*.pdf$"
        self.assertFalse(self.allowed(rules, "/hu/private/x"))
        self.assertFalse(self.allowed(rules, "/files/terms.pdf"))
        self.assertTrue(self.allowed(rules, "/files/terms.pdf?x=1"))

    def test_longest_rule_wins_and_allow_wins_a_tie(self):
        rules = "User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /c\nAllow: /c"
        self.assertFalse(self.allowed(rules, "/a/x"))
        self.assertTrue(self.allowed(rules, "/a/b/x"))
        self.assertTrue(self.allowed(rules, "/c"))

    def test_our_own_group_beats_the_star_group(self):
        name = fetch.ROBOT_NAME
        rules = "User-agent: *\nDisallow:\n\nUser-agent: %s\nDisallow: /" % name
        self.assertFalse(self.allowed(rules, "/x"))
        self.assertTrue(self.allowed("User-agent: Googlebot\nDisallow: /", "/x"))

    def test_shared_group_and_comments(self):
        rules = "User-agent: a\nUser-agent: *  # all\nDisallow: /x # not this\n"
        self.assertFalse(self.allowed(rules, "/x/y"))
        self.assertTrue(self.allowed(rules, "/y"))


if __name__ == "__main__":
    unittest.main()
