#!/usr/bin/env python3
"""Makes, signs and checks the price list the app downloads. See README.md.

    python3 catalogue/signing/pricelist.py keygen --out ~/price-keys/key-2027.pem
    python3 catalogue/signing/pricelist.py public --key ~/price-keys/key-2027.pem
    python3 catalogue/signing/pricelist.py sign --key KEY --previous OLD --out NEW FILE.json ...
    python3 catalogue/signing/pricelist.py verify FILE --key PUBLIC_KEY_BASE64

All cryptography is done by the openssl command (3.0 or newer; set OPENSSL to choose one).
Standard library only. The key's passphrase is asked for, never taken from the command line.
"""
import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check as catalogue_check  # noqa: E402

REPOSITORY = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
HIDDEN_LOGOS = os.path.join(REPOSITORY, "catalogue", "hidden-logos.json")
MAGIC = "pricelist1"
HEADER = re.compile(rb"pricelist1 ([0-9a-f]{16}) ([A-Za-z0-9+/]{85}[AQgw]==)")
# The fixed DER wrapping of a raw 32 byte Ed25519 public key (RFC 8410).
DER_PREFIX = bytes.fromhex("302a300506032b6570032100")
MAX_BYTES = 1024 * 1024
MAX_LIFE = 90 * 86400   # expiresAt - version
MAX_AHEAD = 86400       # how far a version may be ahead of the clock that reads it
MAX_NUMBER = 2 ** 53
DEFAULT_DAYS = 45
MIN_PASSPHRASE = 14
PASSPHRASE_ENV = "PRICE_KEY_PASSPHRASE"


class Failure(Exception):
    pass


def ask(prompt):
    return input(prompt)


def openssl(*args, passphrase=None, data=None):
    env = dict(os.environ)
    env.pop(PASSPHRASE_ENV, None)
    if passphrase is not None:
        env[PASSPHRASE_ENV] = passphrase
    result = subprocess.run([os.environ.get("OPENSSL", "openssl"), *args], env=env,
                            input=data, capture_output=True)
    if result.returncode != 0:
        raise Failure("openssl %s failed: %s" % (args[0], result.stderr.decode(errors="replace")))
    return result.stdout


def new_key(path, passphrase):
    """Writes a new encrypted Ed25519 private key. The plain key only passes through a pipe."""
    plain = openssl("genpkey", "-algorithm", "ed25519")
    locked = openssl("pkcs8", "-topk8", "-v2", "aes-256-cbc", "-v2prf", "hmacWithSHA256",
                     "-iter", "600000", "-passout", "env:" + PASSPHRASE_ENV,
                     passphrase=passphrase, data=plain)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as f:
        f.write(locked)


def public_key(path, passphrase):
    der = openssl("pkey", "-in", path, "-passin", "env:" + PASSPHRASE_ENV,
                  "-pubout", "-outform", "DER", passphrase=passphrase)
    if len(der) != len(DER_PREFIX) + 32 or not der.startswith(DER_PREFIX):
        raise Failure("%s is not an Ed25519 key" % path)
    return base64.b64encode(der[len(DER_PREFIX):]).decode()


def key_id(public):
    """Returns the id of a base64 public key: the start of its SHA-256."""
    return hashlib.sha256(base64.b64decode(public)).hexdigest()[:16]


def sign_bytes(payload, path, passphrase):
    """Returns the finished file: one header line, then exactly the bytes that were signed."""
    public = public_key(path, passphrase)
    with tempfile.TemporaryDirectory() as folder:
        source = os.path.join(folder, "payload")
        with open(source, "wb") as f:
            f.write(payload)
        signature = openssl("pkeyutl", "-sign", "-rawin", "-inkey", path, "-in", source,
                            "-passin", "env:" + PASSPHRASE_ENV, passphrase=passphrase)
    header = "%s %s %s\n" % (MAGIC, key_id(public), base64.b64encode(signature).decode())
    return header.encode() + payload


def signature_is_good(payload, signature, public):
    with tempfile.TemporaryDirectory() as folder:
        files = {"payload": payload, "signature": signature,
                 "public": DER_PREFIX + base64.b64decode(public)}
        for name, content in files.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(content)
        try:
            openssl("pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-rawin",
                    "-inkey", os.path.join(folder, "public"),
                    "-in", os.path.join(folder, "payload"),
                    "-sigfile", os.path.join(folder, "signature"))
        except Failure:
            return False
    return True


def is_number(value):
    return type(value) is int and 0 < value < MAX_NUMBER


