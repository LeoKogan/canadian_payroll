"""Salary Slip hook: fill Canadian source deductions into the mapped components."""

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import flt, getdate

from canadian_payroll.calculation import (
	EMPLOYER_KEYS,
	CanadianPayrollError,
	EarningLine,
	EmployeeProfile,
	YearToDate,
	compute,
)
from canadian_payroll.rate_editions import cra_data_for_date

# Settings mapping field -> result key
MAPPING_FIELDS = {
	"federal_tax_component": "federal_tax",
	"provincial_tax_component": "provincial_tax",
	"cpp_component": "cpp",
	"cpp2_component": "cpp2",
	"ei_component": "ei",
	"employer_cpp_component": "employer_cpp",
	"employer_cpp2_component": "employer_cpp2",
	"employer_ei_component": "employer_ei",
}

EMPLOYEE_FIELDS = [
	"cp_province_of_employment",
	"cp_federal_claim_amount",
	"cp_provincial_claim_amount",
	"cp_additional_tax",
	"cp_federal_no_claim",
	"cp_provincial_no_claim",
	"cp_cpp_exempt",
	"cp_ei_exempt",
	"date_of_birth",
]

COMPONENT_FLAGS = ["cp_non_periodic", "cp_exclude_from_taxable", "cp_exclude_from_pensionable", "cp_exclude_from_insurable"]


def get_settings():
	return frappe.get_cached_doc("Canadian Payroll Settings")


def get_mapping(settings, company):
	for row in settings.get("company_mappings") or []:
		if row.company == company:
			return row
	return None


def validate(doc, method=None):
	"""doc_events hook. Runs after Frappe HR has calculated the slip."""
	settings = get_settings()
	if not settings.get("enabled"):
		return
	mapping = get_mapping(settings, doc.company)
	if not mapping:
		return  # this company is not set up for Canadian payroll
	try:
		result, edition = compute_for_slip(doc, settings, mapping)
	except CanadianPayrollError as e:
		frappe.throw(str(e), title=_("Canadian Payroll"))
	apply_result(doc, mapping, result, edition)


def employee_profile(employee, settings):
	emp = frappe.db.get_value("Employee", employee, EMPLOYEE_FIELDS, as_dict=True) or {}
	return EmployeeProfile(
		province=emp.get("cp_province_of_employment") or settings.get("default_province") or "AB",
		federal_claim_amount=flt(emp.get("cp_federal_claim_amount")),
		provincial_claim_amount=flt(emp.get("cp_provincial_claim_amount")),
		additional_tax=flt(emp.get("cp_additional_tax")),
		federal_no_claim=bool(emp.get("cp_federal_no_claim")),
		provincial_no_claim=bool(emp.get("cp_provincial_no_claim")),
		cpp_exempt=bool(emp.get("cp_cpp_exempt")),
		ei_exempt=bool(emp.get("cp_ei_exempt")),
		date_of_birth=getdate(emp.get("date_of_birth")) if emp.get("date_of_birth") else None,
	)


def earning_lines(doc):
	rows = [r for r in (doc.get("earnings") or []) if not r.get("statistical_component") and not r.get("do_not_include_in_total")]
	names = list({r.salary_component for r in rows})
	flags = {}
	if names:
		for c in frappe.get_all("Salary Component", filters={"name": ["in", names]}, fields=["name"] + COMPONENT_FLAGS):
			flags[c["name"]] = c
	lines = []
	for r in rows:
		f = flags.get(r.salary_component, {})
		lines.append(
			EarningLine(
				amount=flt(r.amount),
				non_periodic=bool(f.get("cp_non_periodic")),
				exclude_from_taxable=bool(f.get("cp_exclude_from_taxable")),
				exclude_from_pensionable=bool(f.get("cp_exclude_from_pensionable")),
				exclude_from_insurable=bool(f.get("cp_exclude_from_insurable")),
			)
		)
	return lines


def is_prior(slip, doc):
	"""True when an earlier slip was paid before this one (same year)."""
	sp, dp = getdate(slip["posting_date"]), getdate(doc.posting_date)
	if sp != dp:
		return sp < dp
	return getdate(slip["start_date"]) < getdate(doc.start_date)


