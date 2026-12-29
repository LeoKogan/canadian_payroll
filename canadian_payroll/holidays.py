"""Statutory holidays: load each province's holidays from canada-holidays.ca into ERPNext Holiday Lists.

One Holiday List per province and year ("Canada AB 2027"). Lists are created but
never assigned to a company or employee. An existing list only gets missing
holidays added, so rows edited or added by hand are kept.
"""

from datetime import date, timedelta

import frappe
import requests
from frappe import _
from frappe.utils import cint, getdate, nowdate

API_BASE = "https://canada-holidays.ca/api/v1"
TIMEOUT = 20
PROVINCES = ("AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT")
WEEKLY_OFFS = {  # date.weekday(): Monday is 0
	"Saturday and Sunday": (5, 6),
	"Sunday": (6,),
	"None": (),
}
DEFAULT_WEEKLY_OFF = "Saturday and Sunday"


def list_name(province, year):
	return f"Canada {province} {year}"


def fetch_holidays(province, year):
	"""Return [(day off, name)] for a province. Raises on network errors or unexpected data."""
	r = requests.get(f"{API_BASE}/provinces/{province}", params={"year": year}, timeout=TIMEOUT)
	r.raise_for_status()
	return parse_holidays(r.json(), province, year)


def parse_holidays(payload, province, year):
	"""Use the observed date (the weekday off when a holiday falls on a weekend)."""
	data = payload["province"]
	if data["id"] != province:
		raise ValueError(f"Asked for {province}, got {data['id']}")
	by_day = {}
	for h in data["holidays"]:
		actual = date.fromisoformat(h["date"])
		if actual.year != year:
			raise ValueError(f"Asked for {year}, got {actual}")
		day = date.fromisoformat(h.get("observedDate") or h["date"])
		if day.year != year:  # a Holiday List cannot hold dates outside its own year
			day = actual
		by_day.setdefault(day, []).append(h["nameEn"])
	if not by_day:
		raise ValueError(f"No holidays returned for {province} {year}")
	return [(day, " / ".join(names)) for day, names in sorted(by_day.items())]


def weekly_off_days(year, setting):
	weekdays = WEEKLY_OFFS[setting or DEFAULT_WEEKLY_OFF]
	day = date(year, 1, 1)
	while day.year == year:
		if day.weekday() in weekdays:
			yield day
		day += timedelta(days=1)


def sync_province(province, year, settings):
	"""Create or top up one Holiday List. Returns "created", "updated" or "unchanged"."""
	holidays = fetch_holidays(province, year)
	name = list_name(province, year)

	if frappe.db.exists("Holiday List", name):
		doc = frappe.get_doc("Holiday List", name)
		present = {getdate(row.holiday_date) for row in doc.holidays}
		missing = [(day, title) for day, title in holidays if day not in present]
		if not missing:
			return "unchanged"
		for day, title in missing:
			doc.append("holidays", {"holiday_date": day, "description": title, "weekly_off": 0})
		doc.save(ignore_permissions=True)
		return "updated"

	rows = [{"holiday_date": day, "description": title, "weekly_off": 0} for day, title in holidays]
	taken = {day for day, _title in holidays}
	rows += [
		{"holiday_date": day, "description": day.strftime("%A"), "weekly_off": 1}
		for day in weekly_off_days(year, settings.get("holiday_weekly_off"))
		if day not in taken
	]
	rows.sort(key=lambda row: row["holiday_date"])
	frappe.get_doc(
		{
			"doctype": "Holiday List",
			"holiday_list_name": name,
			"from_date": date(year, 1, 1),
			"to_date": date(year, 12, 31),
			"holidays": rows,
		}
	).insert(ignore_permissions=True)
	return "created"


def provinces_in_use(settings):
	"""The default province plus every active employee's province of employment."""
	used = set(
		frappe.get_all("Employee", filters={"status": "Active"}, pluck="cp_province_of_employment", distinct=True)
	)
	used.add(settings.get("default_province") or "AB")
	return [p for p in PROVINCES if p in used]


def daily():
	"""On December 31, sync next year's lists.

	On other days only create this year's lists if they are missing, which also
	retries a December 31 run that failed. The API is not called once they exist.
	"""
	settings = frappe.get_single("Canadian Payroll Settings")
	if not settings.get("auto_sync_holidays"):
		return
	today = getdate(nowdate())
	year_end = (today.month, today.day) == (12, 31)
	year = today.year + 1 if year_end else today.year
	for province in provinces_in_use(settings):
		if not year_end and frappe.db.exists("Holiday List", list_name(province, year)):
			continue
		try:
			sync_province(province, year, settings)
		except requests.RequestException:
			continue  # site unreachable: try again tomorrow
		except Exception:
			frappe.log_error(title=f"Canadian Payroll: could not load {province} {year} holidays")


@frappe.whitelist()
def sync_now(year):
	"""Manual 'Sync Statutory Holidays' button. Returns {list name: outcome}."""
	frappe.only_for(("System Manager", "HR Manager"))
	year = cint(year)
	settings = frappe.get_single("Canadian Payroll Settings")
	result = {}
	for province in provinces_in_use(settings):
		try:
			result[list_name(province, year)] = sync_province(province, year, settings)
		except requests.RequestException as e:
			frappe.throw(_("Could not get {0} {1} holidays from canada-holidays.ca: {2}").format(province, year, e))
	return result
