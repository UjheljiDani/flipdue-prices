import unittest

from updater.decide import decide
from updater.read import Reading

PLAN = {"planId": "x-std", "name": "Standard", "amountMinor": 219000, "currency": "HUF",
        "checkedOn": "2026-12-22"}
TODAY = "2026-12-23"


def reading(amount_minor, currency="HUF"):
    return Reading(amount_minor, currency, "Standard 2190 Ft")


class DecideTest(unittest.TestCase):
    def kind(self, amount_minor, currency="HUF"):
        return decide(PLAN, reading(amount_minor, currency), TODAY).kind

    def test_same_amount_and_currency(self):
        self.assertEqual(self.kind(219000), "same")

    def test_changed(self):
        self.assertEqual(self.kind(249000), "changed")

    def test_exactly_half_up_or_down_is_changed_not_odd(self):
        self.assertEqual(self.kind(328500), "changed")
        self.assertEqual(self.kind(109500), "changed")

    def test_more_than_half_up_or_down_is_odd(self):
        self.assertEqual(self.kind(328600), "odd")
        self.assertEqual(self.kind(109400), "odd")
        self.assertEqual(self.kind(0), "odd")

    def test_other_currency_is_never_a_price_change(self):
        self.assertEqual(self.kind(1000, "USD"), "wrong_currency")
        self.assertEqual(self.kind(219000, "USD"), "wrong_currency")

    def test_nothing_read(self):
        self.assertEqual(decide(PLAN, None, TODAY).kind, "not_found")

    def test_only_same_gives_a_new_date_and_the_plan_is_left_alone(self):
        before = dict(PLAN)
        self.assertEqual(decide(PLAN, reading(219000), TODAY).checked_on, TODAY)
        for other in (reading(249000), reading(999999999), reading(1000, "USD"), None):
            self.assertIsNone(decide(PLAN, other, TODAY).checked_on)
        self.assertEqual(PLAN, before)

    def test_a_date_never_moves_back(self):
        plan = dict(PLAN, checkedOn="2027-01-05")
        self.assertIsNone(decide(plan, reading(219000), TODAY).checked_on)


if __name__ == "__main__":
    unittest.main()
