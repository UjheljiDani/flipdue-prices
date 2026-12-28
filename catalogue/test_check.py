"""Tests for check.py. Run: python3 -I catalogue/test_check.py"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check.py")


def plan(**changes):
    p = {"planId": "spotify-individual", "name": "Individual", "amountMinor": 219000,
         "currency": "HUF", "unit": "month", "interval": 1, "taxIncluded": True,
         "sourceUrl": "https://www.spotify.com/hu/premium/", "checkedOn": "2026-12-22"}
    p.update(changes)
    return p


def service(**changes):
    s = {"serviceId": "spotify", "name": "Spotify", "aliases": ["Spotify Premium"],
         "category": "music", "simpleIcon": "spotify",
         "website": "https://www.spotify.com/hu/", "cancelUrl": None, "signupUrl": None,
         "helpUrl": None, "steps": None, "stepsCheckedOn": None, "plans": [plan()]}
    s.update(changes)
    return s


def catalogue(*services, **changes):
    c = {"schemaVersion": 1, "country": "HU", "updatedOn": "2026-12-22",
         "services": list(services) or [service()]}
    c.update(changes)
    return c


def with_steps(n, **changes):
    fields = {"steps": {"en": ["a"] * n, "hu": ["a"] * n},
              "helpUrl": "https://support.spotify.com/hu/", "stepsCheckedOn": "2026-12-22"}
    fields.update(changes)
    return service(**fields)


class CheckTest(unittest.TestCase):
    def run_check(self, *contents):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for i, content in enumerate(contents):
                path = os.path.join(folder, "file%d.json" % i)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content if isinstance(content, str) else json.dumps(content))
                paths.append(path)
            return subprocess.run([sys.executable, "-I", CHECK] + paths,
                                  capture_output=True, text=True)

    def run_hidden(self, hidden):
        with tempfile.TemporaryDirectory() as folder:
            listing, path = (os.path.join(folder, n) for n in ("a.json", "hidden.json"))
            with open(listing, "w", encoding="utf-8") as f:
                json.dump(catalogue(), f)
            if hidden is not None:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(hidden)
            return subprocess.run([sys.executable, "-I", CHECK, "--hidden", path, listing],
                                  capture_output=True, text=True)

    def test_hidden_logos_of_known_services(self):
        for text in ("[]", '["spotify"]'):
            result = self.run_hidden(text)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_hidden_logos_bad(self):
        self.assert_fails(self.run_hidden('["spotfy"]'), "hidden.json", "spotfy", "no service")
        self.assert_fails(self.run_hidden('["spotify", "spotify"]'), "spotify", "twice")
        for text in ('{"spotify": true}', '"spotify"', "[1]", '[""]', "[["):
            self.assert_fails(self.run_hidden(text), "hidden.json")
        self.assert_fails(self.run_hidden(None), "hidden.json", "cannot read")

    def assert_fails(self, result, *fragments):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        lines = result.stdout.splitlines()
        self.assertTrue(any(all(x in line for x in fragments) for line in lines),
                        "no line with %r in:\n%s" % (fragments, result.stdout))

    def test_valid_file_passes_with_count(self):
        result = self.run_check(catalogue(service(), with_steps(2, serviceId="b", plans=[]),
                                          with_steps(4, serviceId="c", plans=[])))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("3 services, 1 plans", result.stdout)

    def test_amount_zero_or_negative(self):
        for amount in (0, -100):
            self.assert_fails(self.run_check(catalogue(service(plans=[plan(amountMinor=amount)]))),
                              "spotify-individual", "amountMinor")

    def test_amount_not_an_integer(self):
        for amount in (2190.0, True, "219000", None):
            self.assert_fails(self.run_check(catalogue(service(plans=[plan(amountMinor=amount)]))),
                              "spotify-individual", "amountMinor")

    def test_huf_amount_not_multiple_of_100(self):
        self.assert_fails(self.run_check(catalogue(service(plans=[plan(amountMinor=219050)]))),
                          "spotify-individual", "multiple of 100")

    def test_eur_amount_may_have_cents(self):
        result = self.run_check(catalogue(service(plans=[plan(amountMinor=599, currency="EUR")])))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_tax_included_true_false_or_null(self):
        for value in (True, False, None):
            result = self.run_check(catalogue(service(plans=[plan(taxIncluded=value)])))
            self.assertEqual(result.returncode, 0, result.stdout)

    def test_tax_included_missing_or_other_value(self):
        for value in ("yes", "null", 0, 1, []):
            self.assert_fails(self.run_check(catalogue(service(plans=[plan(taxIncluded=value)]))),
                              "spotify-individual", "taxIncluded")
        p = plan()
        del p["taxIncluded"]
        self.assert_fails(self.run_check(catalogue(service(plans=[p]))),
                          "spotify-individual", "taxIncluded")

    def test_http_links(self):
        for key in ("website", "cancelUrl", "signupUrl", "helpUrl"):
            self.assert_fails(self.run_check(catalogue(service(**{key: "http://x.hu/"}))),
                              "spotify", key, "https")
        self.assert_fails(self.run_check(catalogue(service(plans=[plan(sourceUrl="http://x.hu/")]))),
                          "spotify-individual", "sourceUrl", "https")

    def test_duplicate_service_id_across_files(self):
        self.assert_fails(self.run_check(catalogue(service(plans=[])), catalogue(service(plans=[]))),
                          "spotify", "duplicate serviceId")

    def test_duplicate_plan_id_across_files(self):
        self.assert_fails(self.run_check(catalogue(), catalogue(service(serviceId="other"))),
                          "spotify-individual", "duplicate planId")

    def test_unknown_category(self):
        self.assert_fails(self.run_check(catalogue(service(category="films"))),
                          "spotify", "category")

    def test_checked_on_in_future_or_malformed(self):
        for value in ("2999-01-01", "22/12/2026", "2026-02-30", None):
            self.assert_fails(self.run_check(catalogue(service(plans=[plan(checkedOn=value)]))),
                              "spotify-individual", "checkedOn")
        self.assert_fails(self.run_check(catalogue(with_steps(2, stepsCheckedOn="2999-01-01"))),
                          "spotify", "stepsCheckedOn")

    def test_one_or_five_steps(self):
        for n in (1, 5):
            self.assert_fails(self.run_check(catalogue(with_steps(n))), "spotify", "steps")

    def test_missing_source_url(self):
        p = plan()
        del p["sourceUrl"]
        self.assert_fails(self.run_check(catalogue(service(plans=[p]))),
                          "spotify-individual", "sourceUrl")

    def test_steps_need_help_url_and_date(self):
        self.assert_fails(self.run_check(catalogue(with_steps(2, helpUrl=None))),
                          "spotify", "helpUrl")
        self.assert_fails(self.run_check(catalogue(with_steps(2, stepsCheckedOn=None))),
                          "spotify", "stepsCheckedOn")

    def test_missing_fields_and_bad_shapes(self):
        broken = copy.deepcopy(catalogue())
        del broken["services"][0]["website"]
        self.assert_fails(self.run_check(broken), "spotify", "website")
        self.assert_fails(self.run_check(catalogue(service(plans=[plan(unit="monthly")]))),
                          "spotify-individual", "unit")
        self.assert_fails(self.run_check("{not json"), "file0.json")
        self.assert_fails(self.run_check("[]"), "file0.json")
        self.assert_fails(self.run_check(catalogue("text")), "file0.json")

    def test_deeply_nested_file_is_a_problem_not_a_crash(self):
        self.assert_fails(self.run_check("[" * 100000), "file0.json", "cannot read")

    def test_key_written_twice(self):
        text = json.dumps(catalogue()).replace('"amountMinor": 219000', '"amountMinor": 219000, "amountMinor": 1000')
        self.assert_fails(self.run_check(text), "file0.json", "amountMinor", "twice")

    def test_schema_version_true_is_not_one(self):
        self.assert_fails(self.run_check(catalogue(schemaVersion=True)), "schemaVersion")


if __name__ == "__main__":
    unittest.main()
