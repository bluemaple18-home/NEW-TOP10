import hashlib
import json
from copy import deepcopy

import pandas as pd
import pytest

from app.data_fetcher import DataFetcherOrchestrator
from app.pipeline.daily_close_snapshot import materialize_daily_close_snapshot
from app.pipeline import fetch_stage as stage

SOURCE = {
    'provider_identity': 'TWSE_MI_INDEX+TPEX_STK_WN1430@official',
    'adapter_contract': 'DataFetcherOrchestrator.fetch_historical_data.v1',
    'endpoint_contract': {
        'finalization_authority': 'OFFICIAL_FINALIZED_DAILY_ENDPOINT_V1',
        'TWSE': {'method': 'GET', 'url': 'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX', 'query_contract': {'date': 'YYYYMMDD', 'response': 'json', 'type': 'ALLBUT0999'}},
        'TPEX': {'method': 'GET', 'url': 'https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/stk_wn1430_result.php', 'query_contract': {'d': 'ROC_YYY/MM/DD', 'l': 'zh-tw', 'se': 'EW'}},
    },
}


def rows(day, markets=('TWSE', 'TPEX')):
    return pd.DataFrame([{'date': pd.Timestamp(day), 'stock_id': '2330' if m == 'TWSE' else '6488', 'stock_name': m, 'market': m, 'open': 10, 'high': 12, 'low': 9, 'close': 11, 'volume': 100, 'value': 1100} for m in markets])


def snapshot(tmp_path, source=SOURCE):
    source = deepcopy(source)
    source['endpoint_contract']['daily_record_counts'] = {'2026-09-01': {'TWSE': 1, 'TPEX': 1}, '2026-09-02': {'TWSE': 1}}
    return materialize_daily_close_snapshot(pd.concat([rows('2026-09-01'), rows('2026-09-02', ('TWSE',))]), root=tmp_path / 'snapshot', source=source, fetched_at='2026-09-04T09:00:00Z', requested_start='2026-09-01', requested_end='2026-09-03')


def pin(monkeypatch, snap):
    monkeypatch.setenv('TOP10_DAILY_CLOSE_MANIFEST', str(snap.manifest_path))
    monkeypatch.setenv('TOP10_DAILY_CLOSE_MANIFEST_SHA256', hashlib.sha256(snap.manifest_path.read_bytes()).hexdigest())


def test_stage_normal_entry_reuses_complete_days_and_matches_full_fetch(tmp_path, monkeypatch):
    snap = snapshot(tmp_path)
    calls = []
    async def fetch(self, session, date):
        calls.append(date.strftime('%Y-%m-%d'))
        for market in ('TWSE', 'TPEX'):
            self.all_source_logs.append({'date': date.strftime('%Y%m%d'), 'source': market, 'records': 1, 'status': 'success'})
        return [rows(date)]
    monkeypatch.setattr(DataFetcherOrchestrator, '_fetch_day_data', fetch)
    monkeypatch.setattr(stage, 'preflight_finmind_quota', lambda *args: {})
    monkeypatch.setattr(stage, '_finmind_token', lambda: None)
    monkeypatch.setattr(stage.FetchStage, '_filter_tradable_universe', lambda self, df, ctx: df)
    monkeypatch.setattr(stage.FetchStage, '_dedupe_trade_keys', lambda self, df, ctx: df)
    class Finmind:
        official_fallbacks = []
        def __init__(self, *args, **kwargs): pass
        def integrate_chip_data(self, df): return df
        def coverage_stats(self): return {'failed_stock_count': 0}
    monkeypatch.setattr(stage, 'FinMindIntegrator', Finmind)
    monkeypatch.setenv('TOP10_FETCH_DAY_DELAY_SECONDS', '0')
    def run(folder):
        context = {'start_date': '2026-09-01', 'end_date': '2026-09-04', 'dirs': {'raw': tmp_path / folder}, 'stats': {}}
        output = stage.FetchStage().execute(pd.DataFrame(), context)
        return output, context
    full, _ = run('full')
    calls.clear()
    pin(monkeypatch, snap)
    incremental, context = run('incremental')
    pd.testing.assert_frame_equal(full, incremental)
    assert calls == ['2026-09-02', '2026-09-03', '2026-09-04']
    assert context['stats']['incremental_daily_close']['reused_dates'] == ['2026-09-01']
    manifest = json.loads(pd.io.common.get_handle(context['stats']['daily_close_snapshot']['manifest_path'], 'r').handle.read())
    assert manifest['identity_payload']['source']['endpoint_contract']['incremental_provenance'] == context['stats']['incremental_daily_close']
    next_manifest = context['stats']['daily_close_snapshot']['manifest_path']
    monkeypatch.setenv('TOP10_DAILY_CLOSE_MANIFEST', next_manifest)
    from pathlib import Path
    monkeypatch.setenv('TOP10_DAILY_CLOSE_MANIFEST_SHA256', hashlib.sha256(Path(next_manifest).read_bytes()).hexdigest())
    calls.clear()
    following, following_context = run('following')
    pd.testing.assert_frame_equal(full, following)
    assert calls == ['2026-09-04']
    assert following_context['stats']['incremental_daily_close']['reused_dates'] == ['2026-09-01', '2026-09-02', '2026-09-03']


