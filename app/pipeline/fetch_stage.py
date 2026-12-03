
"""
ETL 階段：資料擷取 (Fetch Stage)
整合 DataFetcher 與 FinMind 資料
"""
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re

import pandas as pd
from pathlib import Path
from .base import PipelineStage
from app.data.reference_repository import ReferenceRepository
from app.data_fetcher import DataFetcherOrchestrator
from app.pipeline.daily_close_snapshot import RECORD_COLUMNS, load_daily_close_snapshot, materialize_daily_close_snapshot
from app.pipeline.validation_snapshot import (
    ValidationSnapshotProvider,
    load_validation_snapshot_from_environment,
    require_snapshot_window,
    validation_mode_enabled,
)
from app.finmind_integrator import (
    FINMIND_TOP_N, FinMindIntegrator, FinMindQuotaError, preflight_finmind_quota,
)

FINMIND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
logger = logging.getLogger(__name__)


def _daily_close_source_counts(actual: dict, expected: dict) -> dict:
    """分開驗穩定來源與逐日擷取證據；缺少筆數的舊快照不直接重用。"""
    stable = dict(actual)
    endpoint = dict(stable.get('endpoint_contract', {}))
    counts = endpoint.pop('daily_record_counts', {})
    has_provenance = 'incremental_provenance' in endpoint
    provenance = endpoint.pop('incremental_provenance', None)
    stable['endpoint_contract'] = endpoint
    if stable != expected:
        raise ValueError('Daily Close 來源不是指定的官方雙市場端點')

    def valid_date(value):
        if not isinstance(value, str):
            return False
        try:
            return datetime.strptime(value, '%Y-%m-%d').date().isoformat() == value
        except ValueError:
            return False

    if not isinstance(counts, dict) or any(
        not valid_date(day) or not isinstance(markets, dict) or not markets
        or set(markets) - {'TWSE', 'TPEX'}
        or any(type(count) is not int or count <= 0 for count in markets.values())
        for day, markets in counts.items()
    ):
        raise ValueError('Daily Close 擷取筆數證據無效')
    if has_provenance:
        if (not isinstance(provenance, dict)
                or set(provenance) != {'manifest_id', 'fetched_at', 'reused_dates', 'fetched_dates'}
                or not isinstance(provenance['manifest_id'], str)
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', provenance['manifest_id'])):
            raise ValueError('Daily Close 增量來源證據無效')
        try:
            observed_at = datetime.fromisoformat(provenance['fetched_at'])
            if observed_at.tzinfo is None:
                raise ValueError('缺少時區')
        except (TypeError, ValueError) as error:
            raise ValueError('Daily Close 增量來源時間無效') from error
        for key in ('reused_dates', 'fetched_dates'):
            dates = provenance[key]
            if (not isinstance(dates, list) or any(not valid_date(day) for day in dates)
                    or dates != sorted(set(dates))):
                raise ValueError('Daily Close 增量來源日期無效')
        if set(provenance['reused_dates']) & set(provenance['fetched_dates']):
            raise ValueError('Daily Close 增量來源日期重疊')
    return counts


def _pinned_daily_close(path_text: str, digest: str, source: dict, start: str, end: str):
    """只載入明確指定且內容雜湊固定的官方快照。"""
    path = Path(path_text)
    if not path.is_absolute() or '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Daily Close manifest 路徑不安全')
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('Daily Close manifest SHA256 格式錯誤')
    pinned = path.read_bytes()
    if hashlib.sha256(pinned).hexdigest() != digest:
        raise ValueError('Daily Close manifest SHA256 不符')
    pinned_manifest = json.loads(pinned)
    records_id = pinned_manifest.get('identity_payload', {}).get('records_content_id', '')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', records_id):
        raise ValueError('Daily Close records identity 無效')
    records_path = path.parent.parent / 'data' / f'{records_id[7:]}.jsonl.gz'
    if any(p.is_symlink() for p in (records_path, *records_path.parents)):
        raise ValueError('Daily Close records 路徑不安全')
    snapshot = load_daily_close_snapshot(path)
    if any(p.is_symlink() for p in (snapshot.records_path, *snapshot.records_path.parents)):
        raise ValueError('Daily Close records 路徑不安全')
    if snapshot.manifest != pinned_manifest:
        raise ValueError('Daily Close manifest 載入期間變更')
    identity = snapshot.manifest['identity_payload']
    counts = _daily_close_source_counts(identity['source'], source)
    if identity['observation_evidence']['expected_markets'] != ['TPEX', 'TWSE']:
        raise ValueError('Daily Close 來源不是指定的官方雙市場端點')
    frame = snapshot.frame
    end_date = pd.Timestamp(end)
    if not frame.empty and frame['date'].max() > end_date:
        raise ValueError('Daily Close 包含超出結束日的資料')
    eligible = frame[(frame['date'] >= pd.Timestamp(start)) & (frame['date'] < end_date)]
    observed_counts = eligible.groupby(['date', 'market']).size().unstack(fill_value=0)
    # 雙市場各出現一筆不能證明沒漏股；只有與原成功擷取筆數完全相同的日期可跳過請求。
    dates = sorted(
        date.strftime('%Y-%m-%d') for date, values in observed_counts.iterrows()
        if set(counts.get(date.strftime('%Y-%m-%d'), {})) == {'TWSE', 'TPEX'}
        and counts[date.strftime('%Y-%m-%d')] == {market: int(count) for market, count in values.items()}
    )
    return snapshot, eligible.loc[eligible['date'].isin(pd.to_datetime(dates)), list(RECORD_COLUMNS)].copy(), dates


