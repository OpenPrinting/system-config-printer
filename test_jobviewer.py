# SPDX-License-Identifier: GPL-2.0-or-later

from unittest.mock import Mock

from jobviewer import JobViewer
from statereason import StateReason


def test_clearing_one_warning_keeps_the_other():
    viewer = Mock(applet=False)
    toner = StateReason("printer", "toner-low-warning")
    paper = StateReason("printer", "media-low-warning")
    viewer.printer_state_reasons = {"printer": [toner, paper]}

    JobViewer.state_reason_removed(viewer, None, paper)

    (remaining,) = viewer.printer_state_reasons["printer"]
    assert remaining is toner


def test_removing_an_unknown_reason_leaves_the_list_alone():
    viewer = Mock(applet=False)
    toner = StateReason("printer", "toner-low-warning")
    viewer.printer_state_reasons = {"printer": [toner]}

    JobViewer.state_reason_removed(viewer, None, StateReason("printer", "media-low-warning"))

    (remaining,) = viewer.printer_state_reasons["printer"]
    assert remaining is toner
    viewer.update_status.assert_not_called()
