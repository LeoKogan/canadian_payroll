frappe.query_reports["Payroll Deduction Check"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company",
		  default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "from_date", label: __("From Pay Date"), fieldtype: "Date",
		  default: frappe.datetime.year_start(), reqd: 1 },
		{ fieldname: "to_date", label: __("To Pay Date"), fieldtype: "Date",
		  default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{ fieldname: "tolerance", label: __("Tolerance"), fieldtype: "Currency", default: 0.01 },
		{ fieldname: "only_differences", label: __("Only Differences"), fieldtype: "Check" },
		{ fieldname: "include_drafts", label: __("Include Draft Slips"), fieldtype: "Check" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "status" && data && data.status && data.status !== "OK") {
			value = `<span style="color: var(--red-500)">${value}</span>`;
		}
		return value;
	},
};
