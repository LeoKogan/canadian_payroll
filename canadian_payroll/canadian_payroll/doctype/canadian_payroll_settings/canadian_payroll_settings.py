from frappe.model.document import Document


class CanadianPayrollSettings(Document):
	def validate(self):
		seen = set()
		for row in self.company_mappings:
			if row.company in seen:
				import frappe

				frappe.throw(frappe._("Company {0} is listed twice.").format(row.company))
			seen.add(row.company)
