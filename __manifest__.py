{
    'name': 'Employee Cost Sharing Management & Ledger',
    'version': '19.0.1.1.0',
    'category': 'Human Resources',
    'summary': 'Employee cost sharing obligations with adjustable % deductions and chronological ledger',
    'description': """
Employee Cost Sharing Management & Ledger
=========================================
Adds a complete cost-sharing lifecycle on the employee form:

* Cost sharing agreements (education / training / sponsorship obligations)
* Adjustable deduction percentage (even while Active) with audit trail
* Calculation bases: Gross Salary, Net Salary, or Total Obligation
* Chronological transaction ledger with running balance
* Optional Deduct from Salary via payroll Salary Adjustments
* Compute & Post Deduction wizard (capped at remaining balance)
* Auto-complete when running balance reaches 0.00
* Multi-company rules; HR Manager create/post, HR User read
    """,
    'author': 'Top Technologies',
    'license': 'LGPL-3',
    'depends': ['hr', 'mail', 'hr_payroll'],
    'data': [
        'security/hr_employee_cost_sharing_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'views/hr_employee_cost_sharing_views.xml',
        'views/hr_employee_cost_sharing_ledger_views.xml',
        'views/hr_employee_views.xml',
        'views/hr_employee_cost_sharing_deduction_wizard_views.xml',
        'views/hr_employee_cost_sharing_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
