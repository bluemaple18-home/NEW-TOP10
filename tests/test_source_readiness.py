"""發布等待、額度恢復及壞資料停止的原入口契約。"""
from datetime import datetime, timedelta

import pandas as pd
import pytest
import requests

from app.finmind_integrator import FinMindQuotaError, InstitutionalDataError
from app.pipeline.source_readiness import TAIPEI, wait_for_institutional_publication


class Clock:
    def __init__(self, hour=17):
        self.value = datetime(2026, 12, 1, hour, 30, tzinfo=TAIPEI)
        self.sleeps = []

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += timedelta(seconds=seconds)


def quotes():
    return pd.DataFrame([
        dict(date='2026-12-01', stock_id='2330', market='TWSE', volume=100, close=100),
        dict(date='2026-12-01', stock_id='6488', market='TPEX', volume=100, close=100),
    ])


def rows(sid):
    return [dict(date='2026-12-01', stock_id=sid, name=name, buy=10, sell=2)
            for name in ['Foreign_Investor', 'Investment_Trust', 'Dealer_self', 'Dealer_Hedging']]


class Response:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def run(clock, get, quota=lambda *args: {}, day='2026-12-01'):
    receipt = {}
    wait_for_institutional_publication(quotes(), day, receipt, 'test-secret',
                                     now=clock.now, sleep=clock.sleep, get=get, quota_check=quota)
    return receipt


def ready(_url, **kwargs):
    return Response(dict(status=200, data=rows(kwargs['params']['data_id'])))


def test_ready_before_documented_time_can_proceed_without_wait():
    clock = Clock()
    calls = []
    result = run(clock, ready, quota=lambda token, count: calls.append(count))
    assert result['status'] == 'ready_for_full_validation'
    assert calls == [402] and clock.sleeps == []
    assert len(result['attempts'][0]['probes']) == 2
    assert 'test-secret' not in str(result)


def test_unpublished_waits_then_automatically_recovers():
    clock = Clock()
    def get(url, **kwargs):
        return Response(dict(status=200, data=[])) if clock.now().hour < 20 else ready(url, **kwargs)
    result = run(clock, get)
    assert len(result['attempts']) == 2
    assert clock.now().strftime('%H:%M') == '20:05'
    assert max(clock.sleeps) <= 30


def test_unpublished_is_bounded_to_three_rounds():
    clock = Clock(20)
    calls = []
    def get(*args, **kwargs):
        calls.append(1)
        return Response(dict(status=200, data=[]))
    with pytest.raises(InstitutionalDataError, match='三輪'):
        run(clock, get)
    assert len(calls) == 6 and sum(clock.sleeps) == 600


@pytest.mark.parametrize('mutate', [
    lambda data: data.update(status=400),
    lambda data: data['data'][0].update(date='2026-11-30'),
    lambda data: data['data'][0].update(stock_id='9999'),
    lambda data: data['data'][0].update(buy=-1),
    lambda data: data['data'].append(data['data'][0].copy()),
])
def test_invalid_data_never_waits_or_passes(mutate):
    clock = Clock()
    def get(_url, **kwargs):
        data = dict(status=200, data=rows(kwargs['params']['data_id']))
        mutate(data)
        return Response(data)
    with pytest.raises(InstitutionalDataError):
        run(clock, get)
    assert clock.sleeps == []


def test_transport_recovers_without_full_dataset_reacquisition():
    clock = Clock()
    calls = []
    def get(url, **kwargs):
        calls.append(kwargs['params'])
        if len(calls) == 1:
            raise requests.Timeout('secret')
        return ready(url, **kwargs)
    result = run(clock, get)
    assert len(calls) == 3 and sum(clock.sleeps) == 60
    assert result['status'] == 'ready_for_full_validation'
    assert all(c['start_date'] == c['end_date'] == '2026-12-01' for c in calls)


def test_tls_failure_never_retries():
    clock = Clock()
    def get(*a, **kw):
        raise requests.exceptions.SSLError('bad certificate')
    with pytest.raises(requests.exceptions.SSLError):
        run(clock, get)
    assert clock.sleeps == []


def test_quota_wait_uses_api_reset_time_then_rechecks():
    clock = Clock()
    calls = []
    def quota(*args):
        calls.append(args)
        if len(calls) == 1:
            raise FinMindQuotaError('FINMIND_QUOTA_INSUFFICIENT', {'next_available_time': '2026-12-01 18:00:00'})
        return {}
    result = run(clock, ready, quota)
    assert result['status'] == 'ready_for_full_validation' and len(calls) == 2
    assert clock.now().strftime('%H:%M:%S') == '18:00:05'


@pytest.mark.parametrize('reset', ['garbage', '2026-12-01 22:00:00', '2026-11-30 18:00:00'])
def test_invalid_or_excessive_quota_wait_stops(reset):
    clock = Clock()
    def quota(*args):
        raise FinMindQuotaError('FINMIND_QUOTA_INSUFFICIENT', {'next_available_time': reset})
    with pytest.raises(InstitutionalDataError):
        run(clock, ready, quota)
    assert clock.sleeps == []


def test_historical_does_not_wait_for_todays_publication():
    def forbidden(*a, **kw):
        raise AssertionError('不應連網')
    result = run(Clock(), forbidden, quota=forbidden, day='2026-11-30')
    assert result['status'] == 'historical_no_publication_wait'


def test_future_and_intraday_dates_rejected():
    with pytest.raises(InstitutionalDataError, match='未來'):
        run(Clock(), ready, day='2026-12-02')
    with pytest.raises(InstitutionalDataError, match='尚未收盤'):
        run(Clock(10), ready)


