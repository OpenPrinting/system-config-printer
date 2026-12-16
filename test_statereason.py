# SPDX-License-Identifier: GPL-2.0-or-later

from statereason import StateReason


def test_waiting_for_job_completion_is_informational():
    waiting = StateReason("test", "cups-waiting-for-job-completed")
    assert waiting.get_level() == StateReason.REPORT


def test_paper_jam_takes_priority_over_completion_wait():
    waiting = StateReason("test", "cups-waiting-for-job-completed")
    for reason in ("media-jam", "media-jam-error"):
        jam = StateReason("test", reason)
        assert jam.get_level() == StateReason.ERROR
        assert jam > waiting
