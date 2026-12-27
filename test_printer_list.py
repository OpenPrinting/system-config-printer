# SPDX-License-Identifier: GPL-2.0-or-later

from importlib import import_module
from unittest.mock import Mock

import cups


def test_hide_discovered_printers():
    scp = import_module("system-config-printer")
    gui = scp.GUI.__new__(scp.GUI)
    scp.GObject.GObject.__init__(gui)
    gui.cups = Mock()
    gui.cups.getPrinters.side_effect = lambda: {
        "Manual": {"device-uri": "ipp://office/ipp/print"},
        "Browsed": {"device-uri": "implicitclass://Browsed/"},
        "Remote": {"printer-type": cups.CUPS_PRINTER_DISCOVERED},
    }
    gui.cups.getClasses.return_value = {}
    gui.cups.getDefault.return_value = None
    gui.servers = set()
    gui.current_filter_text = ""
    gui.ui_manager = Mock()
    gui.mainlist = scp.Gtk.ListStore(object, scp.GdkPixbuf.Pixbuf, str, str)
    gui.dests_iconview = scp.Gtk.IconView.new_with_model(gui.mainlist)
    gui.dests_notebook = scp.Gtk.Notebook()
    gui.view_discovered_printers = scp.Gtk.CheckMenuItem()

    def visible(show_discovered):
        gui.view_discovered_printers.set_active(show_discovered)
        gui.populateList()
        return {row[2] for row in gui.mainlist}

    assert visible(True) == {"Manual", "Browsed", "Remote"}
    assert visible(False) == {"Manual"}
    assert visible(True) == {"Manual", "Browsed", "Remote"}
