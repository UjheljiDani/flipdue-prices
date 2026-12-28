import json
import unittest

from updater import read
from updater.decide import decide


def plan(plan_id, amount_minor=219000, currency="HUF"):
    return {"planId": plan_id, "name": plan_id, "amountMinor": amount_minor,
            "currency": currency, "checkedOn": "2026-12-22"}


def run(rules, page, plans, **options):
    return read.PatternReader(rules, **options).read(page, plans)


class AmountTest(unittest.TestCase):
    def test_the_ways_amounts_are_written(self):
        for text, expected in (
                ("2190 Ft", (219000, "HUF")), ("2 190 Ft", (219000, "HUF")),
                ("2\u00a0190\u00a0Ft", (219000, "HUF")), ("2.190 Ft", (219000, "HUF")),
                ("2,190 HUF", (219000, "HUF")), ("HUF 2,190", (219000, "HUF")),
                ("3 549,00 Ft", (354900, "HUF")), ("3&nbsp;490,00&nbsp;Ft", (349000, "HUF")),
                ("1890\nHUF", (189000, "HUF")), ("7,99 €", (799, "EUR")), ("€7.99", (799, "EUR")),
                ("$10", (1000, "USD")), ("$10 USD", (1000, "USD")), ("CA$10", (1000, "CAD")),
                ("10 $ CAD", (1000, "CAD"))):
            with self.subTest(text=text):
                found = read.find_prices("csak %s havonta" % text)
                self.assertEqual([(a, c) for a, c, _ in found], [expected])

    def test_a_number_alone_is_not_a_price(self):
        self.assertEqual(read.find_prices("30 days, 2 screens, 2026"), [])

    def test_amounts_in_a_quote(self):
        self.assertIn(219000, read.amounts_in("2 190 Ft"))
        self.assertIn(69000, read.amounts_in('"PRICE_100_MONTHLY": 690,'))
        self.assertIn(359000, read.amounts_in('"MSRP":3590.0'))
        self.assertNotIn(219000, read.amounts_in("12190 Ft"))


class VisibleTextTest(unittest.TestCase):
    def test_scripts_and_styles_are_not_page_text(self):
        html = ("<style>.a{}</style><h3>Alap</h3><script>var x = '9999 Ft'</script>"
                "<p><b>:</b> 3190&nbsp;Ft / hónap</p>")
        self.assertEqual(read.visible_text(html), "Alap\n:\n3190 Ft / hónap")


