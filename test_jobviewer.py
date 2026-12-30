# SPDX-License-Identifier: GPL-2.0-or-later

from unittest.mock import Mock

import pytest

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


@pytest.mark.parametrize("active_reason", ["toner-low-warning", "media-empty-error"])
def test_removing_an_unknown_reason_leaves_the_list_alone(active_reason):
    viewer = Mock(applet=False)
    active = StateReason("printer", active_reason)
    viewer.printer_state_reasons = {"printer": [active]}

    JobViewer.state_reason_removed(viewer, None, StateReason("printer", "media-low-warning"))

    (remaining,) = viewer.printer_state_reasons["printer"]
    assert remaining is active
    viewer.update_status.assert_not_called()
