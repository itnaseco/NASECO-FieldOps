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
    values = defaultdict(lambda: {"planned": 0.0, "issued": 0.0, "returned": 0.0, "reported": 0.0, "accepted": 0.0, "reported_cost": 0.0, "verified_cost": 0.0, "resource_type": "Stock Input"})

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
    from naseco_fieldopsbackend.resource_pricing import cycle_issues
    for dispatch in cycle_issues(crop_cycle):
        key = (stage_names.get(dispatch.stage, ""), dispatch.item_code, dispatch.unit or "")
        values[key]["issued"] += dispatch.quantity_dispatched

    from naseco_fieldopsbackend.field_stock import returns_for
    from naseco_fieldopsbackend.uom import get_item_uom_conversion
    for r in returns_for([crop_cycle]):
        unit = r.unit
        matching = [k for k in values if k[:2] == (stage_names.get(r.stage, ""), r.item_code) and values[k]["issued"]]
        if len(matching) == 1:
            unit = matching[0][2]
        factor = get_item_uom_conversion(r.item_code, unit).conversion_factor
        values[(stage_names.get(r.stage, ""), r.item_code, unit)]["returned"] += r.returned / factor

    reports = frappe.get_all(
        "Reported Work", filters={"crop_cycle": crop_cycle, "review_status": ["in", ["Reported", "Accepted"]]},
        fields=["name", "stage", "stage_activity", "activity", "review_status", "worked_polygon"],
    )
    reported_planting_polygons = []
    accepted_planting_polygons = []
    provisions = {}
    activity_groups = {}
    resources = defaultdict(lambda: {"reported": 0.0, "accepted": 0.0, "reported_cost": 0.0, "verified_cost": 0.0})
    scheduled = {row.name: row for row in frappe.get_all(
        "Stage Activity", filters={"crop_cycle": crop_cycle},
        fields=["name", "title", "activity_template", "stage"])}
    for report in reports:
        scheduled_activity = scheduled.get(report.stage_activity) if report.stage_activity else None
        activity_name = (scheduled_activity.title if scheduled_activity else report.activity or "Unscheduled work").strip()
        activity_template = scheduled_activity.activity_template if scheduled_activity else None
        key = (report.stage or "", report.stage_activity or "", activity_template or "", activity_name.casefold())
        group = activity_groups.setdefault(key, {
            "stage": report.stage, "stage_activity": report.stage_activity,
            "activity_template": activity_template, "activity_name": activity_name,
            "reported_polygons": [], "accepted_polygons": [], "report_count": 0, "accepted_count": 0})
        group["report_count"] += 1
        if report.review_status == "Accepted":
            group["accepted_count"] += 1
        if report.worked_polygon:
            worked = _points(report.worked_polygon)
            group["reported_polygons"].append(worked)
            if report.review_status == "Accepted":
                group["accepted_polygons"].append(worked)
        if report.stage in planting_stages and report.worked_polygon and _is_planting_work(activity_name, activity_template):
            polygon = _points(report.worked_polygon)
            reported_planting_polygons.append(polygon)
            if report.review_status == "Accepted":
                accepted_planting_polygons.append(polygon)
        for provision in frappe.get_all(
            "Reported Work Provision", filters={"parent": report.name, "parentfield": "provisions"},
            fields=["provision_name", "item", "quantity", "uom", "amount", "cost_bearer"],
        ):
            label = (provision.provision_name or "").strip()
            unit = (provision.uom or "").strip()
            if not label or not unit:
                continue
            item = provision.item if frappe.db.has_column("Reported Work Provision", "item") else None
            bearer = provision.cost_bearer or "Farmer"
            amount = flt(provision.amount)
            key = (item or label.casefold(), unit.casefold(), bearer)
            if key not in provisions:
                provisions[key] = {"provision_name": label, "item": item, "uom": unit,
                                   "quantity": 0.0, "amount": 0.0, "cost_bearer": bearer}
            provisions[key]["quantity"] += flt(provision.quantity)
            provisions[key]["amount"] += amount
            if bearer != "Farmer" and item and frappe.db.get_value("Item", item, "is_stock_item"):
                stock_key = (stage_names.get(report.stage, ""), item, unit)
                values[stock_key]["reported"] += flt(provision.quantity)
                values[stock_key]["reported_cost"] += amount
                values[stock_key]["resource_type"] = "Stock Provision"
                if report.review_status == "Accepted":
                    values[stock_key]["accepted"] += flt(provision.quantity)
                    values[stock_key]["verified_cost"] += amount
            else:
                resource_key = (stage_names.get(report.stage, ""), item or "", label, unit, bearer, "Provision")
                resources[resource_key]["reported"] += flt(provision.quantity)
                resources[resource_key]["reported_cost"] += amount
                if report.review_status == "Accepted":
                    resources[resource_key]["accepted"] += flt(provision.quantity)
                    resources[resource_key]["verified_cost"] += amount
        for labor in frappe.get_all(
            "Reported Work Labor", filters={"parent": report.name, "parentfield": "labor_details"},
            fields=["service_item", "labor_role", "headcount", "person_days", "amount", "cost_bearer"],
        ):
            item = labor.service_item or ""
            unit = "Person Day" if item else "Worker (legacy)"
            quantity = flt(labor.person_days) if item else flt(labor.headcount)
            resource_key = (stage_names.get(report.stage, ""), item, labor.labor_role or item,
                            unit, labor.cost_bearer or "Farmer", "Labour Service" if item else "Legacy Labour")
            resources[resource_key]["reported"] += quantity
            resources[resource_key]["reported_cost"] += flt(labor.amount)
            if report.review_status == "Accepted":
                resources[resource_key]["accepted"] += quantity
                resources[resource_key]["verified_cost"] += flt(labor.amount)
        for input_row in frappe.get_all(
            "Reported Work Input", filters={"parent": report.name},
            fields=["item", "uom", "quantity_used", "amount"],
        ):
            if not input_row.item:
                continue
            key = (stage_names.get(report.stage, ""), input_row.item, input_row.uom or "")
            values[key]["reported_cost"] += flt(input_row.amount)
            values[key]["reported"] += flt(input_row.quantity_used)
            if report.review_status == "Accepted":
                values[key]["verified_cost"] += flt(input_row.amount)
                values[key]["accepted"] += flt(input_row.quantity_used)

    frappe.db.delete("Crop Cycle Input Reconciliation", {"parent": crop_cycle})
    for idx, ((stage, item, uom), totals) in enumerate(sorted(values.items()), 1):
        frappe.get_doc({
            "doctype": "Crop Cycle Input Reconciliation",
            "parent": crop_cycle, "parenttype": "Crop Cycle", "parentfield": "input_reconciliation",
            "idx": idx, "stage_name": stage, "item": item, "uom": uom,
            "planned_qty": totals["planned"], "issued_qty": totals["issued"],
            "reported_qty": totals["reported"], "verified_qty": totals["accepted"],
            "field_balance": totals["issued"] - totals["accepted"] - totals["returned"],
            "plan_variance": totals["accepted"] - totals["planned"],
            "outside_plan": not bool(totals["planned"]),
            "resource_type": totals["resource_type"],
            "reported_cost": totals["reported_cost"], "verified_cost": totals["verified_cost"],
        }).insert(ignore_permissions=True)

    for idx, ((stage, item, label, uom, bearer, category), totals) in enumerate(sorted(resources.items()), len(values) + 1):
        frappe.get_doc({
            "doctype": "Crop Cycle Input Reconciliation",
            "parent": crop_cycle, "parenttype": "Crop Cycle", "parentfield": "input_reconciliation",
            "idx": idx, "stage_name": stage, "item": item or None, "description": label,
            "uom": uom if item else None, "resource_type": category,
            "cost_bearer": bearer, "reported_qty": totals["reported"],
            "verified_qty": totals["accepted"], "reported_cost": totals["reported_cost"],
            "verified_cost": totals["verified_cost"], "outside_plan": 1,
        }).insert(ignore_permissions=True)

    if frappe.db.table_exists("Crop Cycle Activity Actual") and frappe.get_meta("Crop Cycle").has_field("activity_actuals"):
        frappe.db.delete("Crop Cycle Activity Actual", {"parent": crop_cycle, "parentfield": "activity_actuals"})
        for idx, group in enumerate(activity_groups.values(), 1):
            frappe.get_doc({
                "doctype": "Crop Cycle Activity Actual", "parent": crop_cycle,
                "parenttype": "Crop Cycle", "parentfield": "activity_actuals", "idx": idx,
                "stage": group["stage"], "stage_activity": group["stage_activity"],
                "activity_template": group["activity_template"], "activity_name": group["activity_name"],
                "reported_area_ha": _union_area(group["reported_polygons"]),
                "accepted_area_ha": _union_area(group["accepted_polygons"]),
                "report_count": group["report_count"], "accepted_count": group["accepted_count"],
            }).insert(ignore_permissions=True)

    # Provision totals are informational and never modify the stock ledger.
    if frappe.get_meta("Crop Cycle").has_field("other_provisions"):
        frappe.db.delete("Reported Work Provision", {"parent": crop_cycle, "parentfield": "other_provisions"})
        for idx, row in enumerate((provisions[key] for key in sorted(provisions)), 1):
            frappe.get_doc({
                "doctype": "Reported Work Provision",
                "parent": crop_cycle, "parenttype": "Crop Cycle", "parentfield": "other_provisions",
                "idx": idx, "rate": row["amount"] / row["quantity"] if row["quantity"] else 0, **row,
            }).insert(ignore_permissions=True)

    # Union avoids double-counting overlapping partial planting walks.
    frappe.db.set_value("Crop Cycle", crop_cycle, {
        "reported_planting_area_ha": round(_hectares(unary_union(reported_planting_polygons)), 4)
        if reported_planting_polygons else 0,
        "verified_planting_area_ha": round(_hectares(unary_union(accepted_planting_polygons)), 4)
        if accepted_planting_polygons else 0,
    }, update_modified=False)


def _is_planting_work(activity_name, activity_template):
    identity = f"{activity_template or ''} {activity_name or ''}".casefold()
    return any(term in identity for term in ("planting", "sowing", "seeding"))


def _union_area(polygons):
    return round(_hectares(unary_union(polygons)), 4) if polygons else 0.0


def backfill_reported_work_rollups():
    """Rebuild derived rows for previously saved reports."""
    if not frappe.db.table_exists("Crop Cycle Activity Actual"):
        return
    cycles = frappe.get_all("Reported Work", fields=["crop_cycle"], group_by="crop_cycle")
    for row in cycles:
        if row.crop_cycle:
            refresh_crop_cycle_inputs(row.crop_cycle)
            frappe.db.commit()
