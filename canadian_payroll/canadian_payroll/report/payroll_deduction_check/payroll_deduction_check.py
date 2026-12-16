"""Compare the deductions stored on Salary Slips with a fresh T4127 calculation."""

import frappe
from frappe import _
from frappe.utils import flt

from canadian_payroll.calculation import CanadianPayrollError
from canadian_payroll.salary_slip import compute_for_slip, get_mapping, get_settings

CHECKS = [
	("federal_tax", "federal_tax_component", _("Federal Tax")),
	("provincial_tax", "provincial_tax_component", _("Provincial Tax")),
	("cpp", "cpp_component", _("CPP")),
	("cpp2", "cpp2_component", _("CPP2")),
	("ei", "ei_component", _("EI")),
]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns():
	cols = [
		{"fieldname": "salary_slip", "label": _("Salary Slip"), "fieldtype": "Link", "options": "Salary Slip", "width": 170},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 150},
		{"fieldname": "posting_date", "label": _("Pay Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "gross_pay", "label": _("Gross Pay"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "cpp_exempt", "label": _("CPP Exempt (this pay)"), "fieldtype": "Check", "width": 90},
		{"fieldname": "ei_exempt", "label": _("EI Exempt"), "fieldtype": "Check", "width": 90},
	]
	for key, _field, label in CHECKS:
		cols += [
			{"fieldname": f"{key}_slip", "label": _("{0} (Slip)").format(label), "fieldtype": "Currency", "width": 110},
			{"fieldname": f"{key}_calc", "label": _("{0} (Engine)").format(label), "fieldtype": "Currency", "width": 110},
			{"fieldname": f"{key}_diff", "label": _("{0} Diff").format(label), "fieldtype": "Currency", "width": 90},
		]
	cols += [
		{"fieldname": "edition", "label": _("Rate Edition"), "fieldtype": "Data", "width": 130},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 160},
	]
	return cols


def get_data(filters):
	settings = get_settings()
	conditions = {"docstatus": 1 if not filters.get("include_drafts") else ["<", 2]}
	if filters.get("company"):
		conditions["company"] = filters.company
	if filters.get("employee"):
		conditions["employee"] = filters.employee
	if filters.get("from_date") and filters.get("to_date"):
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]
	tolerance = flt(filters.get("tolerance") or 0.01)

	names = frappe.get_all("Salary Slip", filters=conditions, pluck="name", order_by="posting_date asc, employee asc", limit=2000)
	exempt = {}
	data = []
	for name in names:
		doc = frappe.get_doc("Salary Slip", name)
		mapping = get_mapping(settings, doc.company)
		if doc.employee not in exempt:
			exempt[doc.employee] = frappe.db.get_value("Employee", doc.employee, ["cp_cpp_exempt", "cp_ei_exempt"], as_dict=True) or {}
		row = {
			"salary_slip": doc.name,
			"employee": doc.employee,
			"employee_name": doc.employee_name,
			"posting_date": doc.posting_date,
			"gross_pay": doc.gross_pay,
			"cpp_exempt": exempt[doc.employee].get("cp_cpp_exempt"),
			"ei_exempt": exempt[doc.employee].get("cp_ei_exempt"),
		}
		if not mapping:
			row["status"] = _("Company not set up")
			data.append(row)
			continue
		try:
			result, edition = compute_for_slip(doc, settings, mapping)
		except CanadianPayrollError as e:
			row["status"] = str(e)[:140]
			data.append(row)
			continue
		amounts = result.amounts()
		stored = slip_amounts(doc, mapping)
		worst = 0.0
		for key, field, _label in CHECKS:
			comp = mapping.get(field)
			if not comp:
				continue
			# When federal and provincial tax share one component, compare the combined total.
			calc = flt(amounts[key])
			if field == "federal_tax_component" and comp == mapping.get("provincial_tax_component"):
				calc = flt(amounts["federal_tax"]) + flt(amounts["provincial_tax"])
			if field == "provincial_tax_component" and comp == mapping.get("federal_tax_component"):
				continue
			slip_val = stored.get(comp, 0.0)
			row[f"{key}_slip"], row[f"{key}_calc"], row[f"{key}_diff"] = slip_val, calc, flt(slip_val - calc, 2)
			worst = max(worst, abs(slip_val - calc))
		row["cpp_exempt"] = 1 if result.cpp_exempt else 0
		row["edition"] = edition
		row["status"] = _("OK") if worst <= tolerance else _("Different")
		if filters.get("only_differences") and worst <= tolerance:
			continue
		data.append(row)
	return data


def slip_amounts(doc, mapping):
	out = {}
	for r in doc.deductions:
		out[r.salary_component] = out.get(r.salary_component, 0.0) + flt(r.amount)
	return out
