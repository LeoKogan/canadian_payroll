frappe.ui.form.on("Canadian Payroll Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Check for New CRA Rates"), () => {
			frappe.call({
				method: "canadian_payroll.updater.check_now",
				freeze: true,
				callback(r) {
					const created = r.message || [];
					frappe.msgprint(created.length
						? __("Loaded as Draft: {0}", [created.join(", ")])
						: __("No new CRA edition found."));
					frm.reload_doc();
				},
			});
		});
		frm.add_custom_button(__("CRA Rate Editions"), () => frappe.set_route("List", "CRA Rate Edition"));
	},
});
