frappe.views.calendar["Reported Work"] = {
	field_map: {
		start: "work_date",
		end: "work_date",
		id: "name",
		title: "activity",
		allDay: 1,
	},
	fields: ["plot", "review_status"],
	get_css_class(doc) {
		const colors = { Reported: "blue", Accepted: "green", Returned: "orange", Rejected: "red" };
		return colors[doc.review_status] || "gray";
	},
	options: {
		selectable: false,
		editable: false,
		eventDataTransform(event) {
			// Frappe sets per-event editability from document write access.
			return {
				...event,
				editable: false,
				title: [event.title || event.name, event.plot].filter(Boolean).join(" · "),
			};
		},
	},
};
