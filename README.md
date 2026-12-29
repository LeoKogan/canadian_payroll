# Canadian Payroll

Canadian payroll source deductions for **Frappe HR (hrms) v16 / ERPNext v16**.

On every Salary Slip it calculates, with the CRA's own *T4127 Payroll Deductions
Formulas*:

- federal income tax and provincial/territorial income tax
- CPP (base + first additional) and CPP2
- EI premiums
- employer CPP, CPP2 and EI (EI at 1.4 times the employee premium)

It respects yearly maximums using the employee's earlier submitted slips in the
same calendar year, handles bonuses with the CRA bonus method, applies the CPP
age rules from the date of birth, and keeps every CRA rate edition as an
approved record, so a January slip uses January rates and older slips keep the
rates they were calculated with.

The calculations come from the open-source
[T4127 Engine](https://github.com/asterling/T4127-Engine) (AGPL), through a fork
that bundles the CRA data inside the package (see that repo's `FORK.md`).

> **Disclaimer.** This software is provided as is, without warranty. It is not
> certified by the CRA. You remain responsible for your payroll, remittances and
> filings. Check results against the CRA's
> [Payroll Deductions Online Calculator (PDOC)](https://www.canada.ca/en/revenue-agency/services/e-services/digital-services-businesses/payroll-deductions-online-calculator.html)
> before relying on them, and again after each yearly update.

## What it covers, and what it does not

| Covered | Not covered (yet) |
|---|---|
| All provinces and territories except Quebec | **Quebec** (QPP, QPIP and Revenu Québec formulas) |
| Weekly, biweekly (Fortnightly), semi-monthly (Bimonthly), monthly | Daily pay, 10/13/22 pay periods |
| TD1 claim amounts (mapped to CRA claim codes 0-10), additional tax per pay | Exact TD1 amounts between claim-code midpoints (the CRA claim-code value is used) |
| CPP/CPP2/EI yearly maximums, CPP proration in the 18th/70th birthday year | Commissions on the TD1X method, RPP/RRSP, union dues, prescribed zones, labour-sponsored funds |
| Bonus / non-periodic payments (CRA bonus method) | Vacation pay accrual (pay it as an earning; flag it as non-periodic if paid on its own) |
| Per-employee CPP and EI exemptions | T4/T4A slips, Records of Employment (ROE), PD7A remittance reports |
| Employer CPP, CPP2, EI shown on the slip | Posting employer contributions to the GL automatically (see Setup step 4) |

## Install on Frappe Cloud

1. In your Frappe Cloud dashboard open the **bench group** that hosts the site
   (it must be on Frappe v16 with ERPNext and HRMS v16).
2. **Apps → Add App → From GitHub**, pick this repository and the branch to
   follow (normally `main`).
3. Deploy the bench group. Frappe Cloud installs the Python dependency (the
   T4127 engine, pinned to a tag in `pyproject.toml`) during the build.
4. On the site, **Apps → Install App → Canadian Payroll**.

On a self-hosted bench:

```bash
bench get-app https://github.com/LeoKogan/canadian_payroll
bench --site your.site install-app canadian_payroll
```

Installing creates the custom fields below and an **Active** 2026 CRA Rate
Edition (T4127 122nd edition, January 2026) from the bundled data. The
engine also bundles the 2027 (124th edition, January 2027) CSVs, which are used
for pay dates in 2027 until a 2027 CRA Rate Edition is approved.

## Setup

1. **Salary Components** (type Deduction). Create, with no formula and
   *Depends on Payment Days* off: Federal Income Tax, Provincial Income Tax (or
   one combined Income Tax), CPP, CPP2, EI. For employer amounts, optionally
   create Employer CPP, Employer CPP2 and Employer EI. The app adds these rows to
   the slip itself, so they don't need to be in the Salary Structure.
2. **Canadian Payroll Settings.** Add a row per company and pick the
   components. Set the default province (AB by default), the **Rate Approver**,
   and keep *Check for New CRA Rates Automatically* on.
3. **Earning components.** On each Salary Component, the *Canadian Payroll*
   section lets you flag *Bonus / Non-periodic Payment*, *Not Taxable*,
   *Not Pensionable (CPP)* and *Not Insurable (EI)*.
4. **Employer contributions** are added as *Do Not Include in Total* rows, so
   they appear on the slip without reducing net pay. Book the employer expense
   and liability with your usual payroll journal or a Payroll Entry setup.
5. **Employees** — fill in the TD1 fields (next section) and the Date of Birth.

Then run payroll as usual. Each slip shows a *Canadian Payroll* section with
the rate edition used, the taxable, pensionable and insurable earnings, the
claim codes, the CPP months and any notes.

### Employee TD1 and exemption fields

| Field | Meaning |
|---|---|
| Province of Employment | Province where the employee reports for work. Blank uses the default. QC is refused. |
| Federal TD1 Total Claim Amount | Total from the federal TD1. **0 = basic personal amount** (claim code 1), which is also what the CRA requires when no TD1 is on file. |
| Provincial TD1 Total Claim Amount | Total from the provincial TD1 (TD1AB in Alberta). 0 = basic amount. |
| Additional Tax per Pay Period | Extra tax the employee asked for on the TD1. Added to the federal tax line. |
| Federal / Provincial Claim Code 0 | Forces claim code 0, for example for a second job. |
| Exempt from CPP (CPT30 / other) | Always skips CPP and CPP2: people aged 65-70 who filed a CPT30, people receiving a CPP disability pension, and similar. |
| EI Exempt | Skips EI, for example an owner controlling more than 40% of the voting shares, or a related person not at arm's length. |
| Date of Birth (standard field) | Drives the automatic CPP age rules below. Blank = no automatic exemption. |

**Automatic CPP age rules** (from the Date of Birth and the slip's posting date,
which is treated as the date paid):

- No CPP on pay dates up to and including the month the employee turns 18. CPP
  starts the month after the 18th birthday.
- CPP stops the month after the 70th birthday.
- In the year of the 18th or 70th birthday the yearly maximum and the CPP2
  threshold are prorated by the months CPP applies (18th: 12 − birth month;
  70th: birth month). The basic exemption is per pay period, as in the CRA
  formulas.

The manual *Exempt from CPP* box always wins.

## Yearly CRA rate updates

The CRA publishes new T4127 tables every January, and sometimes a July edition.

**Inside ERPNext.** A daily job runs only from **Dec 15 to Jan 31** (next
January edition) and **Jun 1 to Jul 31** (July edition). When it finds the new
CSVs on canada.ca it:

1. downloads and parses them, and runs a smoke test;
2. stores them as a **Draft** *CRA Rate Edition* with the effective date
   (Jan 1 or Jul 1);
3. emails and notifies the Rate Approver.

Nothing changes until the approver opens the edition and clicks **Approve**.
The previous edition then becomes *Superseded* but still applies to pay dates
before the new effective date. *Reject* discards a draft. Network errors and
"not published yet" are silent; only real problems (unreadable data, email
failure) go to the Error Log. If nothing is found by January 20 the approver
gets one reminder. Slips for a year with no approved edition stop with a clear
error instead of using last year's rates. There is also a **Check for New CRA
Rates** button in Canadian Payroll Settings.

**In this repository.** The `cra-update` GitHub workflow does the same each
December/January (and June/July): it downloads the CSVs into
`canadian_payroll/cra_data/<year>/csvs`, runs the tests and opens a pull
request. Sites that update the app get the new data bundled even if their own
download fails.

> A few yearly constants live in the engine code rather than the CRA CSVs
> (federal BPAF range, Alberta K5P threshold, Ontario and BC reductions). Each
> new edition shows a note when the installed engine predates that year; update
> the app (and the pinned engine tag) before approving.

## Statutory holidays

**Sync Statutory Holidays** in Canadian Payroll Settings loads a year's
provincial holidays from the [Canada Holidays API](https://canada-holidays.ca/api)
into ERPNext Holiday Lists named like *Canada AB 2027*: one for the default
province and one for each province set on an active employee.

*Update Holiday Lists Automatically* (on by default) does this by itself every
**December 31** for the next year. On other days it only creates this year's lists
if they are missing, so a failed December 31 run is retried daily from January 1.

- Holidays use the **observed** date (a holiday on a weekend moves to the
  weekday off).
- New lists also get weekly days off (Saturday and Sunday by default).
- Syncing an existing list only adds missing holidays; it never changes or
  removes rows.
- Lists are **not assigned** to companies or employees. Review them, then assign
  them in ERPNext/HRMS. Once assigned, they can affect working days, leave and
  attendance.
- Statutory holiday *pay* is not calculated; add it as an earning.

The API is a third-party service, not a government one. Check the dates against
your province's employment standards.

## Payroll Deduction Check report

*Payroll Deduction Check* (Script Report on Salary Slip) recalculates every slip
in a date range with the engine and shows, per slip, the stored and fresh
federal tax, provincial tax, CPP, CPP2 and EI and the difference, plus whether
CPP or EI was exempt for that pay (manual flag or age rule). Filters: company,
dates, employee, tolerance, *Only Differences*, *Include Draft Slips*. When
federal and provincial tax share one component the combined total is compared.

## Rounding

The CRA reports the per-period income tax as one rounded total
(round(T1/P + T2/P + additional tax)). The app keeps that total exact and puts
any rounding cent on the provincial line, so the combined tax matches the PDOC
and other payroll software to the cent. Bonus tax is split between the federal
and provincial lines in proportion to annual tax; the total is exact.

## Development

```bash
python -m venv venv && . venv/bin/activate
pip install "t4127-engine @ git+https://github.com/LeoKogan/T4127-Engine@v0.1.1" pytest
python -m pytest -q          # unit tests, no bench needed (frappe is stubbed)
```

The tests use synthetic employees only. Never commit real payroll data.

## Licence

GNU Affero General Public License v3.0 or later (see `license.txt`), the same
licence as the T4127 Engine it uses. You can use, change and run it for free,
including commercially. If you distribute it, or let others use a modified
version over a network, you must share your changes under the same licence.
