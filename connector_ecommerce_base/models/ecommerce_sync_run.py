# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
import traceback

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class EcommerceSyncRun(models.Model):
    """Execution of a synchronization task of an account.

    The channels add their tasks to ``task`` (the ``_do_<task>`` method of the
    account has the same name) and extend ``_is_auth_error`` and
    ``_is_expected_error`` for the exceptions of their API client.
    """

    _name = "ecommerce.sync.run"
    _inherit = "ecommerce.base"
    _description = "E-commerce Synchronization Run"
    _order = "id desc"

    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="cascade", index=True
    )
    channel = fields.Selection(related="account_id.channel", store=True, index=True)
    company_id = fields.Many2one(
        related="account_id.company_id", store=True, index=True
    )
    task = fields.Selection(selection=[], required=True)
    arguments = fields.Json(help="Arguments passed to the task.")
    state = fields.Selection(
        [
            ("pending", "Pending"),
            ("running", "Running"),
            ("done", "Done"),
            ("error", "Error"),
        ],
        default="pending",
        readonly=True,
    )
    date_start = fields.Datetime(readonly=True)
    date_end = fields.Datetime(readonly=True)
    message = fields.Text(readonly=True)
    log_ids = fields.One2many("ecommerce.sync.log", "run_id")

    @api.depends("task", "account_id.name")
    def _compute_display_name(self):
        labels = dict(self._fields["task"]._description_selection(self.env))
        for run in self:
            run.display_name = f"{run.account_id.name} - {labels.get(run.task, '')}"

    def _is_auth_error(self, error):
        """The credentials are not valid anymore."""
        return False

    def _is_expected_error(self, error):
        """Error of the API of the channel: no traceback in the server log."""
        return False

    # Execution layer ---------------------------------------------------
    def _dispatch(self):
        """Decide how and when the runs are executed.

        By default they are executed immediately. A module adding queue_job
        overrides this method to delay ``action_run`` instead.
        """
        self.action_run()

    def action_dispatch(self):
        self._dispatch()

    def action_run(self):
        for run in self.filtered(lambda r: r.state in ("pending", "error")):
            run._execute()

    def _execute(self):
        self.ensure_one()
        # sudo: state of the run, written by the connector itself; operators
        # cannot edit the runs.
        self.sudo().write(
            {
                "state": "running",
                "date_start": fields.Datetime.now(),
                "date_end": False,
                "message": False,
            }
        )
        self.sudo().log_ids.unlink()
        try:
            with self.env.cr.savepoint():
                result = self.account_id.with_context(
                    ecommerce_run_id=self.id
                )._call_task(self.task, **(self.arguments or {}))
        except Exception as error:
            if self._is_auth_error(error):
                self.account_id._set_auth_error(str(error))
            if not self._is_expected_error(error):
                _logger.exception("Synchronization task %s failed", self.task)
            self._finish_error(str(error), traceback.format_exc())
        else:
            message = (result or {}).get("message") or self.env._(
                "Finished successfully."
            )
            self.sudo().write(
                {
                    "state": "done",
                    "date_end": fields.Datetime.now(),
                    "message": message,
                }
            )

    def _finish_error(self, message, trace):
        self.sudo().write(
            {"state": "error", "date_end": fields.Datetime.now(), "message": message}
        )
        self.env["ecommerce.sync.log"].sudo().create(
            {
                "run_id": self.id,
                "level": "error",
                "message": message,
                "traceback": trace,
            }
        )

    def _action_open(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
        }
