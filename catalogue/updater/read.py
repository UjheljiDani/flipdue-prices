"""Reading prices out of page text. Page text is data: it is only ever searched.

A Reader has one method, read(page_text, plans) -> {planId: Reading}, so that an AI reader can
take the place of the ones here. Whatever a reader says, the run checks that its quote stands on
the page and holds the amount. A plan a reader is not sure of is left out.
"""
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Protocol

_SPACE = "(?:[ \u00a0\u202f]|&nbsp;)"
_NUMBER = (r"(?:\d{1,3}(?:(?:[.,]|" + _SPACE + r")\d{3}(?!\d))+|\d+)(?:[.,]\d{1,2}(?!\d))?")
_GAP = r"(?:\s|&nbsp;)*"
_BEFORE = r"(?:(?<![A-Za-z])(?:HUF|EUR|USD)|(?<![A-Za-z])[A-Z]{0,3}\$|€|£)"
_AFTER = r"(?:(?:Ft|HUF|EUR|USD|CAD|AUD|GBP|RON|CZK|PLN)\b|€|£|zł|Kč|\$(?:" + _GAP + r"(?:USD|CAD|AUD)\b)?)"
_PRICE = (r"(?<![\d.,])(?:" + _BEFORE + _GAP + _NUMBER + "(?:" + _GAP + _AFTER + ")?|"
          + _NUMBER + _GAP + _AFTER + ")")
_CURRENCIES = {"Ft": "HUF", "€": "EUR", "£": "GBP", "zł": "PLN", "Kč": "CZK", "$": "USD",
               "US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD", "AU$": "AUD"}
MAX_GAP_LINES = 12


@dataclass(frozen=True)
class Reading:
    amount_minor: int
    currency: str
    quote: str  # the piece of page text the amount came from


class Reader(Protocol):
    def read(self, page_text: str, plans: list[dict]) -> dict[str, Reading]: ...


def _minor(number):
    """"3 549,00" -> 354900. Every currency here has two decimal places."""
    decimals = re.search(r"[.,](\d{1,2})$", number)
    whole = number[:decimals.start()] if decimals else number
    whole = re.sub(r"\D", "", whole.replace("&nbsp;", " "))
    return int(whole) * 100 + int((decimals.group(1) if decimals else "0").ljust(2, "0"))


def _parse(price):
    number = re.search(_NUMBER, price)
    before, after = price[:number.start()], price[number.end():]
    signs = [re.sub(r"\s|&nbsp;", "", sign) for sign in (before, after)]
    words = [w for sign in signs for w in re.findall(r"[A-Z]{3}$", sign)]
    sign = words[-1] if words else next(s for s in signs if s)
    return _minor(number.group()), _CURRENCIES.get(sign, sign)


def find_prices(text):
    """[(amount_minor, currency, the words)] for every amount with a currency beside it."""
    return [(*_parse(m.group()), m.group()) for m in re.finditer(_PRICE, text)]


def amounts_in(text):
    """Every number written in the text, as minor units."""
    return {_minor(m.group()) for m in re.finditer(r"(?<![\d.,])" + _NUMBER, text)}


class _Text(HTMLParser):
    HIDDEN = ("script", "style", "template", "noscript", "svg")

    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in self.HIDDEN
        self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def visible_text(html):
    """The page's words, one line per piece, spaces tidied."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _compile(pattern):
    # {price} the amount to take, {other} an amount to step over,
    # {gap} a few lines without any amount in them.
    pattern = pattern.replace("{price}", "(?P<price>" + _PRICE + ")")
    pattern = pattern.replace("{other}", "(?:" + _PRICE + ")")
    pattern = pattern.replace(
        "{gap}", r"(?:(?![^\n]*" + _PRICE + r")[^\n]*\n){0,%d}?" % MAX_GAP_LINES)
    return re.compile(pattern, re.M)


class PatternReader:
    """One rule per planId: {"patterns": [regex, ...]}.

    Every pattern must be found, and everything found must be one and the same price.
    A pattern has {price}, or an (?P<amount>) group with the currency from `currency`.
    `require` lists things that show this is the right country's page.
    """

    def __init__(self, rules, currency=None, require=()):
        self.rules, self.currency, self.require = rules, currency, require
        self.problems = {}

    def read(self, page_text, plans):
        readings = {}
        for plan in plans:
            plan_id = plan["planId"]
            found = self._read_one(plan_id, page_text)
            if isinstance(found, Reading):
                readings[plan_id] = found
            else:
                self.problems[plan_id] = found
        return readings

    def _read_one(self, plan_id, text):
        """A Reading, or why there is none."""
        rule = self.rules.get(plan_id)
        if not rule:
            return "no rule says where this price is"
        if not all(re.search(mark, text, re.M) for mark in self.require):
            return "not found: this is not the page that was expected"
        found = []
        for pattern in rule["patterns"]:
            matches = list(_compile(pattern).finditer(text))
            if not matches:
                return "not found: the page no longer looks as expected"
            for match in matches:
                values = match.groupdict()
                if values.get("price"):
                    found.append(Reading(*_parse(values["price"]), match.group()))
                    continue
                currency = values.get("currency")
                if not currency:
                    named = {m.group("currency") for m in re.finditer(self.currency or r"(?!)", text)}
                    currency = named.pop() if len(named) == 1 else None
                if not currency:
                    return "not found: the currency is not stated"
                found.append(Reading(_minor(values["amount"]),
                                     _CURRENCIES.get(currency, currency), match.group()))
        values = sorted({(r.amount_minor, r.currency) for r in found})
        if len(values) != 1:
            return "the page shows different prices: " + ", ".join(
                "%g %s" % (amount / 100, currency) for amount, currency in values)
        return found[0]


class XboxReader:
    """Microsoft's product catalogue, the data the Game Pass page fills its prices from.

    `products` is {planId: (product id, sku id)}. The price is the regular one (MSRP) of what
    can be bought, not a first-month offer.
    """

    def __init__(self, products):
        self.products = products
        self.problems = {}

    def read(self, page_text, plans):
        readings = {}
        try:
            catalogue = {p["ProductId"]: p for p in json.loads(page_text)["Products"]}
        except (ValueError, KeyError, TypeError, RecursionError):
            catalogue = {}
        for plan in plans:
            product, sku = self.products.get(plan["planId"], (None, None))
            try:
                prices = {(a["OrderManagementData"]["Price"]["MSRP"],
                           a["OrderManagementData"]["Price"]["CurrencyCode"])
                          for s in catalogue[product]["DisplaySkuAvailabilities"]
                          if s["Sku"]["SkuId"] == sku
                          for a in s["Availabilities"]
                          if {"Browse", "Purchase"} <= set(a.get("Actions", ()))
                          and len(a["Actions"]) > 2
                          and a["OrderManagementData"]["Price"]["MSRP"]}
                (msrp, currency), = prices
                quote = '"MSRP":%s' % json.dumps(msrp)
                if quote not in page_text:
                    raise ValueError
                readings[plan["planId"]] = Reading(round(msrp * 100), currency, quote)
            except (KeyError, TypeError, ValueError):
                self.problems[plan["planId"]] = "not found: no single price in the catalogue"
        return readings
