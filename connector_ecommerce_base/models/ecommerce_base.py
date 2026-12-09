# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models
from odoo.exceptions import AccessError, UserError


class EcommerceBase(models.AbstractModel):
    """Helpers shared by the models of the connectors.

    The models of this module are shared by all the channels (Amazon,
    WooCommerce...). A channel adds its value to ``channel`` of the account,
    its fields with ``_inherit`` and implements the hooks named
    ``_<hook>_<channel>`` (for example ``_get_client_amazon``), which are
    called with ``_channel_call``.
    """

    _name = "ecommerce.base"
    _description = "E-commerce Connector Base"

    _manager_group = "connector_ecommerce_base.res_groups_group_manager"

    def _check_manager(self, message):
        """Raise ``message`` unless the user is an administrator of the
        connectors."""
        if not self.env.user.has_group(self._manager_group):
            raise AccessError(message)

    def _channel_call(self, hook, *args, **kwargs):
        """Call the ``_<hook>_<channel>`` method of the channel of the record."""
        self.ensure_one()
        method = getattr(self, f"_{hook}_{self.channel}", None)
        if method is None:
            raise UserError(
                self.env._(
                    "%(hook)s is not supported by the channel %(channel)s.",
                    hook=hook,
                    channel=self.channel,
                )
            )
        return method(*args, **kwargs)
