"""Firewall regressions, two layers:

1. Stale-reply guards (the original PR): a delayed on_firewall_read
   landing while _run_blocking pumps the nested MainLoop must not open
   the "Adjust Firewall" dialog mid-validation, and
   adjust_firewall_response must not fire fetchDevices(network=True)
   while a blocking operation is in flight.

2. Synchronous wizard-start check: the firewall check runs in
   start_fetching_devices, before the first device fetch, using the
   backends' blocking no-handler read; discovery/fetching starts
   exactly once after it resolves, so no asynchronous reply is ever
   outstanding to go stale.
"""
from unittest.mock import MagicMock, call

import gi
import pytest

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

import newprinter


class FakeFirewall:
    running = True

    def __init__(self):
        self.write = MagicMock()
        self.add_service = MagicMock()

    def read(self, reply_handler, error_handler=None):
        self.reply_handler = reply_handler
        self.error_handler = error_handler

    def deliver_reply(self):
        self.reply_handler(None)

    def check_mdns_allowed(self):
        return False


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.setattr(newprinter.PhysicalDevice, "_get_address", lambda self, host: None)
    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.check_firewall = MagicMock()
    connection = MagicMock()
    connection.adminGetServerSettings.return_value = {}
    monkeypatch.setattr(newprinter.authconn, "Connection", lambda **kwargs: connection)
    monkeypatch.setattr(newprinter.cupshelpers, "getPrinters", lambda *args: {})
    assert gui.init("printer", host="localhost")
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    gui.ntbkNewPrinter.set_current_page(gui.PAGE_SELECT_DEVICE)
    yield gui
    for window in Gtk.Window.list_toplevels():
        window.destroy()


def _firewall_dialogs():
    return [w for w in Gtk.Window.list_toplevels()
            if isinstance(w, Gtk.MessageDialog) and w.get_visible()]


def test_firewall_read_opens_dialog_when_idle(ui):
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert len(_firewall_dialogs()) == 1


def test_firewall_read_does_not_open_dialog_while_blocking(ui, monkeypatch):
    ui.firewall = FakeFirewall()
    ui._blocking_operation_in_flight = True
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert _firewall_dialogs() == []
    assert ui.firewall is None  # dropped read must allow a later re-check


def test_firewall_response_does_not_fetch_devices_while_blocking(ui, monkeypatch):
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    dialogs = _firewall_dialogs()
    assert len(dialogs) == 1
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    ui._blocking_operation_in_flight = True
    ui.adjust_firewall_response(dialogs[0], Gtk.ResponseType.NO)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    ui.fetchDevices.assert_not_called()


def test_firewall_response_fetches_devices_when_idle(ui, monkeypatch):
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    dialogs = _firewall_dialogs()
    assert len(dialogs) == 1
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    monkeypatch.setattr(ui, "_show_searching_spinner", MagicMock())
    ui.adjust_firewall_response(dialogs[0], Gtk.ResponseType.NO)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    ui.fetchDevices.assert_called_once_with(network=True)


def test_dropped_read_does_not_lose_prompt_on_next_read(ui):
    # A read dropped while blocking must be recoverable: with the flag
    # cleared and a fresh read, the dialog appears again.
    ui.firewall = FakeFirewall()
    ui._blocking_operation_in_flight = True
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert _firewall_dialogs() == []
    assert ui.firewall is None
    ui._blocking_operation_in_flight = False
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert len(_firewall_dialogs()) == 1


def test_firewall_read_dropped_after_leaving_device_page(ui):
    ui.ntbkNewPrinter.set_current_page(ui.PAGE_DESCRIBE_PRINTER)
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert _firewall_dialogs() == []
    assert ui.firewall is None


