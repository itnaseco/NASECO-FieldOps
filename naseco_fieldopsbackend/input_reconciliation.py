"""Read-only Crop Cycle input totals derived from the plan, stock and work reports."""

from collections import defaultdict

import frappe
from frappe.utils import flt
from shapely.ops import unary_union

from naseco_fieldopsbackend.naseco_fieldopsbackend.doctype.reported_work.reported_work import _hectares, _points


def refresh_crop_cycle_inputs_from_stock(stock_entry):
    cycles = frappe.get_all(
        "Stage Input Dispatch", filters={"stock_entry": stock_entry}, pluck="crop_cycle"
    )
    for cycle in set(filter(None, cycles)):
        refresh_crop_cycle_inputs(cycle)


def refresh_crop_cycle_inputs(crop_cycle):
    if not crop_cycle or not frappe.db.exists("Crop Cycle", crop_cycle):
        return
    if not frappe.db.has_column("Crop Cycle Input Reconciliation", "planned_qty"):
        return  # Allows code rollout before bench migrate.

    # Serialize competing report/dispatch updates for the same cycle.
    frappe.db.sql("select name from `tabCrop Cycle` where name = %s for update", crop_cycle)
    values = defaultdict(lambda: {"planned": 0.0, "issued": 0.0, "reported": 0.0, "accepted": 0.0})

    stage_names = dict(frappe.get_all(
        "Crop Cycle Stage", filters={"crop_cycle": crop_cycle},
        fields=["name", "stage_name"], as_list=True,
    ))
    planting_stages = set(frappe.get_all(
        "Crop Cycle Stage", filters={"crop_cycle": crop_cycle, "stage_code": "PLANTING"},
        pluck="name",
    ))

    for plan in frappe.get_all(
        "Crop Cycle Planned Input", filters={"parent": crop_cycle},
        fields=["stage_name", "item_code", "uom", "planned_qty"],
    ):
        if plan.item_code:
            key = ((plan.stage_name or "").strip(), plan.item_code, plan.uom or "")
            values[key]["planned"] += flt(plan.planned_qty)

    # Only submitted stock movements count as issued. Draft dispatches are visible
    # on their source documents but must never be counted as physical stock.
    dispatches = frappe.get_all(
        "Stage Input Dispatch", filters={"crop_cycle": crop_cycle, "docstatus": ["!=", 2]},
        fields=["stage", "item_code", "unit", "quantity_dispatched", "stock_entry"],
    )
    posted = {}
    for dispatch in dispatches:
        entry = dispatch.stock_entry
        if not entry:
            continue
        if entry not in posted:
            posted[entry] = frappe.db.get_value("Stock Entry", entry, "docstatus") == 1
        if posted[entry] and dispatch.item_code:
            key = (stage_names.get(dispatch.stage, ""), dispatch.item_code, dispatch.unit or "")
            values[key]["issued"] += flt(dispatch.quantity_dispatched)

    reports = frappe.get_all(
        "Reported Work", filters={"crop_cycle": crop_cycle, "review_status": ["!=", "Rejected"]},
        fields=["name", "stage", "review_status", "worked_polygon"],
    )
    reported_planting_polygons = []
    accepted_planting_polygons = []
    provisions = {}
    for report in reports:
        if report.stage in planting_stages and report.worked_polygon:
            polygon = _points(report.worked_polygon)
            reported_planting_polygons.append(polygon)
            if report.review_status == "Accepted":
                accepted_planting_polygons.append(polygon)
        for provision in frappe.get_all(
            "Reported Work Provision", filters={"parent": report.name, "parentfield": "provisions"},
            fields=["provision_name", "quantity", "uom"],
        ):
            label = (provision.provision_name or "").strip()
            unit = (provision.uom or "").strip()
            if not label or not unit:
                continue
            key = (label.casefold(), unit.casefold())
            if key not in provisions:
                provisions[key] = {"provision_name": label, "uom": unit, "quantity": 0.0}
            provisions[key]["quantity"] += flt(provision.quantity)
        for input_row in frappe.get_all(
            "Reported Work Input", filters={"parent": report.name},
            fields=["item", "uom", "quantity_used"],
        ):
            if not input_row.item:
                continue
            key = (stage_names.get(report.stage, ""), input_row.item, input_row.uom or "")
            values[key]["reported"] += flt(input_row.quantity_used)
            if report.review_status == "Accepted":
                values[key]["accepted"] += flt(input_row.quantity_used)

    frappe.db.delete("Crop Cycle Input Reconciliation", {"parent": crop_cycle})
    for idx, ((stage, item, uom), totals) in enumerate(sorted(values.items()), 1):
        frappe.get_doc({
            "doctype": "Crop Cycle Input Reconciliation",
            "parent": crop_cycle, "parenttype": "Crop Cycle", "parentfield": "input_reconciliation",
            "idx": idx, "stage_name": stage, "item": item, "uom": uom,
            "planned_qty": totals["planned"], "issued_qty": totals["issued"],
            "reported_qty": totals["reported"], "verified_qty": totals["accepted"],
            "field_balance": totals["issued"] - totals["accepted"],
            "plan_variance": totals["accepted"] - totals["planned"],
            "outside_plan": not bool(totals["planned"]),
        }).insert(ignore_permissions=True)

    # Provision totals are informational and never modify the stock ledger.
    if frappe.db.has_column("Reported Work Provision", "provision_name") and frappe.db.has_column("Crop Cycle", "other_provisions"):
        frappe.db.delete("Reported Work Provision", {"parent": crop_cycle, "parentfield": "other_provisions"})
        for idx, row in enumerate((provisions[key] for key in sorted(provisions)), 1):
            frappe.get_doc({
                "doctype": "Reported Work Provision",
                "parent": crop_cycle, "parenttype": "Crop Cycle", "parentfield": "other_provisions",
                "idx": idx, **row,
            }).insert(ignore_permissions=True)

    # Union avoids double-counting overlapping partial planting walks.
    frappe.db.set_value("Crop Cycle", crop_cycle, {
        "reported_planting_area_ha": round(_hectares(unary_union(reported_planting_polygons)), 4)
        if reported_planting_polygons else 0,
        "verified_planting_area_ha": round(_hectares(unary_union(accepted_planting_polygons)), 4)
        if accepted_planting_polygons else 0,
    }, update_modified=False)
