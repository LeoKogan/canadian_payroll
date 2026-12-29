"""Tests for the canada-holidays.ca sync against the frappe stub."""

from datetime import date
from types import SimpleNamespace

import frappe
import pytest

from canadian_payroll import holidays

if not getattr(frappe, "_is_stub", False):
	pytest.skip("these tests use the frappe stub", allow_module_level=True)

SETTINGS = {"default_province": "AB", "auto_sync_holidays": 1}


def holiday(day, name, observed=None):
	return {"date": day, "nameEn": name, "observedDate": observed or day}


PAYLOAD = {
	"province": {
		"id": "AB",
		"holidays": [
			holiday("2027-01-01", "New Year’s Day"),
			holiday("2027-12-25", "Christmas Day", "2027-12-27"),  # a Saturday
		],
	}
}


class FakeList(SimpleNamespace):
	def append(self, field, values):
		getattr(self, field).append(SimpleNamespace(**values))

	def insert(self, **k):
		self.inserted = True

	def save(self, **k):
		self.saved = True


@pytest.fixture
def site(monkeypatch):
	"""Holiday Lists by name; the API always answers with PAYLOAD."""
	lists, calls = {}, []

	def get_doc(arg, name=None):
		if name:
			return lists[name]
		doc = FakeList(**{**arg, "holidays": [SimpleNamespace(**r) for r in arg["holidays"]]})
		lists[doc.holiday_list_name] = doc
		return doc

	def get(url, params=None, timeout=None):
		calls.append((url, params))
		return SimpleNamespace(raise_for_status=lambda: None, json=lambda: PAYLOAD)

	monkeypatch.setattr(frappe, "get_doc", get_doc)
	monkeypatch.setattr(frappe, "get_single", lambda *a: SETTINGS)
	monkeypatch.setattr(frappe.db, "exists", lambda dt, name: name in lists)
	monkeypatch.setattr(holidays.requests, "get", get)
	frappe.error_log.clear()
	return SimpleNamespace(lists=lists, calls=calls)


def stat_days(doc):
	return {r.holiday_date: r.description for r in doc.holidays if not r.weekly_off}


def test_creates_list_with_observed_dates_and_weekends(site):
	assert holidays.sync_province("AB", 2027, SETTINGS) == "created"
	doc = site.lists["Canada AB 2027"]
	assert site.calls == [("https://canada-holidays.ca/api/v1/provinces/AB", {"year": 2027})]
	assert doc.inserted and (doc.from_date, doc.to_date) == (date(2027, 1, 1), date(2027, 12, 31))
	assert stat_days(doc) == {date(2027, 1, 1): "New Year’s Day", date(2027, 12, 27): "Christmas Day"}
	assert sum(r.weekly_off for r in doc.holidays) == 104


def test_holiday_on_weekly_off_is_listed_once(monkeypatch, site):
	monkeypatch.setattr(holidays, "fetch_holidays", lambda *a: [(date(2027, 3, 28), "Easter Sunday")])
	holidays.sync_province("AB", 2027, SETTINGS)
	rows = [r for r in site.lists["Canada AB 2027"].holidays if r.holiday_date == date(2027, 3, 28)]
	assert [r.description for r in rows] == ["Easter Sunday"] and not rows[0].weekly_off


def test_existing_list_keeps_manual_rows(site):
	site.lists["Canada AB 2027"] = doc = FakeList(holidays=[
		SimpleNamespace(holiday_date="2027-01-01", description="Edited", weekly_off=0),
		SimpleNamespace(holiday_date="2027-08-02", description="Company day", weekly_off=0),
	])
	assert holidays.sync_province("AB", 2027, SETTINGS) == "updated"
	assert [r.description for r in doc.holidays] == ["Edited", "Company day", "Christmas Day"]
	assert holidays.sync_province("AB", 2027, SETTINGS) == "unchanged"


def test_observed_date_outside_the_year_uses_actual_date():
	payload = {"province": {"id": "AB", "holidays": [holiday("2027-01-01", "New Year", "2026-12-31")]}}
	assert holidays.parse_holidays(payload, "AB", 2027) == [(date(2027, 1, 1), "New Year")]


@pytest.mark.parametrize("payload", [
	{"province": {"id": "BC", "holidays": []}},
	{"province": {"id": "AB", "holidays": []}},
	{"province": {"id": "AB", "holidays": [holiday("2026-01-01", "Wrong year")]}},
])
def test_unexpected_data_is_refused(payload):
	with pytest.raises(ValueError):
		holidays.parse_holidays(payload, "AB", 2027)


def test_provinces_in_use(monkeypatch):
	monkeypatch.setattr(frappe, "get_all", lambda *a, **k: ["ON", None, "", "QC"])
	assert holidays.provinces_in_use(SETTINGS) == ["AB", "ON", "QC"]


def test_daily_syncs_next_year_on_december_31(monkeypatch, site):
	site.lists["Canada AB 2026"] = FakeList(holidays=[])
	monkeypatch.setattr(holidays, "nowdate", lambda: "2026-12-30")
	holidays.daily()
	assert site.calls == []
	monkeypatch.setattr(holidays, "nowdate", lambda: "2026-12-31")
	holidays.daily()
	assert len(stat_days(site.lists["Canada AB 2027"])) == 2


def test_december_31_tops_up_a_list_made_earlier(monkeypatch, site):
	site.lists["Canada AB 2027"] = doc = FakeList(holidays=[])
	monkeypatch.setattr(holidays, "nowdate", lambda: "2026-12-31")
	holidays.daily()
	assert [r.description for r in doc.holidays] == ["New Year’s Day", "Christmas Day"]


def test_missed_december_31_is_retried_once_in_january(monkeypatch, site):
	monkeypatch.setattr(holidays, "nowdate", lambda: "2027-01-01")
	holidays.daily()
	holidays.daily()
	assert "Canada AB 2027" in site.lists and len(site.calls) == 1


def test_daily_can_be_turned_off(monkeypatch, site):
	monkeypatch.setattr(frappe, "get_single", lambda *a: {**SETTINGS, "auto_sync_holidays": 0})
	holidays.daily()
	assert site.calls == []


def test_network_error_is_quiet_daily_but_shown_on_button(monkeypatch, site):
	def offline(*a, **k):
		raise holidays.requests.ConnectionError("offline")

	monkeypatch.setattr(holidays.requests, "get", offline)
	holidays.daily()
	assert frappe.error_log == [] and site.lists == {}
	with pytest.raises(frappe.ValidationError):
		holidays.sync_now("2027")