class PatternReaderTest(unittest.TestCase):
    def test_reading_carries_the_quote(self):
        rules = {"a": {"patterns": ["^Solo\n{price}/hó"]}}
        reading = run(rules, "Solo\n2 190 Ft/hó", [plan("a")])["a"]
        self.assertEqual((reading.amount_minor, reading.currency), (219000, "HUF"))
        self.assertEqual(reading.quote, "Solo\n2 190 Ft/hó")

    def test_offer_next_to_the_regular_price(self):
        rules = {"a": {"patterns": ["Utána {price}/hó"]}}
        page = "Egyéni\n0 Ft 3 hónapra\nUtána 2190 Ft/hó\nmost 990 Ft/hó"
        self.assertEqual(run(rules, page, [plan("a")])["a"].amount_minor, 219000)

    def test_two_prices_for_one_plan_are_not_guessed_between(self):
        rules = {"a": {"patterns": ["Solo {price}"]}}
        reader = read.PatternReader(rules)
        self.assertEqual(reader.read("Solo 990 Ft\nSolo 2190 Ft", [plan("a")]), {})
        self.assertIn("different prices", reader.problems["a"])

    def test_two_places_must_agree_and_both_be_there(self):
        rules = {"a": {"patterns": ["card {price}", "faq {price}"]}}
        self.assertIn("a", run(rules, "card 2190 Ft faq 2 190 Ft", [plan("a")]))
        self.assertEqual(run(rules, "card 2190 Ft faq 2490 Ft", [plan("a")]), {})
        self.assertEqual(run(rules, "card 2190 Ft", [plan("a")]), {})

    def test_redesign_leaves_nothing(self):
        rules = {"a": {"patterns": ["^Solo\n{price}"]}}
        reader = read.PatternReader(rules)
        self.assertEqual(reader.read("All new plans! From 2190 Ft", [plan("a")]), {})
        self.assertIn("not found", reader.problems["a"])

    def test_names_inside_longer_names(self):
        rules = {"std": {"patterns": ["^Standard\n{gap}{price}"]},
                 "ads": {"patterns": ["^Standard with ads\n{gap}{price}"]}}
        page = "Standard with ads\nfull HD\n2590 Ft\nStandard\nfull HD\n3190 Ft"
        readings = run(rules, page, [plan("std"), plan("ads")])
        self.assertEqual(readings["std"].amount_minor, 319000)
        self.assertEqual(readings["ads"].amount_minor, 259000)

    def test_a_gap_never_skips_over_a_price(self):
        rules = {"a": {"patterns": ["^Solo\n{gap}{price}/év"]}}
        self.assertEqual(run(rules, "Solo\n990 Ft/hó\nDuo\n9900 Ft/év", [plan("a")]), {})

    def test_us_page_is_read_as_us_prices(self):
        rules = {"a": {"patterns": ["^Solo\n{price}"]}}
        reading = run(rules, "Solo\n$10", [plan("a")])["a"]
        self.assertEqual(decide(plan("a"), reading, "2026-12-23").kind, "wrong_currency")

    def test_named_groups_with_the_currency_elsewhere_on_the_page(self):
        rules = {"a": {"patterns": ['"PRICE_100": (?P<amount>\\d+)']}}
        page = '{"COUNTRY_CODE": "HU", "CURRENCY_CODE": "HUF", "PRICE_100": 690}'
        options = dict(currency='"CURRENCY_CODE": "(?P<currency>[A-Z]{3})"',
                       require=['"COUNTRY_CODE": "HU"'])
        reading = run(rules, page, [plan("a")], **options)["a"]
        self.assertEqual((reading.amount_minor, reading.currency), (69000, "HUF"))
        self.assertEqual(run(rules, page.replace('"HU",', '"US",'), [plan("a")], **options), {})

    def test_only_the_plans_asked_for(self):
        rules = {"a": {"patterns": ["{price}"]}, "b": {"patterns": ["{price}"]}}
        self.assertEqual(list(run(rules, "5 Ft", [plan("b")])), ["b"])


def xbox_page(*availabilities, sku="000C"):
    return json.dumps({"Products": [{"ProductId": "CFQ1", "DisplaySkuAvailabilities": [
        {"Sku": {"SkuId": sku}, "Availabilities": list(availabilities)}]}]},
        separators=(",", ":"))


def offer(msrp, currency="HUF", actions=("Browse", "Details", "Purchase")):
    return {"Actions": list(actions), "OrderManagementData": {"Price": {
        "CurrencyCode": currency, "ListPrice": 350.0, "MSRP": msrp}}}


class XboxReaderTest(unittest.TestCase):
    reader = read.XboxReader({"a": ("CFQ1", "000C")})

    def test_the_regular_price_of_the_sku_on_sale(self):
        page = xbox_page(offer(9890.0, actions=("Details", "Gift")), {"Actions": ["Redeem"]},
                         offer(3590.0))
        reading = self.reader.read(page, [plan("a")])["a"]
        self.assertEqual((reading.amount_minor, reading.currency), (359000, "HUF"))
        self.assertIn(reading.quote, page)

    def test_nothing_on_sale_or_two_prices_or_bad_data(self):
        for page in (xbox_page(), xbox_page(offer(3590.0), offer(3990.0)), "<html>", "{}",
                     xbox_page(offer(3590.0), sku="0002")):
            self.assertEqual(self.reader.read(page, [plan("a")]), {}, page)


if __name__ == "__main__":
    unittest.main()
