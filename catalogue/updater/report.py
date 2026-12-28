"""The list for a person to check, in Markdown, and the one GitHub issue that holds it."""
import json
import subprocess
from pathlib import Path

from updater import decide

ISSUE_TITLE = "Prices to check"
MAX_ISSUE = 60000
UNREAD = {decide.NOT_FOUND: "Not read", decide.BLOCKED: "Blocked",
          decide.WRONG_CURRENCY: "Wrong currency"}


def to_check(results):
    """Known gaps come back every week and would hide a new problem, so they do not count."""
    return any(r["decision"].kind != decide.SAME and not r["known"] for r in results)


def _unread(heading, results):
    if not results:
        return []
    lines = [heading, "", "The old price and the old date were kept.", ""]
    groups = {}
    for r in results:
        decision = r["decision"]
        key = (r["service"], UNREAD[decision.kind], decision.reason or "", r["url"])
        name = r["plan"]["name"]
        if decision.reading:
            name += " (the page says %s)" % _code(decision.reading.quote)
        groups.setdefault(key, []).append(name)
    for (service, kind, reason, url), names in groups.items():
        lines.append("- **%s** (%s): %s: %s. [page](%s)" % (
            service, ", ".join(names), kind, reason, url))
    return lines + [""]


def _code(text):
    """Page text as inert Markdown: no links, no mentions, no way out of the code span."""
    return "`%s`" % " ".join(str(text).split()).replace("`", "'")[:200]


def _money(amount_minor, currency):
    number = "%d" % (amount_minor // 100) if amount_minor % 100 == 0 else "%.2f" % (amount_minor / 100)
    return "%s %s" % (number, currency)


def _period(plan):
    if plan["interval"] == 1:
        return "per " + plan["unit"]
    return "per %d %ss" % (plan["interval"], plan["unit"])


def build(results, country, today, dry_run=False):
    lines = ["# %s: %s, %s" % (ISSUE_TITLE, country, today), ""]
    changes = [r for r in results if r["decision"].kind in (decide.CHANGED, decide.ODD)]
    unread = [r for r in results if r["decision"].kind in UNREAD]
    if changes:
        lines += ["## Changes", "", "None of these was written to the price list.", ""]
        for r in changes:
            plan, found = r["plan"], r["decision"].reading
            odd = " **Looks odd: more than 50% apart.**" if r["decision"].kind == decide.ODD else ""
            lines += [
                "- **%s, %s** (`%s`): %s → %s %s.%s [page](%s)" % (
                    r["service"], plan["name"], plan["planId"],
                    _money(plan["amountMinor"], plan["currency"]),
                    _money(found.amount_minor, found.currency), _period(plan), odd, r["url"]),
                "  The page says: %s" % _code(found.quote)]
        lines.append("")
    lines += _unread("## Could not be read", [r for r in unread if not r["known"]])
    lines += _unread("## Known gaps, to look at by hand now and then", [r for r in unread if r["known"]])
    same = [r for r in results if r["decision"].kind == decide.SAME]
    lines.append("Unchanged: %d of %d prices.%s" % (
        len(same), len(results), " Dry run: no file was written." if dry_run else ""))
    return "\n".join(lines) + "\n"


def publish_issue(path):
    """Keeps one open issue while there is something to check, and none when there is not."""
    listed = subprocess.run(
        ["gh", "issue", "list", "--state", "open", "--limit", "500", "--json", "number,title"],
        check=True, capture_output=True, text=True).stdout
    numbers = [i["number"] for i in json.loads(listed) if i["title"] == ISSUE_TITLE]

    def gh(*command):
        subprocess.run(["gh", "issue", *command], check=True)

    if not Path(path).exists():
        for number in numbers:
            gh("close", str(number), "--comment", "Nothing left to check.")
    elif numbers:
        gh("edit", str(min(numbers)), "--body-file", str(path))
        gh("comment", str(min(numbers)), "--body", "The list above is new.")
    else:
        gh("create", "--title", ISSUE_TITLE, "--body-file", str(path))


def issue_body(text):
    if len(text) <= MAX_ISSUE:
        return text
    return text[:MAX_ISSUE] + "\n\n(Cut short. The whole list is in the run's log.)\n"
