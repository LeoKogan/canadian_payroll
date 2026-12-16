"""Pure calculation glue between Frappe HR data and the T4127 engine.

Nothing in this module imports frappe, so it can be unit tested without a bench.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Optional

from payroll_calc.calculator import calculate
from payroll_calc.config import PayPeriod, Province
from payroll_calc.data.schema import CraData, ClaimCode
from payroll_calc.models import DeductionRequest

ZERO = Decimal("0")
CENT = Decimal("0.01")
EMPLOYER_EI_MULTIPLIER = Decimal("1.4")

# Frappe HR payroll_frequency -> pay periods per year.
# In Frappe HR "Bimonthly" means twice a month (semi-monthly, 24 periods).
FREQUENCY_TO_PERIODS = {
    "Weekly": PayPeriod.WEEKLY,
    "Fortnightly": PayPeriod.BIWEEKLY,
    "Bimonthly": PayPeriod.SEMI_MONTHLY,
    "Monthly": PayPeriod.MONTHLY,
}

SUPPORTED_PROVINCES = [p.value for p in Province]
UNSUPPORTED_PROVINCES = {"QC": "Quebec uses QPP, QPIP and Revenu Quebec formulas, which this app does not calculate."}

# Keys of the amounts written to the salary slip.
EMPLOYEE_KEYS = ("federal_tax", "provincial_tax", "cpp", "cpp2", "ei")
EMPLOYER_KEYS = ("employer_cpp", "employer_cpp2", "employer_ei")
ALL_KEYS = EMPLOYEE_KEYS + EMPLOYER_KEYS


class CanadianPayrollError(ValueError):
    """A setup or data problem the user has to fix (shown as a validation message)."""


def D(value) -> Decimal:
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def money(value) -> Decimal:
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class EarningLine:
    """One earnings row of a salary slip, with the component's Canadian flags."""
    amount: Decimal
    non_periodic: bool = False          # bonus, retroactive pay, vacation payout
    exclude_from_taxable: bool = False
    exclude_from_pensionable: bool = False
    exclude_from_insurable: bool = False


@dataclass
class EmployeeProfile:
    province: str = "AB"
    federal_claim_amount: Optional[Decimal] = None   # TD1 total claim; blank/0 = basic amount
    provincial_claim_amount: Optional[Decimal] = None
    federal_no_claim: bool = False                   # claim code 0 (e.g. second employer)
    provincial_no_claim: bool = False
    cpp_exempt: bool = False                         # manual override (CPT30 / other): always exempt
    ei_exempt: bool = False
    additional_tax: Decimal = ZERO                   # TD1 "additional tax per pay"
    date_of_birth: Optional[date] = None             # drives the automatic CPP age rules


@dataclass
class YearToDate:
    """Totals from earlier submitted slips in the same calendar year."""
    cpp: Decimal = ZERO
    cpp2: Decimal = ZERO
    ei: Decimal = ZERO
    pensionable: Decimal = ZERO


@dataclass
class Earnings:
    periodic_taxable: Decimal = ZERO
    bonus_taxable: Decimal = ZERO
    pensionable: Decimal = ZERO
    insurable: Decimal = ZERO
    periodic_pensionable: Decimal = ZERO
    periodic_insurable: Decimal = ZERO


@dataclass
class DeductionResult:
    federal_tax: Decimal = ZERO
    provincial_tax: Decimal = ZERO
    cpp: Decimal = ZERO
    cpp2: Decimal = ZERO
    ei: Decimal = ZERO
    employer_cpp: Decimal = ZERO
    employer_cpp2: Decimal = ZERO
    employer_ei: Decimal = ZERO
    bonus_tax: Decimal = ZERO
    pensionable: Decimal = ZERO
    insurable: Decimal = ZERO
    taxable: Decimal = ZERO
    federal_claim_code: int = 1
    provincial_claim_code: int = 1
    cpp_exempt: bool = False                          # exempt for this pay (manual or by age)
    cpp_months: int = 12                              # PM used for the yearly maximum
    notes: list[str] = field(default_factory=list)

    @property
    def total_employee(self) -> Decimal:
        return self.federal_tax + self.provincial_tax + self.cpp + self.cpp2 + self.ei

    def amounts(self) -> dict[str, Decimal]:
        return {k: getattr(self, k) for k in ALL_KEYS}

    def as_dict(self) -> dict:
        d = asdict(self)
        d["total_employee"] = self.total_employee
        return d


def pay_periods(frequency: Optional[str]) -> PayPeriod:
    try:
        return FREQUENCY_TO_PERIODS[frequency or ""]
    except KeyError:
        raise CanadianPayrollError(
            f"Payroll frequency '{frequency}' is not supported. Use Weekly, Fortnightly, "
            "Bimonthly (twice a month) or Monthly."
        ) from None


