from collections import defaultdict

import frappe
from frappe.utils import flt, getdate
from shapely.geometry import Polygon, mapping
from shapely.ops import unary_union

from naseco_fieldopsbackend.naseco_fieldopsbackend.doctype.reported_work.reported_work import _points, _hectares


def authorize():
    frappe.only_for(["System Manager", "Outgrower Manager", "Outgrower Supervisor"])
    frappe.has_permission("Reported Work", "read", throw=True)


@frappe.whitelist()
def ongoing():
    authorize()
    return frappe.get_list("Season", filters={"season_status": "Ongoing"},
                           order_by="start_date desc", pluck="name", limit_page_length=1)


def children(dt, parents, parenttype, fields):
    # Only fetch children of parents already scoped by get_list.
    if not parents:
        return []
    return frappe.get_all(dt, filters={"parent": ["in", list(parents)], "parenttype": parenttype},
                          fields=["parent", *fields.split()], order_by="idx asc")


def selected(f, keys):
    return {k: f[k] for k in keys.split() if f.get(k)}


def visible(dt, filters, fields):
    return frappe.get_list(dt, filters=filters, fields=fields.split(), limit_page_length=0)


@frappe.whitelist()
def analyse(filters):
    authorize()
    f = frappe._dict(frappe.parse_json(filters))
    if any(not isinstance(v, str) for v in f.values()):
        frappe.throw("Use individual filter values.")
    if f.stage_activity:
        activity = frappe.get_doc("Stage Activity", f.stage_activity)
        activity.check_permission("read")
        if not activity.crop_cycle or not activity.stage:
            frappe.throw("This activity needs a crop cycle and stage.")
        if (f.crop_cycle and f.crop_cycle != activity.crop_cycle) or (f.stage and f.stage != activity.stage):
            frappe.throw("The selected activity does not match the cycle or stage.")
        f.crop_cycle, f.stage = activity.crop_cycle, activity.stage
    if not (f.season or f.crop_cycle or f.plot or (f.start and f.end)):
        frappe.throw("Choose a season, plot, crop cycle or date range.")
    if f.start and f.end and getdate(f.start) > getdate(f.end):
        frappe.throw("The end date must follow the start date.")
    query = selected(f, "outgrower plot crop_cycle review_status stage stage_activity")
    conditions = [[k, "=", v] for k, v in query.items()]
    for key, op in (("start", ">="), ("end", "<=")):
        if f.get(key):
            conditions.append(["work_date", op, getdate(f[key])])
    if f.activity:
        conditions.append(["activity", "like", "%" + f.activity + "%"])
    if f.region or f.assigned_supervisor:
        owners = visible("Outgrower", selected(f, "region assigned_supervisor"), "name")
        conditions.append(["outgrower", "in", [o.name for o in owners]])
    cycles = selected(f, "season crop variety plot")
    if f.crop_cycle:
        cycles["name"] = f.crop_cycle
    allowed = {c.name: c.plot for c in visible("Crop Cycle", cycles, "name plot")}
    if not allowed:
        return {}
    conditions.append(["crop_cycle", "in", list(allowed)])
    rows = frappe.get_list("Reported Work", filters=conditions, order_by="work_date asc, name asc",
        fields="name work_date plot outgrower activity review_status crop_cycle stage stage_activity worked_polygon mapped_area_ha correction_of resource_pricing".split(),
        limit_page_length=1001)
    if len(rows) > 1000:
        frappe.throw("More than 1,000 reports. Narrow the date range or choose a plot.")
    rows = [r for r in rows if allowed.get(r.crop_cycle) == r.plot]
    if not rows:
        return {}
    plots = {p.name: p.plot_name or p.name for p in visible("Farm Plot",
        {"name": ["in", list({r.plot for r in rows})]}, "name plot_name")}
    reports = {r.name: r for r in rows if r.plot in plots}
    resources = defaultdict(list)
    for kind, dt, fields in [
        ("Input", "Input", "item quantity_used uom amount rate_source"),
        ("Labour", "Labor", "service_item labor_role headcount person_days amount cost_bearer rate_source"),
        ("Provision", "Provision", "item provision_name quantity uom amount cost_bearer rate_source")]:
        for line in children("Reported Work " + dt, reports, "Reported Work", fields):
            item = line.item or line.service_item
            if f.item and item != f.item or f.cost_bearer and line.cost_bearer != f.cost_bearer:
                continue
            resources[line.parent].append((kind, item or line.labor_role or line.provision_name, line))
    rows = [r for r in reports.values() if resources[r.name] or not (f.item or f.cost_bearer)]
    if not rows:
        return {}
    plot_ids = {r.plot for r in rows}
    vertices = defaultdict(list)
    for v in children("Plot Vertex", plot_ids, "Farm Plot", "longitude latitude order_index"):
        vertices[v.parent].append(v)
    boundaries = {}
    for pid in plot_ids:
        pts = sorted(vertices[pid], key=lambda v: v.order_index or 0)
        if len(pts) >= 3:
            poly = Polygon([(v.longitude, v.latitude) for v in pts])
            if poly.is_valid and poly.area:
                boundaries[pid] = poly
    ids = list({r.crop_cycle for r in rows})
    stages = {s.name: s.stage_name for s in visible("Crop Cycle Stage",
        {"crop_cycle": ["in", ids]}, "name stage_name")}
    plans = children("Crop Cycle Planned Input", ids, "Crop Cycle",
                     "stage_name item_code uom planned_qty quantity_per_hectare")
    issues = visible("Stage Input Dispatch", {"crop_cycle": ["in", ids], "docstatus": ["!=", 2]},
        "crop_cycle stage item_code unit stock_entry stock_entry_detail quantity_dispatched") if frappe.has_permission("Stage Input Dispatch") else None
    if issues is not None:
        from naseco_fieldopsbackend.resource_pricing import posted_issues
        issues = posted_issues(issues)
    return summarize(rows, boundaries, plots, resources, stages, plans, issues, f)


