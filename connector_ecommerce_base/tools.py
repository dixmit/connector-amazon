# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).


def to_float(value):
    """Float of a value of an API or a report (``"12,5"``, ``None``...)."""
    if isinstance(value, str):
        value = value.strip().replace(",", ".")
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
