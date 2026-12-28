"""Minimal stand-in for the frappe package, enough to import this app's modules."""

import sys
import types
from datetime import date, datetime


class _Dict(dict):
	__getattr__ = dict.get

	def __setattr__(self, k, v):
		self[k] = v


class ValidationError(Exception):
	pass


class PermissionError_(Exception):
	pass


def _throw(msg, exc=ValidationError, title=None):
	raise exc(msg) if isinstance(exc, type) else ValidationError(msg)


def flt(v, precision=None):
	try:
		f = float(v or 0)
	except (TypeError, ValueError):
		f = 0.0
	return round(f, precision) if precision is not None else f


def getdate(v=None):
	if v is None:
		return date.today()
	if isinstance(v, datetime):
		return v.date()
	if isinstance(v, date):
		return v
	return date.fromisoformat(str(v)[:10])


def install():
	if "frappe" in sys.modules and getattr(sys.modules["frappe"], "_is_stub", False):
		return sys.modules["frappe"]
	f = types.ModuleType("frappe")
	f._is_stub = True
	f._ = lambda s, *a, **k: s
	f._dict = _Dict
	f.ValidationError = ValidationError
	f.PermissionError = PermissionError_
	f.throw = _throw
	f.local = types.SimpleNamespace(site="test")
	f.session = types.SimpleNamespace(user="Administrator")
	f.error_log = []
	f.sent = []
	f.log_error = lambda *a, **k: f.error_log.append((a, k))
	f.get_all = lambda *a, **k: []
	f.get_cached_value = lambda *a, **k: None
	f.get_cached_doc = lambda *a, **k: None
	f.get_single = lambda *a, **k: None
	f.get_doc = lambda *a, **k: None
	f.sendmail = lambda **k: f.sent.append(k)
	f.whitelist = lambda *a, **k: (a[0] if a and callable(a[0]) else (lambda fn: fn))
	f.only_for = lambda *a, **k: None
	f.db = types.SimpleNamespace(
		get_value=lambda *a, **k: None,
		exists=lambda *a, **k: None,
		set_single_value=lambda *a, **k: None,
		get_single_value=lambda *a, **k: None,
	)

	utils = types.ModuleType("frappe.utils")
	utils.flt = flt
	utils.cint = lambda v: int(flt(v))
	utils.getdate = getdate
	utils.nowdate = lambda: date.today().isoformat()
	utils.now_datetime = datetime.now
	utils.get_url_to_form = lambda dt, dn: f"/app/{dt}/{dn}"
	f.utils = utils

	model = types.ModuleType("frappe.model")
	document = types.ModuleType("frappe.model.document")

	class Document:
		pass

	document.Document = Document
	model.document = document

	sys.modules.update({"frappe": f, "frappe.utils": utils, "frappe.model": model, "frappe.model.document": document})
	return f
