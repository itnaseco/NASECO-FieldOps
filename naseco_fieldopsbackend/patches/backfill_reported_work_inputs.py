"""Backfill the new read-only input reconciliation rows without changing source documents."""

import frappe


def execute():
    from naseco_fieldopsbackend.input_reconciliation import refresh_crop_cycle_inputs

    for cycle in frappe.get_all("Crop Cycle", pluck="name"):
        refresh_crop_cycle_inputs(cycle)
