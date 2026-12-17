// Copyright (c) 2026, NASECO and contributors
// For license information, please see license.txt

frappe.ui.form.on("Stage Activity", {
	refresh(frm) {
		if (frm.is_new()) return;

		if (
			frm.doc.crop_cycle &&
			frm.doc.stage &&
			frappe.model.can_read("Reported Work") &&
			frappe.user_roles.some((role) =>
				["System Manager", "Outgrower Manager", "Outgrower Supervisor"].includes(role)
			)
		) {
			frm.add_custom_button(
				__("Work & Resource Analysis"),
				async () => {
					const activity = frm.doc.name;
					await frappe.require([
						"/assets/naseco_fieldopsbackend/js/work_analysis_view.js",
						"/assets/naseco_fieldopsbackend/js/work_analysis_view.css",
					]);
					if (frm.doc.name !== activity) return;
					let view;
					const dialog = new frappe.ui.Dialog({
						title: __("Work & Resource Analysis"),
						size: "extra-large",
						fields: [
							{
								fieldtype: "Select",
								fieldname: "review_status",
								label: __("Review status"),
								options: [
									"All",
									"Accepted",
									"Reported",
									"Returned",
									"Rejected",
								].join("\n"),
								default: "All",
								onchange: () => {
									if (view) refreshSnapshot();
								},
							},
							{ fieldtype: "HTML", fieldname: "snapshot" },
						],
					});
					const body = dialog.fields_dict.snapshot.$wrapper;
					$("<strong>")
						.text([frm.doc.title, frm.doc.crop_cycle, frm.doc.stage].join(" ? "))
						.appendTo(body);
					const root = $("<div class='wa'>").appendTo(body);
					view = naseco_fieldopsbackend.workAnalysisView(root, undefined, () =>
						dialog.hide()
					);
					function refreshSnapshot() {
						const status = dialog.get_value("review_status");
						return view.run({
							stage_activity: activity,
							review_status: status === "All" ? "" : status || "",
						});
					}
					dialog.$wrapper
						.one("shown.bs.modal", refreshSnapshot)
						.one("hidden.bs.modal", () => {
							view.destroy();
							dialog.$wrapper.remove();
						});
					dialog.show();
				},
				__("Navigate")
			);
		}

		if (frm.doc.crop_cycle) {
			frm.add_custom_button(
				__("Open Crop Cycle"),
				() => {
					frappe.set_route("Form", "Crop Cycle", frm.doc.crop_cycle);
				},
				__("Navigate")
			);
		}
		if (frm.doc.stage) {
			frappe.db
				.get_value("Crop Cycle Stage", frm.doc.stage, "agronomy_report")
				.then(({ message }) => {
					if (!message?.agronomy_report) return;
					frm.add_custom_button(
						__("Open Agronomy Report"),
						() => {
							frappe.set_route("Form", "Agronomy Report", message.agronomy_report);
						},
						__("Navigate")
					);
				});
		}

		frm.add_custom_button(
			__("Create Field Visit"),
			() => {
				frappe.new_doc("Field Visit", {
					crop_cycle: frm.doc.crop_cycle,
					stage: frm.doc.stage,
					scheduled_date: frm.doc.activity_date,
				});
			},
			__("Create")
		);
	},
});