def test_firewall_read_landing_inside_run_blocking_op(ui, monkeypatch):
    # Closest mirror of the reported ordering: the reply is delivered from
    # inside a blocking operation (as the nested MainLoop would deliver
    # it during PPD validation). No dialog may open.
    monkeypatch.setattr(newprinter.authconn, "Connection", type(ui.cups))

    def run_on_worker(op):
        def deliver(*args, **kwargs):
            kwargs.pop("_timeout", None)
            return op(*args, **kwargs)
        return deliver

    ui.cups.run_on_worker.side_effect = run_on_worker
    ui.firewall = FakeFirewall()

    def probe_op():
        ui.on_firewall_read(None)
        return "done"

    assert ui._run_blocking(probe_op) == "done"
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert _firewall_dialogs() == []
    assert ui.firewall is None


def test_firewall_yes_while_blocking_writes_but_does_not_fetch(ui, monkeypatch):
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    dialogs = _firewall_dialogs()
    assert len(dialogs) == 1
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    ui._blocking_operation_in_flight = True
    ui.adjust_firewall_response(dialogs[0], Gtk.ResponseType.YES)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    ui.fetchDevices.assert_not_called()
    assert ui.firewall is None


def test_firewall_yes_while_blocking_writes_exactly_once(ui, monkeypatch):
    fake = FakeFirewall()
    ui.firewall = fake
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    dialogs = _firewall_dialogs()
    assert len(dialogs) == 1
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    ui._blocking_operation_in_flight = True
    ui.adjust_firewall_response(dialogs[0], Gtk.ResponseType.YES)
    fake.write.assert_called_once_with()


def test_firewall_no_while_blocking_does_not_write(ui, monkeypatch):
    fake = FakeFirewall()
    ui.firewall = fake
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    dialogs = _firewall_dialogs()
    assert len(dialogs) == 1
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    ui._blocking_operation_in_flight = True
    ui.adjust_firewall_response(dialogs[0], Gtk.ResponseType.NO)
    fake.write.assert_not_called()
    ui.fetchDevices.assert_not_called()
    assert ui.firewall is None


def test_firewall_read_suppressed_after_cancel(ui):
    ui._cancelled = True
    ui.firewall = FakeFirewall()
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    assert _firewall_dialogs() == []
    assert ui.firewall is None


def test_firewall_response_suppressed_after_cancel(ui, monkeypatch):
    fake = FakeFirewall()
    ui.firewall = fake
    ui.on_firewall_read(None)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    dialogs = _firewall_dialogs()
    assert len(dialogs) == 1
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    ui._cancelled = True
    ui.adjust_firewall_response(dialogs[0], Gtk.ResponseType.NO)
    ui.fetchDevices.assert_not_called()
    assert ui.firewall is None




# ---------------------------------------------------------------------------
# _run_blocking busy-stack handling.  These tests originally also asserted
# that a deferred network discovery resumed at the outer exit; that
# machinery is gone (the synchronous start check leaves nothing to
# defer), so only the stack behaviour itself is asserted now.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("outer_cancelable,inner_cancelable",
                         [(True, False), (False, True)])
def test_nested_blocking_restores_outer_cancelable(
        ui, monkeypatch, outer_cancelable, inner_cancelable):
    monkeypatch.setattr(newprinter.authconn, "Connection", type(ui.cups))
    ui.cups.run_on_worker.side_effect = lambda op: lambda **kwargs: op()
    busy = MagicMock()
    monkeypatch.setattr(ui, "_set_wizard_busy", busy)
    expected_calls = [
        call(True, "Outer", cancelable=outer_cancelable),
        call(True, "Inner", cancelable=inner_cancelable),
        call(True, "Outer", cancelable=outer_cancelable),
    ]

    def outer():
        ui._run_blocking(lambda: None, spinner_text="Inner",
                         cancelable=inner_cancelable)
        assert ui._blocking_operation_in_flight
        assert busy.call_args_list == expected_calls

    ui._run_blocking(outer, spinner_text="Outer", cancelable=outer_cancelable)
    assert not ui._blocking_operation_in_flight
    assert ui._blocking_busy_stack == []
    assert busy.call_args_list == expected_calls + [call(False)]


