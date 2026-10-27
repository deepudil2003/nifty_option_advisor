"""Mock now to a known weekday and forward --preview.

Usage:
    C:\\Python312\\python.exe __override_today.py
"""
import datetime
import runpy
import sys

# Fake now -> Friday 2026-07-03 15:30 IST (after market close)
_FAKE_NOW = datetime.datetime(2026, 7, 3, 15, 30, 0)


def _fake_now(cls, tz=None):
    return _FAKE_NOW


datetime.datetime.now = _fake_now

if "--preview" not in sys.argv:
    sys.argv.append("--preview")

runpy.run_path(r"C:\Users\DELL\projects\nifty_option_advisor\main.py", run_name="__main__")
