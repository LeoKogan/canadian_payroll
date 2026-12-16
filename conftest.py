"""Let the unit tests run without a Frappe bench: install a small frappe stub
when the real package is not importable."""

import sys

try:
	import frappe  # noqa: F401
except ImportError:
	from canadian_payroll.tests import frappe_stub

	frappe_stub.install()