def test_nested_blocking_busy_setup_error_restores_outer_state(
        ui, monkeypatch):
    monkeypatch.setattr(newprinter.authconn, "Connection", type(ui.cups))
    ui.cups.run_on_worker.side_effect = lambda op: lambda **kwargs: op()

    def set_busy(busy, spinner_text="", *, cancelable=True):
        if busy and spinner_text == "Inner":
            raise TypeError("busy setup failed")

    busy = MagicMock(side_effect=set_busy)
    monkeypatch.setattr(ui, "_set_wizard_busy", busy)

    def outer():
        with pytest.raises(TypeError, match="busy setup failed") as setup_error:
            ui._run_blocking(lambda: None, spinner_text="Inner", cancelable=True)
        assert ui._blocking_operation_depth == 1
        assert ui._blocking_operation_in_flight
        assert ui._blocking_busy_stack == [("Outer", False)]
        assert busy.call_args_list == [
            call(True, "Outer", cancelable=False),
            call(True, "Inner", cancelable=True),
            call(True, "Outer", cancelable=False),
        ]
        raise setup_error.value

    with pytest.raises(TypeError, match="busy setup failed"):
        ui._run_blocking(outer, spinner_text="Outer")
    assert ui._blocking_operation_depth == 0
    assert ui._blocking_operation_in_flight is False
    assert ui._blocking_busy_stack == []
    assert busy.call_args_list[-1] == call(False)


# ---------------------------------------------------------------------------
# Synchronous firewall check at the start of the wizard
# (check_firewall_before_fetching, called from start_fetching_devices).
# ---------------------------------------------------------------------------

from gi.repository import GLib


class SyncFakeFirewall:
    """Firewall backend with the real backends' synchronous read shape:
    read() without handlers blocks and returns data (or None)."""

    running = True

    def __init__(self, allowed=False, events=None):
        self.write = MagicMock()
        self.add_service = MagicMock()
        self._allowed = allowed
        self._events = events
        self.read_calls = []

    def read(self, reply_handler=None, error_handler=None):
        self.read_calls.append((reply_handler, error_handler))
        if self._events is not None:
            self._events.append("read")

    def check_mdns_allowed(self):
        return self._allowed


@pytest.fixture
def sync_start(ui, monkeypatch):
    events = []
    firewall = SyncFakeFirewall(allowed=True, events=events)
    get_firewall = MagicMock(return_value=firewall)
    monkeypatch.setattr(ui, "_get_firewall", get_firewall)
    monkeypatch.setattr(newprinter.asyncconn, "Connection", MagicMock())
    fetch = MagicMock(side_effect=lambda *args, **kwargs: events.append("fetch"))
    monkeypatch.setattr(ui, "fetchDevices", fetch)
    ui.firewall = None
    ui.current_uri = None
    return events, firewall, get_firewall, fetch


def _start(ui):
    # The ui fixture replaces start_fetching_devices with a mock; call
    # the real method on the instance.
    newprinter.NewPrinterGUI.start_fetching_devices(ui)
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


def _answer_dialog_when_shown(events, response):
    # dialog.run() blocks in a nested main loop; answer the dialog from
    # a timeout once it is visible, recording that no fetch had started
    # before the answer.
    def answer():
        dialogs = _firewall_dialogs()
        if not dialogs:
            return True  # keep polling
        events.append("dialog")
        dialogs[0].response(response)
        return False
    GLib.timeout_add(50, answer)


def test_sync_check_allowed_runs_before_fetch_and_skips_dialog(sync_start, ui):
    events, firewall, get_firewall, fetch = sync_start
    _start(ui)
    assert events == ["read", "fetch"]
    assert firewall.read_calls == [(None, None)]  # synchronous, no handlers
    assert not _firewall_dialogs()
    fetch.assert_called_once_with(network=False, current_uri=None)
    assert ui.firewall is firewall


def test_sync_check_dialog_yes_writes_before_fetch(sync_start, ui):
    events, firewall, get_firewall, fetch = sync_start
    firewall._allowed = False
    firewall.write.side_effect = lambda: events.append("write")
    _answer_dialog_when_shown(events, Gtk.ResponseType.YES)
    _start(ui)
    assert events == ["read", "dialog", "write", "fetch"]
    firewall.write.assert_called_once_with()
    firewall.add_service.assert_called_once()
    fetch.assert_called_once_with(network=False, current_uri=None)


