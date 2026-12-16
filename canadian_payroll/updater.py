"""Yearly CRA rate update: find a new T4127 edition, load it as a Draft, tell the approver.

Runs daily from the scheduler but only does anything from Dec 15 to Jan 31
(January edition) and from Jun 1 to Jul 31 (July edition, which the CRA
publishes only in some years). Network problems and "not published yet" are
normal and stay silent; only real errors (bad data, failed email) are logged.
"""

import frappe
import requests
from frappe import _
from frappe.utils import get_url_to_form, getdate, now_datetime, nowdate
from payroll_calc.download_cra import T4127_BASE_TEMPLATE, csv_filenames

from canadian_payroll.calculation import (
	EarningLine,
	EmployeeProfile,
	compute,
	effective_date_for,
	update_window_candidates,
)
from canadian_payroll.rate_editions import decode_csv, load_rows, sha256

EDITION_LABEL = {"jan": "January", "jul": "July"}
TIMEOUT = 20


def daily():
	settings = frappe.get_single("Canadian Payroll Settings")
	if not settings.auto_check_updates:
		return
	today = getdate(nowdate())
	for year, edition in update_window_candidates(today):
		found = check_edition(year, edition, settings)
		if not found and edition == "jan" and today.month == 1 and today.day >= 20:
			remind_missing(year, settings)


def edition_exists(year, edition):
	return frappe.db.exists("CRA Rate Edition", {"tax_year": year, "edition_month": EDITION_LABEL[edition]})


def fetch_edition_files(year, edition):
	"""Download every CSV of an edition. Returns [(name, text)], or None if not available."""
	base = T4127_BASE_TEMPLATE.format(edition=edition)
	rows = []
	try:
		with requests.Session() as s:
			for name in csv_filenames(year, edition):
				r = s.get(f"{base}/{name}", timeout=TIMEOUT)
				if r.status_code != 200 or "text/html" in (r.headers.get("Content-Type") or ""):
					return None  # not published yet (or moved): stay quiet
				rows.append((name, decode_csv(r.content)))
	except requests.RequestException:
		return None
	return rows, base


def smoke_test(cra):
	"""A quick sanity run so a broken CSV never reaches the approver."""
	r = compute(cra, "Fortnightly", EmployeeProfile(province="AB"), [EarningLine(amount=1200)])
	if not (r.federal_tax > 0 and r.cpp > 0 and r.ei > 0):
		raise ValueError(f"Smoke test gave implausible results: {r.as_dict()}")
	return f"$1,200 biweekly AB claim code 1: federal {r.federal_tax}, AB {r.provincial_tax}, CPP {r.cpp}, EI {r.ei}"


def check_edition(year, edition, settings=None, notify=True):
	"""Create a Draft CRA Rate Edition if the CRA has published it. Returns the doc or None."""
	if edition_exists(year, edition):
		return None
	fetched = fetch_edition_files(year, edition)
	if not fetched:
		return None
	rows, base = fetched
	try:
		cra = load_rows(rows, year)
		smoke = smoke_test(cra)
	except Exception:
		frappe.log_error(title=f"Canadian Payroll: CRA {year} {EDITION_LABEL[edition]} data could not be parsed")
		return None

	doc = frappe.get_doc(
		{
			"doctype": "CRA Rate Edition",
			"tax_year": year,
			"edition_month": EDITION_LABEL[edition],
			"effective_date": effective_date_for(year, edition),
			"status": "Draft",
			"source_urls": "\n".join(f"{base}/{n}" for n, _c in rows),
			"smoke_test": smoke,
			"engine_note": engine_note(year),
			"files": [{"file_name": n, "content": c, "sha256": sha256(c)} for n, c in rows],
		}
	)
	doc.insert(ignore_permissions=True)
	if notify:
		notify_approver(doc, settings or frappe.get_single("Canadian Payroll Settings"))
	return doc


def engine_note(year):
	from canadian_payroll.rate_editions import bundled_years

	if year in bundled_years():
		return f"The installed Canadian Payroll app already includes {year} data."
	return (
		f"The installed T4127 engine was built before {year}. A few yearly constants live in the engine "
		"code (federal BPAF range, Alberta K5P threshold, Ontario/BC reductions). Update the Canadian "
		"Payroll app (and its engine) before approving, then compare one slip with the CRA PDOC."
	)


def _approver(settings):
	return settings.get("approver") or "Administrator"


def _send(settings, subject, message, doc=None):
	user = _approver(settings)
	email = frappe.db.get_value("User", user, "email") or None
	try:
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"type": "Alert",
				"subject": subject,
				"email_content": message,
				"document_type": doc.doctype if doc else None,
				"document_name": doc.name if doc else None,
			}
		).insert(ignore_permissions=True)
		if email:
			frappe.sendmail(recipients=[email], subject=subject, message=message)
	except Exception:
		frappe.log_error(title="Canadian Payroll: could not notify the rate approver")


def notify_approver(doc, settings):
	subject = _("New CRA payroll rates ready for approval: {0}").format(doc.name)
	message = _(
		"The CRA published the {0} {1} payroll deduction tables (T4127). They are loaded as a Draft "
		"CRA Rate Edition and will not be used until you approve them.<br><br>Smoke test: {2}<br>{3}"
		"<br><br><a href='{4}'>Review and approve</a>"
	).format(doc.edition_month, doc.tax_year, doc.smoke_test, doc.engine_note, get_url_to_form(doc.doctype, doc.name))
	_send(settings, subject, message, doc)


def remind_missing(year, settings):
	if settings.get("last_missing_notice") == str(year):
		return
	subject = _("CRA {0} payroll rates not found yet").format(year)
	message = _(
		"Canadian Payroll could not download the January {0} T4127 tables from canada.ca. The CRA may have "
		"moved the files. Update the Canadian Payroll app, or create a CRA Rate Edition by hand, before the "
		"first {0} pay run. Until then, {0} slips will stop with an error rather than use old rates."
	).format(year)
	_send(settings, subject, message)
	frappe.db.set_single_value("Canadian Payroll Settings", "last_missing_notice", str(year))


@frappe.whitelist()
def check_now():
	"""Manual 'Check for new CRA rates' button."""
	frappe.only_for("System Manager")
	today = getdate(nowdate())
	candidates = update_window_candidates(today) or [(today.year, "jan"), (today.year + 1, "jan"), (today.year, "jul")]
	created = []
	for year, edition in candidates:
		doc = check_edition(year, edition)
		if doc:
			created.append(doc.name)
	frappe.db.set_single_value("Canadian Payroll Settings", "last_checked", now_datetime())
	return created
