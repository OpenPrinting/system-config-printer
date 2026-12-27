# SPDX-License-Identifier: GPL-2.0-or-later

from unittest.mock import Mock

import cups
import pytest

import jobviewer
import monitor


@pytest.mark.parametrize("job, text", [
    ({}, "—"),
    ({"job-media-sheets": 2, "job-media-sheets-completed": 1}, "—"),
    ({"job-impressions": 4}, "— / 4"),
    ({"job-impressions-completed": 3}, "3 / —"),
    ({"job-impressions": 4, "job-impressions-completed": 0}, "0 / 4"),
    ({"job-impressions": 4, "job-impressions-completed": 2,
      "job-media-sheets-completed": 1}, "2 / 4"),
    ({"job-impressions": 4, "job-impressions-completed": 5, "copies": 2}, "5 / 8"),
    ({"job-impressions": 4, "job-impressions-completed": 5}, "5 / —"),
    ({"job-impressions": 0, "job-impressions-completed": -1}, "—"),
])
def test_page_counts(job, text):
    assert jobviewer.format_job_pages(job) == text


def test_duplex_progress_uses_job_counters(monkeypatch):
    mon = monitor.Monitor(bus=Mock())
    mon.received_any_dbus_signals = True
    mon.fetch_first_job_id = 1
    conn = Mock()
    monkeypatch.setattr(cups, "Connection", lambda **kwargs: conn)
    conn.getJobs.return_value = {1: {"job-printer-uri": "ipp://localhost/printers/Office",
                                     "job-impressions": 4, "job-impressions-completed": 0}}
    mon.fetch_jobs(True)
    requested = conn.getJobs.call_args[1]["requested_attributes"]
    assert {"job-impressions", "job-impressions-completed", "copies"} <= set(requested)

    # CUPS 2.x can report sheets as impressions in the event.
    event = {"notify-subscribed-event": "job-progress", "notify-job-id": 1,
             "notify-text": "Printing", "job-state": cups.IPP_JOB_PROCESSING,
             "job-name": "Report", "job-impressions-completed": 1}
    conn.getNotifications.return_value = {"events": [
        {**event, "notify-sequence-number": n} for n in (1, 2)
    ]}
    conn.getJobAttributes.return_value = {"job-impressions-completed": 3}
    updates = []
    mon.connect("job-event", lambda mon, jobid, name, event, data: updates.append(data))
    mon.get_notifications()
    conn.getJobAttributes.assert_called_once()
    assert jobviewer.format_job_pages(updates[-1]) == "3 / 4"

    # A purged job must not interrupt delivery of the remaining events.
    conn.getJobAttributes.side_effect = cups.IPPError(cups.IPP_NOT_FOUND, "Gone")
    conn.getNotifications.return_value = {"events": [
        {**event, "notify-sequence-number": 3}
    ]}
    mon.get_notifications()
    assert len(updates) == 3
    assert jobviewer.format_job_pages(updates[-1]) == "3 / 4"
