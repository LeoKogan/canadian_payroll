"""Tests for the Frappe glue (salary_slip, updater) against the frappe stub."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import frappe
import pytest
from payroll_calc.config import PACKAGE_DATA_ROOT
from payroll_calc.data.loader import load_cra_data

from canadian_payroll import rate_editions, salary_slip, updater

D = Decimal
if not getattr(frappe, "_is_stub", False):
	pytest.skip("glue tests use the frappe stub; run them with bench run-tests on a real site", allow_module_level=True)


class Row(SimpleNamespace):
	def get(self, k, default=None):
		return getattr(self, k, default)


class FakeSlip(SimpleNamespace):
	doctype = "Salary Slip"

	def get(self, k, default=None):
		return getattr(self, k, default)

	def append(self, field, values):
		row = Row(amount=0, do_not_include_in_total=0, **values)
		getattr(self, field).append(row)
		return row


MAPPING = Row(company="Test Co", federal_tax_component="Income Tax", provincial_tax_component="Income Tax AB",
              cpp_component="CPP", cpp2_component="CPP2", ei_component="EI",
              employer_cpp_component="CPP Employer", employer_cpp2_component=None, employer_ei_component="EI Employer")
SETTINGS = Row(enabled=1, default_province="AB", default_payroll_frequency="Fortnightly", company_mappings=[MAPPING],
               auto_check_updates=1, approver="hr@example.com", last_missing_notice=None)


@pytest.fixture
def env(monkeypatch):
	cra = load_cra_data(year=2026, data_dir=PACKAGE_DATA_ROOT)
	state = {"employee": {}, "prior": [], "details": [], "components": []}

	def get_all(doctype, filters=None, fields=None, **kw):
		if doctype == "Salary Slip":
			return state["prior"]
		if doctype == "Salary Detail":
			return state["details"]
		if doctype == "Salary Component":
			return state["components"]
		return []

	monkeypatch.setattr(frappe, "get_all", get_all)
	monkeypatch.setattr(frappe, "get_cached_doc", lambda *a, **k: SETTINGS)
	monkeypatch.setattr(frappe, "get_cached_value", lambda *a, **k: "X")
	monkeypatch.setattr(frappe.db, "get_value", lambda *a, **k: state["employee"])
	monkeypatch.setattr(salary_slip, "cra_data_for_date", lambda d: (cra, "CRA-2026-January"))
	return state


def slip(gross=1200, earnings=None, posting="2026-06-12", start="2026-05-30"):
	earnings = earnings or [Row(salary_component="Wages", amount=gross)]
	return FakeSlip(name="SAL-1", company="Test Co", employee="EMP-1", posting_date=posting, start_date=start,
	                end_date=posting, payroll_frequency="Fortnightly", gross_pay=sum(r.amount for r in earnings),
	                earnings=earnings, deductions=[], total_loan_repayment=0)


def amounts(doc):
	return {r.salary_component: r.amount for r in doc.deductions}


def test_validate_writes_components(env):
	doc = slip()
	salary_slip.validate(doc)
	a = amounts(doc)
	assert a == {"Income Tax": 59.72, "Income Tax AB": 19.30, "CPP": 63.39, "EI": 19.56,
	             "CPP Employer": 63.39, "EI Employer": 27.38}  # CPP2 is 0, so no row is added
	employer = [r for r in doc.deductions if r.salary_component.endswith("Employer")]
	assert all(r.do_not_include_in_total for r in employer)
	assert doc.total_deduction == pytest.approx(59.72 + 19.30 + 63.39 + 19.56)
	assert doc.net_pay == pytest.approx(1200 - doc.total_deduction)
	assert doc.cp_rate_edition == "CRA-2026-January" and doc.cp_pensionable_earnings == 1200


def test_disabled_or_unmapped_company(env, monkeypatch):
	doc = slip()
	doc.company = "Other Co"
	salary_slip.validate(doc)
	assert doc.deductions == []


def test_exempt_flags_from_employee(env):
	env["employee"] = {"cp_cpp_exempt": 1, "cp_ei_exempt": 1}
	doc = slip()
	salary_slip.validate(doc)
	a = amounts(doc)
	assert "CPP" not in a and "EI" not in a
	assert a["Income Tax"] > 59.72


def test_birth_date_auto_exempt(env):
	env["employee"] = {"date_of_birth": "2010-02-01"}  # 16 years old
	doc = slip()
	salary_slip.validate(doc)
	assert "CPP" not in amounts(doc) and doc.cp_cpp_exempt == 1
	assert amounts(doc)["EI"] == 19.56


def test_ytd_from_prior_slips(env):
	env["prior"] = [{"name": "SAL-0", "posting_date": date(2026, 5, 29), "start_date": date(2026, 5, 16),
	                 "gross_pay": 50000, "cp_pensionable_earnings": 50000, "cp_rate_edition": "CRA-2026-January"},
	                {"name": "SAL-LATER", "posting_date": date(2026, 7, 10), "start_date": date(2026, 6, 27),
	                 "gross_pay": 1, "cp_pensionable_earnings": 1, "cp_rate_edition": "x"}]
	cra = load_cra_data(year=2026)
	env["details"] = [{"salary_component": "CPP", "amount": float(cra.cpp.max_total) - 10},
	                  {"salary_component": "EI", "amount": float(cra.ei.max_employee_premium)}]
	doc = slip()
	ytd = salary_slip.year_to_date(doc, MAPPING)
	assert ytd.pensionable == D("50000.00")  # the later slip is ignored
	salary_slip.validate(doc)
	a = amounts(doc)
	assert a["CPP"] == 10.0 and "EI" not in a


def test_bonus_component(env):
	env["components"] = [{"name": "Bonus", "cp_non_periodic": 1}]
	doc = slip(earnings=[Row(salary_component="Wages", amount=1200), Row(salary_component="Bonus", amount=2000)])
	salary_slip.validate(doc)
	assert doc.cp_bonus_tax > 0
	a = amounts(doc)
	assert a["Income Tax"] + a["Income Tax AB"] == pytest.approx(59.72 + 19.30 + doc.cp_bonus_tax)


def test_is_prior():
	doc = SimpleNamespace(posting_date="2026-06-12", start_date="2026-05-30")
	assert salary_slip.is_prior({"posting_date": "2026-05-29", "start_date": "2026-05-16"}, doc)
	assert not salary_slip.is_prior({"posting_date": "2026-06-26", "start_date": "2026-06-13"}, doc)
	assert salary_slip.is_prior({"posting_date": "2026-06-12", "start_date": "2026-05-01"}, doc)


# ── updater ─────────────────────────────────────────────────────────────

class FakeResp:
	def __init__(self, status=200, text="", ctype="text/csv"):
		self.status_code, self.content, self.headers, self.encoding = status, text.encode(), {"Content-Type": ctype}, "utf-8"


class FakeSession:
	def __init__(self, handler):
		self.handler = handler

	def __enter__(self):
		return self

	def __exit__(self, *a):
		return False

	def get(self, url, timeout=None):
		return self.handler(url)


def test_fetch_not_published_is_quiet(monkeypatch):
	monkeypatch.setattr(updater.requests, "Session", lambda: FakeSession(lambda u: FakeResp(404)))
	assert updater.fetch_edition_files(2027, "jan") is None


def test_fetch_network_error_is_quiet(monkeypatch):
	def boom(u):
		raise updater.requests.ConnectionError("offline")

	monkeypatch.setattr(updater.requests, "Session", lambda: FakeSession(boom))
	frappe.error_log.clear()
	assert updater.check_edition(2027, "jan", SETTINGS) is None
	assert frappe.error_log == []


def test_bundled_files_parse_and_smoke():
	rows = rate_editions.bundled_rows(2026)
	assert len(rows) == 21
	msg = updater.smoke_test(rate_editions.load_rows(rows, 2026))
	assert "federal 59.72" in msg


def test_new_edition_created_as_draft(monkeypatch):
	# Pretend the CRA published "2027" files identical to 2026 (renamed).
	rows = {n.replace("-26e", "-27e"): c for n, c in rate_editions.bundled_rows(2026)}
	monkeypatch.setattr(updater.requests, "Session",
	                    lambda: FakeSession(lambda u: FakeResp(200, rows[u.rsplit("/", 1)[1]])))
	created = {}

	class Doc(SimpleNamespace):
		doctype = "CRA Rate Edition"

		def insert(self, **k):
			self.name = "CRA-2027-January"
			created["doc"] = self

	monkeypatch.setattr(frappe, "get_doc", lambda d: Doc(**d) if d["doctype"] == "CRA Rate Edition" else Doc(**d))
	monkeypatch.setattr(frappe.db, "get_value", lambda *a, **k: "hr@example.com")
	frappe.sent.clear()
	doc = updater.check_edition(2027, "jan", SETTINGS)
	assert doc.status == "Draft" and str(doc.effective_date) == "2027-01-01"
	assert len(doc.files) == 21 and "engine was built before 2027" in doc.engine_note
	assert frappe.sent and "approval" in frappe.sent[0]["subject"]


def test_bad_data_logs_one_error(monkeypatch):
	monkeypatch.setattr(updater.requests, "Session", lambda: FakeSession(lambda u: FakeResp(200, "garbage")))
	frappe.error_log.clear()
	assert updater.check_edition(2027, "jan", SETTINGS) is None
	assert len(frappe.error_log) == 1


def test_daily_outside_window_does_nothing(monkeypatch):
	monkeypatch.setattr(frappe, "get_single", lambda *a: SETTINGS)
	monkeypatch.setattr(updater, "nowdate", lambda: "2026-09-01")
	called = []
	monkeypatch.setattr(updater, "check_edition", lambda *a, **k: called.append(a))
	updater.daily()
	assert called == []
