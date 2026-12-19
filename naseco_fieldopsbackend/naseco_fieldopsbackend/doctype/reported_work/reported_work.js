frappe.ui.form.on("Reported Work", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.resource_exceptions) {
			frm.dashboard.add_comment(
				frappe.utils.escape_html(frm.doc.resource_exceptions).replace(/\n/g, "<br>"), "orange", true
			);
			if (frm.doc.review_status === "Accepted" && frm.perm[0].write) {
				frm.add_custom_button(__("Recheck resources"), async () => {
					await frappe.call({
						method: "naseco_fieldopsbackend.resource_pricing.recheck_resources",
						args: { name: frm.doc.name },
						freeze: true,
					});
					await frm.reload_doc();
					if (!frm.doc.resource_exceptions) {
						frappe.show_alert({ message: __("Resource checks passed"), indicator: "green" });
					}
				});
			}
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
