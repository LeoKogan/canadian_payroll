"""Unit tests for the pure calculation glue (synthetic data only, no real employees)."""

from datetime import date
from decimal import ROUND_DOWN, Decimal

import pytest
from payroll_calc.calculator import calculate
from payroll_calc.config import PayPeriod, Province
from payroll_calc.data.loader import load_cra_data
from payroll_calc.models import DeductionRequest

from canadian_payroll.calculation import (
	CanadianPayrollError,
	EarningLine,
	EmployeeProfile,
	YearToDate,
	claim_code_for_amount,
	compute,
	cpp_age_status,
	effective_date_for,
	pick_edition,
	update_window_candidates,
)

D = Decimal
PAY_DATE = date(2026, 6, 12)


@pytest.fixture(scope="module")
def cra():
	return load_cra_data(year=2026)


def run(cra, gross, freq="Fortnightly", profile=None, ytd=None, lines=None, pay_date=PAY_DATE):
	lines = lines if lines is not None else [EarningLine(amount=D(str(gross)))]
	return compute(cra, freq, profile or EmployeeProfile(province="AB"), lines, ytd, pay_date=pay_date)


def expected_cpp(cra, gross, P, pm=12):
	exemption = (cra.cpp.basic_exemption / P).quantize(D("0.01"), rounding=ROUND_DOWN)
	return max(D(0), cra.cpp.total_rate * (D(str(gross)) - exemption)).quantize(D("0.01"))


# ── Reference smoke test ────────────────────────────────────────────────

def test_smoke_reference(cra):
	r = run(cra, 1200)
	assert (r.federal_tax, r.provincial_tax, r.cpp, r.ei) == (D("59.72"), D("19.30"), D("63.39"), D("19.56"))
	assert r.employer_cpp == r.cpp
	assert r.employer_ei == D("27.38")  # 19.56 x 1.4
	assert r.cpp2 == 0 and r.employer_cpp2 == 0


def test_zero_earnings(cra):
	r = run(cra, 0)
	assert r.total_employee == 0 and r.employer_ei == 0


# ── Exemption flags ─────────────────────────────────────────────────────

def test_cpp_exempt_flag(cra):
	base = run(cra, 1200)
	r = run(cra, 1200, profile=EmployeeProfile(province="AB", cpp_exempt=True))
	assert r.cpp == r.cpp2 == r.employer_cpp == r.employer_cpp2 == 0
	assert r.ei == base.ei
	assert r.federal_tax >= base.federal_tax  # loses the CPP credit
	assert r.cpp_exempt


def test_ei_exempt_flag(cra):
	base = run(cra, 1200)
	r = run(cra, 1200, profile=EmployeeProfile(province="AB", ei_exempt=True))
	assert r.ei == r.employer_ei == 0
	assert r.cpp == base.cpp
	assert r.insurable == 0


def test_both_exempt(cra):
	r = run(cra, 1200, profile=EmployeeProfile(province="AB", cpp_exempt=True, ei_exempt=True))
	assert r.cpp == r.ei == 0
	assert r.federal_tax > 0


def test_cpp_exempt_matches_engine_with_zero_pensionable(cra):
	r = run(cra, 1200, profile=EmployeeProfile(province="AB", cpp_exempt=True))
	e = calculate(DeductionRequest(province=Province.AB, pay_period=PayPeriod.BIWEEKLY, gross_pay=D("1200"),
	                               pensionable_earnings=D("0")), cra)
	assert r.federal_tax + r.provincial_tax == e.total_tax


# ── YTD maximums ────────────────────────────────────────────────────────

def test_ytd_cpp_maximum(cra):
	near = run(cra, 3000, ytd=YearToDate(cpp=cra.cpp.max_total - D("10")))
	assert near.cpp == D("10.00")
	at = run(cra, 3000, ytd=YearToDate(cpp=cra.cpp.max_total))
	assert at.cpp == 0 and at.employer_cpp == 0


def test_ytd_ei_maximum(cra):
	near = run(cra, 3000, ytd=YearToDate(ei=cra.ei.max_employee_premium - D("5")))
	assert near.ei == D("5.00")
	assert near.employer_ei == D("7.00")
	at = run(cra, 3000, ytd=YearToDate(ei=cra.ei.max_employee_premium))
	assert at.ei == 0


# ── CPP2 ────────────────────────────────────────────────────────────────

def test_cpp2_below_ympe_is_zero(cra):
	r = run(cra, 5000, "Monthly", ytd=YearToDate(pensionable=D("20000")))
	assert r.cpp2 == 0


def test_cpp2_crossing_ympe(cra):
	ytd_pi = cra.cpp.ympe - D("2000")
	r = run(cra, 10000, "Monthly", ytd=YearToDate(pensionable=ytd_pi, cpp=D("3000")))
	expected = ((ytd_pi + D("10000") - cra.cpp.ympe) * cra.cpp.second_additional_rate).quantize(D("0.01"))
	assert r.cpp2 == expected > 0
	assert r.employer_cpp2 == r.cpp2


