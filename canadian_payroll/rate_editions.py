"""Load CRA rate data from CRA Rate Edition records (or the engine's bundled data)."""

import hashlib
import shutil
import tempfile
from pathlib import Path

import frappe
from frappe.utils import getdate
from payroll_calc.config import PACKAGE_DATA_ROOT, available_years, csv_path
from payroll_calc.data.loader import load_cra_data

from canadian_payroll.calculation import CanadianPayrollError, pick_edition

_CACHE: dict = {}

# CRA CSVs shipped with this app (added each year by the cra-update workflow),
# checked before the data bundled inside the engine.
APP_DATA_ROOT = Path(__file__).parent / "cra_data"


def bundled_root(year: int):
	"""Folder (<root>/<year>/csvs layout) holding bundled CSVs for a year, or None."""
	for root in (APP_DATA_ROOT, PACKAGE_DATA_ROOT):
		if year in available_years(root):
			return root
	return None


def bundled_years() -> list[int]:
	return sorted(set(available_years(APP_DATA_ROOT)) | set(available_years(PACKAGE_DATA_ROOT)))


def write_files(rows, folder: Path) -> Path:
	"""Write (file_name, content) rows into folder and return it."""
	folder.mkdir(parents=True, exist_ok=True)
	for name, content in rows:
		safe = Path(name).name  # never allow paths
		(folder / safe).write_text(content or "", encoding="utf-8")
	return folder


def load_rows(rows, year: int):
	"""Parse CRA CSV rows (file_name, content) into engine data."""
	tmp = Path(tempfile.mkdtemp(prefix="cra_"))
	try:
		write_files(rows, tmp)
		return load_cra_data(data_path=tmp, year=year)
	finally:
		shutil.rmtree(tmp, ignore_errors=True)


def decode_csv(raw: bytes) -> str:
	"""CRA CSVs are usually Windows-1252; some have a UTF-8 BOM."""
	try:
		return raw.decode("utf-8-sig")
	except UnicodeDecodeError:
		return raw.decode("cp1252")


def bundled_rows(year: int):
	"""(file_name, content) rows for the CSVs bundled in the engine for a year."""
	root = bundled_root(year)
	if root is None:
		return []
	folder = csv_path(year, root)
	return [(f.name, decode_csv(f.read_bytes())) for f in sorted(folder.glob("*.csv"))]


def sha256(content: str) -> str:
	return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def usable_editions():
	return frappe.get_all(
		"CRA Rate Edition",
		filters={"status": ["in", ["Active", "Superseded"]]},
		fields=["name", "status", "effective_date", "tax_year", "modified"],
	)


def load_edition(name: str, modified=None):
	key = (getattr(frappe.local, "site", None), name, str(modified))
	if key not in _CACHE:
		doc = frappe.get_doc("CRA Rate Edition", name)
		_CACHE[key] = load_rows([(r.file_name, r.content) for r in doc.files], int(doc.tax_year))
	return _CACHE[key]


def cra_data_for_date(on_date):
	"""Return (CraData, label) for the edition in force on a date (the pay date)."""
	on_date = getdate(on_date)
	editions = [dict(e, effective_date=getdate(e["effective_date"])) for e in usable_editions()]
	chosen = pick_edition(editions, on_date)
	if chosen and chosen.get("tax_year") and int(chosen["tax_year"]) == on_date.year:
		return load_edition(chosen["name"], chosen.get("modified")), chosen["name"]
	root = bundled_root(on_date.year)
	if root is not None:
		key = ("bundled", on_date.year)
		if key not in _CACHE:
			_CACHE[key] = load_cra_data(year=on_date.year, data_dir=root)
		return _CACHE[key], f"bundled-{on_date.year}"
	raise CanadianPayrollError(
		f"No approved CRA Rate Edition for {on_date.year}. Approve the {on_date.year} edition in "
		"CRA Rate Edition (or update the Canadian Payroll app) before running payroll for that year."
	)