def summarize(rows, boundaries, plots, resources, stages, plans, issues, f):
    groups, usage, stock = defaultdict(list), defaultdict(lambda: [0., 0., 0.]), defaultdict(lambda: [0., 0., 0., 0., 0.])
    coverage, stage_area = defaultdict(list), defaultdict(list)
    overlaps, invalid = [], []
    activity_names = {}
    input_costs = defaultdict(float)
    incomplete = set()
    # Resolve only linked items from the selected records. Keep codes as aggregation keys.
    codes = {line.item or line.service_item for r in rows for _, _, line in resources[r.name]}
    codes.update(p.item_code for p in plans)
    codes.update(d.item_code for d in issues or [])
    names = dict(frappe.get_all("Item", filters={"name": ["in", list(codes - {None, ""})]},
                                fields=["name", "item_name"], as_list=True)) if any(codes) else {}

    def item_label(code):
        return names.get(code) or code

    replaced = {r.correction_of for r in rows if r.correction_of}
    for r in rows:
        r.plot_label = plots[r.plot]
        r.stage_label = stages.get(r.stage) or r.stage or "Unspecified"
        key = (r.crop_cycle, r.stage_label)
        # Keep separate scheduled passes distinct even when their display titles match.
        activity = (*key, r.stage_activity, None if r.stage_activity else r.activity, r.plot)
        raw = r.pop("worked_polygon")
        try:
            poly = _points(raw)
            r.geometry = mapping(poly)
        except (frappe.ValidationError, IndexError, ValueError, OverflowError):
            poly = None
        boundary = boundaries.get(r.plot)
        if poly is None or boundary is None:
            invalid.append(r.name)
        r.resources = [f"{kind}: {item_label(item)} {flt(line.quantity_used or line.person_days or line.quantity):g} {line.uom or 'person-days'}" for kind, item, line in resources[r.name]]
        if r.name in replaced or r.review_status not in ("Accepted", "Reported"):
            continue
        accepted = r.review_status == "Accepted"
        if accepted:
            activity_names[activity] = r.activity or "Unnamed activity"
            parts = groups[activity]
            if poly is not None and boundary is not None:
                piece = poly.intersection(boundary)
                if not piece.is_empty and piece.area:
                    parts.append(piece)
                    coverage[r.plot].append(piece)
                    stage_area[key].append(piece)
        for kind, item, line in resources[r.name]:
            if kind == "Input":
                input_key = (*key, item, line.uom)
                stock[input_key][3 if accepted else 4] += flt(line.quantity_used)
                if accepted:
                    input_costs[input_key] += flt(line.amount)
                    if not line.rate_source or line.rate_source == "Legacy":
                        incomplete.add(input_key)
            else:
                total = usage[(kind, item, line.uom or ("person-days" if kind == "Labour" else ""))]
                total[0] += flt(line.person_days if kind == "Labour" else line.quantity)
                if r.resource_pricing == "Pending" and not line.rate_source:
                    total[1] = None
                elif total[1] is not None:
                    total[1] += flt(line.amount)
                total[2] += flt(line.headcount)
    selected_stages = {(r.crop_cycle, r.stage_label) for r in rows}
    for p in plans:
        if (p.parent, p.stage_name) in selected_stages and not f.cost_bearer and (not f.item or p.item_code == f.item):
            values = stock[(p.parent, p.stage_name, p.item_code, p.uom)]
            values[0] += flt(p.planned_qty)
            values[1] += flt(p.quantity_per_hectare)
    for d in issues or []:
        key = (d.crop_cycle, stages.get(d.stage))
        if key in selected_stages and not f.cost_bearer and (not f.item or d.item_code == f.item):
            stock[(*key, d.item_code, d.unit)][2] += flt(d.quantity_dispatched)
    activities = []
    for activity_key, parts in groups.items():
        cycle, stage, _, _, pid = activity_key
        activity = activity_names[activity_key]
        union = unary_union(parts)
        area = _hectares(union)
        full = _hectares(boundaries[pid]) if pid in boundaries else None
        activities.append([cycle, stage, activity, sum(map(_hectares, parts)), area,
                           full - area if full else None, 100 * area / full if full else None])
        seen = Polygon()
        for part in parts if len(parts) > 1 else []:
            overlap = seen.intersection(part)
            if overlap.area:
                overlaps.append(mapping(overlap))
            seen = seen.union(part)
    inputs = []
    areas = {key: _hectares(unary_union(parts)) for key, parts in stage_area.items()}
    for (cycle, stage, item, unit), (plan, rate, issued, used, pending) in stock.items():
        expected = rate * areas.get((cycle, stage), 0) if rate else None
        cost_key = (cycle, stage, item, unit)
        amount = None if cost_key in incomplete else input_costs[cost_key]
        rate = amount / used if used and amount is not None else None
        inputs.append([cycle, stage, item_label(item), unit, plan, issued if issues is not None else None,
                       used, pending, issued-used if issues is not None else None, expected,
                       used-expected if expected is not None else None, rate, amount])
    result = dict(rows=rows, plots={k: mapping(v) for k,v in boundaries.items()}, overlaps=overlaps,
                invalid=invalid, activities=activities, inputs=inputs,
                resources=[[kind, item_label(item), unit, *values] for (kind, item, unit), values in usage.items()],
                full=sum(map(_hectares, boundaries.values())),
                worked=sum(_hectares(unary_union(parts)) for parts in coverage.values()))


    return result