def test_deadline_and_market_identity_fail_closed():
    with pytest.raises(InstitutionalDataError, match='期限'):
        run(Clock(22), ready)
    frame = quotes(); frame.loc[1, 'market'] = 'UNKNOWN'
    clock = Clock()
    with pytest.raises(InstitutionalDataError, match='上市／上櫃'):
        wait_for_institutional_publication(frame, '2026-12-01', {}, 'test-secret',
                                          now=clock.now, sleep=clock.sleep, get=ready)


def test_fetch_stage_checks_publication_then_keeps_full_validation(monkeypatch, tmp_path):
    from app.pipeline import fetch_stage as stage
    from app.pipeline import source_readiness as readiness
    from tests.test_incremental_daily_close import rows as quote_rows
    clock = Clock()
    order = []
    class StageClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now().astimezone(tz)
    monkeypatch.setattr(stage, 'datetime', StageClock)
    def wait(frame, day, receipt, token):
        result = wait_for_institutional_publication(frame, day, receipt, token, now=clock.now,
                                                   sleep=clock.sleep, get=ready, quota_check=lambda *a: {})
        order.append('publication')
        return result
    monkeypatch.setattr(readiness, 'wait_for_institutional_publication', wait)
    monkeypatch.setattr(stage.DataFetcherOrchestrator, 'fetch_historical_data',
                        lambda self, **kw: quote_rows('2026-12-01'))
    monkeypatch.setattr(stage.FetchStage, '_filter_tradable_universe', lambda self, df, ctx: df)
    monkeypatch.setattr(stage.FetchStage, '_dedupe_trade_keys', lambda self, df, ctx: df)
    monkeypatch.setattr(stage, 'preflight_finmind_quota', lambda *args: {})
    monkeypatch.setattr(stage, '_finmind_token', lambda: None)
    monkeypatch.delenv('TOP10_DAILY_CLOSE_MANIFEST', raising=False)
    monkeypatch.delenv('TOP10_DAILY_CLOSE_MANIFEST_SHA256', raising=False)
    class Integrator:
        def __init__(self, **kw):
            pass
        def integrate_chip_data(self, df):
            assert self.official_cache_dir == tmp_path / 'artifacts/tskg/t86'
            order.append('full_validation')
            raise InstitutionalDataError('其餘股票缺資料，探測不能取代全量檢查')
        def coverage_stats(self):
            return {'failed_stock_count': 1}
    monkeypatch.setattr(stage, 'FinMindIntegrator', Integrator)
    context = dict(start_date='2026-12-01', end_date='2026-12-01', stats={},
                   dirs=dict(raw=tmp_path / 'raw', artifacts=tmp_path / 'artifacts'))
    with pytest.raises(InstitutionalDataError, match='其餘股票'):
        stage.FetchStage().execute(pd.DataFrame(), context)
    assert order == ['publication', 'full_validation']


def test_two_timeouts_then_unpublished_still_checks_after_publication():
    clock = Clock()
    calls = []
    def get(url, **kwargs):
        calls.append(clock.now())
        if len(calls) <= 2:
            raise requests.Timeout('temporary')
        if clock.now().hour < 20:
            return Response(dict(status=200, data=[]))
        return ready(url, **kwargs)
    result = run(clock, get)
    assert result['status'] == 'ready_for_full_validation'
    assert clock.now().strftime('%H:%M') == '20:05'
    assert len(calls) == 6


@pytest.mark.parametrize('failure,recovers,expected_calls', [
    (requests.Timeout('temporary'), True, 3),
    (requests.Timeout('temporary'), False, 3),
    (requests.exceptions.SSLError('certificate'), False, 1),
])
def test_real_quota_preflight_preserves_transport_classification(monkeypatch, failure, recovers, expected_calls):
    from app import finmind_integrator as integrator
    clock = Clock()
    calls = []
    class QuotaResponse(Response):
        status_code = 200
    def get(*a, **kw):
        calls.append(1)
        if len(calls) <= 2 or not recovers:
            raise failure
        return QuotaResponse(dict(api_request_limit_hour=600, user_count=0, next_available_time=''))
    monkeypatch.setattr(integrator.requests, 'get', get)
    if recovers:
        assert run(clock, ready, integrator.preflight_finmind_quota)['status'] == 'ready_for_full_validation'
    else:
        with pytest.raises(FinMindQuotaError):
            run(clock, ready, integrator.preflight_finmind_quota)
    assert len(calls) == expected_calls
    assert sum(clock.sleeps) == (0 if expected_calls == 1 else 120)


def test_quota_reset_then_unpublished_keeps_publication_budget():
    clock = Clock()
    calls = []
    def quota(*a):
        calls.append(1)
        if len(calls) == 1:
            raise FinMindQuotaError('FINMIND_QUOTA_INSUFFICIENT', {'next_available_time': '2026-12-01 18:00:00'})
        return {}
    def get(url, **kw):
        return Response(dict(status=200, data=[])) if clock.now().hour < 20 else ready(url, **kw)
    assert run(clock, get, quota)['status'] == 'ready_for_full_validation'
    assert clock.now().strftime('%H:%M') == '20:05'


def test_tpex_outside_top_200_does_not_block_publication_probe():
    clock = Clock()
    frame = pd.DataFrame([
        dict(date='2026-12-01', stock_id=str(1000+i), market='TWSE', volume=1000, close=1000)
        for i in range(200)
    ] + [dict(date='2026-12-01', stock_id='6488', market='TPEX', volume=1, close=1)])
    receipt = {}
    wait_for_institutional_publication(frame, '2026-12-01', receipt, None,
                                      now=clock.now, sleep=clock.sleep, get=ready, quota_check=lambda *a: {})
    assert receipt['status'] == 'ready_for_full_validation'
    assert '6488' in [row['stock_id'] for row in receipt['attempts'][0]['probes']]
