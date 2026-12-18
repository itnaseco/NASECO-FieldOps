frappe.ui.form.on("Reported Work", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.resource_exceptions) {
			frm.dashboard.add_comment(frappe.utils.escape_html(frm.doc.resource_exceptions), "orange", true);
		}
		const status = frm.doc.review_status || "Reported";
		const colors = {
			Reported: "blue",
			Accepted: "green",
			Returned: "orange",
			Rejected: "red",
		};
		frm.page.set_indicator(status, colors[status] || "grey");
	},
});
