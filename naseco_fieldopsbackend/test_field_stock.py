from datetime import date
from unittest import TestCase

import frappe

from naseco_fieldopsbackend.field_stock import balances


class TestFieldStock(TestCase):
    def event(self, day, kind, quantity, stage="Planting"):
        return (frappe._dict(crop_cycle="C", stage=stage, item_code="Seed",
                             posting_date=date(2026, 12, day)), kind, quantity)

    def test_opening_pending_and_partial_return(self):
        events = [self.event(1, "issued", 100), self.event(2, "consumed", 15),
                  self.event(3, "consumed", 20), self.event(4, "returned", 10),
                  self.event(4, "pending", 25), self.event(5, "issued", 80)]
        row, = balances(events, date(2026, 12, 3), date(2026, 12, 4))
        self.assertEqual((row.opening, row.consumed, row.returned, row.pending, row.balance),
                         (85, 20, 10, 25, 55))

    def test_shortfalls_do_not_offset_another_stage(self):
        rows = balances([self.event(1, "issued", 30), self.event(2, "consumed", 10, "Flowering")])
        self.assertEqual({r.stage: r.balance for r in rows}, {"Planting": 30, "Flowering": -10})
