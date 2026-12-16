import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from canadian_payroll.custom_fields import get_custom_fields

BUNDLED_YEAR = 2026
BUNDLED_EDITION_NUMBER = 122  # T4127 122nd edition, effective January 1, 2026


def after_install():
	create_custom_fields(get_custom_fields(), update=True)
	create_bundled_edition()


def after_migrate():
	create_custom_fields(get_custom_fields(), update=True)


def create_bundled_edition():
	"""Load the engine's bundled 2026 CSVs as the first Active CRA Rate Edition."""
	from canadian_payroll.rate_editions import bundled_rows, sha256
	from canadian_payroll.updater import engine_note

	if frappe.db.exists("CRA Rate Edition", {"tax_year": BUNDLED_YEAR, "edition_month": "January"}):
		return
	rows = bundled_rows(BUNDLED_YEAR)
	if not rows:
		return
	doc = frappe.get_doc(
		{
			"doctype": "CRA Rate Edition",
			"tax_year": BUNDLED_YEAR,
			"edition_month": "January",
			"edition_number": BUNDLED_EDITION_NUMBER,
			"effective_date": f"{BUNDLED_YEAR}-01-01",
			"status": "Active",
			"approved_by": "Administrator",
			"approved_on": frappe.utils.now_datetime(),
			"source_urls": "Bundled with the T4127 engine (https://www.canada.ca/content/dam/cra-arc/formspubs/pub/t4127-jan)",
			"engine_note": engine_note(BUNDLED_YEAR),
			"files": [{"file_name": n, "content": c, "sha256": sha256(c)} for n, c in rows],
		}
	)
	doc.flags.ignore_status_check = True
	doc.insert(ignore_permissions=True)


def before_uninstall():
	fields = get_custom_fields()
	for doctype, defs in fields.items():
		for d in defs:
			name = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": d["fieldname"]})
			if name:
				frappe.delete_doc("Custom Field", name, ignore_permissions=True)
