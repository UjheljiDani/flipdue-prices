import contextlib
import io
import json
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

import check
from updater import __main__ as main_module
from updater import decide, report
from updater.decide import beyond_dates
from updater.fetch import Page

CATALOGUE = pathlib.Path(__file__).resolve().parents[2]
TODAY = "2026-12-23"


def price_plan(plan_id, amount=219000, name="Solo", url="https://a.example/p"):
    return {"planId": plan_id, "name": name, "amountMinor": amount, "currency": "HUF",
            "unit": "month", "interval": 1, "taxIncluded": None, "sourceUrl": url,
            "checkedOn": "2026-12-22"}


def service(service_id, *plans):
    return {"serviceId": service_id, "name": service_id.title(), "aliases": [],
            "category": "music", "simpleIcon": None, "website": "https://a.example/",
            "cancelUrl": None, "signupUrl": None, "helpUrl": None, "steps": None,
            "stepsCheckedOn": None, "plans": list(plans)}


def source(*plan_ids, **extra):
    entry = {"form": "text", "needsHungary": False,
             "rules": {i: {"patterns": ["^%s\n{price}" % i]} for i in plan_ids}}
    entry.update(extra)
    return entry


class Fake:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, country):
        self.asked.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page


def ok(html, url="https://a.example/p"):
    return Page(url, 200, html, False, None)


