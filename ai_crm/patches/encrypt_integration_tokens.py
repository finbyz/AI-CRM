# Copyright (c) 2026, FinByz Tech Pvt Ltd and contributors
# For license information, please see license.txt
"""Move plain-text tokens and secrets into Frappe's encrypted password store.

These fields used to be Data or Small Text, so their values sit in the table in plain text.
They are Password fields now: store each value encrypted and leave the usual mask behind.
"""

import frappe
from frappe.utils.password import set_encrypted_password

FIELDS = {
	"Twitter Integration": ("client_secret", "access_token", "refresh_token", "code_verifier", "access_token_key"),
	"LinkedIn Integration": ("access_token", "refresh_token"),
}


def execute():
	for doctype, fields in FIELDS.items():
		if not frappe.db.table_exists(doctype):
			continue
		columns = [f for f in fields if frappe.db.has_column(doctype, f)]
		for row in frappe.get_all(doctype, fields=["name", *columns]):
			for field in columns:
				value = row.get(field)
				if not value or set(value) == {"*"}:
					continue
				set_encrypted_password(doctype, row.name, value, field)
				frappe.db.set_value(doctype, row.name, field, "*" * len(value), update_modified=False)
