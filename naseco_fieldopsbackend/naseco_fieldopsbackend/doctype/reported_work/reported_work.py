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
        cycle = frappe.get_doc("Crop Cycle", self.crop_cycle)
        if not cycle.plot or cycle.plot != self.plot:
            frappe.throw(_("The selected plot does not belong to this crop cycle."))
        plot = frappe.get_doc("Farm Plot", self.plot)
        if plot.outgrower != self.outgrower:
            frappe.throw(_("The plot does not belong to this outgrower."))
        if self.stage and frappe.db.get_value("Crop Cycle Stage", self.stage, "crop_cycle") != self.crop_cycle:
            frappe.throw(_("The stage does not belong to this crop cycle."))
        polygon = _points(self.worked_polygon)
        boundary = [(float(v.longitude), float(v.latitude)) for v in plot.polygon or []]
        if len(boundary) >= 3:
            full_plot = Polygon(boundary)
            outside_ha = _hectares(polygon.difference(full_plot))
            if outside_ha > 0.001 and not (self.gps_override_reason or "").strip():
                frappe.throw(_("The worked portion extends outside the plot. Record a GPS override reason."))
        if self.is_new() and "FieldOps Farmer" in frappe.get_roles():
            owner = frappe.db.get_value("Outgrower", self.outgrower, "farmer_user")
            if owner != frappe.session.user:
                frappe.throw(_("This farmer account is not linked to the outgrower."), frappe.PermissionError)
        self.mapped_area_ha = round(_hectares(polygon), 4)
        if self.mapped_area_ha <= 0:
            frappe.throw(_("Worked area must be greater than zero."))
        for row in self.inputs_used or []:
            if flt(row.quantity_used) <= 0:
                frappe.throw(_("Input consumption must be positive."))
        if not self.is_new() and "FieldOps Farmer" in frappe.get_roles():
            if self.review_status not in ("Reported", "Returned") or self.reported_by != frappe.session.user:
                frappe.throw(_("This report cannot be edited by the farmer."), frappe.PermissionError)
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
