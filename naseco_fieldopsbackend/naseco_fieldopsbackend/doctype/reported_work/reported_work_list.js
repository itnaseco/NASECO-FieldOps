const reported_work_review_indicator = (status) => {
	const colors = {
		Reported: "blue",
		Accepted: "green",
		Returned: "orange",
		Rejected: "red",
	};
	return [status || "Reported", colors[status] || "grey", `review_status,=,${status || "Reported"}`];
};

frappe.listview_settings["Reported Work"] = {
	add_fields: ["review_status"],
	get_indicator(doc) {
		return reported_work_review_indicator(doc.review_status);
	},
};
