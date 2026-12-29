import frappe

SETTINGS = "Canadian Payroll Settings"


def execute():
	"""Field defaults don't reach a settings record that is already saved, so set them here."""
	if not frappe.db.get_singles_dict(SETTINGS):
		return  # never saved: the defaults still apply
	frappe.db.set_single_value(SETTINGS, "auto_sync_holidays", 1)
	frappe.db.set_single_value(SETTINGS, "holiday_weekly_off", "Saturday and Sunday")
