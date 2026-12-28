"""What to do about one price. Only "same" ever changes a file, and only its checkedOn."""
import re
from dataclasses import dataclass
from pathlib import Path

from updater.read import Reading

SAME = "same"
CHANGED = "changed"
ODD = "odd"
WRONG_CURRENCY = "wrong_currency"
NOT_FOUND = "not_found"
BLOCKED = "blocked"


@dataclass(frozen=True)
class Decision:
    kind: str
    plan_id: str
    reading: Reading | None = None
    checked_on: str | None = None  # the new checkedOn; None leaves the old one
    reason: str | None = None


def decide(plan, reading, today):
    plan_id, old = plan["planId"], plan["amountMinor"]
    if reading is None:
        return Decision(NOT_FOUND, plan_id)
    if reading.currency != plan["currency"]:
        return Decision(WRONG_CURRENCY, plan_id, reading)
    new = reading.amount_minor
    if new == old:
        newer = today if today > plan["checkedOn"] else None
        return Decision(SAME, plan_id, reading, checked_on=newer)
    # More than 50% up or down, in whole numbers.
    if 2 * abs(new - old) > old:
        return Decision(ODD, plan_id, reading)
    return Decision(CHANGED, plan_id, reading)


_DATE = re.compile(r'("(?:checkedOn|updatedOn)"\s*:\s*)"(\d{4}-\d{2}-\d{2})"')


def beyond_dates(old_dir, new_dir):
    """Why new_dir may not be committed over old_dir; [] if only checkedOn and updatedOn moved on."""
    old, new = ({str(p.relative_to(d)): p.read_bytes().decode("utf-8") for p in d.rglob("*.json")}
                for d in (Path(old_dir), Path(new_dir)))
    if not old:
        return ["there are no price files to compare with"]
    problems = ["%s: file added or removed" % name for name in sorted(old.keys() ^ new.keys())]
    for name in sorted(old.keys() & new.keys()):
        if _DATE.sub(r'\1"?"', old[name]) != _DATE.sub(r'\1"?"', new[name]):
            problems.append("%s: more than checkedOn and updatedOn differs" % name)
        elif any(b[1] < a[1] for a, b in zip(_DATE.findall(old[name]), _DATE.findall(new[name]))):
            problems.append("%s: a date moved back" % name)
    return problems
