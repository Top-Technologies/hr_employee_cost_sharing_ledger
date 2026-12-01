# -*- coding: utf-8 -*-
from odoo import fields, models


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    def _record_attachment_payment(self, attachments, slip_lines):
        """Pass payslip context so cost sharing ledger deductions get the right date/reference."""
        self.ensure_one()
        return super(
            HrPayslip,
            self.with_context(
                cost_sharing_payroll_payslip_id=self.id,
                cost_sharing_payroll_payment_date=self.date_to or fields.Date.context_today(self),
            ),
        )._record_attachment_payment(attachments, slip_lines)