def is_catalogue(value):
    return (isinstance(value, dict) and type(value.get("schemaVersion")) is int
            and value["schemaVersion"] == 1 and isinstance(value.get("country"), str)
            and re.fullmatch(r"[A-Z]{2}", value["country"]) is not None
            and isinstance(value.get("services"), list))


def read_payload(payload):
    """The payload as a dict, or None if it is not a price list."""
    try:
        data = json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if not (isinstance(data, dict) and data.get("type") == "price-list"
            and is_number(data.get("version")) and is_number(data.get("expiresAt"))
            and 0 < data["expiresAt"] - data["version"] <= MAX_LIFE):
        return None
    catalogues = data.get("catalogues")
    if not (isinstance(catalogues, list) and catalogues and all(map(is_catalogue, catalogues))):
        return None
    hidden = data.get("hiddenLogos", [])  # lists signed before it was added have none
    if not (isinstance(hidden, list) and all(isinstance(i, str) and i for i in hidden)):
        return None
    return data


def check(data, trusted, now=None, last_version=None, allow_expired=False):
    """Returns (status, payload). The payload is None unless the status is "ok".

    The same rules, in the same order, as dart/lib/price_list.dart.
    """
    now = int(time.time()) if now is None else now
    if len(data) > MAX_BYTES:
        return "badFile", None
    header, newline, payload = data.partition(b"\n")
    match = HEADER.fullmatch(header)
    if not newline or not match:
        return "badFile", None
    wanted = match.group(1).decode()
    public = None
    for candidate in trusted:
        try:
            if len(base64.b64decode(candidate, validate=True)) == 32 and key_id(candidate) == wanted:
                public = candidate
        except ValueError:
            pass
    if public is None:
        return "unknownKey", None
    if not signature_is_good(payload, base64.b64decode(match.group(2)), public):
        return "badSignature", None
    listing = read_payload(payload)
    if listing is None:
        return "badContents", None
    if listing["version"] > now + MAX_AHEAD:
        return "fromFuture", None
    if not allow_expired and now >= listing["expiresAt"]:
        return "expired", None
    if last_version is not None and listing["version"] <= last_version:
        return "notNewer", None
    return "ok", listing


def merge(paths, hidden):
    """One catalogue per country from the checked catalogue files."""
    problems, _, _ = catalogue_check.check_files(paths, hidden)
    if problems:
        raise Failure("the catalogue check failed, nothing was signed:\n" + "\n".join(problems))
    countries = {}
    for path in paths:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        merged = countries.setdefault(data["country"], {
            "schemaVersion": 1, "country": data["country"],
            "updatedOn": data["updatedOn"], "services": []})
        merged["updatedOn"] = max(merged["updatedOn"], data["updatedOn"])
        merged["services"] += data["services"]
    return [countries[code] for code in sorted(countries)]


def facts(catalogues):
    """What a person should look at before signing. Dates of checking are left out."""
    result = {}
    for catalogue in catalogues:
        for service in catalogue["services"]:
            name = "%s %s" % (catalogue["country"], service["serviceId"])
            for key in ("name", "website", "cancelUrl", "signupUrl", "helpUrl", "steps"):
                result["%s %s" % (name, key)] = service.get(key)
            for plan in service["plans"]:
                for key in ("name", "amountMinor", "currency", "unit", "interval",
                            "taxIncluded", "sourceUrl"):
                    result["%s %s %s" % (name, plan["planId"], key)] = plan.get(key)
    return result


def changes(before, after, hidden_before=(), hidden_after=()):
    old, new = facts(before), facts(after)
    old.update({"logo of %s hidden" % i: True for i in hidden_before})
    new.update({"logo of %s hidden" % i: True for i in hidden_after})
    lines = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            lines.append("  %s: %s -> %s" % (key, json.dumps(old.get(key), ensure_ascii=False),
                                             json.dumps(new.get(key), ensure_ascii=False)))
    return lines


def inside_repository(path):
    real = os.path.realpath(path)
    return os.path.commonpath([real, REPOSITORY]) == REPOSITORY


def passphrase_for(confirm=False):
    given = os.environ.get(PASSPHRASE_ENV)
    if given is None:
        given = getpass.getpass("Key passphrase: ")
        if confirm and getpass.getpass("Again: ") != given:
            raise Failure("the two passphrases differ")
    if confirm and len(given) < MIN_PASSPHRASE:
        raise Failure("the passphrase needs at least %d characters" % MIN_PASSPHRASE)
    return given


