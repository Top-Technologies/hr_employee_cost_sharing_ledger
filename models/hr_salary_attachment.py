# -*- coding: utf-8 -*-
from odoo import fields, models


class HrSalaryAttachment(models.Model):
    _inherit = 'hr.salary.attachment'

    cost_sharing_id = fields.Many2one(
        comodel_name='hr.employee.cost.sharing',
        string='Employee Cost Sharing',
        ondelete='set null',
        index=True,
        copy=False,
        help='Linked cost sharing obligation repaid through this salary adjustment.',
    )

    def record_payment(self, total_amount):
        paid_before = {attachment.id: attachment.paid_amount for attachment in self}
        res = super().record_payment(total_amount)
        payment_date = (
            self.env.context.get('cost_sharing_payroll_payment_date')
            or fields.Date.context_today(self)
        )
        payslip = self.env['hr.payslip'].browse(
            self.env.context.get('cost_sharing_payroll_payslip_id')
        )
        for attachment in self.filtered('cost_sharing_id'):
            delta = attachment.paid_amount - paid_before.get(attachment.id, 0.0)
            if delta:
                attachment.cost_sharing_id._post_payroll_deduction(
                    amount=delta,
                    payment_date=payment_date,
                    payslip=payslip,
                )
        return res
