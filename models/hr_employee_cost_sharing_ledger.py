# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round


class HrEmployeeCostSharingLedger(models.Model):
    _name = 'hr.employee.cost.sharing.ledger'
    _description = 'Employee Cost Sharing Ledger'
    _order = 'date asc, id asc'
    _check_company_auto = True

    cost_sharing_id = fields.Many2one(
        comodel_name='hr.employee.cost.sharing',
        string='Cost Sharing',
        required=True,
        index=True,
        ondelete='cascade',
        check_company=True,
    )
    employee_id = fields.Many2one(
        related='cost_sharing_id.employee_id',
        string='Employee',
        store=True,
        readonly=True,
        index=True,
    )
    company_id = fields.Many2one(
        related='cost_sharing_id.company_id',
        string='Company',
        store=True,
        readonly=True,
        index=True,
    )
    currency_id = fields.Many2one(
        related='cost_sharing_id.currency_id',
        string='Currency',
        store=True,
        readonly=True,
    )
    date = fields.Date(
        string='Date',
        required=True,
        default=fields.Date.context_today,
        index=True,
    )
    transaction_type = fields.Selection(
        selection=[
            ('initial', 'Initial Obligation'),
            ('scheduled_deduction', 'Scheduled Deduction'),
            ('direct_payment', 'Direct Payment'),
            ('percentage_adjustment', 'Percentage Adjustment'),
            ('waiver', 'Waiver/Adjustment'),
        ],
        string='Type',
        required=True,
        index=True,
    )
    reference = fields.Char(string='Reference')
    applied_percentage = fields.Float(
        string='Applied %',
        digits=(16, 4),
        help='Snapshot of the deduction percentage used at the time of this transaction.',
    )
    base_amount = fields.Monetary(
        string='Base Amount',
        currency_field='currency_id',
        default=0.0,
        help='Salary or base amount the percentage was calculated against.',
    )
    debit = fields.Monetary(
        string='Debit (+)',
        currency_field='currency_id',
        default=0.0,
        help='Increases obligation (e.g. initial obligation, upward adjustment).',
    )
    credit = fields.Monetary(
        string='Credit (-)',
        currency_field='currency_id',
        default=0.0,
        help='Reduces obligation via deduction / payment / waiver.',
    )
    running_balance = fields.Monetary(
        string='Running Balance',
        compute='_compute_running_balance',
        store=True,
        currency_field='currency_id',
        help='Remaining balance after this sequential transaction.',
    )

    @api.depends(
        'cost_sharing_id',
        'cost_sharing_id.ledger_line_ids',
        'cost_sharing_id.ledger_line_ids.date',
        'cost_sharing_id.ledger_line_ids.debit',
        'cost_sharing_id.ledger_line_ids.credit',
        'date',
        'debit',
        'credit',
    )
    def _compute_running_balance(self):
        """Chronological: previous_balance + debit - credit (per cost sharing)."""
        obligations = self.mapped('cost_sharing_id')
        balance_map = {}
        for obligation in obligations:
            currency = obligation.currency_id or obligation.company_id.currency_id
            rounding = currency.rounding if currency else 0.01
            balance = 0.0
            lines = obligation.ledger_line_ids.sorted(
                key=lambda l: (l.date or fields.Date.today(), l.id or 0)
            )
            for line in lines:
                balance = float_round(
                    balance + (line.debit or 0.0) - (line.credit or 0.0),
                    precision_rounding=rounding,
                )
                balance_map[line.id] = balance

        for line in self:
            if not line.cost_sharing_id:
                rounding = line.currency_id.rounding if line.currency_id else 0.01
                line.running_balance = float_round(
                    (line.debit or 0.0) - (line.credit or 0.0),
                    precision_rounding=rounding,
                )
            else:
                line.running_balance = balance_map.get(line.id, 0.0)

    @api.constrains('debit', 'credit', 'transaction_type')
    def _check_debit_credit(self):
        for line in self:
            currency = line.currency_id or line.company_id.currency_id
            rounding = currency.rounding if currency else 0.01
            debit = line.debit or 0.0
            credit = line.credit or 0.0

            if float_compare(debit, 0.0, precision_rounding=rounding) < 0:
                raise ValidationError(_('Debit cannot be negative.'))
            if float_compare(credit, 0.0, precision_rounding=rounding) < 0:
                raise ValidationError(_('Credit cannot be negative.'))

            # Percentage Adjustment audit lines may be zero-amount
            if line.transaction_type == 'percentage_adjustment':
                if (
                    float_compare(debit, 0.0, precision_rounding=rounding) > 0
                    and float_compare(credit, 0.0, precision_rounding=rounding) > 0
                ):
                    raise ValidationError(
                        _('A ledger line cannot have both Debit and Credit amounts.')
                    )
                continue

            if float_is_zero(debit, precision_rounding=rounding) and float_is_zero(
                credit, precision_rounding=rounding
            ):
                if not self.env.context.get('allow_zero_amount'):
                    raise ValidationError(
                        _('Either Debit or Credit must be greater than zero.')
                    )
            if (
                float_compare(debit, 0.0, precision_rounding=rounding) > 0
                and float_compare(credit, 0.0, precision_rounding=rounding) > 0
            ):
                raise ValidationError(
                    _('A ledger line cannot have both Debit and Credit amounts.')
                )
            if line.transaction_type == 'initial' and float_compare(
                credit, 0.0, precision_rounding=rounding
            ) > 0:
                raise ValidationError(
                    _('Initial Obligation lines must use Debit only.')
                )
            if line.transaction_type in (
                'scheduled_deduction',
                'direct_payment',
            ) and float_compare(debit, 0.0, precision_rounding=rounding) > 0:
                raise ValidationError(
                    _('Deduction and Direct Payment lines must use Credit only.')
                )

    @api.constrains('credit', 'debit', 'cost_sharing_id', 'date')
    def _check_over_deduction(self):
        """Prevent any credit that would drive the chronological balance below zero."""
        for line in self:
            currency = line.currency_id or line.company_id.currency_id
            rounding = currency.rounding if currency else 0.01
            if not line.cost_sharing_id or float_is_zero(
                line.credit or 0.0, precision_rounding=rounding
            ):
                continue

            line_key = (line.date or fields.Date.today(), line.id or 0)
            prior_balance = 0.0
            for pl in line.cost_sharing_id.ledger_line_ids.sorted(
                key=lambda l: (l.date or fields.Date.today(), l.id or 0)
            ):
                pl_key = (pl.date or fields.Date.today(), pl.id or 0)
                if pl.id == line.id or pl_key >= line_key:
                    continue
                prior_balance = float_round(
                    prior_balance + (pl.debit or 0.0) - (pl.credit or 0.0),
                    precision_rounding=rounding,
                )

            available = float_round(
                prior_balance + (line.debit or 0.0),
                precision_rounding=rounding,
            )
            if float_compare(line.credit, available, precision_rounding=rounding) > 0:
                raise ValidationError(
                    _(
                        'Over-deduction not allowed. Credit %(credit)s would exceed '
                        'current balance %(balance)s on cost sharing %(name)s.',
                        credit=line.credit,
                        balance=available,
                        name=line.cost_sharing_id.display_name,
                    )
                )

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.mapped('cost_sharing_id').ledger_line_ids._compute_running_balance()
        lines.mapped('cost_sharing_id')._sync_completed_state()
        return lines

    def write(self, vals):
        locked = self.mapped('cost_sharing_id').filtered(
            lambda r: r.state in ('completed', 'cancelled')
        )
        if locked and not self.env.context.get('allow_cost_sharing_ledger_edit'):
            editable_keys = set(vals.keys()) - {
                'running_balance',
                'employee_id',
                'company_id',
                'currency_id',
            }
            if editable_keys:
                raise UserError(
                    _(
                        'Cannot modify ledger lines of Completed or Cancelled '
                        'cost sharing records.'
                    )
                )
        res = super().write(vals)
        if any(k in vals for k in ('debit', 'credit', 'date', 'cost_sharing_id')):
            obligations = self.mapped('cost_sharing_id')
            obligations.ledger_line_ids._compute_running_balance()
            obligations._sync_completed_state()
        return res

    def unlink(self):
        obligations = self.mapped('cost_sharing_id')
        if obligations.filtered(lambda r: r.state in ('completed', 'cancelled')):
            if not self.env.context.get('allow_cost_sharing_ledger_edit'):
                raise UserError(
                    _(
                        'Cannot delete ledger lines of Completed or Cancelled '
                        'cost sharing records.'
                    )
                )
        res = super().unlink()
        remaining = obligations.exists()
        if remaining:
            remaining.ledger_line_ids._compute_running_balance()
            remaining._sync_completed_state()
        return res
