frappe.ui.form.on("Reported Work", {
	refresh(frm) {
		if (frm.is_new()) return;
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