def province_of(code: Optional[str]) -> Province:
    code = (code or "").strip().upper()
    if code in UNSUPPORTED_PROVINCES:
        raise CanadianPayrollError(UNSUPPORTED_PROVINCES[code])
    try:
        return Province(code)
    except ValueError:
        raise CanadianPayrollError(f"Unknown province of employment '{code}'.") from None


def claim_code_for_amount(codes: Iterable[ClaimCode], amount: Optional[Decimal], no_claim: bool = False) -> int:
    """Map a TD1 total claim amount to the CRA claim code (0-10).

    Blank or 0 means no TD1 amount was entered, so the basic personal amount
    applies (claim code 1), which is what the CRA requires when no TD1 is on
    file. no_claim=True forces claim code 0 (for example a second employer).
    """
    if no_claim:
        return 0
    amount = D(amount)
    if amount <= ZERO:
        return 1
    best = None
    for cc in codes:
        if cc.tc_from is None or cc.tc_to is None:
            continue
        if cc.tc_from <= amount <= cc.tc_to:
            return cc.code
        if best is None or cc.tc_to > best.tc_to:
            best = cc
    # Above the top range: highest claim code (CRA says use code 10 / manual calc)
    return best.code if best else 1


def cpp_age_status(date_of_birth: Optional[date], pay_date: Optional[date]) -> tuple[bool, int, str]:
    """CRA CPP age rules for one pay date: (exempt, months PM, reason).

    - No CPP on pay dates up to and including the month the employee turns 18;
      contributions start the month after the 18th birthday.
    - No CPP from the month after the 70th birthday.
    - In the year of the 18th or 70th birthday the yearly maximum (and the CPP2
      threshold) are prorated by PM, the number of months CPP applies:
      18th: 12 - birth month; 70th: birth month.
      The basic exemption is already per pay period, so it needs no proration.
    A missing birth date or pay date means no automatic exemption (PM = 12).
    """
    if not date_of_birth or not pay_date:
        return False, 12, ""
    y18, y70 = date_of_birth.year + 18, date_of_birth.year + 70
    year, month, bmonth = pay_date.year, pay_date.month, date_of_birth.month
    if year < y18:
        return True, 12, "under 18"
    if year == y18:
        months = 12 - bmonth
        if month <= bmonth or months == 0:
            return True, max(months, 1), "turns 18 this year; CPP starts the month after the birthday"
        return False, months, f"turned 18 this year; maximum prorated to {months}/12"
    if year > y70:
        return True, 12, "over 70"
    if year == y70:
        if month > bmonth:
            return True, bmonth, "turned 70; CPP stops the month after the birthday"
        return False, bmonth, f"turns 70 this year; maximum prorated to {bmonth}/12"
    return False, 12, ""


def summarize_earnings(lines: Iterable[EarningLine], profile: EmployeeProfile) -> Earnings:
    e = Earnings()
    for line in lines:
        amt = D(line.amount)
        if not line.exclude_from_taxable:
            if line.non_periodic:
                e.bonus_taxable += amt
            else:
                e.periodic_taxable += amt
        if not line.exclude_from_pensionable:
            e.pensionable += amt
            if not line.non_periodic:
                e.periodic_pensionable += amt
        if not line.exclude_from_insurable:
            e.insurable += amt
            if not line.non_periodic:
                e.periodic_insurable += amt
    if profile.cpp_exempt:
        e.pensionable = e.periodic_pensionable = ZERO
    if profile.ei_exempt:
        e.insurable = e.periodic_insurable = ZERO
    return e


