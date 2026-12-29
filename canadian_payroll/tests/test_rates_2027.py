"""January 2027 rates, checked against the CRA's T4127, 124th edition (Tables 8.1 to 8.7)."""

from datetime import date
from decimal import Decimal as D

import pytest

from canadian_payroll import rate_editions
from canadian_payroll.calculation import EarningLine, EmployeeProfile, compute

# jurisdiction: (thresholds, rates, constants)
TABLE_8_1 = {
	"Federal": ("0 60044 120088 186157 265203", ".14 .205 .26 .29 .33", "0 3903 10508 16092 26701"),
	"AB": ("0 62424 157344 188813 251750 377625", ".08 .10 .12 .13 .14 .15", "0 1248 4395 6283 8801 12577"),
	"BC": (
		"0 50363 100728 115648 140430 190405 265545",
		".056 .077 .105 .1229 .147 .168 .205",
		"0 1058 3878 5948 9332 13331 23156",
	),
	"MB": ("0 47000 100000", ".108 .1275 .174", "0 917 5567"),
	"NB": ("0 53693 107388 198902", ".094 .14 .16 .195", "0 2470 4618 11579"),
	"NL": (
		"0 46152 92303 164792 230710 294734 589469 1178938",
		".087 .145 .158 .178 .198 .208 .213 .218",
		"0 2677 3877 7173 11787 14734 17681 23576",
	),
	"NS": ("0 32080 64160 100827 162624", ".0879 .1495 .1667 .175 .21", "0 1976 3080 3917 9608"),
	"NT": ("0 54381 108765 176827", ".059 .086 .122 .1405", "0 1468 5384 8655"),
	"NU": ("0 57252 114503 186156", ".04 .07 .09 .115", "0 1718 4008 8662"),
	"ON": ("0 55023 110049 150000 220000", ".0505 .0915 .1116 .1216 .1316", "0 2256 4468 5968 8168"),
	"PE": (
		"0 33928 65820 106890 142520 200000",
		".095 .1347 .166 .1762 .19 .20",
		"0 1347 3407 4497 6464 8464",
	),
	"SK": ("0 55950 159856", ".105 .125 .145", "0 1119 4316"),
	"YT": ("0 60044 120088 186157 500000", ".064 .09 .109 .128 .15", "0 1561 3843 7380 18380"),
}


@pytest.fixture
def cra(monkeypatch):
	monkeypatch.setattr(rate_editions, "usable_editions", lambda: [])
	monkeypatch.setattr(rate_editions, "_CACHE", {})
	data, label = rate_editions.cra_data_for_date(date(2027, 1, 8))
	assert label == "bundled-2027"
	return data


@pytest.mark.parametrize("name", TABLE_8_1)
def test_brackets_match_cra(cra, name):
	params = cra.federal if name == "Federal" else cra.provinces[name]
	expected = list(zip(*([D(v) for v in column.split()] for column in TABLE_8_1[name])))
	assert [(b.threshold, b.rate, b.constant) for b in params.brackets] == expected


def test_cpp_and_ei_match_cra(cra):
	cpp, ei = cra.cpp, cra.ei
	assert (cpp.ympe, cpp.yampe, cpp.total_rate, cpp.base_rate) == (D(76700), D(87400), D(".0575"), D(".0475"))
	assert (cpp.max_total, cpp.max_base, cpp.max_second_additional) == (D(4209), D(3477), D(428))
	assert (ei.max_insurable, ei.employee_rate, ei.max_employee_premium) == (D(70800), D(".0164"), D("1161.12"))


def test_alberta_tax_uses_second_bracket(cra):
	"""$80,000 a year, paid every two weeks: worked out by hand from the CRA formulas."""
	pay = D(80000) / 26
	r = compute(cra, "Fortnightly", EmployeeProfile(province="AB"), [EarningLine(amount=pay)], pay_date=date(2027, 1, 8))
	# CPP this pay and its base part (credit); the 1% additional part is deducted from income
	c = (D(".0575") * (pay - D("134.61"))).quantize(D(".01"))
	ei = (D(".0164") * pay).quantize(D(".01"))
	income = 26 * (pay - c * D("0.01") / D("0.0575"))
	k1p, k2p = D("1858.00"), D(".08") * (min(26 * c * D(".0475") / D(".0575"), D(3477)) + min(26 * ei, D("1161.12")))
	k5p = max(D(0), (k1p + k2p - D("4993.92")) * D(".25"))
	expected = (D(".10") * income - 1248 - k1p - k2p - k5p) / 26
	assert abs(r.provincial_tax - expected) <= D(".01")


def test_misaligned_brackets_are_refused(cra):
	cra.provinces["AB"].brackets[1].threshold = D(157344)
	with pytest.raises(ValueError, match="AB"):
		rate_editions.check_brackets(cra)
