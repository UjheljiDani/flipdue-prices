"""python3 -m updater --country HU [--only SERVICE_ID] [--dry-run] [--report FILE]

Run in catalogue/. Re-reads every price, moves checkedOn on for the unchanged ones and lists the
rest for a person. See updater/README.md.
"""
import argparse
import dataclasses
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
from pathlib import Path

import check
from updater import decide, report
from updater.fetch import DirectFetcher, Page, ProxyFetcher
from updater.read import (PatternReader, Reading, XboxReader, amounts_in, find_prices,
                          visible_text)

HERE = Path(__file__).resolve().parent
MAX_SCRIPTS = 20


class Failure(Exception):
    pass


def load_sources():
    return json.loads((HERE / "sources.json").read_text(encoding="utf-8"))["services"]


def today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def fetchers():
    """(from here, through a connection in the country or None)."""
    proxy = ProxyFetcher() if os.environ.get("PRICE_PROXY_URL") else None
    return DirectFetcher(), proxy


def make_reader(entry):
    if entry["form"] == "xbox":
        return XboxReader(entry["products"])
    return PatternReader(entry["rules"], entry.get("currency"), entry.get("require", ()))


class _Unread(Exception):
    def __init__(self, reason, blocked=False):
        super().__init__(reason)
        self.reason, self.blocked = reason, blocked


def _page(get, url):
    page = get(url)
    if page.blocked or page.reason:
        raise _Unread(page.reason or "blocked", page.blocked)
    return page


def _google_feed(entry, url, get, country):
    """The price feed whose name the page's own scripts carry. The name changes with new prices,
    and an old feed may stay up, so it is looked up every time."""
    page = _page(get, url)
    scripts = list(dict.fromkeys(re.findall(entry["scripts"], page.text)))
    for script in scripts[:MAX_SCRIPTS]:
        names = set(re.findall(entry["name"], _page(get, urllib.parse.urljoin(page.url, script)).text))
        if len(names) == 1:
            feed = entry["feed"].format(cc=country.lower(), name=names.pop())
            return _page(get, feed).text, entry
        if names:
            break
    raise _Unread("not found: the page's scripts no longer name one price feed")


def _xbox(entry, url, get, country):
    """The page names its products, its price script names the monthly edition of each, and the
    catalogue has the price."""
    page = _page(get, url)
    script = _page(get, entry["script"]).text
    products = {}
    for plan_id, product in entry["skus"].items():
        block = re.search(r'bigId: "%s",\s*sku: \[(.*?)\]' % re.escape(product), script, re.S)
        monthly = re.findall(r'id: "(\w+)", type: "month"', block.group(1) if block else "")
        if 'data-bigid="%s"' % product in page.text and len(monthly) == 1:
            products[plan_id] = (product, monthly[0])
    if not products:
        raise _Unread("not found: the page no longer lists these products")
    ids = ",".join(sorted({product for product, _ in products.values()}))
    catalogue = _page(get, entry["api"].format(ids=ids, cc=country)).text
    return catalogue, dict(entry, products=products)


def load(entry, url, get, country):
    """(the text the prices are read from, the source entry for the reader)."""
    if entry["form"] == "google_feed":
        return _google_feed(entry, url, get, country)
    if entry["form"] == "xbox":
        return _xbox(entry, url, get, country)
    text = _page(get, url).text
    return (visible_text(text) if entry["form"] == "text" else text), entry


def read_service(entry, plans, url, get, country, day):
    """{planId: Decision} for the plans of one service that are read from one address."""
    def unread(kind, plan, reason):
        return decide.Decision(kind, plan["planId"], reason=reason)

    try:
        text, entry = load(entry, url, get, country)
        reader = make_reader(entry)
        readings = reader.read(text, plans)
    except _Unread as problem:
        kind = decide.BLOCKED if problem.blocked else decide.NOT_FOUND
        return {p["planId"]: unread(kind, p, problem.reason) for p in plans}
    except Exception as error:  # one broken source must not stop the others
        reason = "the reader failed (%s)" % type(error).__name__
        return {p["planId"]: unread(decide.NOT_FOUND, p, reason) for p in plans}
    shown = {currency for _, currency, _ in find_prices(text)}
    decisions = {}
    for plan in plans:
        plan_id = plan["planId"]
        reading = readings.get(plan_id)
        # Whatever the reader says: the quote is on the page and the amount is in the quote.
        proven = (reading is not None and reading.quote in text
                  and reading.amount_minor in amounts_in(reading.quote))
        if proven:
            decision = decide.decide(plan, reading, day)
            if decision.kind == decide.WRONG_CURRENCY:
                decision = dataclasses.replace(decision, reason="the page shows %s, not %s: "
                                               "another currency" % (reading.currency, plan["currency"]))
        elif shown and plan["currency"] not in shown:
            decision = unread(decide.WRONG_CURRENCY, plan, "the page shows %s prices and none in %s: "
                              "another currency, probably another country's page"
                              % (", ".join(sorted(shown)), plan["currency"]))
        else:
            reason = "not found" if reading else reader.problems.get(plan_id, "not found")
            decision = unread(decide.NOT_FOUND, plan, reason)
        decisions[plan_id] = decision
    return decisions


