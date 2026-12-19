frappe.query_reports["Field Stock Accountability"] = {
	filters: [
  {
    "fieldname": "season",
    "label": "Season",
    "fieldtype": "Link",
    "options": "Season"
  },
  {
    "fieldname": "outgrower",
    "label": "Outgrower",
    "fieldtype": "Link",
    "options": "Outgrower"
  },
  {
    "fieldname": "plot",
    "label": "Plot",
    "fieldtype": "Link",
    "options": "Farm Plot"
  },
  {
    "fieldname": "crop_cycle",
    "label": "Crop Cycle",
    "fieldtype": "Link",
    "options": "Crop Cycle"
  },
  {
    "fieldname": "stage",
    "label": "Stage",
    "fieldtype": "Link",
    "options": "Crop Cycle Stage"
  },
  {
    "fieldname": "item_code",
    "label": "Item",
    "fieldtype": "Link",
    "options": "Item"
  },
  {
    "fieldname": "from_date",
    "label": "From",
    "fieldtype": "Date"
  },
  {
    "fieldname": "to_date",
    "label": "To",
    "fieldtype": "Date"
  },
  {
    "fieldname": "exceptions_only",
    "label": "Shortfalls only",
    "fieldtype": "Check"
  }
]
};