def compute(
    cra: CraData,
    frequency: str,
    profile: EmployeeProfile,
    lines: Iterable[EarningLine],
    ytd: Optional[YearToDate] = None,
    pay_date: Optional[date] = None,
) -> DeductionResult:
    """Compute one pay period's source deductions and employer contributions.

    pay_date (the date paid) is needed for the automatic CPP age rules.
    """
    ytd = ytd or YearToDate()
    period = pay_periods(frequency)
    province = province_of(profile.province)
    age_exempt, cpp_months, age_reason = cpp_age_status(profile.date_of_birth, pay_date)
    cpp_exempt = profile.cpp_exempt or age_exempt
    if cpp_exempt != profile.cpp_exempt:
        profile = EmployeeProfile(**{**profile.__dict__, "cpp_exempt": cpp_exempt})
    earnings = summarize_earnings(list(lines), profile)

    fed_code = claim_code_for_amount(cra.federal_claim_codes, profile.federal_claim_amount,
                                     profile.federal_no_claim)
    prov_code = claim_code_for_amount(cra.provincial_claim_codes[province.value],
                                      profile.provincial_claim_amount, profile.provincial_no_claim)

    req = DeductionRequest(
        province=province,
        pay_period=period,
        gross_pay=earnings.periodic_taxable,
        bonus=earnings.bonus_taxable,
        pensionable_earnings=earnings.pensionable,
        insurable_earnings=earnings.insurable,
        federal_claim_code=fed_code,
        provincial_claim_code=prov_code,
        additional_tax=D(profile.additional_tax),
        ytd_cpp=D(ytd.cpp),
        ytd_cpp2=D(ytd.cpp2),
        ytd_ei=D(ytd.ei),
        ytd_pensionable=D(ytd.pensionable),
        cpp_months=cpp_months,
    )
    r = calculate(req, cra)

    res = DeductionResult(
        pensionable=earnings.pensionable,
        insurable=earnings.insurable,
        taxable=earnings.periodic_taxable + earnings.bonus_taxable,
        federal_claim_code=fed_code,
        provincial_claim_code=prov_code,
        cpp_exempt=cpp_exempt,
        cpp_months=cpp_months,
    )
    if profile.cpp_exempt and not age_exempt and profile.date_of_birth is not None:
        res.notes.append("CPP exempt by manual override (CPT30 / other).")
    elif age_reason:
        res.notes.append(f"CPP: {age_reason}.")
    res.cpp = ZERO if profile.cpp_exempt else money(r.cpp_total)
    res.cpp2 = ZERO if profile.cpp_exempt else money(r.cpp2)
    res.ei = ZERO if profile.ei_exempt else money(r.ei_premium)

    # Periodic tax. When a bonus is paid, the periodic tax is worked out on the
    # regular pay alone (as on a normal pay), and the bonus is taxed on top.
    rp = r
    if earnings.bonus_taxable > ZERO:
        rp = calculate(req.model_copy(update={
            "bonus": ZERO,
            "pensionable_earnings": earnings.periodic_pensionable,
            "insurable_earnings": earnings.periodic_insurable,
        }), cra)
    # total_tax = round(T1/P + T2/P + L) is what the CRA (and PDOC) report; keep
    # that total exact and put any rounding cent on the provincial side.
    # Additional tax (L) is federal.
    fed = money(rp.federal_tax)
    periodic_total = money(rp.total_tax)
    prov = periodic_total - fed - money(req.additional_tax)
    fed = fed + money(req.additional_tax)
    if earnings.periodic_taxable <= ZERO and req.additional_tax <= ZERO:
        fed, prov = ZERO, ZERO

    # Bonus tax: the engine gives one combined figure. Split it in the same
    # ratio as the annual federal/provincial tax so the total stays exact.
    bonus = money(r.bonus_tax or ZERO)
    if bonus > ZERO:
        t1, t2 = D(rp.annual_federal_tax), D(rp.annual_provincial_tax)
        share = (t1 / (t1 + t2)) if (t1 + t2) > ZERO else Decimal("0.5")
        bonus_fed = money(bonus * share)
        fed += bonus_fed
        prov += bonus - bonus_fed
        res.notes.append(f"Bonus tax {bonus} included (split federal/provincial).")
    res.bonus_tax = bonus
    res.federal_tax = max(ZERO, fed)
    res.provincial_tax = max(ZERO, prov)

    # Employer: CPP and CPP2 match the employee; EI is 1.4x the employee premium.
    res.employer_cpp = res.cpp
    res.employer_cpp2 = res.cpp2
    res.employer_ei = money(res.ei * EMPLOYER_EI_MULTIPLIER)
    return res


# ── Rate editions ────────────────────────────────────────────────────────

USABLE_STATUSES = ("Active", "Superseded")


def pick_edition(editions: Iterable[dict], on_date: date) -> Optional[dict]:
    """Choose the approved edition in force on a date.

    editions: dicts with name, status and effective_date (date). Draft and
    Rejected editions are never used. Superseded editions still apply to dates
    before the edition that replaced them.
    """
    usable = [e for e in editions if e.get("status") in USABLE_STATUSES and e.get("effective_date")
              and e["effective_date"] <= on_date]
    if not usable:
        return None
    return max(usable, key=lambda e: (e["effective_date"], e.get("status") == "Active"))


def update_window_candidates(today: date) -> list[tuple[int, str]]:
    """Which (tax_year, edition) the yearly updater should look for today.

    Runs Dec 15-Jan 31 (January edition) and Jun 1-Jul 31 (July edition).
    Returns [] outside those windows.
    """
    if today.month == 12 and today.day >= 15:
        return [(today.year + 1, "jan")]
    if today.month == 1:
        return [(today.year, "jan")]
    if today.month in (6, 7):
        return [(today.year, "jul")]
    return []


def effective_date_for(tax_year: int, edition: str) -> date:
    return date(tax_year, 7 if edition == "jul" else 1, 1)