@pytest.mark.parametrize('evidence', ['missing', 'missing-stock'])
def test_two_markets_without_matching_acquisition_counts_are_refetched(tmp_path, evidence):
    source = deepcopy(SOURCE)
    if evidence == 'missing':
        source['endpoint_contract'].pop('daily_record_counts', None)
    else:
        source['endpoint_contract']['daily_record_counts'] = {'2026-09-01': {'TWSE': 2, 'TPEX': 1}}
    snap = materialize_daily_close_snapshot(rows('2026-09-01'), root=tmp_path / 'snapshot', source=source, fetched_at='2026-09-04T09:00:00Z', requested_start='2026-09-01', requested_end='2026-09-03')
    _, cached, dates = stage._pinned_daily_close(str(snap.manifest_path), hashlib.sha256(snap.manifest_path.read_bytes()).hexdigest(), SOURCE, '2026-09-01', '2026-09-04')
    assert cached.empty and dates == []


@pytest.mark.parametrize('change', ['unknown-key', 'bad-id', 'bad-time', 'duplicate', 'overlap', 'bad-count'])
def test_incremental_source_evidence_stays_strict(change):
    source = deepcopy(SOURCE)
    provenance = {'manifest_id': 'sha256:' + 'a' * 64, 'fetched_at': '2026-09-04T09:00:00Z', 'reused_dates': ['2026-09-01'], 'fetched_dates': ['2026-09-02']}
    source['endpoint_contract']['incremental_provenance'] = provenance
    if change == 'unknown-key':
        provenance['unknown'] = True
    elif change == 'bad-id':
        provenance['manifest_id'] = 'other'
    elif change == 'bad-time':
        provenance['fetched_at'] = '2026-09-04'
    elif change == 'duplicate':
        provenance['reused_dates'] *= 2
    elif change == 'overlap':
        provenance['fetched_dates'] = provenance['reused_dates']
    else:
        source['endpoint_contract']['daily_record_counts'] = {'2026-09-01': {'TWSE': True}}
    with pytest.raises(ValueError):
        stage._daily_close_source_counts(source, SOURCE)


def test_repeated_window_and_fetch_failure(tmp_path, monkeypatch):
    calls = []
    async def fetch(self, session, date):
        calls.append(date.strftime('%Y-%m-%d'))
        return [rows(date)]
    monkeypatch.setattr(DataFetcherOrchestrator, '_fetch_day_data', fetch)
    obj = DataFetcherOrchestrator(str(tmp_path))
    obj.reused_daily_close = pd.concat([rows('2026-09-01'), rows('2026-09-02')])
    obj.reused_dates = ['2026-09-01', '2026-09-02']
    obj.fetch_historical_data('2026-09-01', '2026-09-02')
    calls.clear()
    result = obj.fetch_historical_data('2026-09-02', '2026-09-03')
    assert calls == ['2026-09-03']
    assert set(result.date.dt.strftime('%Y-%m-%d')) == {'2026-09-02', '2026-09-03'}
    async def failure(*args): raise RuntimeError('offline failure')
    monkeypatch.setattr(DataFetcherOrchestrator, '_fetch_day_data', failure)
    with pytest.raises(RuntimeError, match='offline failure'):
        obj.fetch_historical_data('2026-09-02', '2026-09-03')


def test_pinned_rejects_wrong_digest_source_future_and_corruption(tmp_path):
    snap = snapshot(tmp_path)
    digest = hashlib.sha256(snap.manifest_path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='SHA256'):
        stage._pinned_daily_close(str(snap.manifest_path), '0' * 64, SOURCE, '2026-09-01', '2026-09-04')
    with pytest.raises(ValueError, match='來源'):
        stage._pinned_daily_close(str(snap.manifest_path), digest, {**SOURCE, 'provider_identity': 'wrong'}, '2026-09-01', '2026-09-04')
    with pytest.raises(ValueError, match='結束日'):
        stage._pinned_daily_close(str(snap.manifest_path), digest, SOURCE, '2026-09-01', '2026-09-01')
    snap.records_path.write_bytes(b'corrupt')
    with pytest.raises(ValueError):
        stage._pinned_daily_close(str(snap.manifest_path), digest, SOURCE, '2026-09-01', '2026-09-04')