def test_cpp2_maximum(cra):
	r = run(cra, 10000, "Monthly", ytd=YearToDate(pensionable=cra.cpp.yampe, cpp=cra.cpp.max_total,
	                                              cpp2=cra.cpp.max_second_additional - D("3")))
	assert r.cpp2 == D("3.00")
	assert r.cpp == 0


# ── Bonus (non-periodic) ────────────────────────────────────────────────

def test_bonus_tax_method(cra):
	lines = [EarningLine(amount=D("1200")), EarningLine(amount=D("2000"), non_periodic=True)]
	r = run(cra, None, lines=lines)
	periodic = run(cra, 1200)
	assert r.bonus_tax > 0
	assert r.federal_tax + r.provincial_tax == periodic.federal_tax + periodic.provincial_tax + r.bonus_tax
	assert r.cpp == expected_cpp(cra, 3200, 26)  # CPP on regular + bonus
	assert r.ei == (cra.ei.employee_rate * D("3200")).quantize(D("0.01"))
	e = calculate(DeductionRequest(province=Province.AB, pay_period=PayPeriod.BIWEEKLY, gross_pay=D("1200"),
	                               bonus=D("2000"), pensionable_earnings=D("3200"), insurable_earnings=D("3200")), cra)
	assert r.bonus_tax == e.bonus_tax.quantize(D("0.01"))  # engine returns it unrounded
	assert e.total_tax < r.federal_tax + r.provincial_tax - r.bonus_tax  # engine alone under-taxes the regular pay


def test_non_taxable_and_non_insurable_components(cra):
	lines = [EarningLine(amount=D("1200")),
	         EarningLine(amount=D("100"), exclude_from_taxable=True, exclude_from_pensionable=True,
	                     exclude_from_insurable=True)]
	assert run(cra, None, lines=lines).as_dict() == run(cra, 1200).as_dict() | {}


# ── Pay frequencies ─────────────────────────────────────────────────────

@pytest.mark.parametrize("freq,P,period,gross", [
	("Weekly", 52, PayPeriod.WEEKLY, "600"),
	("Bimonthly", 24, PayPeriod.SEMI_MONTHLY, "1300"),
	("Monthly", 12, PayPeriod.MONTHLY, "2600"),
	("Fortnightly", 26, PayPeriod.BIWEEKLY, "1200"),
])
def test_frequencies(cra, freq, P, period, gross):
	r = run(cra, gross, freq)
	e = calculate(DeductionRequest(province=Province.AB, pay_period=period, gross_pay=D(gross)), cra)
	assert r.cpp == expected_cpp(cra, gross, P) == e.cpp_total
	assert r.ei == (cra.ei.employee_rate * D(gross)).quantize(D("0.01"))
	assert r.federal_tax + r.provincial_tax == e.total_tax


def test_bad_frequency_and_quebec(cra):
	with pytest.raises(CanadianPayrollError):
		run(cra, 1000, "Daily")
	with pytest.raises(CanadianPayrollError):
		run(cra, 1000, profile=EmployeeProfile(province="QC"))


def test_other_province(cra):
	r = run(cra, 1200, profile=EmployeeProfile(province="ON"))
	assert r.cpp == D("63.39") and r.provincial_tax > 0


# ── TD1 claims ──────────────────────────────────────────────────────────

def test_claim_code_mapping(cra):
	fed = cra.federal_claim_codes
	assert claim_code_for_amount(fed, None) == 1
	assert claim_code_for_amount(fed, 0) == 1
	assert claim_code_for_amount(fed, D("16452")) == 1
	assert claim_code_for_amount(fed, D("18000")) == 2
	assert claim_code_for_amount(fed, D("10000"), no_claim=True) == 0
	assert claim_code_for_amount(fed, D("999999")) == 10


def test_additional_tax_goes_to_federal(cra):
	r = run(cra, 1200, profile=EmployeeProfile(province="AB", additional_tax=D("25")))
	assert r.federal_tax == D("84.72") and r.provincial_tax == D("19.30")


def test_higher_claim_lowers_tax(cra):
	r = run(cra, 1200, profile=EmployeeProfile(province="AB", federal_claim_amount=D("25000")))
	assert r.federal_claim_code > 1 and r.federal_tax < D("59.72")


# ── CPP age rules (date of birth) ───────────────────────────────────────