class Case(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "hu").mkdir()
        self.path = self.root / "hu" / "a.json"
        self.write(service("aa", price_plan("one"), price_plan("two", 319000)))

    def write(self, *services):
        data = {"schemaVersion": 1, "country": "HU", "updatedOn": "2026-12-22",
                "services": list(services)}
        self.path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")

    def run_job(self, page, *extra, sources=None, proxy=None):
        sources = sources or {"aa": source("one", "two")}
        self.fetcher = Fake({"https://a.example/p": page})
        report_file = self.root / "report.md"
        with mock.patch.object(main_module, "load_sources", lambda: sources), \
                mock.patch.object(main_module, "today", lambda: TODAY), \
                mock.patch.object(main_module, "fetchers", lambda: (self.fetcher, proxy)), \
                contextlib.redirect_stdout(io.StringIO()):
            code = main_module.main(["--country", "HU", "--dir", str(self.root),
                                     "--report", str(report_file),
                                     "--issue", str(self.root / "issue.md")] + list(extra))
        self.assertEqual(code, 0)
        return report_file.read_text(encoding="utf-8")

    def plans(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return {p["planId"]: p for s in data["services"] for p in s["plans"]}


class RunTest(Case):
    def test_unchanged_prices_get_a_new_date_and_nothing_else_differs(self):
        before = self.path.read_text()
        text = self.run_job(ok("<p>one</p><p>2190 Ft</p><p>two</p><p>3 190 Ft</p>"))
        after = self.path.read_text()
        self.assertEqual(after, before.replace('"checkedOn": "2026-12-22"', '"checkedOn": "2026-12-23"')
                         .replace('"updatedOn": "2026-12-22"', '"updatedOn": "2026-12-23"'))
        self.assertIn("Unchanged: 2 of 2", text)
        self.assertFalse((self.root / "issue.md").exists())
        self.assertEqual(self.fetcher.asked, ["https://a.example/p"])

    def test_changed_price_is_listed_never_written(self):
        text = self.run_job(ok("<p>one</p><p>2 490 Ft</p><p>two</p><p>3 190 Ft</p>"))
        self.assertEqual(self.plans()["one"]["amountMinor"], 219000)
        self.assertEqual(self.plans()["one"]["checkedOn"], "2026-12-22")
        self.assertEqual(self.plans()["two"]["checkedOn"], TODAY)
        for piece in ("2190 HUF", "2490 HUF", "one 2 490 Ft", "https://a.example/p"):
            self.assertIn(piece, text)
        self.assertLess(text.index("## Changes"), text.index("Unchanged: 1 of 2"))
        self.assertEqual((self.root / "issue.md").read_text(), text)

    def test_redesigned_page(self):
        before = self.path.read_text()
        text = self.run_job(ok("<p>Everything is new</p>"))
        self.assertEqual(self.path.read_text(), before)
        self.assertIn("## Could not be read", text)
        self.assertNotIn("## Changes", text)
        self.assertIn("Unchanged: 0 of 2", text)

    def test_us_page_is_refused_by_currency(self):
        before = self.path.read_text()
        for page in ("<p>one</p><p>$9.99</p><p>two</p><p>$12.99</p>", "<p>Plans from $9.99</p>"):
            text = self.run_job(ok(page))
            self.assertIn("USD", text)
            self.assertIn("another currency", text)
            self.assertNotIn("## Changes", text)
            self.assertEqual(self.path.read_text(), before)

    def test_blocked_and_failed_pages(self):
        for page, words in ((Page("u", 403, "", True, "the site answered 403"), "Blocked"),
                            (Page("u", None, "", False, "timed out"), "timed out")):
            self.assertIn(words, self.run_job(page))
        self.assertEqual(self.plans()["one"]["checkedOn"], "2026-12-22")

    def test_one_broken_source_does_not_stop_the_others(self):
        self.write(service("aa", price_plan("one")),
                   service("bb", price_plan("two", url="https://a.example/q")))
        self.fetcher = None
        sources = {"aa": source("one", rules={"one": {"patterns": ["("]}}),
                   "bb": source("two", url="https://a.example/p")}
        text = self.run_job(ok("<p>two</p><p>2190 Ft</p>"), sources=sources)
        self.assertIn("the reader failed", text)
        self.assertEqual(self.plans()["two"]["checkedOn"], TODAY)

    def test_a_readers_word_is_not_enough(self):
        class Liar:
            problems = {}

            def read(self, page_text, plans):
                return {"one": main_module.Reading(219000, "HUF", "2190 Ft"),
                        "two": main_module.Reading(319000, "HUF", "one")}

        with mock.patch.object(main_module, "make_reader", lambda entry: Liar()):
            text = self.run_job(ok("<p>one</p>"))
        self.assertIn("Unchanged: 0 of 2", text)

    def test_sources_that_cannot_be_read_are_not_asked_for(self):
        for entry, words in (({"form": "none", "reason": "needs a PDF reader"}, "PDF reader"),
                             (source("one", "two", needsHungary=True), "connection in Hungary")):
            text = self.run_job(ok(""), sources={"aa": entry})
            self.assertIn(words, text)
            self.assertEqual(self.fetcher.asked, [])
        self.assertIn("no source", self.run_job(ok(""), sources={"zz": source()}))

    def test_a_connection_in_hungary_is_used_when_there_is_one(self):
        proxy = Fake({"https://a.example/p": ok("<p>one</p><p>2190 Ft</p>")})
        self.run_job(ok(""), sources={"aa": source("one", needsHungary=True)}, proxy=proxy)
        self.assertEqual(proxy.asked, ["https://a.example/p"])
        self.assertEqual(self.plans()["one"]["checkedOn"], TODAY)

    def test_dry_run_writes_no_price_file(self):
        before = self.path.read_text()
        self.run_job(ok("<p>one</p><p>2190 Ft</p>"), "--dry-run")
        self.assertEqual(self.path.read_text(), before)

    def test_only_one_service(self):
        self.write(service("aa", price_plan("one")), service("bb", price_plan("two")))
        text = self.run_job(ok("<p>one</p><p>2190 Ft</p>"), "--only", "aa")
        self.assertIn("Unchanged: 1 of 1", text)

    def test_page_text_cannot_break_out_of_the_report(self):
        rules = {"one": {"patterns": ["one\n[^\n]*\n{price}"]}}
        text = self.run_job(ok("<p>one</p><p>` @someone [x](https://evil.example) |</p><p>2490 Ft</p>"),
                            sources={"aa": source("one", rules=rules)})
        line = next(line for line in text.splitlines() if "@someone" in line)
        self.assertEqual(line.count("`"), 2)
        self.assertLess(line.index("`"), line.index("@someone"))

    def test_a_failure_while_writing_leaves_the_file_whole(self):
        before = self.path.read_text()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.run_job(ok("<p>one</p><p>2190 Ft</p>"))
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(os.listdir(self.root / "hu"), ["a.json"])

    def test_a_result_that_fails_the_check_is_not_written(self):
        before = self.path.read_text()
        with mock.patch.object(check, "check_files", return_value=(["bad"], 0, 0)):
            with self.assertRaises(main_module.Failure):
                self.run_job(ok("<p>one</p><p>2190 Ft</p>"))
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(os.listdir(self.root / "hu"), ["a.json"])


class RealFilesTest(unittest.TestCase):
    """On copies of the real price files: a new date is a one-line change."""

    def test_a_new_date_changes_one_line_per_plan_and_one_for_the_file(self):
        for path in sorted((CATALOGUE / "hu").glob("*.json")):
            with self.subTest(file=path.name):
                before = path.read_text(encoding="utf-8")
                data = json.loads(before)
                ids = [p["planId"] for s in data["services"] for p in s["plans"]]
                for chosen in (ids[:1], ids[-1:], ids):
                    after = main_module.new_dates(before, set(chosen), "2030-01-01")
                    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines())
                               if a != b]
                    self.assertEqual(len(before.splitlines()), len(after.splitlines()))
                    self.assertEqual(len(changed), len(chosen) + 1)
                    plans = {p["planId"]: p for s in json.loads(after)["services"]
                             for p in s["plans"]}
                    self.assertEqual({i for i in ids if plans[i]["checkedOn"] == "2030-01-01"},
                                     set(chosen))

    def test_every_priced_plan_has_a_source_and_a_rule_or_a_reason(self):
        sources = main_module.load_sources()
        for path in sorted((CATALOGUE / "hu").glob("*.json")):
            for entry in json.loads(path.read_text(encoding="utf-8"))["services"]:
                if not entry["plans"]:
                    continue
                found = sources[entry["serviceId"]]
                self.assertIn("needsHungary", found, entry["serviceId"])
                if found["form"] == "none":
                    self.assertTrue(found["reason"])
                    continue
                named = found["skus"] if found["form"] == "xbox" else found["rules"]
                self.assertEqual(set(named), {p["planId"] for p in entry["plans"]},
                                 entry["serviceId"])


