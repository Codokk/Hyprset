"""Layouts page: dwindle, master and scrolling layout options."""

from ..hypr_schema import LAYOUT_SCHEMA
from .settings_base import SchemaSettingsPage


class LayoutsPage(SchemaSettingsPage):
    def __init__(self, win):
        super().__init__(win, LAYOUT_SCHEMA)
