from unittest.mock import Mock

import pytest

from operations.collectors.updown_clock import sample


def test_public_clock_rtt():
    session = Mock()
    session.get.return_value.json.return_value = {"serverTime": 1250}
    assert sample(session, "binance", iter([1000, 1020]).__next__) == (20, 240)
    session.get.return_value.json.return_value = {"serverTime": -5000}
    with pytest.raises(ValueError):
        sample(session, "binance", iter([1000, 1020]).__next__)
