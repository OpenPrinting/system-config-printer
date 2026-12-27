# SPDX-License-Identifier: GPL-2.0-or-later

from unittest.mock import Mock

import cups

from jobviewer import format_job_pages
from monitor import Monitor


def test_missing_page_counts():
    sheets = {"job-media-sheets": 2, "job-media-sheets-completed": 1}
    assert format_job_pages(sheets) == "—"
    assert format_job_pages({"job-impressions": 4}) == "— / 4"
    assert format_job_pages({"job-impressions-completed": 3}) == "3 / —"


def test_page_total_includes_copies():
    job = {"job-impressions": 4, "job-impressions-completed": 5}
    assert format_job_pages(job) == "5 / —"
    job["copies"] = 2
    assert format_job_pages(job) == "5 / 8"


def test_duplex_progress_uses_job_counters(monkeypatch):
    mon = Monitor(bus=Mock())
    mon.received_any_dbus_signals = True
    mon.fetch_first_job_id = 1
    conn = Mock()
    monkeypatch.setattr(cups, "Connection", lambda **kwargs: conn)
    job = {"job-impressions": 4, "job-impressions-completed": 0}
    conn.getJobs.return_value = {1: job}
    mon.fetch_jobs(True)
    requested = conn.getJobs.call_args[1]["requested_attributes"]
    assert {"job-impressions", "job-impressions-completed", "copies"} <= set(requested)
    assert format_job_pages(mon.jobs[1]) == "0 / 4"

    # CUPS 2.x can report sheets as impressions in the event.
    event = {"notify-subscribed-event": "job-progress", "notify-job-id": 1,
             "notify-text": "Printing", "job-state": cups.IPP_JOB_PROCESSING,
             "job-name": "Report", "job-impressions-completed": 1}
    conn.getNotifications.return_value = {"events": [
        {**event, "notify-sequence-number": n} for n in (1, 2)
    ]}
    conn.getJobAttributes.return_value = {"job-impressions-completed": 2}
    updates = []
    mon.connect("job-event", lambda mon, jobid, name, event, data: updates.append(data))
    mon.get_notifications()
    conn.getJobAttributes.assert_called_once()
    assert format_job_pages(updates[-1]) == "2 / 4"

    # The job may be purged before its last notification arrives.
    conn.getJobAttributes.side_effect = cups.IPPError(cups.IPP_NOT_FOUND, "Gone")
    conn.getNotifications.return_value = {
        "events": [{**event, "notify-sequence-number": 3}]}
    mon.get_notifications()
    assert len(updates) == 3
    assert format_job_pages(updates[-1]) == "2 / 4"