def run(services, country, day):
    """One result per priced plan."""
    sources = load_sources()
    direct, proxy = fetchers()
    pages = {}
    results = []
    for service in services:
        plans = service["plans"]
        if not plans:
            continue
        entry = sources.get(service["serviceId"])
        fetcher, reason, known = direct, None, False
        if entry is None:
            reason = (decide.NOT_FOUND, "no source is configured for this service")
        elif entry["form"] == "none":
            reason, known = (decide.NOT_FOUND, "not readable yet: " + entry["reason"]), True
        elif entry.get("needsHungary"):
            fetcher = proxy
            if proxy is None:
                reason = (decide.BLOCKED, "needs a connection in Hungary, and there is none yet")
                known = True

        def get(url, fetcher=fetcher):
            key = (fetcher is proxy, url)
            if key not in pages:
                pages[key] = fetcher.get(url, country)
            return pages[key]

        by_url = {}
        for plan in plans:
            by_url.setdefault((entry or {}).get("url") or plan["sourceUrl"], []).append(plan)
        decisions = {}
        for url, group in by_url.items():
            if reason:
                decisions.update({p["planId"]: decide.Decision(reason[0], p["planId"], reason=reason[1])
                                  for p in group})
            else:
                decisions.update(read_service(entry, group, url, get, country, day))
        results += [{"service": service["name"], "plan": plan, "url": plan["sourceUrl"],
                     "known": known, "decision": decisions[plan["planId"]]} for plan in plans]
    return results


def new_dates(text, plan_ids, day):
    """The file's text with a new checkedOn for these plans and a new updatedOn. Only the dates
    are touched, so everything else stays exactly as it was written."""
    expected = json.loads(text)
    for service in expected["services"]:
        for plan in service["plans"]:
            if plan["planId"] in plan_ids:
                plan["checkedOn"] = day
    expected["updatedOn"] = max(expected["updatedOn"], day)

    def redate(piece, key, value):
        return re.sub(r'("%s"\s*:\s*)"\d{4}-\d{2}-\d{2}"' % key,
                      lambda m: m.group(1) + '"%s"' % value, piece, count=1)

    for plan_id in plan_ids:
        at = re.search(r'"planId"\s*:\s*%s' % re.escape(json.dumps(plan_id, ensure_ascii=False)), text)
        if not at:
            raise Failure("cannot find %s in its file" % plan_id)
        start, end = text.rfind("{", 0, at.start()), text.find("}", at.end())
        text = text[:start] + redate(text[start:end], "checkedOn", day) + text[end:]
    text = redate(text, "updatedOn", expected["updatedOn"])
    if json.loads(text) != expected:
        raise Failure("changing the dates would have changed something else")
    return text


def write(files, checked, day):
    """files is [(path, text, data)]. Every new file is written beside the old one and checked
    before the first one is renamed into place."""
    temps = []
    try:
        for path, text, data in files:
            ids = {p["planId"] for s in data["services"] for p in s["plans"]} & checked
            if not ids:
                continue
            handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".%s." % path.name, suffix=".tmp")
            temps.append((temp, path))
            with open(handle, "w", encoding="utf-8", newline="") as out:
                out.write(new_dates(text, ids, day))
                out.flush()
                os.fsync(out.fileno())
            shutil.copymode(path, temp)
        if temps:
            problems = check.check_files([temp for temp, _ in temps])[0]
            if problems:
                raise Failure("the new files do not pass check.py:\n" + "\n".join(problems))
        for temp, path in temps:
            os.replace(temp, path)
    finally:
        for temp, _ in temps:
            if os.path.exists(temp):
                os.remove(temp)


def arguments(argv):
    parser = argparse.ArgumentParser(prog="python3 -m updater")
    parser.add_argument("--country", help="two letters, e.g. HU")
    parser.add_argument("--only", metavar="SERVICE_ID")
    parser.add_argument("--dry-run", action="store_true", help="write no price file")
    parser.add_argument("--report", metavar="FILE")
    parser.add_argument("--issue", metavar="FILE",
                        help="write the issue's text here, only if there is something to check")
    parser.add_argument("--dir", type=Path, default=HERE.parent, help=argparse.SUPPRESS)
    parser.add_argument("--only-dates", nargs=2, metavar=("OLD_DIR", "NEW_DIR"),
                        help="fail unless only checkedOn and updatedOn differ")
    parser.add_argument("--publish-issue", metavar="FILE",
                        help='put FILE, if it exists, in the open issue "%s"' % report.ISSUE_TITLE)
    args = parser.parse_args(argv)
    if not (args.country or args.only_dates or args.publish_issue):
        parser.error("--country is needed")
    return args


def main(argv=None):
    args = arguments(argv)
    if args.only_dates:
        problems = decide.beyond_dates(*args.only_dates)
        print("\n".join(problems) or "Only dates differ.")
        return 1 if problems else 0
    if args.publish_issue:
        report.publish_issue(args.publish_issue)
        return 0
    country = args.country.upper()
    paths = sorted((args.dir / country.lower()).glob("*.json"))
    if not paths:
        raise Failure("no price files for %s" % country)
    files = []
    for path in paths:
        text = path.read_bytes().decode("utf-8")
        files.append((path, text, json.loads(text)))
    services = [s for _, _, data in files for s in data["services"]
                if not args.only or s["serviceId"] == args.only]
    if args.only and not services:
        raise Failure("no service called %s" % args.only)
    day = today()
    results = run(services, country, day)
    if not args.dry_run:
        write(files, {r["plan"]["planId"] for r in results if r["decision"].checked_on}, day)
    text = report.build(results, country, day, args.dry_run)
    print(text, end="")
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
    if args.issue and report.to_check(results):
        Path(args.issue).write_text(report.issue_body(text), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as failure:
        print("error: %s" % failure, file=sys.stderr)
        sys.exit(1)