def year_to_date(doc, mapping):
	year = getdate(doc.posting_date).year
	slips = frappe.get_all(
		"Salary Slip",
		filters={
			"employee": doc.employee,
			"company": doc.company,
			"docstatus": 1,
			"posting_date": ["between", [f"{year}-01-01", f"{year}-12-31"]],
			"name": ["!=", doc.name or ""],
		},
		fields=["name", "posting_date", "start_date", "gross_pay", "cp_pensionable_earnings", "cp_rate_edition"],
	)
	slips = [s for s in slips if is_prior(s, doc)]
	totals = {"cpp": 0.0, "cpp2": 0.0, "ei": 0.0, "pensionable": 0.0}
	if not slips:
		return YearToDate()
	for s in slips:
		# Slips made before this app was installed: assume gross pay was pensionable.
		totals["pensionable"] += flt(s.get("cp_pensionable_earnings")) if s.get("cp_rate_edition") else flt(s.get("gross_pay"))
	comp_to_key = {}
	for field, key in (("cpp_component", "cpp"), ("cpp2_component", "cpp2"), ("ei_component", "ei")):
		if mapping.get(field):
			comp_to_key.setdefault(mapping.get(field), key)
	if comp_to_key:
		details = frappe.get_all(
			"Salary Detail",
			filters={
				"parenttype": "Salary Slip",
				"parentfield": "deductions",
				"parent": ["in", [s["name"] for s in slips]],
				"salary_component": ["in", list(comp_to_key)],
			},
			fields=["salary_component", "amount"],
		)
		for d in details:
			totals[comp_to_key[d["salary_component"]]] += flt(d["amount"])
	return YearToDate(**{k: Decimal(str(round(v, 2))) for k, v in totals.items()})


def compute_for_slip(doc, settings=None, mapping=None):
	"""Return (DeductionResult, edition label) for a Salary Slip document."""
	settings = settings or get_settings()
	mapping = mapping or get_mapping(settings, doc.company)
	if not mapping:
		raise CanadianPayrollError(_("Company {0} is not set up in Canadian Payroll Settings.").format(doc.company))
	profile = employee_profile(doc.employee, settings)
	cra, edition = cra_data_for_date(doc.posting_date or doc.end_date)
	frequency = doc.get("payroll_frequency") or settings.get("default_payroll_frequency")
	pay_date = getdate(doc.posting_date or doc.end_date)
	result = compute(cra, frequency, profile, earning_lines(doc), year_to_date(doc, mapping), pay_date=pay_date)
	return result, edition


def apply_result(doc, mapping, result, edition):
	amounts = result.amounts()
	for field, key in MAPPING_FIELDS.items():
		component = mapping.get(field)
		if not component:
			continue
		amount = flt(amounts[key], 2)
		row = next((r for r in doc.get("deductions") or [] if r.salary_component == component), None)
		if row is None:
			if not amount:
				continue
			row = doc.append(
				"deductions",
				{
					"salary_component": component,
					"abbr": frappe.get_cached_value("Salary Component", component, "salary_component_abbr"),
				},
			)
		row.amount = amount
		row.default_amount = amount
		if key in EMPLOYER_KEYS:
			# Employer contributions are shown on the slip but do not reduce net pay.
			row.do_not_include_in_total = 1

	doc.cp_rate_edition = edition
	doc.cp_taxable_earnings = flt(result.taxable, 2)
	doc.cp_pensionable_earnings = flt(result.pensionable, 2)
	doc.cp_insurable_earnings = flt(result.insurable, 2)
	doc.cp_federal_claim_code = result.federal_claim_code
	doc.cp_provincial_claim_code = result.provincial_claim_code
	doc.cp_bonus_tax = flt(result.bonus_tax, 2)
	doc.cp_cpp_months = result.cpp_months
	doc.cp_cpp_exempt = 1 if result.cpp_exempt else 0
	doc.cp_notes = " ".join(result.notes)
	refresh_totals(doc)


def refresh_totals(doc):
	"""Recalculate total deduction and net pay after changing deduction rows."""
	if hasattr(doc, "set_net_pay"):
		doc.set_net_pay()
	else:  # fallback (also used by unit tests)
		doc.total_deduction = sum(flt(r.amount) for r in doc.deductions if not r.get("do_not_include_in_total"))
		doc.net_pay = flt(doc.gross_pay) - flt(doc.total_deduction) - flt(doc.get("total_loan_repayment"))
		doc.rounded_total = round(doc.net_pay)
	if hasattr(doc, "compute_component_wise_year_to_date"):
		doc.compute_component_wise_year_to_date()
