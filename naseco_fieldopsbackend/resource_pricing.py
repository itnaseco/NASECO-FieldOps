"""Field costs use effective Item Prices. Stock valuation and recovery stay in ERPNext."""
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt, getdate

from naseco_fieldopsbackend.uom import get_item_uom_conversion, normalize_uom

PRICE_LIST = "FieldOps Resource Rates"
LINES = (
    ("inputs_used", "item", "quantity_used", "rate"),
    ("provisions", "item", "quantity", "rate"),
    ("labor_details", "service_item", "person_days", "rate_per_person_day"),
)


def currency():
    company = frappe.db.get_single_value("FieldOps Settings", "company")
    return (frappe.db.get_value("Company", company, "default_currency") if company else None) or frappe.defaults.get_global_default("currency")


def ensure_price_list():
    if not frappe.db.exists("Price List", PRICE_LIST) and currency():
        frappe.get_doc(dict(doctype="Price List", price_list_name=PRICE_LIST,
                             buying=1, selling=0, enabled=1, currency=currency())).insert(ignore_permissions=True)


def effective_prices(codes, date):
    prices = defaultdict(list)
    if not codes or not frappe.db.exists("Price List", {"name": PRICE_LIST, "enabled": 1,
                                                         "currency": currency(), "buying": 1}):
        return prices
    expected_currency = currency()
    for p in frappe.get_all("Item Price", filters={"price_list": PRICE_LIST, "item_code": ["in", list(codes)]},
                            fields=["name", "item_code", "uom", "valid_from", "valid_upto", "price_list_rate",
                                    "supplier", "customer", "batch_no", "packing_unit", "currency"]):
        if p.supplier or p.customer or p.batch_no or flt(p.packing_unit) > 1 or p.currency != expected_currency:
            continue
        if (p.valid_from and getdate(p.valid_from) > date) or (p.valid_upto and getdate(p.valid_upto) < date):
            continue
        prices[p.item_code, normalize_uom(p.uom)].append(p)
    return prices


def apply_rates(doc, previous):
    date = getdate(doc.work_date)
    codes = {r.get(item) for table, item, _, _ in LINES for r in doc.get(table) if r.get(item)}
    prices = effective_prices(codes, date)
    missing = []
    for table, item, qty, rate in LINES:
        old = {r.name: r for r in previous.get(table)} if previous else {}
        for row in doc.get(table):
            code = row.get(item)
            unit = normalize_uom(row.get("uom") or "Person Day")
            prior = old.get(row.name)
            unchanged = (prior and prior.get(item) == code and prior.get("uom") == row.get("uom")
                         and getdate(previous.work_date) == date)
            if unchanged and (prior.rate_source or not previous.resource_pricing):
                row.rate_source = prior.rate_source or "Legacy"
                row.set(rate, prior.get(rate))
                row.amount = prior.amount if prior.get(qty) == row.get(qty) else round(flt(row.get(qty)) * flt(row.get(rate)), 2)
                continue
            candidates = prices[code, unit]
            factor = 1
            if code and not candidates and table != "labor_details":
                try:
                    conversion = get_item_uom_conversion(code, unit)
                    candidates = prices[code, conversion.stock_uom]
                    factor = conversion.conversion_factor
                except frappe.ValidationError:
                    candidates = []
            if len(candidates) != 1 or flt(candidates[0].price_list_rate) < 0:
                row.rate_source = None
                row.set(rate, 0)
                row.amount = 0
                missing.append(f"{code or table} ({unit})")
                continue
            row.rate_source = candidates[0].name
            row.set(rate, flt(candidates[0].price_list_rate) * factor)
            row.amount = round(flt(row.get(qty)) * row.get(rate), 2)
    doc.resource_pricing = "Pending" if missing else "Priced"
    if any(r.rate_source == "Legacy" for t, *_ in LINES for r in doc.get(t)) and not missing:
        doc.resource_pricing = "Legacy"
    return [_("Check {0} for {1} on {2}. Exactly one applicable Item Price is required.").format(
        PRICE_LIST, ", ".join(missing), date)] if missing else []


def reconcile(doc, previous):
    # Historical reports keep their original terms through review.
    warnings = apply_rates(doc, previous)
    if not previous or previous.resource_pricing not in (None, "", "Legacy") or any(
        r.rate_source != "Legacy" for t, *_ in LINES for r in doc.get(t)
    ):
        warnings.extend(check_issues(doc))
    doc.resource_exceptions = "\n".join(warnings)
    # A supervisor verifies field work. Only stores can post a stock movement.
    # Retain exceptions for follow-up without changing inventory or recovery.
    return warnings


def posted_issues(dispatches):
    """One posted issue detail may have multiple acknowledgements. Count it once."""
    entries = list({d.stock_entry for d in dispatches if d.stock_entry})
    if not entries:
        return []
    rows = frappe.db.sql("""
        select i.parent, i.name, i.item_code, i.crop_cycle, i.transfer_qty, i.stock_uom, i.uom, i.qty, e.posting_date
        from `tabStock Entry Detail` i join `tabStock Entry` e on e.name=i.parent
        where e.docstatus=1 and e.purpose='Material Issue' and i.parent in %s
    """, (entries,), as_dict=True)
    by_entry = defaultdict(list)
    for row in rows:
        by_entry[row.parent, row.item_code].append(row)
    seen = set()
    posted = []
    for d in dispatches:
        matches = [r for r in by_entry[d.stock_entry, d.item_code]
                   if (not d.stock_entry_detail or d.stock_entry_detail == r.name)
                   and (not r.crop_cycle or r.crop_cycle == d.crop_cycle)]
        if len(matches) != 1 or matches[0].name in seen:
            continue
        row = matches[0]
        seen.add(row.name)
        result = frappe._dict(d)
        result.posting_date = row.posting_date
        result.stock_entry_detail = row.name
        result.stock_qty = flt(row.transfer_qty)
        if d.unit == row.uom:
            result.quantity_dispatched = flt(row.qty)
        else:
            result.unit = row.stock_uom
            result.quantity_dispatched = result.stock_qty
        posted.append(result)
    return posted


