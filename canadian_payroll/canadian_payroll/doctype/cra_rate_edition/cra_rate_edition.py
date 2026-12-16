import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime

from canadian_payroll.calculation import effective_date_for


class CRARateEdition(Document):
	def validate(self):
		if not self.effective_date:
			self.effective_date = effective_date_for(int(self.tax_year), "jul" if self.edition_month == "July" else "jan")
		if getdate(self.effective_date).year != int(self.tax_year):
			frappe.throw(_("The effective date must be in tax year {0}.").format(self.tax_year))
		if self.is_new() and self.status not in ("Draft", None, "") and not self.flags.ignore_status_check:
			frappe.throw(_("New CRA Rate Editions start as Draft. Use Approve to activate one."))
		if not self.is_new() and not self.flags.ignore_status_check:
			before = self.get_doc_before_save()
			if before and before.status != self.status:
				frappe.throw(_("Use the Approve or Reject buttons to change the status."))
			if before and before.status in ("Active", "Superseded") and self.files_changed(before):
				frappe.throw(_("The data of an approved edition cannot be changed. Create a new edition instead."))

	def files_changed(self, before):
		key = lambda d: [(r.file_name, r.content) for r in d.files]
		return key(before) != key(self)

	def check_approver(self):
		approver = frappe.db.get_single_value("Canadian Payroll Settings", "approver")
		if frappe.session.user != approver and "System Manager" not in frappe.get_roles():
			frappe.throw(_("Only the Rate Approver in Canadian Payroll Settings or a System Manager can do this."), frappe.PermissionError)

	@frappe.whitelist()
	def approve(self):
		self.check_approver()
		if self.status != "Draft":
			frappe.throw(_("Only Draft editions can be approved."))
		from canadian_payroll.rate_editions import load_rows
		from canadian_payroll.updater import smoke_test

		try:
			cra = load_rows([(r.file_name, r.content) for r in self.files], int(self.tax_year))
			self.smoke_test = smoke_test(cra)
		except Exception as e:
			frappe.throw(_("The CRA data in this edition does not load: {0}").format(e))

		for name in frappe.get_all(
			"CRA Rate Edition",
			filters={"status": "Active", "name": ["!=", self.name], "effective_date": ["<=", self.effective_date]},
			pluck="name",
		):
			other = frappe.get_doc("CRA Rate Edition", name)
			other.status = "Superseded"
			other.flags.ignore_status_check = True
			other.save(ignore_permissions=True)

		self.status = "Active"
		self.approved_by = frappe.session.user
		self.approved_on = now_datetime()
		self.flags.ignore_status_check = True
		self.save()
		return self.status

	@frappe.whitelist()
	def reject(self):
		self.check_approver()
		if self.status != "Draft":
			frappe.throw(_("Only Draft editions can be rejected."))
		self.status = "Rejected"
		self.flags.ignore_status_check = True
		self.save()
		return self.status
