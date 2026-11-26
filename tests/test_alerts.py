"""Tests for the pure alert state machine in alerts.py."""

from alerts import AlertTracker
from models import Alert


def test_unseen_coin_is_neutral():
    tracker = AlertTracker()
    assert tracker.evaluate("BTC", 1.0) is None


def test_first_crossing_fires_up():
    tracker = AlertTracker()
    alert = tracker.evaluate("BTC", 3.1)
    assert alert == Alert(coin="BTC", pct=3.1, direction="up")


def test_first_crossing_fires_down():
    tracker = AlertTracker()
    alert = tracker.evaluate("BTC", -3.1)
    assert alert == Alert(coin="BTC", pct=-3.1, direction="down")


def test_refire_same_direction_blocked():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    assert tracker.evaluate("BTC", 3.5) is None
    assert tracker.evaluate("BTC", 4.0) is None


def test_hysteresis_band_stays_fired_no_refire():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    # between reset (2.5) and threshold (3.0) inclusive while already fired
    assert tracker.evaluate("BTC", 2.7) is None
    assert tracker.evaluate("BTC", 3.0) is None  # exactly at threshold, not > so no fire
    # still fired, re-crossing above threshold again should not refire
    assert tracker.evaluate("BTC", 3.2) is None


def test_reset_to_neutral_below_reset_band():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    assert tracker.evaluate("BTC", 1.0) is None  # below 2.5 -> reset to neutral
    # now a fresh crossing should fire again
    alert = tracker.evaluate("BTC", 3.1)
    assert alert == Alert(coin="BTC", pct=3.1, direction="up")


def test_direction_flip_fires_again_without_passing_through_neutral():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    alert = tracker.evaluate("BTC", -3.2)
    assert alert == Alert(coin="BTC", pct=-3.2, direction="down")


def test_exactly_threshold_does_not_fire():
    tracker = AlertTracker()
    assert tracker.evaluate("BTC", 3.0) is None
    assert tracker.evaluate("BTC", -3.0) is None


def test_exactly_reset_band_edge_while_fired_stays_fired():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    # exactly 2.5 is inclusive of hysteresis band (spec: "between 2.5 and 3.0 inclusive")
    assert tracker.evaluate("BTC", 2.5) is None
    assert tracker.evaluate("BTC", 3.1) is None  # still fired, no refire


def test_prune_drops_stale_coins():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    tracker.evaluate("ETH", 3.1)
    tracker.prune({"BTC"})
    # ETH state dropped -> fresh crossing fires again
    alert = tracker.evaluate("ETH", 3.1)
    assert alert == Alert(coin="ETH", pct=3.1, direction="up")
    # BTC retained -> still fired, no refire
    assert tracker.evaluate("BTC", 3.2) is None


def test_independent_coins_tracked_separately():
    tracker = AlertTracker()
    tracker.evaluate("BTC", 3.1)
    alert = tracker.evaluate("ETH", 3.1)
    assert alert == Alert(coin="ETH", pct=3.1, direction="up")