def _finmind_token() -> str | None:
    """以環境變數為先；未設定時讀取專案的私有 .env。"""
    value = os.environ.get("FINMIND_TOKEN")
    if value is None:
        try:
            for line in FINMIND_ENV_FILE.read_text(encoding="utf-8").splitlines():
                key, separator, candidate = line.strip().partition("=")
                if separator and key.strip() == "FINMIND_TOKEN":
                    value = candidate.strip()
                    break
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("FinMind token 檔案不可讀 error_type=%s；回退未登入額度", type(exc).__name__)
    return (value or "").strip().strip('"\'') or None

class FetchStage(PipelineStage):
    def execute(self, data: pd.DataFrame, context: dict) -> pd.DataFrame:
        self.logger.info(f"擷取資料: {context['start_date']} ~ {context['end_date']}")
        validation_mode = validation_mode_enabled()
        quota: dict[str, object] = {}
        token = None
        if validation_mode:
            snapshot = load_validation_snapshot_from_environment()
            require_snapshot_window(
                snapshot,
                start_date=context['start_date'],
                end_date=context['end_date'],
            )
            orchestrator = ValidationSnapshotProvider(snapshot.frame)
            context['stats']['validation_snapshot'] = {
                'provider_acquisition': 'snapshot',
                **snapshot.metadata,
            }
            daily_close_source = {
                'provider_identity': f"validation-file@sha256:{snapshot.metadata['sha256']}",
                'adapter_contract': 'validation-snapshot-provider.v1',
                'endpoint_contract': {
                    'transport': 'LOCAL_FILE',
                    'format': Path(snapshot.metadata['path']).suffix.lower().removeprefix('.'),
                    'finalization_authority': 'OFFICIAL_FINALIZED_DAILY_ENDPOINT_V1',
                },
            }

        else:
            orchestrator = DataFetcherOrchestrator(data_dir=str(context['dirs']['raw']))
            daily_close_source = {
                'provider_identity': 'TWSE_MI_INDEX+TPEX_STK_WN1430@official',
                'adapter_contract': 'DataFetcherOrchestrator.fetch_historical_data.v1',
                'endpoint_contract': {
                    'finalization_authority': 'OFFICIAL_FINALIZED_DAILY_ENDPOINT_V1',
                    'TWSE': {
                        'method': 'GET',
                        'url': 'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX',
                        'query_contract': {
                            'date': 'YYYYMMDD',
                            'response': 'json',
                            'type': 'ALLBUT0999',
                        },
                    },
                    'TPEX': {
                        'method': 'GET',
                        'url': 'https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/stk_wn1430_result.php',
                        'query_contract': {'d': 'ROC_YYY/MM/DD', 'l': 'zh-tw', 'se': 'EW'},
                    },
                },
            }
            manifest_path = os.environ.get('TOP10_DAILY_CLOSE_MANIFEST', '')
            manifest_sha = os.environ.get('TOP10_DAILY_CLOSE_MANIFEST_SHA256', '')
            if bool(manifest_path) != bool(manifest_sha):
                raise ValueError('Daily Close manifest 路徑與 SHA256 必須同時指定')
            if manifest_path:
                prior, reused, dates = _pinned_daily_close(manifest_path, manifest_sha, daily_close_source, context['start_date'], context['end_date'])
                orchestrator.reused_daily_close = reused
                orchestrator.reused_dates = dates

        df = orchestrator.fetch_historical_data(
            start_date=context['start_date'],
            end_date=context['end_date']
        )

        if not validation_mode and manifest_path:
            provenance = {
                'manifest_id': prior.manifest['snapshot_id'],
                'fetched_at': prior.manifest['identity_payload']['fetched_at'],
                'reused_dates': orchestrator.reused_dates,
                'fetched_dates': orchestrator.fetched_dates,
            }
            daily_close_source['endpoint_contract']['incremental_provenance'] = provenance
            context['stats']['incremental_daily_close'] = provenance

        if not validation_mode:
            counts = {}
            if manifest_path:
                prior_counts = prior.manifest['identity_payload']['source']['endpoint_contract'].get('daily_record_counts', {})
                counts.update({day: prior_counts[day] for day in orchestrator.reused_dates})
            for record in getattr(orchestrator, 'all_source_logs', ()):
                if record.get('status') == 'success' and record.get('source') in {'TWSE', 'TPEX'}:
                    day = pd.Timestamp(record['date']).strftime('%Y-%m-%d')
                    counts.setdefault(day, {})[record['source']] = record['records']
            daily_close_source['endpoint_contract']['daily_record_counts'] = counts

        daily_close = materialize_daily_close_snapshot(
            df,
            root=Path(context['dirs']['raw']) / 'daily_close_snapshots',
            source=daily_close_source,
            fetched_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
            requested_start=context['start_date'],
            requested_end=context['end_date'],
        )
        df = daily_close.frame
        context['stats']['daily_close_snapshot'] = {
            'snapshot_id': daily_close.manifest['snapshot_id'],
            'manifest_path': str(daily_close.manifest_path),
            'records_path': str(daily_close.records_path),
            'records_content_id': daily_close.manifest['identity_payload']['records_content_id'],
            'coverage': daily_close.manifest['identity_payload']['coverage'],
            'resolution_status': daily_close.manifest['identity_payload']['resolution_status'],
        }

        if df.empty:
            raise ValueError("資料擷取失敗，產出為空")

        df = self._filter_tradable_universe(df, context)
        df = self._dedupe_trade_keys(df, context)

        if not validation_mode:
            token = _finmind_token()
            from app.pipeline.source_readiness import wait_for_institutional_publication
            publication_receipt = context['stats'].setdefault('institutional_publication', {})
            try:
                quota = wait_for_institutional_publication(df, context['end_date'], publication_receipt, token)
                if quota is None:
                    # 歷史窗口無當日發布等待，沿原額度預檢。
                    quota = preflight_finmind_quota(token, FINMIND_TOP_N * 2)
            except FinMindQuotaError as exc:
                status = (
                    'quota_exhausted' if exc.reason_code == 'FINMIND_QUOTA_EXHAUSTED'
                    else 'quota_insufficient' if exc.reason_code == 'FINMIND_QUOTA_INSUFFICIENT'
                    else 'quota_preflight_failed'
                )
                context['stats']['finmind'] = {
                    'status': status, 'provider_acquisition': 'FinMind',
                    'reason_code': exc.reason_code, **exc.quota,
                }
                self.logger.warning("FinMind 額度預檢停止抓取 reason_code=%s", exc.reason_code)
                raise

        # 離線驗收使用獨立法人原始快照；正式路徑沿用 FinMind 並對缺口官方補回。
        if validation_mode:
            from app.pipeline.institutional_snapshot import (
                INPUT_ENV, REQUIRED_ENV, load_institutional_snapshot_from_environment,
            )
            if os.environ.get(INPUT_ENV) or os.environ.get(REQUIRED_ENV) == '1':
                source, metadata = load_institutional_snapshot_from_environment()
                finmind = FinMindIntegrator(offline=True)
                df = finmind.integrate_chip_data(df, institutional_source=source, include_margin=False)
                context['stats']['finmind'] = {'status': 'ok', 'provider_acquisition': 'digest-pinned-institutional-snapshot', **metadata}
            else:
                context['stats']['finmind'] = {
                    'status': 'skipped',
                    'reason': 'storage validation snapshot provider is offline',
                }
        else:
            finmind = None
            try:
                finmind = FinMindIntegrator(token=token)
                if context['dirs'].get('artifacts') is not None:
                    finmind.official_cache_dir = (Path(context['dirs']['artifacts']) / 'tskg' / 't86').absolute()
                df = finmind.integrate_chip_data(df)
            except Exception as exc:
                coverage = finmind.coverage_stats() if finmind is not None else {}
                failed_count = coverage.get('failed_stock_count', 0)
                reason_code = exc.reason_code if isinstance(exc, FinMindQuotaError) else None
                if isinstance(exc, FinMindQuotaError):
                    quota = exc.quota or quota
                self.logger.warning("FinMind 籌碼整合失敗 failed_stock_count=%s error_type=%s reason_code=%s", failed_count, type(exc).__name__, reason_code)
                context['stats']['finmind'] = {
                    'status': (
                        'quota_exhausted' if reason_code == 'FINMIND_QUOTA_EXHAUSTED'
                        else 'quota_insufficient' if reason_code == 'FINMIND_QUOTA_INSUFFICIENT'
                        else 'quota_preflight_failed' if isinstance(exc, FinMindQuotaError)
                        else 'failed'
                    ),
                    'provider_acquisition': 'FinMind',
                    'error_type': type(exc).__name__, 'reason_code': reason_code,
                    **quota, **coverage,
                }
                raise
            coverage = finmind.coverage_stats()
            failed_count = coverage['failed_stock_count']
            if failed_count:
                self.logger.warning("FinMind 籌碼擷取不完整 failed_stock_count=%s", failed_count)
            context['stats']['finmind'] = {
                'status': 'partial' if failed_count else 'ok',
                'provider_acquisition': 'FinMind',
                'official_fallbacks': finmind.official_fallbacks,
                **quota, **coverage,
            }
        
        context['stats']['data_fetching'] = {
            'total_records': len(df),
            'unique_stocks': df['stock_id'].nunique(),
        }
        if not validation_mode and manifest_path:
            context['stats']['data_fetching']['incremental_daily_close'] = provenance
        context['suspended_list'] = orchestrator.fetch_suspended_stocks_list()
        context['orchestrator'] = orchestrator # 傳遞給後續需要調取資料的階段
        
        return df

    def _filter_tradable_universe(self, df: pd.DataFrame, context: dict) -> pd.DataFrame:
        repository = ReferenceRepository(Path.cwd())
        universe = repository.tradable_universe(active_only=True, include_etfs=False)
        if not universe.available:
            self.logger.warning("tradable_universe.csv 不可用，略過股票池過濾")
            context['stats']['tradable_universe_filter'] = {'status': 'skipped'}
            return df

        allowed = {item.stock_id for item in universe.items}
        before_rows = len(df)
        before_stocks = df['stock_id'].astype(str).str.strip().nunique()
        filtered = df.copy()
        filtered['stock_id'] = filtered['stock_id'].astype(str).str.strip()
        filtered = filtered[filtered['stock_id'].isin(allowed)].copy()
        context['stats']['tradable_universe_filter'] = {
            'status': 'ok',
            'allowed_stocks': len(allowed),
            'before_rows': before_rows,
            'after_rows': len(filtered),
            'before_stocks': int(before_stocks),
            'after_stocks': int(filtered['stock_id'].nunique()) if not filtered.empty else 0,
        }
        self.logger.info(
            "套用 tradable universe filter: rows %s -> %s, stocks %s -> %s",
            before_rows,
            len(filtered),
            before_stocks,
            filtered['stock_id'].nunique() if not filtered.empty else 0,
        )
        if filtered.empty:
            raise ValueError("套用 tradable universe 後資料為空")
        return filtered


    def _dedupe_trade_keys(self, df: pd.DataFrame, context: dict) -> pd.DataFrame:
        """確保後續 pivot 前交易日與股票代號唯一。"""
        if df.empty:
            return df

        normalized = df.copy()
        normalized['date'] = pd.to_datetime(normalized['date'])
        normalized['stock_id'] = normalized['stock_id'].astype(str).str.strip()

        duplicate_mask = normalized.duplicated(['date', 'stock_id'], keep=False)
        duplicate_rows = int(duplicate_mask.sum())
        if duplicate_rows == 0:
            context['stats']['trade_key_dedupe'] = {'status': 'ok', 'duplicate_rows': 0}
            return normalized

        before_rows = len(normalized)
        market_priority = {'TWSE': 0, 'TPEX': 1}
        market_values = normalized['market'] if 'market' in normalized.columns else pd.Series(index=normalized.index, dtype='object')
        normalized['_market_priority'] = market_values.map(market_priority).fillna(99)
        normalized = normalized.sort_values(['date', 'stock_id', '_market_priority'])
        deduped = normalized.drop_duplicates(['date', 'stock_id'], keep='first').drop(columns=['_market_priority'])

        sample = (
            normalized.loc[duplicate_mask, ['date', 'stock_id', 'stock_name', 'market']]
            .drop_duplicates()
            .head(10)
            .to_dict(orient='records')
        )
        context['stats']['trade_key_dedupe'] = {
            'status': 'deduped',
            'duplicate_rows': duplicate_rows,
            'before_rows': before_rows,
            'after_rows': len(deduped),
            'sample': sample,
        }
        self.logger.warning(
            'FetchStage 發現同日同股重複資料，已依市場優先序去重: duplicate_rows=%s rows %s -> %s sample=%s',
            duplicate_rows,
            before_rows,
            len(deduped),
            sample,
        )
        return deduped
