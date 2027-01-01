import os
from types import SimpleNamespace
from unittest.mock import Mock

import gi
gi.require_version('Gtk', '3.0')
import pytest
from gi.repository import Gtk

from printerproperties import PrinterPropertiesDialog


pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="needs a GTK display connection")


def color_dialog(choices, default="RGB", mode="color", supported=None):
    dialog = PrinterPropertiesDialog.__new__(PrinterPropertiesDialog)
    dialog._monitor = None
    model = SimpleNamespace(defchoice=default,
                            choices=[{"choice": choice} for choice in choices])
    dialog.ppd = Mock() if choices else None
    if dialog.ppd:
        dialog.ppd.findOption.return_value = model
    dialog.options = {}
    dialog.option_manualfeed = None
    dialog.changed = set()
    dialog.conflicts = set()
    dialog.other_job_options = []
    dialog.server_side_options = {}
    dialog.tblJOOther = Gtk.Grid()
    dialog.setDataButtonState = Mock()
    dialog.add_job_option("print-color-mode", mode,
                          supported or ["monochrome", "color"], is_new=False)
    dialog.changed.clear()
    return dialog


@pytest.mark.parametrize("default,mode", [("RGB", "color"), ("Gray", "monochrome")])
def test_duplicate_color_mode_stays_registered(default, mode):
    dialog = color_dialog(["Gray", "RGB"], default, mode)
    assert not dialog.other_job_options
    option = dialog.server_side_options["print-color-mode"]
    assert not option.is_changed()
    assert option.get_current_value() == mode


@pytest.mark.parametrize("choices,mode,supported", [
    ([], "color", None),
    (["RGB"], "color", None),
    (["Gray", "RGB"], "monochrome", None),
    (["Gray", "RGB", "Custom"], "color", None),
    (["Gray", "RGB"], "color", ["auto", "color", "monochrome"]),
])
def test_independent_color_mode_remains_editable(choices, mode, supported):
    dialog = color_dialog(choices, mode=mode, supported=supported)
    option = dialog.server_side_options["print-color-mode"]
    assert dialog.other_job_options == [option]
    assert option.selector.get_sensitive()


def test_color_model_change_and_revert_update_hidden_job_option():
    dialog = color_dialog(["Gray", "RGB", "CMYK"], "Gray", "monochrome")
    model = Mock(conflicts=None)
    dialog.options["ColorModel"] = model
    option = dialog.server_side_options["print-color-mode"]
    model.get_current_value.return_value = "CMYK"
    dialog.option_changed(model)
    assert option.get_current_value() == "color"
    assert option.is_changed()
    model.get_current_value.return_value = "Gray"
    dialog.option_changed(model)
    assert not option.is_changed()


def test_existing_monochrome_override_survives_color_model_edits():
    dialog = color_dialog(["Gray", "RGB", "CMYK"], "RGB", "monochrome")
    model = Mock(conflicts=None)
    dialog.options["ColorModel"] = model
    model.get_current_value.return_value = "CMYK"
    dialog.option_changed(model)
    option = dialog.server_side_options["print-color-mode"]
    assert option.get_current_value() == "monochrome"
    assert not option.is_changed()

def apply_changes(dialog, mode):
    # Exercise the real Apply/save path without changing a system CUPS queue.
    printer = Mock()
    printer.name = "test-printer"
    printer.is_class = False
    printer.info, printer.location, printer.device_uri = "", "old", "test-uri"
    printer.enabled, printer.rejecting, printer.is_shared = True, False, True
    printer.job_sheet_start = printer.job_sheet_end = "none"
    printer.error_policy = printer.op_policy = "default"
    printer.default_allow, printer.except_users = True, []
    printer.attributes = {"print-color-mode": mode}
    dialog.printer = printer
    dialog.cups = Mock(_use_pk=True)
    dialog.dialog = None
    dialog._monitor = Mock()
    dialog.load = Mock()
    dialog.updatePrinterProperties = Mock()
    dialog.getPUsers = lambda: []
    dialog.entPDescription = Mock(get_text=Mock(return_value=printer.info))
    dialog.entPLocation = Mock(get_text=Mock(return_value="new"))
    dialog.entPDevice = Mock(get_text=Mock(return_value=printer.device_uri))
    for name in ("chkPEnabled", "chkPAccepting", "chkPShared", "rbtnPAllow"):
        setattr(dialog, name, Mock(get_active=Mock(return_value=True)))
    for name, value in (("cmbPStartBanner", "none"), ("cmbPEndBanner", "none"),
                        ("cmbPErrorPolicy", "default"), ("cmbPOperationPolicy", "default")):
        combo = Mock()
        combo.get_model.return_value.get_value.return_value = value
        setattr(dialog, name, combo)
    if dialog.ppd:
        dialog.ppd.nondefaultsMarked.return_value = any(
            option.is_changed() for option in dialog.options.values()
        )
    dialog.printer_properties_response(None, Gtk.ResponseType.APPLY)
    dialog.load.assert_called_once_with(printer.name)
    return printer


@pytest.mark.parametrize("mode", ["color", "monochrome"])
def test_unrelated_apply_does_not_set_or_unset_color_mode(mode):
    dialog = color_dialog(["Gray", "RGB"], "RGB", mode)
    printer = apply_changes(dialog, mode)
    dialog.cups.setPrinterLocation.assert_called_once_with(printer.name, "new")
    dialog.cups.addPrinter.assert_not_called()
    printer.setOption.assert_not_called()
    printer.unsetOption.assert_not_called()


@pytest.mark.parametrize("current,choice,mode,expected", [
    ("RGB", "Gray", "color", "monochrome"),
    ("Gray", "RGB", "monochrome", "color"),
    ("RGB", "Gray", "monochrome", None),
])
def test_color_model_apply_only_writes_matching_job_default(current, choice,
                                                           mode, expected):
    dialog = color_dialog(["Gray", "RGB"], current, mode)
    model = Mock(conflicts=None)
    model.get_current_value.return_value = choice
    model.is_changed.return_value = True
    dialog.options["ColorModel"] = model
    dialog.option_changed(model)

    printer = apply_changes(dialog, mode)
    model.writeback.assert_called_once_with()
    dialog.cups.addPrinter.assert_called_once_with(printer.name, ppd=dialog.ppd)
    printer.unsetOption.assert_not_called()
    if expected is None:
        printer.setOption.assert_not_called()
    else:
        printer.setOption.assert_called_once_with("print-color-mode", expected)
