import json
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, now_datetime
from shapely.geometry import Polygon
from shapely.ops import transform
from math import cos, radians


def _points(raw):
    try:
        value = json.loads(raw or "[]")
        points = [(float(p["longitude"]), float(p["latitude"])) if isinstance(p, dict) else (float(p[1]), float(p[0])) for p in value]
    except (TypeError, ValueError, KeyError):
        frappe.throw(_("Worked boundary must contain valid latitude and longitude points."))
    if len(points) < 3 or any(abs(x)>180 or abs(y)>90 for x,y in points):
        frappe.throw(_("Capture at least three valid worked-area points."))
    polygon = Polygon(points)
    if not polygon.is_valid or polygon.area == 0:
        frappe.throw(_("Worked boundary must form a valid, non-zero polygon."))
    return polygon


def _hectares(polygon):
    if polygon.is_empty:
        return 0.0
    c = polygon.centroid
    factor = cos(radians(c.y))
    return transform(lambda x,y,z=None: (x*111320*factor,y*110574), polygon).area / 10000


class ReportedWork(Document):
    def validate(self):
        farmer_only = "FieldOps Farmer" in frappe.get_roles() and not ({"System Manager", "Outgrower Manager"} & set(frappe.get_roles()))
        cycle = frappe.get_doc("Crop Cycle", self.crop_cycle)
        if not cycle.plot or cycle.plot != self.plot:
            frappe.throw(_("The selected plot does not belong to this crop cycle."))
        plot = frappe.get_doc("Farm Plot", self.plot)
        if plot.outgrower != self.outgrower:
            frappe.throw(_("The plot does not belong to this outgrower."))
        if self.stage and frappe.db.get_value("Crop Cycle Stage", self.stage, "crop_cycle") != self.crop_cycle:
            frappe.throw(_("The stage does not belong to this crop cycle."))
        if self.stage_activity:
            scheduled = frappe.get_doc("Stage Activity", self.stage_activity)
            if scheduled.crop_cycle != self.crop_cycle:
                frappe.throw(_("The selected activity does not belong to this crop cycle."))
            if self.stage and scheduled.stage and scheduled.stage != self.stage:
                frappe.throw(_("The selected activity belongs to a different stage."))
            self.stage = scheduled.stage or self.stage
            self.activity = scheduled.title
        if self.correction_of:
            original = frappe.db.get_value("Reported Work", self.correction_of,
                ["crop_cycle", "outgrower", "review_status"], as_dict=True)
            if not original or original.crop_cycle != self.crop_cycle or original.outgrower != self.outgrower or original.review_status != "Returned":
                frappe.throw(_("A correction must reference a returned report for the same crop cycle and outgrower."))
        self.validate_stage_scope(cycle)
        if flt(self.fuel_litres) < 0 or flt(self.rainfall_mm) < 0:
            frappe.throw(_("Fuel and rainfall cannot be negative."))
        from naseco_fieldopsbackend.field_resource_catalog import (
            LABOUR_GROUP, PROVISION_GROUP, validate_resource_item,
        )
        input_items = {row.item for row in self.inputs_used or [] if row.item}
        for provision in self.provisions or []:
            if not (provision.provision_name or "").strip() or flt(provision.quantity) <= 0 or not (provision.uom or "").strip():
                frappe.throw(_("Each daily provision needs a name, positive quantity and unit."))
            if provision.item:
                item = validate_resource_item(provision.item, PROVISION_GROUP)
                if provision.item in input_items:
                    frappe.throw(_("Record item {0} once, as an input or a provision.").format(provision.item))
                from naseco_fieldopsbackend.uom import get_item_uom_conversion
                get_item_uom_conversion(provision.item, provision.uom)
                provision.provision_name = item.item_name
            if flt(provision.rate) < 0:
                frappe.throw(_("Provision rate cannot be negative."))
            provision.amount = round(flt(provision.quantity) * flt(provision.rate), 2)
            provision.cost_bearer = provision.cost_bearer or "Farmer"
        self.labor_count = 0
        for labor in self.labor_details or []:
            if not (labor.labor_role or "").strip() or int(labor.headcount or 0) <= 0:
                frappe.throw(_("Each labour deployment needs a role and positive worker count."))
            if labor.service_item:
                item = validate_resource_item(labor.service_item, LABOUR_GROUP, stock_required=False)
                labor.labor_role = item.item_name
            days = flt(labor.days_worked) if labor.days_worked is not None else 1
            if days <= 0 or days > 1 or flt(labor.rate_per_person_day) < 0:
                frappe.throw(_("Daily labour requires a day fraction above zero and at most one, and a non-negative rate."))
            labor.days_worked = days
            labor.person_days = round(int(labor.headcount) * days, 3)
            labor.amount = round(labor.person_days * flt(labor.rate_per_person_day), 2)
            labor.cost_bearer = labor.cost_bearer or "Farmer"
            self.labor_count += int(labor.headcount)
        polygon = _points(self.worked_polygon)
        boundary = [(float(v.longitude), float(v.latitude)) for v in plot.polygon or []]
        if len(boundary) >= 3:
            full_plot = Polygon(boundary)
            outside_ha = _hectares(polygon.difference(full_plot))
            if outside_ha > 0.001 and not (self.gps_override_reason or "").strip():
                frappe.throw(_("The worked portion extends outside the plot. Record a GPS override reason."))
        if self.is_new() and farmer_only:
            owner = frappe.db.get_value("Outgrower", self.outgrower, "farmer_user")
            if owner != frappe.session.user:
                frappe.throw(_("This farmer account is not linked to the outgrower."), frappe.PermissionError)
        self.mapped_area_ha = round(_hectares(polygon), 4)
        if self.mapped_area_ha <= 0:
            frappe.throw(_("Worked area must be greater than zero."))
        stage_name = frappe.db.get_value("Crop Cycle Stage", self.stage, "stage_name") if self.stage else None
        prior_names = frappe.get_all("Reported Work", filters={
            "crop_cycle": self.crop_cycle, "review_status": ["!=", "Rejected"],
            "name": ["!=", self.name or ""]}, pluck="name")
        seen_items = set()
        for row in self.inputs_used or []:
            if flt(row.quantity_used) <= 0:
                frappe.throw(_("Input consumption must be positive."))
            if self.is_new() and not row.uom:
                frappe.throw(_("Specify the unit for input {0}.").format(row.item))
            if row.item in seen_items:
                frappe.throw(_("Record each stock item once per work report."))
            seen_items.add(row.item)
            planned = [p for p in cycle.planned_inputs or []
                       if p.item_code == row.item and p.uom == row.uom and (not stage_name or
                       (p.stage_name or "").strip().casefold() == stage_name.strip().casefold())]
            if self.stage_activity and not planned and not (row.variance_reason or "").strip():
                frappe.throw(_("Explain why input {0} is outside this stage's input plan.").format(row.item))
            row.planned_rate_per_ha = sum(flt(p.quantity_per_hectare) for p in planned)
            row.planned_qty = sum(flt(p.planned_qty) for p in planned)
            dispatches = frappe.get_all("Stage Input Dispatch", filters={
                "crop_cycle": self.crop_cycle, "item_code": row.item, "unit": row.uom,
                "workflow_status": "Stock Posted"},
                fields=["quantity", "quantity_dispatched"])
            row.dispatched_qty = sum(flt(d.quantity_dispatched or d.quantity) for d in dispatches)
            earlier = frappe.get_all("Reported Work Input", filters={
                "parent": ["in", prior_names], "item": row.item, "uom": row.uom},
                fields=["quantity_used"]) if prior_names else []
            row.prior_reported_qty = sum(flt(p.quantity_used) for p in earlier)
            row.balance_after_report = row.dispatched_qty - row.prior_reported_qty - flt(row.quantity_used)
            row.actual_rate_per_ha = flt(row.quantity_used) / self.mapped_area_ha if self.mapped_area_ha else 0
        if not self.is_new() and farmer_only:
            if self.review_status not in ("Reported", "Returned") or self.reported_by != frappe.session.user:
                frappe.throw(_("This report cannot be edited by the farmer."), frappe.PermissionError)
        previous = self.get_doc_before_save() if not self.is_new() else None
        if previous and previous.review_status in ("Accepted", "Rejected"):
            frappe.throw(_("Final reviewed work cannot be edited. Create a correction report instead."))
        if previous and previous.review_status != self.review_status and self.review_status in ("Accepted", "Returned", "Rejected"):
            roles = set(frappe.get_roles())
            manager = frappe.session.user == "Administrator" or "System Manager" in roles or "Outgrower Manager" in roles
            assigned = frappe.db.get_value("Outgrower", self.outgrower, "assigned_supervisor") == frappe.session.user
            if not manager and not ("Outgrower Supervisor" in roles and assigned):
                frappe.throw(_("Only the assigned supervisor or Outgrower Manager may review this report."), frappe.PermissionError)
            if self.review_status in ("Returned", "Rejected") and not (self.review_notes or "").strip():
                frappe.throw(_("A review reason is required for returned or rejected work."))
            self.reviewed_by = frappe.session.user
            self.reviewed_on = now_datetime()
        if self.is_new():
            self.review_status = "Reported"
            self.reported_by = self.reported_by or frappe.session.user
        elif self.has_value_changed("review_status") and "Outgrower Manager" not in frappe.get_roles() and "Outgrower Supervisor" not in frappe.get_roles() and "System Manager" not in frappe.get_roles():
            frappe.throw(_("Only a supervisor or manager may review reported work."), frappe.PermissionError)
        if self.review_status == "Accepted":
            self.reviewed_by = self.reviewed_by or frappe.session.user
            self.reviewed_on = self.reviewed_on or now_datetime()
        accepted = frappe.get_all("Reported Work", filters={"crop_cycle": self.crop_cycle, "activity": self.activity, "review_status":"Accepted", "name":["!=", self.name or ""]}, fields=["worked_polygon"])
        for row in accepted:
            polygon = polygon.difference(_points(row.worked_polygon))
        self.unique_area_ha = round(_hectares(polygon),4) if not polygon.is_empty else 0

    def validate_stage_scope(self, cycle):
        # Historical records must remain reviewable after a cycle advances.
        previous = self.get_doc_before_save() if not self.is_new() else None
        identity_changed = self.is_new() or (previous and any(
            self.get(field) != previous.get(field)
            for field in ("crop_cycle", "stage", "stage_activity", "activity")
        ))
        if not identity_changed:
            return
        if not cycle.current_stage:
            frappe.throw(_("Start the Crop Cycle stage before reporting work."))

        if not self.stage_activity:
            if self.stage and self.stage != cycle.current_stage:
                frappe.throw(_("Unscheduled work can only be reported against the current stage."))
            self.stage = cycle.current_stage
            if not (self.activity or "").strip() or not (self.activity_exception_reason or "").strip():
                frappe.throw(_("Describe unscheduled work and why it was not scheduled."))
            return

        if not self.stage:
            frappe.throw(_("The scheduled activity has no crop-cycle stage."))
        if self.stage == cycle.current_stage:
            return

        current_order = frappe.db.get_value("Crop Cycle Stage", cycle.current_stage, "order_index")
        selected_order = frappe.db.get_value("Crop Cycle Stage", self.stage, "order_index")
        if current_order is None or selected_order is None or int(selected_order) >= int(current_order):
            frappe.throw(_("Work may only reference the current or an earlier crop-cycle stage."))
        if not (self.activity_exception_reason or "").strip():
            if self.is_new() and self.capture_ended_at:
                # The report may have been captured while this stage was active,
                # then queued offline until the server advanced. Review remains mandatory.
                self.activity_exception_reason = "Captured offline; server stage advanced before sync."
            else:
                frappe.throw(_("Explain why earlier-stage work is being reported now."))

    def on_update(self):
        from naseco_fieldopsbackend.input_reconciliation import refresh_crop_cycle_inputs
        refresh_crop_cycle_inputs(self.crop_cycle)
        previous = self.get_doc_before_save()
        if not self.worked_map_image or (previous and previous.worked_polygon != self.worked_polygon):
            frappe.enqueue(
                "naseco_fieldopsbackend.reported_work_map.generate_reported_work_map",
                queue="short", enqueue_after_commit=True, name=self.name,
            )

    def after_delete(self):
        from naseco_fieldopsbackend.input_reconciliation import refresh_crop_cycle_inputs
        refresh_crop_cycle_inputs(self.crop_cycle)
