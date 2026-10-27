"""NSE trading-holiday calendar.

Standalone copy of the screener's holidays module — no cross-project import.
The NSE publishes the official holiday list each December for the following
calendar year. Keep ``NSE_HOLIDAYS_2026`` updated annually.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta


# NSE holidays observed by the equity (capital market) segment.
# Source: NSE 2026 holiday list (best-effort; verify against NSE before deploy).
NSE_HOLIDAYS_2026: set[date] = {
    date(2026, 1, 26),   # Republic Day
    date(2026, 2, 19),   # Maha Shivaratri
    date(2026, 3, 3),    # Holi
    date(2026, 3, 31),   # Eid al-Fitr (subject to moon sighting)
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 14),   # Dr. Ambedkar Jayanti
    date(2026, 5, 1),    # Maharashtra Day
    date(2026, 5, 27),   # Buddha Purnima
    date(2026, 6, 16),   # Eid al-Adha (subject to moon sighting)
    date(2026, 8, 15),   # Independence Day
    date(2026, 8, 26),   # Ganesh Chaturthi
    date(2026, 10, 2),   # Gandhi Jayanti / Dussehra
    date(2026, 10, 19),  # Diwali (Lakshmi Puja)
    date(2026, 11, 8),   # Guru Nanak Jayanti
    date(2026, 12, 25),  # Christmas
}


def is_trading_day(d: date | None = None) -> bool:
    """Return True if ``d`` (default: today) is an NSE trading day."""
    d = d or datetime.now().date()
    if d.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    if d in NSE_HOLIDAYS_2026:
        return False
    return True


def next_trading_day(d: date | None = None) -> date:
    d = d or datetime.now().date()
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


if __name__ == "__main__":
    today = datetime.now().date()
    print(f"Today: {today}  Trading day: {is_trading_day(today)}")
    print(f"Next trading day: {next_trading_day(today)}")
