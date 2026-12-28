#!/usr/bin/env python3
"""Checks price list files. Usage:

    python3 catalogue/check.py [--hidden catalogue/hidden-logos.json] catalogue/hu/*.json

Exit code 0 and a count, or 1 with one line per problem. Standard library only.
"""
import datetime
import json
import re
import sys

CATEGORIES = ("video", "music", "software", "cloud", "gaming", "reading", "education",
              "fitness", "shopping", "telecom", "finance", "other")
UNITS = {"day": 365, "week": 52, "month": 36, "year": 10}  # largest interval per unit
LINKS = ("website", "cancelUrl", "signupUrl", "helpUrl")
SERVICE_KEYS = ("serviceId", "name", "aliases", "category", "simpleIcon") + LINKS + (
    "steps", "stepsCheckedOn", "plans")
PLAN_KEYS = ("planId", "name", "amountMinor", "currency", "unit", "interval",
             "taxIncluded", "sourceUrl", "checkedOn")


def is_text(value):
    return isinstance(value, str) and value.strip() != ""


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_https(value):
    return isinstance(value, str) and re.fullmatch(r"https://[^\s/]+\.[^\s]+", value) is not None


def date_problem(value):
    """None if value is a YYYY-MM-DD date that is not in the future."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "must be a YYYY-MM-DD date"
    try:
        day = datetime.date.fromisoformat(value)
    except ValueError:
        return "is not a real date"
    if day > datetime.date.today():
        return "is in the future"
    return None


def check_plan(plan, where, seen_plans, problems):
    if not isinstance(plan, dict):
        problems.append("%s: plan must be an object" % where)
        return
    plan_id = plan.get("planId")
    where = "%s plan %s" % (where, plan_id if is_text(plan_id) else "?")

    def bad(text):
        problems.append("%s: %s" % (where, text))

    for key in PLAN_KEYS:
        if key not in plan:
            bad("missing %s" % key)
    if "planId" in plan:
        if not is_text(plan_id):
            bad("planId must be text")
        elif plan_id in seen_plans:
            bad("duplicate planId, also in %s" % seen_plans[plan_id])
        else:
            seen_plans[plan_id] = where
    if "name" in plan and not is_text(plan["name"]):
        bad("name must be text")
    currency = plan.get("currency")
    if "currency" in plan and not (isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency)):
        bad("currency must be a three letter code")
    amount = plan.get("amountMinor")
    if "amountMinor" in plan:
        if not is_int(amount) or not 1 <= amount <= 1_000_000_000:
            bad("amountMinor must be an integer from 1 to 1000000000")
        elif currency == "HUF" and amount % 100:
            bad("amountMinor must be a multiple of 100 for HUF")
    unit = plan.get("unit")
    if "unit" in plan and unit not in tuple(UNITS):
        bad("unit must be day, week, month or year")
    elif "interval" in plan and unit in tuple(UNITS):
        if not is_int(plan["interval"]) or not 1 <= plan["interval"] <= UNITS[unit]:
            bad("interval must be an integer from 1 to %d" % UNITS[unit])
    tax = plan.get("taxIncluded")
    if "taxIncluded" in plan and not (tax is None or isinstance(tax, bool)):
        bad("taxIncluded must be true, false or null")
    if "sourceUrl" in plan and not is_https(plan["sourceUrl"]):
        bad("sourceUrl must be an https link")
    if "checkedOn" in plan and date_problem(plan["checkedOn"]):
        bad("checkedOn %s" % date_problem(plan["checkedOn"]))


def check_service(service, where, seen_services, seen_plans, problems):
    if not isinstance(service, dict):
        problems.append("%s: service must be an object" % where)
        return
    service_id = service.get("serviceId")
    if is_text(service_id):
        where = "%s %s" % (where.split(" #")[0], service_id)

    def bad(text):
        problems.append("%s: %s" % (where, text))

    for key in SERVICE_KEYS:
        if key not in service:
            bad("missing %s" % key)
    if "serviceId" in service:
        if not is_text(service_id):
            bad("serviceId must be text")
        elif service_id in seen_services:
            bad("duplicate serviceId, also in %s" % seen_services[service_id])
        else:
            seen_services[service_id] = where
    if "name" in service and not is_text(service["name"]):
        bad("name must be text")
    aliases = service.get("aliases")
    if "aliases" in service and not (isinstance(aliases, list) and all(map(is_text, aliases))):
        bad("aliases must be a list of text")
    if "category" in service and service["category"] not in CATEGORIES:
        bad("unknown category %r" % (service["category"],))
    if service.get("simpleIcon") is not None and not is_text(service["simpleIcon"]):
        bad("simpleIcon must be text or null")
    if "website" in service and service["website"] is None:
        bad("website is required")
    for key in LINKS:
        if service.get(key) is not None and not is_https(service[key]):
            bad("%s must be an https link" % key)

    steps = service.get("steps")
    checked = service.get("stepsCheckedOn")
    if steps is not None:
        if not isinstance(steps, dict) or set(steps) != {"en", "hu"}:
            bad('steps must have "en" and "hu"')
        else:
            for language in ("en", "hu"):
                items = steps[language]
                if not (isinstance(items, list) and 2 <= len(items) <= 4 and all(map(is_text, items))):
                    bad("steps %s must have 2 to 4 items of text" % language)
        if service.get("helpUrl") is None:
            bad("steps need a helpUrl")
        if checked is None:
            bad("steps need stepsCheckedOn")
    if checked is not None and date_problem(checked):
        bad("stepsCheckedOn %s" % date_problem(checked))

    plans = service.get("plans")
    if "plans" in service:
        if not isinstance(plans, list):
            bad("plans must be a list")
        else:
            for plan in plans:
                check_plan(plan, where, seen_plans, problems)


def no_repeated_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("key %s is written twice in one entry" % key)
        result[key] = value
    return result


def check_hidden(path, seen_services):
    """The problems of the list of hidden logos: ids of services in the files, each once."""
    try:
        with open(path, encoding="utf-8") as f:
            ids = json.load(f)
    except (OSError, ValueError, RecursionError) as error:
        return ["%s: cannot read: %s" % (path, error)]
    if not (isinstance(ids, list) and all(map(is_text, ids))):
        return ["%s: the file must hold a list of service ids" % path]
    problems = ["%s: %s is written twice" % (path, i)
                for i in sorted(set(ids)) if ids.count(i) > 1]
    return problems + ["%s: %s is no service" % (path, i)
                       for i in sorted(set(ids)) if i not in seen_services]


def check_files(paths, hidden=None):
    """Returns (problems, number of services, number of plans)."""
    problems, seen_services, seen_plans = [], {}, {}
    services_count = plans_count = 0
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f, object_pairs_hook=no_repeated_keys)
        except (OSError, ValueError, RecursionError) as error:
            problems.append("%s: cannot read: %s" % (path, error))
            continue
        if not isinstance(data, dict):
            problems.append("%s: the file must hold an object" % path)
            continue
        if data.get("schemaVersion") != 1 or data["schemaVersion"] is True:
            problems.append("%s: schemaVersion must be 1" % path)
        if not (isinstance(data.get("country"), str) and re.fullmatch(r"[A-Z]{2}", data["country"])):
            problems.append("%s: country must be a two letter code" % path)
        if date_problem(data.get("updatedOn")):
            problems.append("%s: updatedOn %s" % (path, date_problem(data.get("updatedOn"))))
        services = data.get("services")
        if not isinstance(services, list):
            problems.append("%s: services must be a list" % path)
            continue
        for number, service in enumerate(services, 1):
            check_service(service, "%s #%d" % (path, number), seen_services, seen_plans, problems)
            services_count += 1
            if isinstance(service, dict) and isinstance(service.get("plans"), list):
                plans_count += len(service["plans"])
    if hidden is not None:
        problems += check_hidden(hidden, seen_services)
    return problems, services_count, plans_count


def main(paths):
    hidden = None
    if paths[:1] == ["--hidden"] and len(paths) > 1:
        hidden, paths = paths[1], paths[2:]
    if not paths:
        print("usage: check.py [--hidden FILE.json] FILE.json ...")
        return 1
    problems, services, plans = check_files(paths, hidden)
    if problems:
        print("\n".join(problems))
        return 1
    print("OK: %d services, %d plans in %d files" % (services, plans, len(paths)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
