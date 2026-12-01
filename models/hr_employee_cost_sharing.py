# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round


class HrEmployeeCostSharing(models.Model):
    _name = 'hr.employee.cost.sharing'
    _description = 'Employee Cost Sharing Obligation'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'start_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default='New',
        tracking=True,
    )
    employee_id = fields.Many2one(
        comodel_name='hr.employee',
        string='Employee',
        required=True,
        index=True,
        tracking=True,
        check_company=True,
        ondelete='restrict',
    )
    department_id = fields.Many2one(
        related='employee_id.department_id',
        string='Department',
        store=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
        tracking=True,
    )
    currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Currency',
        required=True,
        default=lambda self: self.env.company.currency_id,
    )
    start_date = fields.Date(
        string='Start Date',
        required=True,
        default=fields.Date.context_today,
        tracking=True,
    )
    total_obligation_amount = fields.Monetary(
        string='Total Obligation Amount',
        required=True,
        currency_field='currency_id',
        tracking=True,
        help='Total education / training / sponsorship cost to be shared.',
    )
    deduction_percentage = fields.Float(
        string='Deduction Percentage (%)',
        digits=(16, 4),
        default=10.0,
        required=True,
        tracking=True,
        help='Adjustable percentage applied to subsequent deductions. '
             'Can be changed at any time while Active without altering historical ledger entries.',
    )
    calculation_basis = fields.Selection(
        selection=[
            ('gross', 'Percentage of Gross Salary'),
            ('net', 'Percentage of Net Salary'),
            ('obligation', 'Percentage of Total Obligation'),
        ],
        string='Calculation Basis',
        required=True,
        default='gross',
        tracking=True,
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('active', 'Active'),
            ('completed', 'Completed'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
        index=True,
    )
    ledger_line_ids = fields.One2many(
        comodel_name='hr.employee.cost.sharing.ledger',
        inverse_name='cost_sharing_id',
        string='Ledger Lines',
        copy=False,
    )
    total_deducted = fields.Monetary(
        string='Total Deducted',
        compute='_compute_balances',
        store=True,
        currency_field='currency_id',
        help='Sum of all credit (deduction / payment) amounts on the ledger.',
    )
    total_debited = fields.Monetary(
        string='Total Debited',
        compute='_compute_balances',
        store=True,
        currency_field='currency_id',
    )
    remaining_balance = fields.Monetary(
        string='Remaining Balance',
        compute='_compute_balances',
        store=True,
        currency_field='currency_id',
        help='Remaining obligation from the latest ledger line.',
    )
    monthly_deduction_amount = fields.Monetary(
        string='Monthly Deduction Amount',
        compute='_compute_monthly_deduction_amount',
        currency_field='currency_id',
        help='Estimated payroll deduction: base × percentage, capped at remaining balance.',
    )
    deduct_from_salary = fields.Boolean(
        string='Deduct from Salary',
        default=False,
        tracking=True,
        help='If enabled, create a payroll salary adjustment so each payslip '
             'deducts the computed percentage amount and posts it to the cost '
             'sharing ledger when the payslip is paid.',
    )
    salary_attachment_id = fields.Many2one(
        comodel_name='hr.salary.attachment',
        string='Salary Adjustment',
        copy=False,
        readonly=True,
        ondelete='set null',
    )
    notes = fields.Text(string='Notes')

    @api.depends(
        'ledger_line_ids',
        'ledger_line_ids.running_balance',
        'ledger_line_ids.debit',
        'ledger_line_ids.credit',
        'ledger_line_ids.date',
    )
    def _compute_balances(self):
        for record in self:
            lines = record.ledger_line_ids.sorted(
                key=lambda l: (l.date or fields.Date.today(), l.id or 0)
            )
            record.total_debited = sum(lines.mapped('debit'))
            record.total_deducted = sum(lines.mapped('credit'))
            record.remaining_balance = lines[-1].running_balance if lines else 0.0

    @api.depends(
        'deduction_percentage',
        'calculation_basis',
        'total_obligation_amount',
        'remaining_balance',
        'employee_id',
        'currency_id',
        'state',
    )
    def _compute_monthly_deduction_amount(self):
        for record in self:
            currency = record.currency_id or record.company_id.currency_id
            rounding = currency.rounding if currency else 0.01
            if (
                not record.employee_id
                or record.state == 'cancelled'
                or float_is_zero(record.deduction_percentage or 0.0, precision_digits=4)
            ):
                record.monthly_deduction_amount = 0.0
                continue
            base = record._get_salary_base_amount()
            raw = float_round(
                (base or 0.0) * ((record.deduction_percentage or 0.0) / 100.0),
                precision_rounding=rounding,
            )
            remaining = record.remaining_balance
            # Before activation, remaining is 0 — use full obligation as the cap
            if record.state == 'draft' and float_is_zero(remaining, precision_rounding=rounding):
                remaining = record.total_obligation_amount or 0.0
            if float_compare(raw, remaining, precision_rounding=rounding) > 0:
                raw = float_round(remaining, precision_rounding=rounding)
            record.monthly_deduction_amount = raw

    @api.constrains('total_obligation_amount', 'deduction_percentage')
    def _check_amounts(self):
        for record in self:
            currency = record.currency_id or record.company_id.currency_id
            if float_compare(
                record.total_obligation_amount, 0.0, precision_rounding=currency.rounding
            ) <= 0:
                raise ValidationError(_('Total obligation amount must be greater than zero.'))
            if float_compare(record.deduction_percentage, 0.0, precision_digits=4) <= 0:
                raise ValidationError(_('Deduction percentage must be greater than zero.'))
            if float_compare(record.deduction_percentage, 100.0, precision_digits=4) > 0:
                raise ValidationError(_('Deduction percentage cannot exceed 100%.'))

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            self.company_id = self.employee_id.company_id
            self.currency_id = (
                self.employee_id.company_id.currency_id
                or self.env.company.currency_id
            )

    @api.onchange('company_id')
    def _onchange_company_id(self):
        if self.company_id and not self.currency_id:
            self.currency_id = self.company_id.currency_id

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = (
                    self.env['ir.sequence'].next_by_code('hr.employee.cost.sharing')
                    or 'New'
                )
            if not vals.get('company_id') and vals.get('employee_id'):
                employee = self.env['hr.employee'].browse(vals['employee_id'])
                vals['company_id'] = employee.company_id.id
            if not vals.get('currency_id'):
                company = self.env['res.company'].browse(
                    vals.get('company_id') or self.env.company.id
                )
                vals['currency_id'] = company.currency_id.id
        return super().create(vals_list)

    def write(self, vals):
        # Lock structural fields once Active / Completed (percentage stays editable)
        protected = {
            'total_obligation_amount',
            'start_date',
            'employee_id',
            'currency_id',
            'calculation_basis',
        }
        if protected.intersection(vals):
            locked = self.filtered(lambda r: r.state in ('active', 'completed'))
            if locked:
                raise UserError(
                    _(
                        'You cannot modify obligation terms on Active or Completed '
                        'cost sharing records. Cancel and recreate, or post a '
                        'Waiver/Adjustment entry.'
                    )
                )

        # Snapshot percentage before write for audit logging
        percentage_changed = 'deduction_percentage' in vals
        old_percentages = {}
        if percentage_changed:
            old_percentages = {r.id: r.deduction_percentage for r in self}

        res = super().write(vals)

        if percentage_changed:
            for record in self.filtered(lambda r: r.state == 'active'):
                old_pct = old_percentages.get(record.id)
                new_pct = record.deduction_percentage
                if old_pct is not None and float_compare(
                    old_pct, new_pct, precision_digits=4
                ) != 0:
                    record._log_percentage_adjustment(old_pct, new_pct)
                    if record.deduct_from_salary:
                        record._sync_salary_attachment_amounts()

        if 'deduct_from_salary' in vals:
            for record in self:
                if record.deduct_from_salary and record.state == 'active':
                    record._ensure_salary_attachment()
                    record._sync_salary_attachment_amounts()
                elif not record.deduct_from_salary:
                    record._close_salary_attachment()
        return res

    def unlink(self):
        if self.filtered(lambda r: r.state not in ('draft', 'cancelled')):
            raise UserError(
                _('Only Draft or Cancelled cost sharing records can be deleted.')
            )
        self._close_salary_attachment()
        return super().unlink()

    def action_activate(self):
        for record in self:
            if record.state != 'draft':
                raise UserError(_('Only Draft cost sharing records can be activated.'))
            if record.ledger_line_ids.filtered(
                lambda l: l.transaction_type == 'initial'
            ):
                raise UserError(
                    _('Cost sharing %s already has an initial obligation entry.', record.name)
                )
            record._create_initial_obligation_entry()
            record.state = 'active'
            if record.deduct_from_salary:
                record._ensure_salary_attachment()
        return True

    def action_cancel(self):
        for record in self:
            if record.state == 'completed':
                raise UserError(_('Completed cost sharing records cannot be cancelled.'))
            if record.ledger_line_ids and record.state == 'active':
                raise UserError(
                    _(
                        'Active cost sharing records with ledger entries cannot be '
                        'cancelled. Post adjusting deductions/waivers first, or keep '
                        'them until the balance reaches zero.'
                    )
                )
            record._close_salary_attachment()
            record.state = 'cancelled'
        return True

    def action_reset_draft(self):
        for record in self:
            if record.state != 'cancelled':
                raise UserError(
                    _('Only Cancelled cost sharing records can be reset to draft.')
                )
            if record.ledger_line_ids:
                raise UserError(
                    _('Cannot reset to draft while ledger entries exist.')
                )
            record.state = 'draft'
        return True

    def action_compute_deduction(self):
        """Open the Compute & Post Deduction wizard."""
        self.ensure_one()
        if self.state != 'active':
            raise UserError(
                _('Deductions can only be posted on Active cost sharing records.')
            )
        return {
            'type': 'ir.actions.act_window',
            'name': _('Compute & Post Deduction'),
            'res_model': 'hr.employee.cost.sharing.deduction.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_cost_sharing_id': self.id,
                'default_employee_id': self.employee_id.id,
                'default_currency_id': self.currency_id.id,
            },
        }

    def action_register_direct_payment(self):
        """Open deduction wizard pre-set for a Direct Payment transaction."""
        self.ensure_one()
        if self.state != 'active':
            raise UserError(
                _('Direct payments can only be posted on Active cost sharing records.')
            )
        return {
            'type': 'ir.actions.act_window',
            'name': _('Register Direct Payment'),
            'res_model': 'hr.employee.cost.sharing.deduction.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_cost_sharing_id': self.id,
                'default_employee_id': self.employee_id.id,
                'default_currency_id': self.currency_id.id,
                'default_transaction_type': 'direct_payment',
            },
        }

    def _create_initial_obligation_entry(self):
        self.ensure_one()
        self.env['hr.employee.cost.sharing.ledger'].create({
            'cost_sharing_id': self.id,
            'date': self.start_date or fields.Date.context_today(self),
            'transaction_type': 'initial',
            'reference': _('Initial obligation — %s', self.name),
            'applied_percentage': self.deduction_percentage,
            'base_amount': self.total_obligation_amount,
            'debit': self.total_obligation_amount,
            'credit': 0.0,
        })

    def _log_percentage_adjustment(self, old_pct, new_pct):
        """Post an audit-only ledger line when deduction % changes on an Active record."""
        self.ensure_one()
        self.env['hr.employee.cost.sharing.ledger'].with_context(
            allow_zero_amount=True
        ).create({
            'cost_sharing_id': self.id,
            'date': fields.Date.context_today(self),
            'transaction_type': 'percentage_adjustment',
            'reference': _(
                'Deduction percentage changed from %(old)s%% to %(new)s%%',
                old=old_pct,
                new=new_pct,
            ),
            'applied_percentage': new_pct,
            'base_amount': 0.0,
            'debit': 0.0,
            'credit': 0.0,
        })

    def _get_salary_base_amount(self, basis=None):
        """
        Resolve the base amount used for percentage deduction calculations.

        - gross: employee contract wage (version wage)
        - net: best-effort net (falls back to gross if payroll net unavailable)
        - obligation: total_obligation_amount
        """
        self.ensure_one()
        basis = basis or self.calculation_basis
        currency = self.currency_id or self.company_id.currency_id

        if basis == 'obligation':
            return float_round(
                self.total_obligation_amount or 0.0,
                precision_rounding=currency.rounding,
            )

        employee = self.employee_id
        wage = 0.0
        # Odoo 19: wage lives on the employee version / contract_wage related field
        if 'contract_wage' in employee._fields:
            wage = employee.sudo().contract_wage or 0.0
        elif hasattr(employee, 'version_id') and employee.version_id:
            version = employee.version_id.sudo()
            wage = getattr(version, 'contract_wage', 0.0) or getattr(version, 'wage', 0.0) or 0.0

        if basis == 'net':
            # Optional payroll awareness without hard dependency
            if 'wage' in employee._fields and not wage:
                wage = employee.sudo().wage or 0.0
            # Prefer last payslip net if hr.payslip is installed
            if 'hr.payslip' in self.env:
                slip = self.env['hr.payslip'].sudo().search(
                    [
                        ('employee_id', '=', employee.id),
                        ('state', 'in', ('done', 'paid')),
                        ('company_id', '=', self.company_id.id),
                    ],
                    order='date_to desc, id desc',
                    limit=1,
                )
                if slip and 'net_wage' in slip._fields and slip.net_wage:
                    wage = slip.net_wage
                elif slip and 'line_ids' in slip._fields:
                    net_line = slip.line_ids.filtered(lambda l: l.code == 'NET')[:1]
                    if net_line:
                        wage = net_line.total

        return float_round(wage or 0.0, precision_rounding=currency.rounding)

    def _compute_payroll_monthly_amount(self):
        """Return the monthly salary adjustment amount (capped at remaining balance)."""
        self.ensure_one()
        currency = self.currency_id or self.company_id.currency_id
        rounding = currency.rounding if currency else 0.01
        base = self._get_salary_base_amount()
        monthly = float_round(
            (base or 0.0) * ((self.deduction_percentage or 0.0) / 100.0),
            precision_rounding=rounding,
        )
        remaining = self.remaining_balance or 0.0
        if float_is_zero(remaining, precision_rounding=rounding):
            remaining = self.total_obligation_amount or 0.0
        if float_compare(monthly, remaining, precision_rounding=rounding) > 0:
            monthly = float_round(remaining, precision_rounding=rounding)
        if float_is_zero(monthly, precision_rounding=rounding):
            monthly = float_round(remaining, precision_rounding=rounding)
        return monthly

    def _ensure_salary_attachment(self):
        """Create / reopen a payroll salary adjustment for optional salary deduction."""
        Attachment = self.env['hr.salary.attachment'].sudo()
        input_type = self.env.ref(
            'hr_payroll.input_attachment_salary', raise_if_not_found=False
        )
        if not input_type:
            raise UserError(
                _('Payroll salary attachment type "Attachment of Salary" was not found.')
            )

        for record in self:
            if not record.deduct_from_salary or record.state != 'active':
                continue

            currency = record.currency_id or record.company_id.currency_id
            monthly = record._compute_payroll_monthly_amount()
            if float_is_zero(monthly, precision_rounding=currency.rounding):
                monthly = record.remaining_balance or record.total_obligation_amount
            total = max(
                record.total_obligation_amount or 0.0,
                record.remaining_balance or 0.0,
                monthly,
            )

            attachment = record.salary_attachment_id.sudo()
            if attachment:
                vals = {
                    'monthly_amount': monthly,
                    'total_amount': max(
                        total, attachment.paid_amount + (record.remaining_balance or 0.0)
                    ),
                    'description': _('Employee Cost Sharing — %s', record.name),
                }
                if attachment.state != 'open' and record.state == 'active':
                    vals.update({'state': 'open', 'date_end': False})
                attachment.write(vals)
                continue

            attachment = Attachment.create({
                'employee_ids': [(6, 0, [record.employee_id.id])],
                'company_id': record.company_id.id,
                'description': _('Employee Cost Sharing — %s', record.name),
                'other_input_type_id': input_type.id,
                'duration_type': 'limited',
                'monthly_amount': monthly,
                'total_amount': total,
                'date_start': record.start_date or fields.Date.context_today(record),
                'state': 'open',
                'cost_sharing_id': record.id,
            })
            record.with_context(allow_cost_sharing_ledger_edit=True).write({
                'salary_attachment_id': attachment.id,
            })

    def _close_salary_attachment(self):
        for record in self:
            attachment = record.salary_attachment_id.sudo()
            if attachment and attachment.state == 'open':
                attachment.action_close()

    def _sync_salary_attachment_amounts(self):
        """Keep salary adjustment totals aligned with remaining cost sharing balance."""
        for record in self:
            if not record.deduct_from_salary:
                continue
            attachment = record.salary_attachment_id.sudo()
            if not attachment:
                continue
            currency = record.currency_id or record.company_id.currency_id
            if float_is_zero(
                record.remaining_balance, precision_rounding=currency.rounding
            ):
                record._close_salary_attachment()
                continue

            monthly = record._compute_payroll_monthly_amount()
            if float_is_zero(monthly, precision_rounding=currency.rounding):
                monthly = max(record.remaining_balance, currency.rounding)
            needed_total = float_round(
                attachment.paid_amount + record.remaining_balance,
                precision_rounding=currency.rounding,
            )
            if float_compare(needed_total, monthly, precision_rounding=currency.rounding) < 0:
                needed_total = monthly

            vals = {}
            if attachment.state != 'open' and record.state == 'active':
                vals.update({'state': 'open', 'date_end': False})
            if float_compare(
                monthly, attachment.monthly_amount, precision_rounding=currency.rounding
            ) != 0:
                vals['monthly_amount'] = monthly
            if float_compare(
                needed_total, attachment.total_amount, precision_rounding=currency.rounding
            ) > 0:
                vals['total_amount'] = needed_total
            if vals:
                attachment.write(vals)

    def _post_payroll_deduction(self, amount, payment_date=None, payslip=None):
        """Post a ledger scheduled deduction from a paid payslip salary adjustment."""
        self.ensure_one()
        currency = self.currency_id or self.company_id.currency_id
        amount = float_round(amount or 0.0, precision_rounding=currency.rounding)
        if float_is_zero(amount, precision_rounding=currency.rounding):
            return

        # Avoid duplicate posts for the same payslip
        payslip_token = False
        if payslip:
            payslip_token = '[PS:%s]' % payslip.id
            existing = self.ledger_line_ids.filtered(
                lambda l: l.transaction_type == 'scheduled_deduction'
                and payslip_token in (l.reference or '')
            )
            if existing:
                return

        balance = self.remaining_balance
        if float_compare(amount, balance, precision_rounding=currency.rounding) > 0:
            amount = balance
        if float_is_zero(amount, precision_rounding=currency.rounding):
            self._close_salary_attachment()
            return

        if payslip:
            reference = _(
                'Payroll deduction — %(payslip)s %(token)s',
                payslip=payslip.name or payslip.display_name,
                token=payslip_token,
            )
        else:
            reference = _('Payroll deduction')

        base = self._get_salary_base_amount()
        self.env['hr.employee.cost.sharing.ledger'].sudo().create({
            'cost_sharing_id': self.id,
            'date': payment_date or fields.Date.context_today(self),
            'transaction_type': 'scheduled_deduction',
            'reference': reference,
            'applied_percentage': self.deduction_percentage,
            'base_amount': base,
            'debit': 0.0,
            'credit': amount,
        })
        self._sync_salary_attachment_amounts()

    def action_open_salary_attachment(self):
        self.ensure_one()
        if not self.salary_attachment_id:
            raise UserError(_('No salary adjustment is linked to this cost sharing record.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Salary Adjustment'),
            'res_model': 'hr.salary.attachment',
            'res_id': self.salary_attachment_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _sync_completed_state(self):
        """Set state to completed when running balance reaches zero; reopen if balance returns."""
        for record in self:
            currency = record.currency_id or record.company_id.currency_id
            if record.state == 'active' and float_is_zero(
                record.remaining_balance, precision_rounding=currency.rounding
            ):
                record.state = 'completed'
                record._close_salary_attachment()
            elif record.state == 'completed' and float_compare(
                record.remaining_balance, 0.0, precision_rounding=currency.rounding
            ) > 0:
                record.state = 'active'
                if record.deduct_from_salary:
                    record._ensure_salary_attachment()
            elif record.state == 'active' and record.deduct_from_salary:
                record._sync_salary_attachment_amounts()
