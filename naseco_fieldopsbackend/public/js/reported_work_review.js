frappe.ui.form.on("Reported Work", {
    refresh(frm) {
        if (frm.is_new() || !["Reported", "Returned"].includes(frm.doc.review_status)) return;
        const roles = frappe.user_roles || [];
        if (!roles.some(role => ["Outgrower Supervisor", "Outgrower Manager", "System Manager"].includes(role))) return;
        for (const decision of ["Accepted", "Returned", "Rejected"]) {
            frm.add_custom_button(__(decision === "Accepted" ? "Accept" : decision === "Returned" ? "Return" : "Reject"), () => {
                const dialog = new frappe.ui.Dialog({
                    title: __(decision + " Reported Work"),
                    fields: [{fieldname: "notes", fieldtype: "Small Text", label: __("Review notes"), reqd: decision !== "Accepted"}],
                    primary_action_label: __("Confirm"),
                    primary_action(values) {
                        frappe.call({
                            method: "naseco_fieldopsbackend.api.review_reported_work",
                            args: {name: frm.doc.name, decision, notes: values.notes || "", expected_modified: frm.doc.modified},
                            freeze: true,
                        }).then(() => { dialog.hide(); frm.reload_doc(); });
                    },
                });
                dialog.show();
            }, __("Review"));
        }
    },
});
