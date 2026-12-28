"""Tests for pricelist.py. Run: python3 catalogue/signing/test_pricelist.py

Every key used here is made on the spot and thrown away, or is a TEST ONLY public key
from test_vectors/.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pricelist  # noqa: E402

VECTORS = os.path.join(HERE, "test_vectors")
PASSPHRASE = "test-only-passphrase"
NOW = 1_800_000_000
DAY = 86400


def read(path):
    with open(path, "rb") as f:
        return f.read()


def catalogue(amount=219000, cancel=None, country="HU", service="spotify"):
    return {"schemaVersion": 1, "country": country, "updatedOn": "2026-12-22", "services": [
        {"serviceId": service, "name": "Spotify", "aliases": [], "category": "music",
         "simpleIcon": None, "website": "https://www.spotify.com/hu/", "cancelUrl": cancel,
         "signupUrl": None, "helpUrl": None, "steps": None, "stepsCheckedOn": None,
         "plans": [{"planId": service + "-individual", "name": "Individual",
                    "amountMinor": amount, "currency": "HUF", "unit": "month", "interval": 1,
                    "taxIncluded": True, "sourceUrl": "https://www.spotify.com/hu/premium/",
                    "checkedOn": "2026-12-22"}]}]}


class VectorTest(unittest.TestCase):
    """The same cases the Dart package runs."""

    def test_every_case(self):
        cases = json.loads(read(os.path.join(VECTORS, "cases.json")))
        names = {case["name"] for case in cases["cases"]}
        for required in ("valid", "changed byte", "wrong key", "older version",
                         "expired", "cut off"):
            self.assertIn(required, names)
        for case in cases["cases"]:
            with self.subTest(case["name"]):
                status, payload = pricelist.check(
                    read(os.path.join(VECTORS, case["file"])), cases["testOnlyTrustedKeys"],
                    now=case["now"], last_version=case["lastVersion"],
                    allow_expired=case.get("allowExpired", False))
                self.assertEqual(status, case["expect"])
                self.assertEqual(payload is not None, status == "ok")


class ToolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp()
        os.environ["PRICE_KEY_PASSPHRASE"] = PASSPHRASE
        cls.key = os.path.join(cls.folder, "test-only-key.pem")
        code, out = cls.run_tool("keygen", "--out", cls.key)
        assert code == 0, out
        cls.public = pricelist.public_key(cls.key, PASSPHRASE)

    @classmethod
    def tearDownClass(cls):
        del os.environ["PRICE_KEY_PASSPHRASE"]
        shutil.rmtree(cls.folder)

    @staticmethod
    def run_tool(*args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = pricelist.main(list(args))
        return code, out.getvalue()

    def write(self, name, content):
        path = os.path.join(self.folder, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(content, f)
        return path

    def sign(self, out, *contents, extra=(), hidden=()):
        paths = [self.write("in%d.json" % i, c) for i, c in enumerate(contents)]
        hidden_path = self.write("hidden.json", list(hidden))
        return self.run_tool("sign", "--key", self.key, "--out", out, "--yes",
                             "--hidden", hidden_path, *extra, *paths)

    def out(self, name):
        return os.path.join(self.folder, name)

    def test_key_file_is_encrypted_and_private(self):
        self.assertIn(b"BEGIN ENCRYPTED PRIVATE KEY", read(self.key))
        self.assertEqual(os.stat(self.key).st_mode & 0o077, 0)

    def test_keygen_never_overwrites(self):
        before = read(self.key)
        self.assertNotEqual(self.run_tool("keygen", "--out", self.key)[0], 0)
        self.assertEqual(read(self.key), before)

    def test_keygen_refuses_the_repository(self):
        inside = os.path.join(HERE, "test-only-should-not-appear.pem")
        self.assertNotEqual(self.run_tool("keygen", "--out", inside)[0], 0)
        self.assertFalse(os.path.exists(inside))

    def test_sign_then_check(self):
        code, out = self.sign(self.out("a"), catalogue(), catalogue(service="other"),
                              catalogue(country="AT", service="third"))
        self.assertEqual(code, 0, out)
        status, payload = pricelist.check(read(self.out("a")), [self.public])
        self.assertEqual(status, "ok")
        by_country = {c["country"]: c for c in payload["catalogues"]}
        self.assertEqual(sorted(by_country), ["AT", "HU"])
        self.assertEqual(len(by_country["HU"]["services"]), 2)
        self.assertEqual(payload["expiresAt"] - payload["version"], 45 * DAY)

    def test_signature_is_over_the_exact_bytes(self):
        self.sign(self.out("b"), catalogue())
        data = read(self.out("b"))
        self.assertEqual(pricelist.check(data + b"\n", [self.public])[0], "badSignature")

    def test_version_rises_even_within_one_second(self):
        self.sign(self.out("c1"), catalogue())
        first = pricelist.check(read(self.out("c1")), [self.public])[1]["version"]
        code, out = self.sign(self.out("c2"), catalogue(),
                              extra=("--previous", self.out("c1")))
        self.assertEqual(code, 0, out)
        status, payload = pricelist.check(read(self.out("c2")), [self.public],
                                          last_version=first)
        self.assertEqual(status, "ok")
        self.assertGreater(payload["version"], first)

    def test_shows_price_and_link_changes_before_signing(self):
        self.sign(self.out("d1"), catalogue())
        code, out = self.sign(self.out("d2"), catalogue(amount=249000,
                              cancel="https://evil.example.com/x"),
                              extra=("--previous", self.out("d1")))
        self.assertEqual(code, 0, out)
        for text in ("219000", "249000", "https://evil.example.com/x", "cancelUrl"):
            self.assertIn(text, out)

    def payload(self, name):
        status, payload = pricelist.check(read(self.out(name)), [self.public])
        self.assertEqual(status, "ok")
        return payload

    def test_hidden_logos_are_signed_with_the_list(self):
        code, out = self.sign(self.out("k1"), catalogue())
        self.assertEqual(code, 0, out)
        self.assertEqual(self.payload("k1")["hiddenLogos"], [])
        code, out = self.sign(self.out("k2"), catalogue(), hidden=["spotify"],
                              extra=("--previous", self.out("k1")))
        self.assertEqual(code, 0, out)
        self.assertIn("logo of spotify hidden: null -> true", out)
        self.assertEqual(self.payload("k2")["hiddenLogos"], ["spotify"])
        data = read(self.out("k2")).replace(b'["spotify"]', b'["spotifz"]')
        self.assertEqual(pricelist.check(data, [self.public])[0], "badSignature")

    def test_refuses_to_hide_the_logo_of_an_unknown_service(self):
        code, out = self.sign(self.out("l"), catalogue(), hidden=["netflx"])
        self.assertNotEqual(code, 0)
        self.assertIn("netflx", out)
        self.assertFalse(os.path.exists(self.out("l")))

    def test_the_repository_list_of_hidden_logos_is_the_default(self):
        self.assertEqual(pricelist.HIDDEN_LOGOS,
                         os.path.join(os.path.dirname(os.path.dirname(HERE)),
                                      "catalogue", "hidden-logos.json"))
        self.assertTrue(os.path.exists(pricelist.HIDDEN_LOGOS))

    def test_does_not_sign_without_a_yes(self):
        path = self.write("e.json", catalogue())
        real_input = pricelist.ask
        pricelist.ask = lambda prompt: "n"
        try:
            code, _ = self.run_tool("sign", "--key", self.key, "--out", self.out("e"),
                                    "--hidden", self.write("none.json", []), path)
        finally:
            pricelist.ask = real_input
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(self.out("e")))

    def test_refuses_a_catalogue_that_fails_the_check(self):
        code, out = self.sign(self.out("f"), catalogue(amount=-1))
        self.assertNotEqual(code, 0)
        self.assertIn("amountMinor", out)
        self.assertFalse(os.path.exists(self.out("f")))

    def test_refuses_more_days_than_the_app_accepts(self):
        for days in ("0", "91"):
            self.assertNotEqual(self.sign(self.out("g"), catalogue(),
                                          extra=("--days", days))[0], 0)

    def test_wrong_passphrase(self):
        os.environ["PRICE_KEY_PASSPHRASE"] = "not the passphrase"
        try:
            code, _ = self.sign(self.out("h"), catalogue())
        finally:
            os.environ["PRICE_KEY_PASSPHRASE"] = PASSPHRASE
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(self.out("h")))

    def test_verify_command(self):
        self.sign(self.out("i"), catalogue())
        self.assertEqual(self.run_tool("verify", self.out("i"), "--key", self.public)[0], 0)
        with open(self.out("i"), "ab") as f:
            f.write(b" ")
        code, out = self.run_tool("verify", self.out("i"), "--key", self.public)
        self.assertNotEqual(code, 0)
        self.assertIn("badSignature", out)

    def test_openssl_alone_agrees(self):
        """The file is plain Ed25519 over the bytes after the first line."""
        self.sign(self.out("j"), catalogue())
        header, payload = read(self.out("j")).split(b"\n", 1)
        import base64
        for name, content in (("payload", payload),
                              ("sig", base64.b64decode(header.split()[2])),
                              ("pub.der", pricelist.DER_PREFIX + base64.b64decode(self.public))):
            with open(self.out(name), "wb") as f:
                f.write(content)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER",
                        "-inkey", self.out("pub.der"), "-rawin", "-in", self.out("payload"),
                        "-sigfile", self.out("sig")], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
