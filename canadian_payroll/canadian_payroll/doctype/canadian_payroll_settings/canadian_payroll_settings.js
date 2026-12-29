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
		frm.add_custom_button(__("Sync Statutory Holidays"), () => {
			const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
			frappe.prompt({
				fieldname: "year",
				fieldtype: "Int",
				label: __("Year"),
				reqd: 1,
				default: today.getFullYear() + (today.getMonth() === 11 ? 1 : 0),
			}, ({ year }) => {
				frappe.call({
					method: "canadian_payroll.holidays.sync_now",
					args: { year },
					freeze: true,
					callback(r) {
						const lines = Object.entries(r.message || {}).map(([name, outcome]) => `${name}: ${__(outcome)}`);
						frappe.msgprint(lines.join("<br>"), __("Holiday Lists"));
					},
				});
			}, __("Sync Statutory Holidays"), __("Sync"));
		});
		frm.add_custom_button(__("CRA Rate Editions"), () => frappe.set_route("List", "CRA Rate Edition"));
	},
});
