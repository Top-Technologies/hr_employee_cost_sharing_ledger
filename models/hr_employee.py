# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import float_is_zero


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    cost_sharing_ids = fields.One2many(
        comodel_name='hr.employee.cost.sharing',
        inverse_name='employee_id',
        string='Cost Sharing',
    )
    cost_sharing_ledger_ids = fields.One2many(
        comodel_name='hr.employee.cost.sharing.ledger',
        inverse_name='employee_id',
        string='Cost Sharing Ledger',
    )
    cost_sharing_count = fields.Integer(
        string='Cost Sharing Count',
        compute='_compute_cost_sharing_kpis',
    )
    cost_sharing_balance_total = fields.Monetary(
        string='Cost Sharing Balance',
        compute='_compute_cost_sharing_kpis',
        currency_field='currency_id',
    )
    cost_sharing_obligation_total = fields.Monetary(
        string='Total Obligation',
        compute='_compute_cost_sharing_kpis',
        currency_field='currency_id',
    )
    cost_sharing_deducted_total = fields.Monetary(
        string='Total Paid/Deducted',
        compute='_compute_cost_sharing_kpis',
        currency_field='currency_id',
    )
    cost_sharing_active_percentage = fields.Float(
        string='Active Deduction %',
        compute='_compute_cost_sharing_kpis',
        digits=(16, 4),
    )

    @api.depends(
        'cost_sharing_ids',
        'cost_sharing_ids.state',
        'cost_sharing_ids.total_obligation_amount',
        'cost_sharing_ids.total_deducted',
        'cost_sharing_ids.remaining_balance',
        'cost_sharing_ids.deduction_percentage',
        'cost_sharing_ids.currency_id',
        'currency_id',
    )
    def _compute_cost_sharing_kpis(self):
        for employee in self:
            currency = employee.currency_id or employee.company_id.currency_id
            records = employee.cost_sharing_ids
            active = records.filtered(lambda r: r.state == 'active')

            employee.cost_sharing_count = len(records)
            employee.cost_sharing_obligation_total = sum(
                records.mapped('total_obligation_amount')
            )
            employee.cost_sharing_deducted_total = sum(
                records.mapped('total_deducted')
            )
            employee.cost_sharing_balance_total = sum(
                active.mapped('remaining_balance')
            )
            # Show the percentage of the latest active agreement (or 0)
            if active:
                latest = active.sorted(
                    key=lambda r: (r.start_date or fields.Date.today(), r.id),
                    reverse=True,
                )[0]
                employee.cost_sharing_active_percentage = latest.deduction_percentage
            else:
                employee.cost_sharing_active_percentage = 0.0

            if currency and float_is_zero(
                employee.cost_sharing_balance_total, precision_rounding=currency.rounding
            ):
                employee.cost_sharing_balance_total = 0.0

    def action_open_employee_cost_sharing(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Employee Cost Sharing'),
            'res_model': 'hr.employee.cost.sharing',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.id)],
            'context': {
                'default_employee_id': self.id,
                'default_company_id': self.company_id.id,
                'default_currency_id': (
                    self.currency_id.id
                    or self.company_id.currency_id.id
                ),
            },
        }

    def action_compute_cost_sharing_deduction(self):
        self.ensure_one()
        active = self.cost_sharing_ids.filtered(lambda r: r.state == 'active')
        if not active:
            raise UserError(
                _('This employee has no active cost sharing obligations.')
            )
        record = active[:1]
        return {
            'type': 'ir.actions.act_window',
            'name': _('Compute & Post Deduction'),
            'res_model': 'hr.employee.cost.sharing.deduction.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_employee_id': self.id,
                'default_cost_sharing_id': record.id,
                'default_currency_id': record.currency_id.id,
            },
        }
