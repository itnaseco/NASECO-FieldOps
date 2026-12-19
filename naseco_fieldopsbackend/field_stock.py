"""Field custody in stock units. Only submitted ERPNext vouchers move inventory."""
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from naseco_fieldopsbackend.uom import get_item_uom_conversion

LINK = "custom_field_return_dispatch"


def returns_for(cycles):
    if not cycles or not frappe.db.has_column("Stock Entry Detail", LINK):
        return []
    return frappe.db.sql("""
        select d.crop_cycle, d.stage, d.name as dispatch, d.stock_entry as issue,
               d.stock_entry_detail as issue_line, s.name as receipt, s.posting_date,
               i.item_code, i.stock_uom as unit, i.transfer_qty as returned,
               i.t_warehouse as warehouse, i.batch_no, i.serial_and_batch_bundle as bundle,
               i.name as receipt_line
        from `tabStock Entry Detail` i
        join `tabStock Entry` s on s.name=i.parent and s.docstatus=1 and s.purpose='Material Receipt'
        join `tabStage Input Dispatch` d on d.name=i.custom_field_return_dispatch
        where d.crop_cycle in %s
        order by s.posting_date desc, s.name, i.idx
    """, (list(cycles),), as_dict=True)


def movements(cycles):
    """Load the complete history so date filters can carry forward opening balances."""
    from naseco_fieldopsbackend.resource_pricing import posted_issues

    issues = posted_issues(frappe.get_all("Stage Input Dispatch",
        filters={"crop_cycle": ["in", list(cycles)], "docstatus": ["!=", 2]},
        fields=["name", "crop_cycle", "stage", "item_code", "unit", "stock_entry", "stock_entry_detail"]))
    for d in issues:
        yield d, "issued", d.stock_qty
    for r in returns_for(cycles):
        yield r, "returned", r.returned
    for table, field in (("Reported Work Input", "quantity_used"), ("Reported Work Provision", "quantity")):
        extra = "and coalesce(nullif(c.cost_bearer,''),'Farmer') != 'Farmer'" if field == "quantity" else ""
        rows = frappe.db.sql(f"""
            select w.crop_cycle, w.stage, w.work_date as posting_date, w.review_status,
                   c.item as item_code, c.uom, c.{field} as qty
            from `tabReported Work` w join `tab{table}` c
              on c.parent=w.name and c.parenttype='Reported Work'
            join `tabItem` it on it.name=c.item and it.is_stock_item=1
            where w.crop_cycle in %s and w.docstatus<2 and w.review_status in ('Accepted','Reported')
            {extra}
        """, (list(cycles),), as_dict=True)
        factors = {}
        for r in rows:
            key = (r.item_code, r.uom)
            if key not in factors:
                factors[key] = get_item_uom_conversion(*key).conversion_factor
            yield r, "consumed" if r.review_status == "Accepted" else "pending", flt(r.qty) * factors[key]


def balances(events, start=None, end=None):
    totals = defaultdict(lambda: frappe._dict(opening=0., issued=0., returned=0., consumed=0., pending=0.))
    for row, kind, qty in events:
        day = getdate(row.posting_date)
        if end and day > end:
            continue
        key = (row.crop_cycle, row.stage, row.item_code)
        if start and day < start:
            if kind != "pending":
                totals[key].opening += qty if kind == "issued" else -qty
        else:
            totals[key][kind] += qty
    for (cycle, stage, code), values in totals.items():
        values.update(dict(crop_cycle=cycle, stage=stage, item_code=code))
        values.balance = flt(values.opening + values.issued - values.consumed - values.returned, 6)
        values.status = _("Shortfall") if values.balance < 0 else (_("Outstanding") if values.balance else _("Balanced"))
    return list(totals.values())


