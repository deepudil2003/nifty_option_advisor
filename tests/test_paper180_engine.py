"""Regression: the engine must never trade outside the market window.

Yahoo keeps serving the previous session's bars after the close, so an
off-hours poll once opened three phantom trades from Friday's signals. The
engine now refuses to process a pass when _in_market_window() is False.
"""
import paper180_engine as e


def test_no_processing_outside_market_window(monkeypatch):
    calls = []

    class FakeScraper:
        def fetch_all(self):
            calls.append("fetch")
            return {"NIFTY": {"spot": 1.0}}

    monkeypatch.setattr(e, "FreeLiveFeedScraper", FakeScraper)
    monkeypatch.setattr(e, "_in_market_window", lambda: False)
    monkeypatch.setattr(e, "_process_pass", lambda *a, **k: calls.append("process"))
    monkeypatch.setattr(e, "load_ledger", lambda: {"meta": {}, "positions": []})
    monkeypatch.setattr(e, "save_ledger", lambda data: calls.append("save"))
    monkeypatch.setenv("ONCE", "1")

    e.run_engine()

    assert "process" not in calls
    assert "save" not in calls
