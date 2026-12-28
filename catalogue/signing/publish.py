#!/usr/bin/env python3
"""Signs catalogue/ into published/prices.pricelist, for the monthly job.

PRICE_KEY is the repository's secret: base64 of the passphrase, a newline and the encrypted
private key. Without it nothing is signed and the last list stays. The list is valid for 90 days,
so that two missed months do no harm.
"""
import base64
import glob
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
LIST = os.path.join(ROOT, "published", "prices.pricelist")


def main():
    secret = os.environ.get("PRICE_KEY", "").strip()
    if not secret:
        print("::warning::There is no secret PRICE_KEY: the list was not signed anew.")
        return 0
    passphrase, _, key = base64.b64decode(secret).partition(b"\n")
    env = {k: v for k, v in os.environ.items() if k != "PRICE_KEY"}
    env["PRICE_KEY_PASSPHRASE"] = passphrase.decode()
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "key.pem")
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(key)
        previous = ["--previous", LIST] if os.path.exists(LIST) else []
        return subprocess.run(
            [sys.executable, os.path.join(HERE, "pricelist.py"), "sign", "--key", path, *previous,
             "--out", LIST, "--days", "90", "--yes",
             *sorted(glob.glob(os.path.join(ROOT, "catalogue", "[a-z][a-z]", "*.json")))],
            env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