def run_report(filters=None, returns_only=False):
    f = frappe._dict(filters or {})
    if not set(frappe.get_roles()).intersection({"System Manager", "Outgrower Manager",
            "Outgrower Supervisor", "FieldOps Stores User", "FieldOps Finance Approver"}):
        frappe.throw(_("Field stock report access required."), frappe.PermissionError)
    if any(not isinstance(v, (str, int, bool, type(None))) for v in f.values()):
        frappe.throw(_("Select individual filter values."))
    start = getdate(f.from_date) if f.from_date else None
    end = getdate(f.to_date) if f.to_date else None
    if start and end and start > end:
        frappe.throw(_("From date cannot follow the end date."))
    scope = {k: f[k] for k in ("season", "plot") if f.get(k)}
    if f.crop_cycle:
        scope["name"] = f.crop_cycle
    cycles = {r.name: r for r in frappe.get_list("Crop Cycle", filters=scope,
              fields=["name", "season", "plot"], limit_page_length=0)}
    plots = dict(frappe.get_all("Farm Plot", filters={"name": ["in", list({r.plot for r in cycles.values()})]},
                 fields=["name", "outgrower"], as_list=True)) if cycles else {}
    if f.outgrower:
        cycles = {k:v for k,v in cycles.items() if plots.get(v.plot) == f.outgrower}
    fields = [
        ("season", "Season", "Season"), ("outgrower", "Outgrower", "Outgrower"),
        ("plot", "Plot", "Farm Plot"), ("crop_cycle", "Crop cycle", "Crop Cycle"),
        ("stage", "Stage", "Crop Cycle Stage"), ("item_name", "Item name", "Data"),
        ("item_code", "Item", "Item"), ("unit", "Unit", "Data"),
    ]
    if returns_only:
        fields = [("posting_date", "Return date", "Date"), ("receipt", "Receipt", "Stock Entry")] + fields + [
            ("returned", "Returned", "Float"), ("warehouse", "Received into", "Warehouse"),
            ("dispatch", "Dispatch", "Stage Input Dispatch"), ("issue", "Original issue", "Stock Entry"),
            ("batch_no", "Batch", "Batch"), ("bundle", "Serial / batch bundle", "Serial and Batch Bundle")]
    else:
        fields += [(k, label, "Float") for k, label in (("opening","Opening"), ("issued","Issued"),
            ("consumed","Accepted use"), ("returned","Returned"), ("balance","Closing"), ("pending","Pending use"))]
        fields.append(("status","Balance status","Data"))
    columns = []
    for key, title, kind in fields:
        link = kind not in ("Data", "Date", "Float")
        columns.append(dict(fieldname=key, label=_(title), fieldtype="Link" if link else kind,
                            options=kind if link else None, width=115 if kind in ("Date","Float") else 170))
    if not cycles:
        return columns, []
    rows = returns_for(cycles) if returns_only else balances(movements(cycles), start, end)
    codes = list({r.item_code for r in rows})
    items = {r.name:r for r in frappe.get_all("Item", filters={"name":["in",codes]},
             fields=["name","item_name","stock_uom"])} if codes else {}
    result = []
    for r in rows:
        if any(f.get(k) and f[k] != r.get(k) for k in ("stage", "item_code")):
            continue
        if returns_only:
            if (start and r.posting_date < start) or (end and r.posting_date > end):
                continue
            if (f.dispatch and f.dispatch != r.dispatch) or (f.warehouse and f.warehouse != r.warehouse):
                continue
        elif cint(f.exceptions_only) and r.balance >= 0:
            continue
        cycle = cycles[r.crop_cycle]
        item = items[r.item_code]
        r.update(dict(season=cycle.season, plot=cycle.plot, outgrower=plots.get(cycle.plot),
                 item_name=item.item_name, unit=item.stock_uom))
        result.append(r)
    if not returns_only:
        result.sort(key=lambda r: (r.balance >= 0, r.crop_cycle, r.stage or "", r.item_code))
    return columns, result

