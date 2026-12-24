"""Pytest progress for CI logs, including a heartbeat during slow tests.

File: scripts/ci_pytest_progress.py

Run with `python -m pytest -s -p scripts.ci_pytest_progress`. The plugin
only observes pytest events and never changes test selection or outcomes.
"""

from __future__ import annotations

import threading
import time

_lock = threading.Lock()
_stop = threading.Event()
_started = 0.0
_total = 0
_completed = 0
_next_percent = 10
_current = "collection"


def _elapsed() -> str:
    seconds = int(time.monotonic() - _started)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _print(message: str) -> None:
    print(f"[CI] {message}", flush=True)


def _heartbeat() -> None:
    while not _stop.wait(60):
        with _lock:
            _print(f"Still running | {_elapsed()} | Test: {_current}")


def pytest_sessionstart(session: object) -> None:
    """Start a heartbeat before collection, which can itself be slow."""
    global _started, _total, _completed, _next_percent, _current
    _started = time.monotonic()
    _total, _completed, _next_percent, _current = 0, 0, 10, "collection"
    _stop.clear()
    threading.Thread(target=_heartbeat, daemon=True).start()
    _print("Preparation started")


def pytest_collection_finish(session: object) -> None:
    """Report the actual selected count after collection."""
    global _total, _current
    with _lock:
        _total = len(session.items)  # type: ignore[attr-defined]
        _current = "starting"
        _print(f"Preparation completed ({_elapsed()})")
        _print(f"Running {_total} tests")


def pytest_runtest_logstart(nodeid: str, location: object) -> None:
    """Track the active test for progress and heartbeat messages."""
    global _current
    with _lock:
        _current = nodeid


def pytest_runtest_logreport(report: object) -> None:
    """Count completed tests at teardown, including skips and subtests."""
    global _completed, _next_percent
    phase = report.when  # type: ignore[attr-defined]
    if phase != "teardown":
        return
    with _lock:
        _completed += 1
        percent = int(100 * _completed / _total) if _total else 0
        if percent >= _next_percent or _completed == _total:
            _print(
                f"{percent:3d}% | {_completed}/{_total} | {_elapsed()} | Test: {_current}"
            )
            _next_percent = (percent // 10 + 1) * 10


def pytest_sessionfinish(session: object, exitstatus: int) -> None:
    """Stop the heartbeat and report the process outcome."""
    _stop.set()
    reporter = session.config.pluginmanager.getplugin("terminalreporter")  # type: ignore[attr-defined]
    stats = getattr(reporter, "stats", {})
    failures = len(stats.get("failed", []))
    errors = len(stats.get("error", []))
    skips = len(stats.get("skipped", []))
    with _lock:
        result = "PASSED" if exitstatus == 0 else "FAILED"
        _print(
            f"{result} | {_completed}/{_total} tests | {failures} failures | "
            f"{errors} errors | {skips} skips | {_elapsed()} | exit {exitstatus}"
        )