def command_keygen(args):
    if inside_repository(args.out):
        raise Failure("a private key must not be inside the repository")
    if os.path.exists(args.out):
        raise Failure("%s exists, it is not overwritten" % args.out)
    passphrase = passphrase_for(confirm=True)
    new_key(args.out, passphrase)
    show_public(public_key(args.out, passphrase))


def show_public(public):
    print("key id:     %s\npublic key: %s" % (key_id(public), public))


def command_public(args):
    show_public(public_key(args.key, passphrase_for()))


def command_sign(args):
    if not 1 <= args.days <= MAX_LIFE // 86400:
        raise Failure("--days must be from 1 to %d" % (MAX_LIFE // 86400))
    catalogues = merge(args.files, args.hidden)
    with open(args.hidden, encoding="utf-8") as f:
        hidden = sorted(json.load(f))
    now = int(time.time())
    version = now
    passphrase = passphrase_for()
    public = public_key(args.key, passphrase)
    if args.previous:
        with open(args.previous, "rb") as f:
            data = f.read()
        status, old = check(data, [public], now=now, allow_expired=True)
        if status == "unknownKey":
            # Signed with the key before this one. Only the version and the comparison use it.
            print("Note: the previous list was signed with another key, not verified.")
            old = read_payload(data.partition(b"\n")[2])
        elif status != "ok":
            old = None
        if old is None:
            raise Failure("the previous list is not usable: %s" % status)
        version = max(now, old["version"] + 1)
        if version > now + MAX_AHEAD:
            raise Failure("the previous version is in the future, check this computer's clock")
        lines = changes(old["catalogues"], catalogues, old.get("hiddenLogos", []), hidden)
        print("Changes to what was published:" if lines else "No prices, links or logos changed.")
        print("\n".join(lines))
    else:
        print("No previous list given: nothing to compare with.")
    listing = {"type": "price-list", "version": version,
               "expiresAt": version + args.days * 86400, "catalogues": catalogues,
               "hiddenLogos": hidden}
    payload = json.dumps(listing, ensure_ascii=False, separators=(",", ":")).encode()
    if not args.yes and ask("Sign and write %s? [y/N] " % args.out).strip().lower() != "y":
        raise Failure("not signed")
    signed = sign_bytes(payload, args.key, passphrase)
    status, _ = check(signed, [public], now=now)
    if status != "ok":
        raise Failure("the new list does not pass its own check: %s" % status)
    with open(args.out + ".part", "wb") as f:
        f.write(signed)
    os.replace(args.out + ".part", args.out)
    print("Wrote %s: version %d, key %s, expires %s UTC" % (
        args.out, version, key_id(public),
        time.strftime("%Y-%m-%d %H:%M", time.gmtime(listing["expiresAt"]))))


def command_verify(args):
    with open(args.file, "rb") as f:
        status, listing = check(f.read(), args.key)
    if status != "ok":
        raise Failure("refused: %s" % status)
    print("OK: version %d, expires %s UTC, countries %s" % (
        listing["version"],
        time.strftime("%Y-%m-%d %H:%M", time.gmtime(listing["expiresAt"])),
        ", ".join(c["country"] for c in listing["catalogues"])))


def main(argv):
    parser = argparse.ArgumentParser(description="Sign and check the price list.")
    commands = parser.add_subparsers(dest="command", required=True)
    keygen = commands.add_parser("keygen")
    keygen.add_argument("--out", required=True)
    keygen.set_defaults(run=command_keygen)
    public = commands.add_parser("public")
    public.add_argument("--key", required=True)
    public.set_defaults(run=command_public)
    sign = commands.add_parser("sign")
    sign.add_argument("--key", required=True)
    sign.add_argument("--out", required=True)
    sign.add_argument("--previous", help="the list that is published now")
    sign.add_argument("--hidden", default=HIDDEN_LOGOS,
                      help="the services whose logo the app must not show")
    sign.add_argument("--days", type=int, default=DEFAULT_DAYS)
    sign.add_argument("--yes", action="store_true", help="do not ask before signing")
    sign.add_argument("files", nargs="+")
    sign.set_defaults(run=command_sign)
    verify = commands.add_parser("verify")
    verify.add_argument("file")
    verify.add_argument("--key", action="append", required=True, help="trusted public key")
    verify.set_defaults(run=command_verify)
    args = parser.parse_args(argv)
    try:
        args.run(args)
    except (Failure, OSError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