@frappe.whitelist()
def export_excel(filters):
    from frappe.utils.xlsxutils import build_xlsx_response

    data = analyse(filters)
    if not data:
        frappe.throw("No matching reports.")
    output = [["Work and resource analysis"], *[list(pair) for pair in frappe.parse_json(filters).items()],
              ["Excluded from area calculations", ", ".join(data["invalid"])]]
    for key, headers in [
        ("activities", "Cycle|Stage|Activity|Gross ha|Unique ha|Remaining ha|Coverage %"),
        ("inputs", "Cycle|Stage|Item name|Unit|Plan|Issued|Accepted|Pending|Issued less accepted|Expected|Variance|Accepted rate|Accepted amount")]:
        output.extend([[], headers.split("|"), *data[key]])
    output.extend([[], ["Type", "Item name", "Unit", "Rate", "Quantity", "Amount", "Worker attendances"]])
    for kind, item, unit, quantity, amount, workers in data["resources"]:
        rate = amount / quantity if quantity and amount is not None else None
        output.append([kind, item, unit, rate, quantity, amount, workers if kind == "Labour" else None])
    output.extend([[], ["Report", "Work date", "Plot", "Cycle", "Stage", "Activity", "Status", "Mapped ha"]])
    for r in data["rows"]:
        output.append([r.name, str(r.work_date), r.plot_label, r.crop_cycle, r.stage_label,
                       r.activity, r.review_status, r.mapped_area_ha])
    return build_xlsx_response([[("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)
                                 for v in row] for row in output], "Work Analysis")