def test_age_rules_status():
	dob = date(2008, 5, 20)  # turns 18 in May 2026
	assert cpp_age_status(dob, date(2026, 5, 29))[0] is True     # birthday month: still exempt
	assert cpp_age_status(dob, date(2026, 6, 5)) == (False, 7, cpp_age_status(dob, date(2026, 6, 5))[2])
	assert cpp_age_status(dob, date(2025, 12, 1))[0] is True     # under 18
	assert cpp_age_status(dob, date(2027, 1, 8)) [:2] == (False, 12)
	old = date(1956, 3, 2)  # turns 70 in March 2026
	assert cpp_age_status(old, date(2026, 3, 31))[:2] == (False, 3)   # birthday month still contributes
	assert cpp_age_status(old, date(2026, 4, 1))[0] is True           # month after: stops
	assert cpp_age_status(old, date(2027, 2, 1))[0] is True
	assert cpp_age_status(None, date(2026, 4, 1)) == (False, 12, "")
	assert cpp_age_status(date(2008, 12, 3), date(2026, 12, 20))[0] is True  # December birthday: none that year


def test_turning_18_month(cra):
	p = EmployeeProfile(province="AB", date_of_birth=date(2008, 5, 20))
	assert run(cra, 1200, profile=p, pay_date=date(2026, 5, 29)).cpp == 0
	after = run(cra, 1200, profile=p, pay_date=date(2026, 6, 12))
	assert after.cpp == D("63.39") and after.cpp_months == 7


def test_turning_70_month(cra):
	p = EmployeeProfile(province="AB", date_of_birth=date(1956, 3, 2))
	assert run(cra, 1200, profile=p, pay_date=date(2026, 3, 27)).cpp == D("63.39")
	r = run(cra, 1200, profile=p, pay_date=date(2026, 4, 10))
	assert r.cpp == 0 and r.cpp_exempt and r.ei > 0


def test_proration_of_maximum_turning_18(cra):
	p = EmployeeProfile(province="AB", date_of_birth=date(2008, 5, 20))  # PM = 7
	prorated_max = cra.cpp.max_total * D(7) / D(12)
	r = run(cra, 5000, "Monthly", profile=p, pay_date=date(2026, 11, 30),
	        ytd=YearToDate(cpp=prorated_max - D("20")))
	assert r.cpp == D("20.00")  # stops at the 7/12 maximum, not the full one
	full = run(cra, 5000, "Monthly", pay_date=date(2026, 11, 30), ytd=YearToDate(cpp=prorated_max - D("20")))
	assert full.cpp > D("20.00")


def test_proration_of_maximum_turning_70(cra):
	p = EmployeeProfile(province="AB", date_of_birth=date(1956, 3, 2))  # PM = 3
	prorated_max = cra.cpp.max_total * D(3) / D(12)
	r = run(cra, 9000, "Monthly", profile=p, pay_date=date(2026, 3, 31), ytd=YearToDate(cpp=prorated_max - D("1")))
	assert r.cpp == D("1.00")


def test_cpp2_threshold_prorated(cra):
	p = EmployeeProfile(province="AB", date_of_birth=date(1956, 6, 2))  # PM = 6
	half_ympe = cra.cpp.ympe * D(6) / D(12)
	ytd = YearToDate(pensionable=half_ympe, cpp=D("100"))
	r = run(cra, 4000, "Monthly", profile=p, pay_date=date(2026, 6, 30), ytd=ytd)
	assert r.cpp2 == (D("4000") * cra.cpp.second_additional_rate).quantize(D("0.01"))
	assert run(cra, 4000, "Monthly", pay_date=date(2026, 6, 30), ytd=ytd).cpp2 == 0


def test_manual_override_always_exempt(cra):
	p = EmployeeProfile(province="AB", date_of_birth=date(1959, 1, 1), cpp_exempt=True)  # age 67, CPT30
	r = run(cra, 1200, profile=p)
	assert r.cpp == 0 and r.cpp_exempt


# ── Rate editions and update window ─────────────────────────────────────

def test_pick_edition():
	eds = [
		{"name": "CRA-2026-January", "status": "Superseded", "effective_date": date(2026, 1, 1), "tax_year": 2026},
		{"name": "CRA-2026-July", "status": "Active", "effective_date": date(2026, 7, 1), "tax_year": 2026},
		{"name": "CRA-2027-January", "status": "Draft", "effective_date": date(2027, 1, 1), "tax_year": 2027},
	]
	assert pick_edition(eds, date(2026, 3, 1))["name"] == "CRA-2026-January"
	assert pick_edition(eds, date(2026, 8, 1))["name"] == "CRA-2026-July"
	assert pick_edition(eds, date(2027, 2, 1))["name"] == "CRA-2026-July"  # draft never used
	assert pick_edition(eds, date(2025, 2, 1)) is None


def test_update_window():
	assert update_window_candidates(date(2026, 12, 14)) == []
	assert update_window_candidates(date(2026, 12, 15)) == [(2027, "jan")]
	assert update_window_candidates(date(2027, 1, 31)) == [(2027, "jan")]
	assert update_window_candidates(date(2027, 2, 1)) == []
	assert update_window_candidates(date(2027, 6, 1)) == [(2027, "jul")]
	assert update_window_candidates(date(2027, 7, 31)) == [(2027, "jul")]
	assert update_window_candidates(date(2027, 8, 1)) == []
	assert effective_date_for(2027, "jul") == date(2027, 7, 1)
