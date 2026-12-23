# SPDX-License-Identifier: GPL-2.0-or-later

import time
from unittest.mock import Mock

import cups
import pytest

from jobviewer import JobViewer


@pytest.fixture
def india_time(monkeypatch):
    with monkeypatch.context() as env:
        env.setenv("TZ", "IST-5:30")
        time.tzset()
        yield
    time.tzset()


def test_hold_time_is_shown_in_local_time(india_time):
    job = {"job-state": cups.IPP_JOB_HELD, "job-hold-until": "03:00"}
    viewer = Mock(jobs={1: job})

    state = JobViewer._find_job_state_text(viewer, 1)

    assert "08:30" in state
    # The rest of the program must stay in local time too.
    assert time.localtime(0)[3:5] == (5, 30)
