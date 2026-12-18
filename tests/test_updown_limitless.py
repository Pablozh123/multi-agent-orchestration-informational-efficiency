import gzip
import json
from unittest.mock import Mock

import pytest

from operations.collectors import updown_limitless as lm


def metadata() -> dict:
    source = 'https://data.chain.link/streams/btc-usd-twap-60s-streams'
    stream = dict(enabled=True, streamType='twap', pair='BTC/USD', streamUrl=source,
                  twapWindowSeconds=60, toleranceSeconds=5)
    return dict(slug='btc-up-or-down-15-min-1797537600', expirationTimestamp=1797538500000,
                status='FUNDED', expired=False, tradeType='clob', tokens=dict(yes='1', no='2'),
                description='This market will resolve to "Up" if the Chainlink BTC/USD '
                            '60-second TWAP is greater than or equal to... was $45848.542939741200000000.',
                metadata=dict(fee=True, takerDelayMs=500, externalSlug='btc-updown-15m-1797537600',
                              chainlinkDataStream=stream),
                settings=dict(takerDelayMs=500), venue=dict(feeModuleType='COLLATERAL'))


def fetch(m: dict) -> dict:
    get = Mock()
    get.return_value.json.return_value = m
    return lm.market('btc', 900, 1797537600, get)


def test_market() -> None:
    m = fetch(metadata())
    assert m['strike_text'] == '45848.542939741200000000'
    assert m['delay_ms'] == 500 and m['rate'] == .05
    assert m['up'] == '1' and m['down'] == '2'
    for key, value in [('venue', {}), ('status', 'RESOLVED'), ('expirationTimestamp', 0),
                       ('settings', dict(takerDelayMs=0)), ('description', 'spot'),
                       ('settings', dict(takerDelayMs=500, creatorFeePct=1)),
                       ('tokens', dict(yes=1, no=2))]:
        with pytest.raises(ValueError):
            fetch({**metadata(), key: value})


def update(m: dict) -> dict:
    return dict(marketSlug=m['slug'], timestamp='2026-12-17T20:01:00.000Z', version=8,
                orderbook=dict(tokenId='1', asks=[dict(price=.58, size=8000000)],
                               bids=[dict(price=.52, size=1500000)]))


def test_book() -> None:
    m = fetch(metadata())
    event = update(m)
    rows = lm.frame(event, m)
    assert rows == [['1', 1797537660000, [(.58, 8)], [(.52, 1.5)]],
                    ['2', 1797537660000, [(.48, 1.5)], [(.42, 8)]]]
    for price in (0, float('nan'), .5, .5801):
        event['orderbook']['asks'][0]['price'] = price
        with pytest.raises(ValueError):
            lm.frame(event, m)


def test_mock_ws(tmp_path, monkeypatch) -> None:
    m = fetch(metadata())
    ws = Mock()
    event = update(m)
    packet = '42/markets,' + json.dumps(['orderbookUpdate', event])
    ws.recv.side_effect = ['0{}', '40/markets,{}', '2', packet, packet, '41/markets,']
    monkeypatch.setattr(lm.time, 'time', lambda: 1797537660.0)
    path = tmp_path / 'btc.limitless.gz'
    with gzip.open(path, 'xt') as out:
        report = dict(rows=0, bytes=0, stale=0)
        lm.stream(ws, {m['slug']: (m, out, report)}, 1797537700, 0)
    assert ws.send.call_args_list[-1].args == ('3',)
    assert report['rows'] == report['stale'] == 1
    with gzip.open(path, 'rt') as tape:
        assert json.load(tape)[2][0][0] == '1'


def test_rest_snapshot_preserves_absent_timestamp() -> None:
    m = fetch(metadata())
    get = Mock()
    get.return_value.headers = {}
    get.return_value.json.return_value = update(m)["orderbook"]
    rows = lm.snapshot(m, get)
    assert rows[0][1] is None and rows[1][2] == [(.48, 1.5)]
    assert rows[0][4] == get.call_args.kwargs['params']['_'] <= rows[0][5]
    assert 'no-cache' in get.call_args.kwargs['headers']['Cache-Control']
    get.return_value.json.return_value["tokenId"] = "2"
    with pytest.raises(ValueError):
        lm.snapshot(m, get)
    get.return_value.headers = {"Age": "1"}
    with pytest.raises(ValueError, match="cache"):
        lm.snapshot(m, get)


@pytest.mark.parametrize('status', ['HIT', 'stale', 'UPDATING'])
def test_exclude_cache(status: str) -> None:
    get = Mock()
    get.return_value.headers = {'CF-Cache-Status': status}
    with pytest.raises(ValueError, match="cache"):
        lm.snapshot(fetch(metadata()), get)


def test_reject_wrong_stream_or_bad_identity() -> None:
    for key, value in [('twapWindowSeconds', 30), ('pair', 'ETH/USD'), ('enabled', False)]:
        m = metadata()
        m['metadata']['chainlinkDataStream'][key] = value
        with pytest.raises(ValueError):
            fetch(m)
    m = metadata()
    m['tokens']['no'] = m['tokens']['yes']
    with pytest.raises(ValueError):
        fetch(m)


def test_depth_cutoff_and_mirroring() -> None:
    m = fetch(metadata())
    event = update(m)
    bids = [dict(price=i/100, size=1000000*i) for i in range(1, 13)]
    event['orderbook'] = dict(asks=[], bids=bids, tokenId=m['up'])
    up, down = lm.frame(event, m)
    assert len(up[3]) == len(down[2]) == 8
    assert up[3][0] == (.12, 12) and down[2][-1] == (.95, 5)
    assert not up[2] and not down[3]
    for invalid in [dict(price=.01, size=1), dict(price=.98, size=-1),
                    dict(price=.99, size=float('inf')), dict(price=.97, size=2.2)]:
        event['orderbook']['bids'] = bids + [invalid]
        with pytest.raises(ValueError):
            lm.frame(event, m)


def test_bad_books_do_not_suppress_the_parallel_market(monkeypatch) -> None:
    m = fetch(metadata())
    snapshot = Mock(side_effect=[ValueError('crossed book')] * 12 + [
        [['1', None, [], [], 1, 2]], [['2', None, [], [], 9999, 10000]]])
    monkeypatch.setattr(lm, 'snapshot', snapshot)
    monkeypatch.setattr(lm.time, 'time', lambda: 0)
    monkeypatch.setattr(lm.time, 'sleep', lambda t: None)
    report = dict(bytes=0, rows=0, errors=[])
    out = Mock()
    out.write.return_value = 1
    lm.poll({'market': (m, out, report)}, 10)
    assert report['rows'] == 1 and len(report['errors']) == 12