def test_sync_check_dialog_no_fetches_without_writing(sync_start, ui):
    events, firewall, get_firewall, fetch = sync_start
    firewall._allowed = False
    _answer_dialog_when_shown(events, Gtk.ResponseType.NO)
    _start(ui)
    assert events == ["read", "dialog", "fetch"]
    firewall.write.assert_not_called()
    fetch.assert_called_once_with(network=False, current_uri=None)


def test_sync_check_unavailable_backend_proceeds(sync_start, ui):
    events, firewall, get_firewall, fetch = sync_start
    # Both real backends report "allowed" when they have no data (no
    # firewalld, no legacy service): no dialog, fetching proceeds.
    firewall.read = lambda reply_handler=None, error_handler=None: None
    firewall.check_mdns_allowed = lambda: True
    _start(ui)
    assert events == ["fetch"]
    assert not _firewall_dialogs()
    fetch.assert_called_once_with(network=False, current_uri=None)


@pytest.mark.parametrize("fail_at", ["construct", "read", "check"])
def test_sync_check_failure_still_fetches(sync_start, ui, monkeypatch, fail_at):
    events, firewall, get_firewall, fetch = sync_start
    report_error = MagicMock()
    monkeypatch.setattr(newprinter, "nonfatalException", report_error)
    if fail_at == "construct":
        get_firewall.side_effect = RuntimeError("No firewall backend")
    elif fail_at == "read":
        firewall.read = MagicMock(side_effect=RuntimeError("Read failed"))
    else:
        firewall.check_mdns_allowed = MagicMock(
            side_effect=RuntimeError("Check failed"))
    _start(ui)
    fetch.assert_called_once_with(network=False, current_uri=None)
    assert not _firewall_dialogs()
    report_error.assert_called_once_with()
    assert ui.firewall is None  # post-discovery fallback may retry


def test_sync_check_write_error_still_fetches(sync_start, ui, monkeypatch):
    events, firewall, get_firewall, fetch = sync_start
    firewall._allowed = False
    firewall.write.side_effect = RuntimeError("Firewall write failed")
    report_error = MagicMock()
    monkeypatch.setattr(newprinter, "nonfatalException", report_error)
    _answer_dialog_when_shown(events, Gtk.ResponseType.YES)
    _start(ui)
    assert events == ["read", "dialog", "fetch"]
    firewall.write.assert_called_once_with()
    report_error.assert_called_once_with()
    fetch.assert_called_once_with(network=False, current_uri=None)


def test_sync_check_remote_host_skips_check(sync_start, ui):
    events, firewall, get_firewall, fetch = sync_start
    ui._host = "cups.example.com"
    _start(ui)
    get_firewall.assert_not_called()
    assert events == ["fetch"]
    fetch.assert_called_once_with(network=False, current_uri=None)


def test_sync_check_skipped_when_already_checked(sync_start, ui):
    events, firewall, get_firewall, fetch = sync_start
    ui.firewall = SyncFakeFirewall(allowed=True)
    _start(ui)
    get_firewall.assert_not_called()
    assert events == ["fetch"]
    fetch.assert_called_once_with(network=False, current_uri=None)


def test_local_devices_reply_fetches_network_devices_directly(ui, monkeypatch):
    # With the gate gone, the network request follows the local reply
    # immediately; no firewall state is consulted on this path any more.
    get_firewall = MagicMock()
    monkeypatch.setattr(ui, "_get_firewall", get_firewall)
    monkeypatch.setattr(ui, "fetchDevices", MagicMock())
    conn = MagicMock()
    ui.local_devices_reply(conn, {}, "usb://printer")
    ui.fetchDevices.assert_called_once_with(network=True,
                                            current_uri="usb://printer")
    get_firewall.assert_not_called()