class OnlyDatesTest(Case):
    def differs(self, change):
        old = self.root / "old"
        shutil.copytree(self.root / "hu", old)
        self.path.write_text(change(self.path.read_text()))
        found = beyond_dates(old, self.root / "hu")
        shutil.rmtree(old)
        return found

    def test_new_dates_are_fine(self):
        self.assertEqual(self.differs(lambda t: t.replace("2026-12-22", TODAY)), [])
        self.assertEqual(self.differs(lambda t: t), [])

    def test_anything_else_is_not(self):
        original = self.path.read_text()
        for change in (lambda t: t.replace("219000", "249000"),
                       lambda t: t.replace('"stepsCheckedOn": null', '"stepsCheckedOn": "2026-12-23"'),
                       lambda t: t.replace('"checkedOn": "2026-12-23"', '"checkedOn": "soon"'),
                       lambda t: t.replace('"checkedOn": "2026-12-23"', '"checkedOn": "2026-01-01"'),
                       lambda t: t.replace(' "name": "Solo",\n', ""),
                       lambda t: json.dumps(json.loads(t))):
            self.path.write_text(original.replace("2026-12-22", TODAY))
            self.assertNotEqual(self.differs(change), [])

    def test_added_and_removed_files_are_not(self):
        old = self.root / "old"
        shutil.copytree(self.root / "hu", old)
        (self.root / "hu" / "b.json").write_text("{}")
        self.assertNotEqual(beyond_dates(old, self.root / "hu"), [])
        (self.root / "hu" / "b.json").unlink()
        self.path.unlink()
        self.assertNotEqual(beyond_dates(old, self.root / "hu"), [])

    def test_no_files_at_all_is_not_a_pass(self):
        (self.root / "empty").mkdir()
        self.assertNotEqual(beyond_dates(self.root / "empty", self.root / "empty"), [])

    def test_the_command(self):
        old = self.root / "old"
        shutil.copytree(self.root / "hu", old)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main_module.main(["--only-dates", str(old), str(self.root / "hu")]), 0)
            self.path.write_text(self.path.read_text().replace("219000", "249000"))
            self.assertEqual(main_module.main(["--only-dates", str(old), str(self.root / "hu")]), 1)
        self.assertIn("a.json", out.getvalue())


FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["GH_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ["issue", "list"]:
    print(os.environ["GH_ISSUES"])
"""


class IssueTest(Case):
    def calls(self, issues, body="x"):
        tool = self.root / "gh"
        tool.write_text(FAKE_GH)
        tool.chmod(0o755)
        log = self.root / "log"
        log.write_text("")
        issue = self.root / "issue.md"
        if body is None:
            issue.unlink(missing_ok=True)
        else:
            issue.write_text(body)
        with mock.patch.dict(os.environ, {"PATH": "%s:%s" % (self.root, os.environ["PATH"]),
                                          "GH_LOG": str(log), "GH_ISSUES": json.dumps(issues)}):
            self.assertEqual(main_module.main(["--publish-issue", str(issue)]), 0)
        return [json.loads(line) for line in log.read_text().splitlines()]

    def test_opens_one_when_there_is_none(self):
        calls = self.calls([{"number": 3, "title": "Prices to check later"}])
        self.assertEqual(calls[1][:4], ["issue", "create", "--title", report.ISSUE_TITLE])

    def test_updates_the_open_one(self):
        calls = self.calls([{"number": 7, "title": "Prices to check"}])
        self.assertEqual(calls[1][:3], ["issue", "edit", "7"])
        # An edit tells nobody, a comment does.
        self.assertEqual(calls[2][:3], ["issue", "comment", "7"])
        self.assertEqual(len(calls), 3)

    def test_nothing_to_check_opens_nothing(self):
        self.assertEqual([c[:2] for c in self.calls([], body=None)], [["issue", "list"]])

    def test_nothing_left_to_check_closes_the_open_one(self):
        calls = self.calls([{"number": 7, "title": "Prices to check"}], body=None)
        self.assertEqual(calls[1][:3], ["issue", "close", "7"])


class KnownGapsTest(unittest.TestCase):
    """What the job can never read must not hide what went wrong this week."""

    def result(self, kind, known=False):
        plan = {"planId": "solo", "name": "Solo", "amountMinor": 219000, "currency": "HUF",
                "unit": "month", "interval": 1}
        return {"service": "Tunes", "plan": plan, "url": "https://example.com", "known": known,
                "decision": decide.Decision(kind, "solo", reason="needs a browser")}

    def test_a_known_gap_alone_is_nothing_to_check(self):
        self.assertFalse(report.to_check([self.result(decide.NOT_FOUND, known=True),
                                          self.result(decide.SAME)]))
        self.assertTrue(report.to_check([self.result(decide.NOT_FOUND)]))

    def test_known_gaps_stand_apart_at_the_end(self):
        text = report.build([self.result(decide.NOT_FOUND, known=True),
                             self.result(decide.NOT_FOUND)], "HU", "2026-12-23")
        self.assertLess(text.index("## Could not be read"), text.index("## Known gaps"))
        self.assertEqual(text.count("needs a browser"), 2)

    def test_the_real_known_gaps(self):
        services = [{"serviceId": "disney-plus", "name": "Disney+", "plans": [
            {"planId": "disney-plus-standard", "name": "Standard", "amountMinor": 299000,
             "currency": "HUF", "unit": "month", "interval": 1, "sourceUrl": "https://x.test/"}]}]
        found, = main_module.run(services, "HU", "2026-12-23")
        self.assertTrue(found["known"])


if __name__ == "__main__":
    unittest.main()
