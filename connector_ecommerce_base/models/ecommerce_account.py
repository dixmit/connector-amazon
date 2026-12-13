# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class EcommerceAccount(models.Model):
    """Account of a channel (an Amazon seller, a WooCommerce shop...).

    Business logic lives in ``_do_<task>`` methods (the *what*), added by the
    channels. They are never called directly by buttons or crons:
    ``_schedule_task`` creates an ``ecommerce.sync.run`` which calls
    ``_dispatch`` (the *how/when*). A later module using queue_job only has to
    override ``ecommerce.sync.run._dispatch``.

    A channel has to implement ``_get_client_<channel>`` and
    ``_test_connection_<channel>``.
    """

    _name = "ecommerce.account"
    _inherit = "ecommerce.base"
    _description = "E-commerce Account"
    _check_company_auto = True
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    channel = fields.Selection(selection=[], required=True, index=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    state = fields.Selection(
        [
            ("draft", "Not verified"),
            ("connected", "Connected"),
            ("auth_error", "Authentication error"),
        ],
        default="draft",
        readonly=True,
        copy=False,
    )
    auth_error_message = fields.Text(readonly=True, copy=False)
    user_id = fields.Many2one("res.users", help="Salesperson of the orders.")
    team_id = fields.Many2one(
        "crm.team", check_company=True, help="Team of the orders."
    )
    shipping_product_id = fields.Many2one(
        "product.product",
        check_company=True,
        domain="[('type', '=', 'service')]",
        help="Product of the delivery charges of the orders. A service "
        "product is created when it is needed if empty.",
    )
    shop_ids = fields.One2many(
        "ecommerce.shop", "account_id", string="Shops", context={"active_test": False}
    )
    listing_ids = fields.One2many("ecommerce.listing", "account_id")
    listing_count = fields.Integer(compute="_compute_listing_count")
    run_ids = fields.One2many("ecommerce.sync.run", "account_id")

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def _compute_listing_count(self):
        counts = {
            record.id: count
            for record, count in self.env["ecommerce.listing"]._read_group(
                [("account_id", "in", self.ids)], ["account_id"], ["__count"]
            )
        }
        for account in self:
            account.listing_count = counts.get(account.id, 0)

    def action_view_listings(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "connector_ecommerce_base.ecommerce_listing_action"
        )
        action["domain"] = [("account_id", "=", self.id)]
        return action

    def _get_client(self):
        return self._channel_call("get_client")

    def action_test_connection(self):
        return self._channel_call("test_connection")

    def _set_auth_error(self, message):
        # sudo: write the state; users cannot write the account
        self.sudo().write({"state": "auth_error", "auth_error_message": message})

    def _set_connected(self):
        # sudo: write the state; users cannot write the account
        self.sudo().write({"state": "connected", "auth_error_message": False})

    def _notify(self, message, notification_type):
        channels = dict(self._fields["channel"]._description_selection(self.env))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": channels.get(self.channel, self.channel),
                "message": message,
                "type": notification_type,
                "sticky": notification_type == "danger",
            },
        }

    # ------------------------------------------------------------------
    # Execution layer: what is done (_do_*) vs how/when (_schedule_task)
    # ------------------------------------------------------------------
    def _schedule_task(self, task, **kwargs):
        """Create a run for ``task`` and hand it over to the execution layer."""
        self.ensure_one()
        run_model = self.env["ecommerce.sync.run"]
        # sudo only to create the record: the run is executed with the rights of
        # the user. Operators cannot create runs by hand.
        run = run_model.browse(
            run_model.sudo()
            .create({"account_id": self.id, "task": task, "arguments": kwargs or False})
            .id
        )
        run._dispatch()
        return run

    def _call_task(self, task, **kwargs):
        self.ensure_one()
        method = getattr(self, f"_do_{task}", None)
        if method is None:
            raise UserError(self.env._("Unknown synchronization task: %s", task))
        return method(**kwargs)

    def _action_run_task(self, task, **kwargs):
        """Run a task from a button and show its result."""
        self.ensure_one()
        run = self._schedule_task(task, **kwargs)
        return run._action_open()

    def _log(self, level, message, record=None):
        """Register a log line in the run being executed (if any)."""
        self.ensure_one()
        # sudo: the logs are written by the connector; operators only read them
        return (
            self.env["ecommerce.sync.log"]
            .sudo()
            .create(
                {
                    "run_id": self.env.context.get("ecommerce_run_id"),
                    "account_id": self.id,
                    "level": level,
                    "message": message,
                    "res_model": record._name if record else False,
                    "res_id": record.id if record else False,
                }
            )
        )

    @api.model
    def _cron_run_tasks(self, channel, tasks):
        """Run ``tasks`` for every connected account of ``channel``."""
        for account in self.search(
            [("channel", "=", channel), ("state", "=", "connected")]
        ):
            for task in tasks:
                account.with_company(account.company_id)._schedule_task(task)
