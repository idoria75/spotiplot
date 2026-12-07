from __future__ import annotations

import logging

import pytest

from spotiplot.main import _StatusPollFilter


def access_record(method: str, path: str, status: int) -> logging.LogRecord:
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", method, path, "1.1", status),
        None,
    )


@pytest.mark.parametrize(
    ("method", "path", "status", "kept"),
    [
        ("GET", "/api/status", 200, False),
        ("GET", "/api/status?x=1", 200, False),
        ("GET", "/api/status", 500, True),
        ("GET", "/api/stats/overview", 200, True),
        ("POST", "/api/contexts/sync", 202, True),
    ],
)
def test_status_poll_filter(method: str, path: str, status: int, kept: bool) -> None:
    assert _StatusPollFilter().filter(access_record(method, path, status)) is kept


def test_status_poll_filter_keeps_other_records() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 0, "hello %s", ("world",), None)
    assert _StatusPollFilter().filter(record) is True