def cycle_issues(cycle):
    return posted_issues(frappe.get_all(
        "Stage Input Dispatch", filters={"crop_cycle": cycle, "docstatus": ["!=", 2]},
        fields=["crop_cycle", "stage", "item_code", "unit", "stock_entry", "stock_entry_detail"],
    ))


def check_issues(doc):
    """Only stores posts stock. Check cumulative use against submitted issue lines."""
    requested = defaultdict(float)
    for row in [*doc.inputs_used, *doc.provisions]:
        if row.get("cost_bearer") == "Farmer" or not row.item:
            continue
        if not frappe.db.get_value("Item", row.item, "is_stock_item"):
            continue
        conversion = get_item_uom_conversion(row.item, row.uom)
        requested[row.item, conversion.stock_uom] += flt(row.get("quantity_used") or row.get("quantity")) * conversion.conversion_factor
    if not requested:
        return []
    frappe.db.get_value("Crop Cycle", doc.crop_cycle, "name", for_update=True)
    warnings = []
    from naseco_fieldopsbackend.field_stock import returns_for
    returned = returns_for([doc.crop_cycle])
    posted = cycle_issues(doc.crop_cycle)
    for (code, unit), qty in requested.items():
        available = sum(d.stock_qty for d in posted if d.stage == doc.stage and d.item_code == code)
        available -= sum(r.returned for r in returned if r.stage == doc.stage and r.item_code == code)
        used = 0
        for table, field in (("Reported Work Input", "quantity_used"), ("Reported Work Provision", "quantity")):
            extra = "and coalesce(c.cost_bearer,'Farmer') != 'Farmer'" if field == "quantity" else ""
            rows = frappe.db.sql(f"""
                select c.uom, c.{field} from `tab{table}` c
                join `tabReported Work` w on w.name=c.parent and c.parenttype='Reported Work'
                where w.crop_cycle=%s and w.stage=%s and w.review_status='Accepted'
                  and w.name<>%s and c.item=%s {extra} for update
            """, (doc.crop_cycle, doc.stage, doc.name or "", code))
            for uom, amount in rows:
                used += flt(amount) * get_item_uom_conversion(code, uom).conversion_factor
        if used + qty > available + 0.000001:
            warnings.append(_("{0} ({1}) - net stage issues {2}, other accepted use {3}, "
                              "this report {4}, uncovered quantity {5}.").format(
                code, unit, flt(available, 4), flt(used, 4), flt(qty, 4), flt(used + qty - available, 4)))
    return warnings


def validate_field_issue(doc):
    """Only enforce this policy on issues generated from FieldOps requests."""
    if not doc.get("custom_stage_input_request"):
        return
    if doc.purpose != "Material Issue":
        frappe.throw(_("Use Material Issue for a field request. Transfer to the issuing store separately."))
    from erpnext.stock.utils import get_stock_balance

    required = defaultdict(float)
    for row in doc.get("items"):
        if not row.s_warehouse or row.t_warehouse or flt(row.transfer_qty) <= 0:
            frappe.throw(_("Choose an issuing store and a positive stock quantity on row {0}.").format(row.idx))
        required[row.item_code, row.s_warehouse] += flt(row.transfer_qty)
    for (code, warehouse), qty in sorted(required.items()):
        frappe.db.get_value("Bin", {"item_code": code, "warehouse": warehouse}, "name", for_update=True)
        balance = get_stock_balance(code, warehouse, doc.posting_date, doc.posting_time)
        if qty > flt(balance) + 0.000001:
            frappe.throw(_("Insufficient stock for {0} in {1}. Available {2}, requested {3}.").format(
                code, warehouse, balance, qty))


@frappe.whitelist(methods=["POST"])
def recheck_resources(name):
    """Refresh unresolved prices and issue warnings without unlocking reviewed work."""
    from naseco_fieldopsbackend.input_reconciliation import refresh_crop_cycle_inputs

    doc = frappe.get_doc("Reported Work", name, for_update=True)
    doc.check_permission("write")
    roles = set(frappe.get_roles())
    if not roles.intersection({"System Manager", "Outgrower Manager"}) and frappe.session.user != "Administrator":
        if "Outgrower Supervisor" not in roles or frappe.db.get_value(
            "Outgrower", doc.outgrower, "assigned_supervisor"
        ) != frappe.session.user:
            frappe.throw(_("This report is outside your assigned growers."), frappe.PermissionError)
    if doc.review_status != "Accepted" or not (doc.resource_exceptions or doc.resource_pricing == "Pending"):
        frappe.throw(_("Only accepted work with unresolved resources can be rechecked."))
    previous = frappe.get_doc("Reported Work", name)
    reconcile(doc, previous)
    for table, _, _, rate in LINES:
        frozen = {row.name for row in previous.get(table) if row.rate_source}
        for row in doc.get(table):
            if row.name not in frozen and row.rate_source and row.rate_source != "Legacy":
                frappe.db.set_value(row.doctype, row.name, {
                    rate: row.get(rate), "amount": row.amount, "rate_source": row.rate_source,
                }, update_modified=False)
    doc.db_set({"resource_exceptions": doc.resource_exceptions, "resource_pricing": doc.resource_pricing})
    refresh_crop_cycle_inputs(doc.crop_cycle)
    doc.notify_update()
    return {"name": name, "resource_exceptions": doc.resource_exceptions}
