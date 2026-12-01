# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round


class HrEmployeeCostSharingDeductionWizard(models.TransientModel):
    _name = 'hr.employee.cost.sharing.deduction.wizard'
    _description = 'Compute & Post Cost Sharing Deduction'

    employee_id = fields.Many2one(
        comodel_name='hr.employee',
        string='Employee',
        required=True,
    )
    cost_sharing_id = fields.Many2one(
        comodel_name='hr.employee.cost.sharing',
        string='Cost Sharing',
        required=True,
        domain="[('employee_id', '=', employee_id), ('state', '=', 'active')]",
    )
    currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Currency',
        required=True,
    )
    deduction_date = fields.Date(
        string='Deduction Date',
        required=True,
        default=fields.Date.context_today,
    )
    transaction_type = fields.Selection(
        selection=[
            ('scheduled_deduction', 'Scheduled Deduction'),
            ('direct_payment', 'Direct Payment'),
            ('waiver', 'Waiver/Adjustment'),
        ],
        string='Transaction Type',
        default='scheduled_deduction',
        required=True,
    )
    calculation_basis = fields.Selection(
        related='cost_sharing_id.calculation_basis',
        string='Calculation Basis',
        readonly=True,
    )
    deduction_percentage = fields.Float(
        string='Deduction Percentage (%)',
        digits=(16, 4),
        help='Defaults to the active agreement percentage; can be overridden for this posting.',
    )
    base_amount = fields.Monetary(
        string='Base Amount',
        currency_field='currency_id',
        help='Salary or obligation base used to compute the deduction.',
    )
    computed_amount = fields.Monetary(
        string='Computed Deduction',
        compute='_compute_amounts',
        currency_field='currency_id',
    )
    deduction_amount = fields.Monetary(
        string='Amount to Post',
        required=True,
        currency_field='currency_id',
        help='Final credit amount. Automatically capped at remaining balance.',
    )
    remaining_balance = fields.Monetary(
        string='Remaining Balance',
        related='cost_sharing_id.remaining_balance',
        readonly=True,
        currency_field='currency_id',
    )
    reference = fields.Char(
        string='Reference',
        help='e.g. Payroll run ID, cash receipt, waiver memo.',
    )

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            active = self.employee_id.cost_sharing_ids.filtered(
                lambda r: r.state == 'active'
            )
            if len(active) == 1:
                self.cost_sharing_id = active
            elif (
                self.cost_sharing_id
                and self.cost_sharing_id.employee_id != self.employee_id
            ):
                self.cost_sharing_id = False

    @api.onchange('cost_sharing_id', 'transaction_type')
    def _onchange_cost_sharing_id(self):
        if self.cost_sharing_id:
            self.currency_id = self.cost_sharing_id.currency_id
            self.employee_id = self.cost_sharing_id.employee_id
            self.deduction_percentage = self.cost_sharing_id.deduction_percentage
            suggested_base = self.cost_sharing_id._get_salary_base_amount()
            self.base_amount = suggested_base
            self._recompute_deduction_amount()

    @api.onchange('base_amount', 'deduction_percentage', 'remaining_balance')
    def _onchange_compute_inputs(self):
        self._recompute_deduction_amount()

    def _recompute_deduction_amount(self):
        """Set deduction_amount = base * pct / 100, capped at remaining balance."""
        for wiz in self:
            currency = wiz.currency_id or wiz.cost_sharing_id.currency_id
            rounding = currency.rounding if currency else 0.01
            raw = (wiz.base_amount or 0.0) * ((wiz.deduction_percentage or 0.0) / 100.0)
            raw = float_round(raw, precision_rounding=rounding)
            remaining = wiz.remaining_balance or 0.0
            if float_compare(raw, remaining, precision_rounding=rounding) > 0:
                raw = float_round(remaining, precision_rounding=rounding)
            # For waiver / direct payment keep suggested amount editable
            wiz.deduction_amount = raw

    @api.depends('base_amount', 'deduction_percentage', 'remaining_balance', 'currency_id')
    def _compute_amounts(self):
        for wiz in self:
            currency = wiz.currency_id
            rounding = currency.rounding if currency else 0.01
            raw = (wiz.base_amount or 0.0) * ((wiz.deduction_percentage or 0.0) / 100.0)
            raw = float_round(raw, precision_rounding=rounding)
            remaining = wiz.remaining_balance or 0.0
            if float_compare(raw, remaining, precision_rounding=rounding) > 0:
                raw = float_round(remaining, precision_rounding=rounding)
            wiz.computed_amount = raw

    @api.constrains('deduction_amount', 'cost_sharing_id')
    def _check_amount(self):
        for wiz in self:
            currency = wiz.currency_id or wiz.cost_sharing_id.currency_id
            rounding = currency.rounding if currency else 0.01
            if float_compare(wiz.deduction_amount, 0.0, precision_rounding=rounding) <= 0:
                raise ValidationError(_('Amount to post must be greater than zero.'))
            if wiz.cost_sharing_id and float_compare(
                wiz.deduction_amount,
                wiz.cost_sharing_id.remaining_balance,
                precision_rounding=rounding,
            ) > 0:
                raise ValidationError(
                    _(
                        'Amount %(amount)s exceeds remaining balance %(balance)s.',
                        amount=wiz.deduction_amount,
                        balance=wiz.cost_sharing_id.remaining_balance,
                    )
                )

    def action_confirm(self):
        self.ensure_one()
        obligation = self.cost_sharing_id
        if obligation.state != 'active':
            raise UserError(
                _('Deductions can only be posted on Active cost sharing records.')
            )

        currency = obligation.currency_id
        amount = float_round(self.deduction_amount, precision_rounding=currency.rounding)

        # Hard cap at remaining balance (never over-deduct)
        if float_compare(
            amount, obligation.remaining_balance, precision_rounding=currency.rounding
        ) > 0:
            amount = float_round(
                obligation.remaining_balance, precision_rounding=currency.rounding
            )

        if float_is_zero(amount, precision_rounding=currency.rounding):
            raise UserError(_('Amount to post must be greater than zero.'))

        type_label = dict(self._fields['transaction_type'].selection).get(
            self.transaction_type, ''
        )
        reference = self.reference or _(
            '%(type)s — %(name)s @ %(pct)s%% of %(base)s',
            type=type_label,
            name=obligation.name,
            pct=self.deduction_percentage,
            base=self.base_amount,
        )

        # Waiver can also increase obligation via debit if negative amounts were
        # intended; this wizard only posts credits (reductions).
        self.env['hr.employee.cost.sharing.ledger'].create({
            'cost_sharing_id': obligation.id,
            'date': self.deduction_date,
            'transaction_type': self.transaction_type,
            'reference': reference,
            'applied_percentage': self.deduction_percentage,
            'base_amount': self.base_amount or 0.0,
            'debit': 0.0,
            'credit': amount,
        })
        return {'type': 'ir.actions.act_window_close'}
