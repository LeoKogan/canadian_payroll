app_name = "canadian_payroll"
app_title = "Canadian Payroll"
app_publisher = "Leonardo Kogan"
app_description = "Canadian payroll source deductions (CRA T4127: federal and provincial tax, CPP, CPP2, EI) for Frappe HR"
app_email = "it@nardo.ca"
app_license = "agpl-3.0"
app_logo_url = "/assets/canadian_payroll/images/canadian_payroll.svg"

required_apps = ["frappe/erpnext", "frappe/hrms"]

add_to_apps_screen = [
	{
		"name": "canadian_payroll",
		"logo": "/assets/canadian_payroll/images/canadian_payroll.svg",
		"title": "Canadian Payroll",
		"route": "/app/canadian-payroll",
	}
]

after_install = "canadian_payroll.install.after_install"
after_migrate = "canadian_payroll.install.after_migrate"
before_uninstall = "canadian_payroll.install.before_uninstall"

doc_events = {
	"Salary Slip": {
		"validate": "canadian_payroll.salary_slip.validate",
	},
}

scheduler_events = {
	"daily": [
		"canadian_payroll.updater.daily",
		"canadian_payroll.holidays.daily",
	],
}


# Help menu links
help_menu = [
	{"label": "Report Bug", "url": "https://github.com/LeoKogan/canadian_payroll/issues/new?template=bug_report.yml", "target": "_blank"},
	{"label": "Request Feature", "url": "https://github.com/LeoKogan/canadian_payroll/issues/new?template=feature_request.yml", "target": "_blank"},
	{"label": "Support on Ko-fi", "url": "https://ko-fi.com/leonardokogan", "target": "_blank"},
]
