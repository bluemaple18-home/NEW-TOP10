"""T86 官方快照補回的正常入口與拒絕反例。"""
import hashlib
from pathlib import Path
import pandas as pd
import pytest
from app.finmind_integrator import FinMindIntegrator,InstitutionalDataError
from app.tskg import twse_t86
from tests.test_tskg_twse_t86 import payload

@pytest.fixture
def pinned(tmp_path,monkeypatch):
    path=tmp_path.resolve()/'t86.json'
    snapshot=twse_t86.build_t86_snapshot(payload(),requested_trade_date='2026-07-17',retrieved_at='2026-07-18T00:00:00Z')
    twse_t86.write_t86_snapshot(snapshot,path)
    monkeypatch.setenv('TOP10_T86_SNAPSHOT_PATH',str(path))
    monkeypatch.setenv('TOP10_T86_SNAPSHOT_SHA256',hashlib.sha256(path.read_bytes()).hexdigest())
    return path

def gaps(day='2026-07-17',sid='2330'):
    return pd.DataFrame([dict(date=pd.Timestamp(day),stock_id=sid,market='TWSE')])

def test_normal_integration_uses_exact_verified_values(pinned,monkeypatch):
    provider=FinMindIntegrator(offline=True)
    provider.fetcher=object()
    available = pd.DataFrame([dict(date=pd.Timestamp('2026-07-17'),stock_id='2317',
        foreign_buy=10,trust_buy=20,dealer_buy=30,institutional_available=True)])
    monkeypatch.setattr(provider,'_load_institutional_frames',lambda *a:available.copy())
    monkeypatch.setattr(twse_t86,'fetch_t86_snapshot',lambda *a:pytest.fail('固定日不應再抓官方'))
    frame=pd.concat([gaps(),gaps(sid='2317')],ignore_index=True).assign(volume=1000,close=100)
    result=provider.integrate_chip_data(frame,include_margin=False)
    assert result.iloc[0][['foreign_buy','trust_buy','dealer_buy']].tolist()==[-44183964,1488520,2759348]
    assert result.iloc[0]['institutional_available']
    assert len(provider.official_fallbacks)==1

def test_other_date_uses_original_source(pinned,monkeypatch):
    seen=[]
    def unavailable(day):
        seen.append(day)
        raise RuntimeError('原來源未就緒')
    monkeypatch.setattr(twse_t86,'fetch_t86_snapshot',unavailable)
    with pytest.raises(RuntimeError,match='原來源'):
        FinMindIntegrator(offline=True)._official_twse_fallback(gaps('2026-07-20'))
    assert seen==['2026-07-20']

@pytest.mark.parametrize('mode',['digest','tamper','half','symlink'])
def test_invalid_snapshot_rejected(pinned,monkeypatch,mode):
    if mode=='digest': monkeypatch.setenv('TOP10_T86_SNAPSHOT_SHA256','0'*64)
    if mode=='tamper': pinned.write_text('{}')
    if mode=='half': monkeypatch.delenv('TOP10_T86_SNAPSHOT_SHA256')
    if mode=='symlink':
        alias=pinned.with_name('alias.json')
        alias.symlink_to(pinned)
        monkeypatch.setenv('TOP10_T86_SNAPSHOT_PATH',str(alias))
    monkeypatch.setattr(twse_t86,'fetch_t86_snapshot',lambda *a:pytest.fail('壞快照不得轉網路放行'))
    with pytest.raises(InstitutionalDataError):
        FinMindIntegrator(offline=True)._official_twse_fallback(gaps())

def test_missing_stock_rejected(pinned,monkeypatch):
    monkeypatch.setattr(twse_t86,'fetch_t86_snapshot',lambda *a:pytest.fail('快照缺股票不得替代'))
    with pytest.raises(InstitutionalDataError,match='官方 T86 也缺'):
        FinMindIntegrator(offline=True)._official_twse_fallback(gaps(sid='9999'))