@pytest.mark.parametrize('key', ['TOP10_DAILY_CLOSE_MANIFEST', 'TOP10_DAILY_CLOSE_MANIFEST_SHA256'])
def test_partial_configuration_rejected_on_stage_entry(tmp_path, monkeypatch, key):
    monkeypatch.setenv(key, 'x')
    context = {'start_date': '2026-09-01', 'end_date': '2026-09-04', 'dirs': {'raw': tmp_path}, 'stats': {}}
    with pytest.raises(ValueError, match='同時指定'):
        stage.FetchStage().execute(pd.DataFrame(), context)


def test_manifest_swap_and_symlink_are_rejected(tmp_path, monkeypatch):
    snap = snapshot(tmp_path)
    digest = hashlib.sha256(snap.manifest_path.read_bytes()).hexdigest()
    link = tmp_path / 'alias'
    link.symlink_to(snap.manifest_path.parent, target_is_directory=True)
    with pytest.raises(ValueError, match='路徑不安全'):
        stage._pinned_daily_close(str(link / snap.manifest_path.name), digest, SOURCE, '2026-09-01', '2026-09-04')
    original = stage.load_daily_close_snapshot
    def swapped(path):
        result = original(path)
        result.manifest['identity_payload']['fetched_at'] = '2026-09-05T09:00:00Z'
        return result
    monkeypatch.setattr(stage, 'load_daily_close_snapshot', swapped)
    with pytest.raises(ValueError, match='載入期間變更'):
        stage._pinned_daily_close(str(snap.manifest_path), digest, SOURCE, '2026-09-01', '2026-09-04')


def test_validation_mode_ignores_incremental_configuration(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('TOP10_DAILY_CLOSE_MANIFEST', '/untrusted/missing')
    monkeypatch.delenv('TOP10_DAILY_CLOSE_MANIFEST_SHA256', raising=False)
    monkeypatch.setattr(stage, 'validation_mode_enabled', lambda: True)
    monkeypatch.setattr(stage, 'load_validation_snapshot_from_environment', lambda: SimpleNamespace(frame=rows('2026-09-01'), metadata={'sha256': 'a' * 64, 'path': '/fixture.csv'}))
    monkeypatch.setattr(stage, 'require_snapshot_window', lambda *args, **kwargs: None)
    monkeypatch.setattr(stage.FetchStage, '_filter_tradable_universe', lambda self, df, ctx: df)
    monkeypatch.setattr(stage.FetchStage, '_dedupe_trade_keys', lambda self, df, ctx: df)
    context = {'start_date': '2026-09-01', 'end_date': '2026-09-01', 'dirs': {'raw': tmp_path}, 'stats': {}}
    result = stage.FetchStage().execute(pd.DataFrame(), context)
    assert len(result) == 2
    assert 'incremental_daily_close' not in context['stats']


@pytest.mark.parametrize('end_markets', [(), ('TWSE',)])
def test_stage_rejects_incomplete_fresh_end_date_with_historical_snapshot(tmp_path, monkeypatch, end_markets):
    snap = snapshot(tmp_path)
    pin(monkeypatch, snap)
    async def fetch(self, session, date):
        if date.strftime('%Y-%m-%d') == '2026-09-04':
            return [rows(date, end_markets)] if end_markets else []
        return [rows(date)]
    monkeypatch.setattr(DataFetcherOrchestrator, '_fetch_day_data', fetch)
    context = {'start_date': '2026-09-01', 'end_date': '2026-09-04', 'dirs': {'raw': tmp_path / 'output'}, 'stats': {}}
    with pytest.raises(RuntimeError, match='QUOTE_END_DATE_INCOMPLETE'):
        stage.FetchStage().execute(pd.DataFrame(), context)
    assert not (tmp_path / 'output' / 'daily_close_snapshots').exists()


def test_default_full_fetch_still_accepts_single_market(tmp_path, monkeypatch):
    async def fetch(self, session, date):
        return [rows(date, ('TWSE',))]
    monkeypatch.setattr(DataFetcherOrchestrator, '_fetch_day_data', fetch)
    result = DataFetcherOrchestrator(str(tmp_path)).fetch_historical_data('2026-09-04', '2026-09-04')
    assert set(result['market']) == {'TWSE'}