def batch_quantities(row, qty):
    from erpnext.stock.serial_batch_bundle import get_batches_from_bundle
    bundle = row.get("serial_and_batch_bundle") or row.get("bundle")
    if bundle:
        return {k: abs(flt(v)) for k, v in dict(get_batches_from_bundle(bundle)).items()}
    return {row.batch_no: qty} if row.batch_no else {}


def validate_returns(doc, method=None):
    rows = [r for r in doc.items if r.get(LINK)]
    if not rows:
        return
    if doc.purpose != "Material Receipt":
        frappe.throw(_("Field returns must use Material Receipt."))
    by_issue, by_stage, by_batch = defaultdict(float), defaultdict(float), defaultdict(float)
    cycles = {}
    for row in rows:
        d = frappe.get_doc("Stage Input Dispatch", row.get(LINK))
        d.check_permission("read")
        if not d.stock_entry_detail or d.docstatus == 2 or d.item_code != row.item_code:
            frappe.throw(_("Choose the original posted dispatch for this item."))
        if not row.t_warehouse or row.s_warehouse or flt(row.transfer_qty) <= 0:
            frappe.throw(_("Enter a positive return quantity and receiving warehouse."))
        if row.get("crop_cycle") and row.crop_cycle != d.crop_cycle:
            frappe.throw(_("The crop cycle differs from the original dispatch."))
        if d.crop_cycle not in cycles:
            frappe.db.get_value("Crop Cycle", d.crop_cycle, "name", for_update=True)
            cycles[d.crop_cycle] = balances(movements([d.crop_cycle]))
        entry = frappe.get_doc("Stock Entry", d.stock_entry, for_update=True)
        if (entry.docstatus != 1 or entry.purpose != "Material Issue" or entry.company != doc.company
                or getdate(entry.posting_date) > getdate(doc.posting_date)):
            frappe.throw(_("The original issue must be submitted, in this company and on or before the return date."))
        line = next((i for i in entry.items if i.name == d.stock_entry_detail), None)
        if not line or line.item_code != row.item_code or (line.get("crop_cycle") and line.crop_cycle != d.crop_cycle):
            frappe.throw(_("The original stock issue row does not match this return."))
        stage_key = (d.crop_cycle, d.stage, row.item_code)
        available = sum(r.balance for r in cycles[d.crop_cycle]
                        if r.stage == d.stage and r.item_code == row.item_code)
        by_stage[stage_key] += flt(row.transfer_qty)
        if by_stage[stage_key] > available + 0.000001:
            frappe.throw(_("Return exceeds the unconsumed stage balance for {0}.").format(row.item_code))
        previous = [r for r in returns_for([d.crop_cycle]) if r.issue_line == line.name]
        by_issue[line.name] += flt(row.transfer_qty)
        if by_issue[line.name] + sum(r.returned for r in previous) > line.transfer_qty + 0.000001:
            frappe.throw(_("Return exceeds the remaining quantity of the original issue."))
        batches = batch_quantities(line, line.transfer_qty)
        incoming = batch_quantities(row, row.transfer_qty)
        if batches and abs(sum(incoming.values()) - row.transfer_qty) > 0.000001:
            frappe.throw(_("Select the original batches for the full returned quantity."))
        for batch, qty in incoming.items():
            by_batch[line.name, batch] += qty
            prior = sum(batch_quantities(r, r.returned).get(batch, 0) for r in previous)
            if prior + by_batch[line.name, batch] > batches.get(batch, 0) + 0.000001:
                frappe.throw(_("Return exceeds the issued quantity of batch {0}.").format(batch))


def guard_issue_cancel(doc, method=None):
    if doc.purpose == "Material Issue" and frappe.db.sql("""
        select 1 from `tabStage Input Dispatch` d join `tabStock Entry Detail` i
        on i.custom_field_return_dispatch=d.name
        where d.stock_entry=%s and i.docstatus=1 limit 1
    """, (doc.name,)):
        frappe.throw(_("Cancel the linked field returns before cancelling this issue."))
