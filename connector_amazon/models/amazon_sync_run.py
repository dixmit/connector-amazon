# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
import traceback

from odoo import api, fields, models

from .amazon_client import AmazonAuthError, AmazonError

_logger = logging.getLogger(__name__)


class AmazonSyncRun(models.Model):
    """Execution of a synchronization task of an account."""

    _name = "amazon.sync.run"
    _description = "Amazon Synchronization Run"
    _order = "id desc"

    account_id = fields.Many2one(
        "amazon.account", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="account_id.company_id", store=True, index=True
    )
    task = fields.Selection(
        [
            ("marketplaces", "Marketplaces"),
            ("listings", "Import listings"),
            ("poll_reports", "Check reports"),
            ("push_prices", "Update prices"),
            ("orders", "Import orders"),
            ("settlements", "Import settlements"),
            ("invoices", "Import invoices"),
        ],
        required=True,
    )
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
    log_ids = fields.One2many("amazon.sync.log", "run_id")

    @api.depends("task", "account_id.name")
    def _compute_display_name(self):
        labels = dict(self._fields["task"]._description_selection(self.env))
        for run in self:
            run.display_name = f"{run.account_id.name} - {labels.get(run.task, '')}"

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
                result = self.account_id.with_context(amazon_run_id=self.id)._call_task(
                    self.task, **(self.arguments or {})
                )
        except AmazonError as error:
            if isinstance(error, AmazonAuthError):
                self.account_id._set_auth_error(str(error))
            self._finish_error(str(error), traceback.format_exc())
        except Exception as error:
            _logger.exception("Amazon task %s failed", self.task)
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
        self.env["amazon.sync.log"].sudo().create(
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
