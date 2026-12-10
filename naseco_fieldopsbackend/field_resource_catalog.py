"""Portable FieldOps resource catalogue and report-time item validation."""

import frappe
from frappe import _
from frappe.utils import flt


LABOUR_GROUP = "FieldOps Labour Services"
PROVISION_GROUP = "FieldOps Field Provisions"


def validate_resource_item(item_code, group, stock_required=None):
    item = frappe.db.get_value("Item", item_code,
        ["item_name", "item_group", "stock_uom", "is_stock_item", "disabled"], as_dict=True)
    if not item or item.disabled or item.item_group != group:
        frappe.throw(_("Select an enabled {0} Item.").format(group))
    if stock_required is not None and bool(item.is_stock_item) != stock_required:
        frappe.throw(_("Item {0} has an incorrect stock setting.").format(item_code))
    return item


def mobile_catalog():
    """Small, controlled catalogue cached on each device for offline capture."""
    items = frappe.get_all("Item", filters={"item_group": ["in", [LABOUR_GROUP, PROVISION_GROUP]],
                            "disabled": 0},
        fields=["name", "item_name", "item_group", "stock_uom", "is_stock_item"])
    codes = [item.name for item in items]
    prices = {}
    if codes:
        for row in frappe.get_all("Item Price",
                filters={"item_code": ["in", codes], "price_list": "Standard Buying"},
                fields=["item_code", "uom", "price_list_rate"], order_by="modified desc"):
            prices.setdefault((row.item_code, row.uom), flt(row.price_list_rate))
    return [{
        "name": item.name, "item_name": item.item_name, "item_group": item.item_group,
        "uom": item.stock_uom, "is_stock_item": bool(item.is_stock_item),
        "default_rate": prices.get((item.name, item.stock_uom), 0),
    } for item in items]


def ensure_resource_groups():
    """Create fixture dependencies before Item fixtures are imported."""
    if not frappe.db.exists("Item Group", "All Item Groups"):
        frappe.throw(_("ERPNext's root Item Group is missing."))
    for name in (LABOUR_GROUP, PROVISION_GROUP):
        if not frappe.db.exists("Item Group", name):
            frappe.get_doc({
                "doctype": "Item Group", "item_group_name": name,
                "parent_item_group": "All Item Groups", "is_group": 0,
            }).insert(ignore_permissions=True)


def catalog_status():
    """Read-only installation check for bench execute."""
    return {
        "groups": {name: bool(frappe.db.exists("Item Group", name))
                   for name in (LABOUR_GROUP, PROVISION_GROUP)},
        "items": [row.name for row in frappe.get_all("Item",
                  filters={"item_group": ["in", [LABOUR_GROUP, PROVISION_GROUP]]},
                  fields=["name"])],
    }
