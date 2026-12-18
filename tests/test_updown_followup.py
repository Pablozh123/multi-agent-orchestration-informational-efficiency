import pytest

from operations.analysis.updown_followup import public_activity, totals


def test_unseen_legs_are_separate_from_zero_pnl():
    rows = [
        {"status": "unknown", "net": None, "max_leg_at_limit": 34, "decision_ms": 1200},
        {"status": "lost", "net": None},
        {"status": "pair", "net": 2.5, "decision_ms": 1150},
    ]
    summary = totals(rows)
    assert summary["launched"] == 2 and summary["known_usd"] == 2.5
    assert summary["unknown_full_loss_usd"] == -31.5
    assert totals(rows[:2])["known_usd"] is None


def test_audit_requires_complete_events_and_separates_unsettled():
    audit = dict(
        slug="btc",
        pm=None,
        lm=None,
        total=1,
        exact_tokens_and_source=True,
        trades=[[1200, "Up", "Buy", 0.4, 25]],
    )
    row = public_activity(audit)
    assert row["match"] is None and row["largest"] == 25 and row["at_least_50"] == 0
    audit.update(pm="Up", lm="Down")
    assert public_activity(audit)["match"] is False
    with pytest.raises(ValueError):
        public_activity(dict(audit, total=2))
