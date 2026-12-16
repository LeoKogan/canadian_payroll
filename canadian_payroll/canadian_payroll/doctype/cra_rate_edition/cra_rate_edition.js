frappe.ui.form.on("CRA Rate Edition", {
	refresh(frm) {
		if (frm.doc.status === "Draft" && !frm.is_new()) {
			frm.add_custom_button(__("Approve"), () => {
				frappe.confirm(__("Activate these CRA rates for pay dates from {0}?", [frm.doc.effective_date]), () =>
					frm.call("approve").then(() => frm.reload_doc())
				);
			}).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), () => frm.call("reject").then(() => frm.reload_doc()));
		}
	},
});
