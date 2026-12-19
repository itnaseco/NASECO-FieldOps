"""Non-posting tests for FieldOps resource pricing and stock controls."""
from collections import defaultdict
from unittest import TestCase
from unittest.mock import patch

import frappe

from naseco_fieldopsbackend import resource_pricing as pricing


class TestResourcePricing(TestCase):
    def report(self):
        return frappe._dict(
            work_date="2026-12-01", inputs_used=[], labor_details=[],
            provisions=[frappe.get_doc(dict(doctype="Reported Work Provision", name="one", item="Fuel", quantity=3, uom="Litre", rate=999))],
        )

    def test_rate_is_authoritative_and_frozen(self):
        prices = defaultdict(list)
        prices["Fuel", "Litre"].append(frappe._dict(name="price-a", price_list_rate=10))
        doc = self.report()
        with patch.object(pricing, "effective_prices", return_value=prices):
            self.assertFalse(pricing.apply_rates(doc, None))
            self.assertEqual(doc.provisions[0].amount, 30)
            prices["Fuel", "Litre"][0].price_list_rate = 20
            updated = self.report()
            pricing.apply_rates(updated, doc)
            self.assertEqual(updated.provisions[0].rate, 10)
            updated.work_date = "2026-12-02"
            pricing.apply_rates(updated, doc)
            self.assertEqual(updated.provisions[0].rate, 20)

    def test_legacy_amount_survives_review(self):
        previous = self.report()
        previous.provisions[0].amount = 44
        doc = self.report()
        with patch.object(pricing, "effective_prices", return_value=defaultdict(list)):
            pricing.apply_rates(doc, previous)
        self.assertEqual(doc.provisions[0].amount, 44)
        self.assertEqual(doc.resource_pricing, "Legacy")

    def test_ambiguous_prices_keep_pending(self):
        prices = defaultdict(list)
        prices["Fuel", "Litre"] = [frappe._dict(), frappe._dict()]
        doc = self.report()
        with patch.object(pricing, "effective_prices", return_value=prices):
            self.assertTrue(pricing.apply_rates(doc, None))
        self.assertEqual(doc.resource_pricing, "Pending")
        self.assertEqual(doc.provisions[0].amount, 0)

    def test_one_stock_line_counts_once(self):
        line = frappe._dict(parent="issue", name="detail", item_code="Fuel", stock_uom="Litre",
                            transfer_qty=10, uom="Litre", qty=10)
        dispatch = frappe._dict(stock_entry="issue", stock_entry_detail="detail",
                                item_code="Fuel", unit="Litre")
        with patch.object(frappe.db, "sql", return_value=[line]):
            self.assertEqual(len(pricing.posted_issues([dispatch, dispatch])), 1)
        with patch.object(frappe.db, "sql", return_value=[]):
            self.assertFalse(pricing.posted_issues([dispatch]))

    def test_field_acceptance_retains_unresolved_resources(self):
        doc = self.report()
        doc.review_status = "Accepted"
        with patch.object(pricing, "apply_rates", return_value=["Missing labour price"]), patch.object(
            pricing, "check_issues", return_value=["Fuel shortfall"]
        ):
            pricing.reconcile(doc, None)
        self.assertEqual(doc.review_status, "Accepted")
        self.assertEqual(doc.resource_exceptions.splitlines(), ["Missing labour price", "Fuel shortfall"])
