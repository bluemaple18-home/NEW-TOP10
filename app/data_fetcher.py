"""
資料擷取模組 (Async Version)
提供從 TWSE、TPEX、Yahoo Finance 擷取台股資料的功能
使用 aiohttp 與 asyncio 進行併發抓取優化
"""

import pandas as pd
import aiohttp
import asyncio
from datetime import datetime, timedelta
from typing import List, Optional, Dict
from pathlib import Path
import time
from tqdm.asyncio import tqdm
import logging
import json
import os
import requests
import errno
import ssl

# 設定日誌
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def _is_retryable_quote_transport_error(exc: Exception) -> bool:
    """僅重試暫時傳輸錯誤；憑證、DNS 與資料錯誤不得當成可恢復斷線。"""
    if isinstance(exc, (ssl.SSLError, aiohttp.ClientSSLError, requests.exceptions.SSLError)):
        return False
    if isinstance(exc, (TimeoutError, requests.exceptions.Timeout, aiohttp.ClientPayloadError, aiohttp.ServerDisconnectedError)):
        return True
    if isinstance(exc, requests.exceptions.ConnectionError):
        return True
    if isinstance(exc, (aiohttp.ClientOSError, ConnectionError)):
        underlying = getattr(exc, 'os_error', exc)
        return getattr(underlying, 'errno', None) in {
            errno.ECONNRESET, errno.ECONNABORTED, errno.ETIMEDOUT, errno.EPIPE,
        }
    return False


async def _run_quote_fallback(operation, *args):
    """取消時也等既有唯讀 worker 收尾，避免留下背景取數。"""
    worker = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        try:
            await asyncio.shield(worker)
        except Exception:
            pass
        raise


def _fetch_quote_payload_with_requests(url, params, headers):
    """同步連線、解碼及關閉皆在線程內完成；只把狀態與 payload 帶回。"""
    response = requests.get(url, params=params, headers=headers, timeout=60, allow_redirects=True)
    try:
        return response.status_code, response.json() if response.status_code == 200 else None
    finally:
        response.close()


class AsyncTWSEFetcher:
    """台灣證券交易所（上市）資料擷取器 (Async)"""
    
    BASE_URL = "https://www.twse.com.tw"
    REQUEST_HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.data_source_log = []
        self.failure_reason = None
    
    async def fetch_daily_quotes(self, date: str) -> Optional[pd.DataFrame]:
        """
        擷取指定日期的上市股票日行情 (使用 RWD API 動態解析)
        """
        self.failure_reason = None
        try:
            # 排除週末 (簡易防呆)
            dt = datetime.strptime(date, '%Y%m%d')
            if dt.weekday() > 4:
                return None

            # TWSE RWD API
            url = f"{self.BASE_URL}/rwd/zh/afterTrading/MI_INDEX"
            params = {
                'date': date,
                'type': 'ALLBUT0999',  # 排除權證與特殊商品，減少資料量
                'response': 'json'
            }
            
            data = None
            last_error = None
            requests_fallback_reason = None
            retry_statuses = {301, 302, 303, 307, 308, 429, 503}
            for attempt in range(1, 5):
                stage = 'request'
                try:
                    async with self.session.get(url, params=params, headers=self.REQUEST_HEADERS, timeout=30, allow_redirects=True) as response:
                        if response.status == 200:
                            stage = 'body_read'
                            try:
                                data = await response.json()
                            except Exception as exc:
                                if _is_retryable_quote_transport_error(exc):
                                    raise
                                last_error = "non-json response"
                                requests_fallback_reason = None
                                if attempt == 4:
                                    break
                                await asyncio.sleep(0.8 * attempt)
                                continue
                            break
                        if response.status not in retry_statuses:
                            last_error = f"status {response.status}"
                            requests_fallback_reason = None
                            break
                        last_error = f"status {response.status}"
                        requests_fallback_reason = last_error if response.status == 307 else None
                        if attempt == 4:
                            break
                        await asyncio.sleep(0.8 * attempt)
                except Exception as exc:
                    if not _is_retryable_quote_transport_error(exc):
                        raise
                    reason = f"stage={stage} exception_type={type(exc).__name__}"
                    logger.warning("TWSE 暫時傳輸失敗 date=%s %s；沿用一次既有備援", date, reason)
                    self.failure_reason = f'category=transport {reason}'
                    # 不增加原重試迴圈；暫時傳輸失敗立即改走既有同日備援一次。
                    frame = await _run_quote_fallback(self._fetch_daily_quotes_with_requests, date, reason)
                    if frame is not None and not frame.empty:
                        self.failure_reason = None
                    return frame

            if data is None:
                if requests_fallback_reason:
                    return await _run_quote_fallback(self._fetch_daily_quotes_with_requests, date, requests_fallback_reason)
                self.failure_reason = f'category=response reason={last_error or "no data"}'
                logger.warning(f"TWSE 連線失敗 ({date}): {last_error or 'no data'}")
                return None

            df = self._parse_daily_quotes_payload(date, data)
            if df is not None and not df.empty:
                self._record_success(date, len(df), method='aiohttp')
                return df
            logger.warning(f"TWSE 回傳資料無有效行情表 ({date})")
            return None
            
        except Exception as e:
            self.failure_reason = f'category=request exception_type={type(e).__name__}'
            logger.error(f"擷取 TWSE {date} 失敗: {e}")
            return None

    def _fetch_daily_quotes_with_requests(self, date: str, reason: str) -> Optional[pd.DataFrame]:
        """沿用同一端點、同一解析器，處理 CDN 307 或暫時傳輸失敗。"""
        url = f"{self.BASE_URL}/rwd/zh/afterTrading/MI_INDEX"
        params = {
            'date': date,
            'type': 'ALLBUT0999',
            'response': 'json'
        }
        response = None
        try:
            response = requests.get(url, params=params, headers=self.REQUEST_HEADERS, timeout=30, allow_redirects=True)
            if response.status_code != 200:
                self.failure_reason = f'category=response http_status={response.status_code}'
                logger.warning(f"TWSE requests fallback 失敗 ({date}): Status {response.status_code}; async_reason={reason}")
                return None
            data = response.json()
            df = self._parse_daily_quotes_payload(date, data)
            if df is None or df.empty:
                logger.warning(f"TWSE requests fallback 無有效資料 ({date}); async_reason={reason}")
                return None
            logger.info(f"TWSE requests fallback 成功 ({date}): records={len(df)}; async_reason={reason}")
            self._record_success(date, len(df), method='requests_fallback')
            return df
        except Exception as exc:
            self.failure_reason = f'category=request exception_type={type(exc).__name__}'
            logger.warning(f"TWSE requests fallback 例外 ({date}): {exc}; async_reason={reason}")
            return None
        finally:
            if response is not None:
                response.close()

    def _parse_daily_quotes_payload(self, date: str, data: dict) -> Optional[pd.DataFrame]:
        if not isinstance(data, dict):
            self.failure_reason = 'category=payload exception_type=InvalidPayload'
            return None
        dt = datetime.strptime(date, '%Y%m%d')
        expected_dates = {date, dt.strftime('%Y/%m/%d'), dt.strftime('%Y-%m-%d'),
                          f'{dt.year - 1911}/{dt.month:02d}/{dt.day:02d}'}
        response_dates = [str(data['date']).strip()] if data.get('date') is not None else []
        for table in data.get('tables', []):
            if isinstance(table, dict) and '每日收盤行情' in str(table.get('title', '')) and table.get('date') is not None:
                response_dates.append(str(table['date']).strip())
        if any(value not in expected_dates for value in response_dates):
            self.failure_reason = 'category=payload_date exception_type=DateMismatch'
            logger.warning('TWSE 回應日期不符 date=%s response_dates=%s', date, response_dates)
            return None

        # 只有官方明示的無資料狀態可解除前次傳輸失敗；空物件或服務錯誤仍須失敗。
        status = str(data.get('stat', '')).strip().rstrip('!！。')
        if status == '很抱歉，沒有符合條件的資料':
            self.failure_reason = None
            logger.info('TWSE 官方回覆無符合資料 date=%s', date)
            return None
        if status != 'OK':
            self.failure_reason = 'category=payload exception_type=InvalidStatus'
            return None

        self.failure_reason = 'category=payload exception_type=InvalidQuoteTable'
        target_table = None
        if 'tables' in data:
            for table in data['tables']:
                title = table.get('title', '')
                if "每日收盤行情" in title:
                    target_table = table
                    break

        if not target_table:
            if 'data9' in data:
                fields = data.get('fields9', [])
                raw_data = data.get('data9', [])
                target_table = {'fields': fields, 'data': raw_data}
            else:
                return None

        fields = target_table.get('fields', [])
        raw_data = target_table.get('data', [])
        if not raw_data:
            return None

        df = pd.DataFrame(raw_data, columns=fields)
        col_map = {
            "證券代號": "stock_id",
            "證券名稱": "stock_name",
            "成交股數": "volume",
            "成交筆數": "transactions",
            "成交金額": "value",
            "開盤價": "open",
            "最高價": "high",
            "最低價": "low",
            "收盤價": "close"
        }
        df = df.rename(columns={c: col_map[c] for c in df.columns if c in col_map})

        required_cols = ['stock_id', 'stock_name', 'open', 'high', 'low', 'close', 'volume']
        missing_cols = [c for c in required_cols if c not in df.columns]
        if missing_cols:
            return None

        df['date'] = pd.to_datetime(date, format='%Y%m%d')
        numeric_cols = ['volume', 'transactions', 'value', 'open', 'high', 'low', 'close']
        for col in numeric_cols:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(',', '').replace('--', 'NaN')
                df[col] = pd.to_numeric(df[col], errors='coerce')
        df = df.dropna(subset=['close'])
        if not df.empty:
            self.failure_reason = None
        return df

    def _record_success(self, date: str, records: int, method: str) -> None:
        self.data_source_log.append({
            'date': date,
            'source': 'TWSE',
            'records': records,
            'status': 'success',
            'method': method,
        })


class AsyncTPEXFetcher:
    """櫃買中心（上櫃）資料擷取器 (Async)"""
    
    BASE_URL = "https://www.tpex.org.tw"
    
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.data_source_log = []
        self.failure_reason = None
    
    async def fetch_daily_quotes(self, date: str) -> Optional[pd.DataFrame]:
        self.failure_reason = None
        try:
            dt = datetime.strptime(date, '%Y%m%d')
            if dt.weekday() > 4:
                return None

            roc_date = f"{dt.year - 1911}/{dt.month:02d}/{dt.day:02d}"
            
            url = f"{self.BASE_URL}/web/stock/aftertrading/otc_quotes_no1430/stk_wn1430_result.php"
            params = {
                'l': 'zh-tw',
                'd': roc_date,
                'se': 'EW'
            }
            
            headers = {
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }

            for attempt in range(1, 4):
                stage = 'request'
                http_status = None
                try:
                    # 第三次仍占原有額度；只在前兩次傳輸失敗後切換 transport，解析與日期契約共用。
                    if attempt == 3:
                        stage = 'requests_body'
                        http_status, data = await _run_quote_fallback(
                            _fetch_quote_payload_with_requests, url, params, headers,
                        )
                        if http_status != 200:
                            self.failure_reason = f'category=response http_status={http_status}'
                            logger.warning('TPEX 備援拒收 date=%s http_status=%s attempt=3/3', date, http_status)
                            return None
                    else:
                        async with self.session.get(url, params=params, headers=headers, timeout=60) as response:
                            http_status = response.status
                            if http_status != 200:
                                self.failure_reason = f'category=response http_status={http_status}'
                                logger.warning(
                                    "TPEX 擷取失敗 date=%s stage=response_status http_status=%s attempt=%s/3 exception_type=HTTPStatus",
                                    date, http_status, attempt,
                                )
                                return None
                            stage = 'body_read'
                            data = await response.json()
                    break
                except Exception as exc:
                    if not _is_retryable_quote_transport_error(exc):
                        self.failure_reason = f'category={stage} exception_type={type(exc).__name__}'
                        logger.warning(
                            "TPEX 擷取失敗 date=%s stage=%s http_status=%s attempt=%s/3 exception_type=%s",
                            date, stage, http_status, attempt, type(exc).__name__,
                        )
                        return None
                    logger.warning(
                        "TPEX 擷取暫時失敗 date=%s stage=%s http_status=%s attempt=%s/3 exception_type=%s retry_exhausted=%s",
                        date, stage, http_status, attempt, type(exc).__name__, attempt == 3,
                    )
                    if attempt == 3:
                        self.failure_reason = f'category=transport stage={stage} exception_type={type(exc).__name__}'
                        return None
                    await asyncio.sleep(0.8 * 2 ** (attempt - 1))

            if not isinstance(data, dict):
                self.failure_reason = 'category=payload exception_type=InvalidPayload'
                logger.warning(
                    "TPEX 擷取失敗 date=%s stage=payload http_status=200 attempt=%s/3 exception_type=InvalidPayload",
                    date, attempt,
                )
                return None
            # 未知空表與解析後空表預設失敗；只有完整官方零筆數證據可解除。
            self.failure_reason = 'category=payload exception_type=InvalidQuoteTable'
            response_dates = []
            if data.get('date') is not None:
                response_dates.append(str(data['date']).strip())
            for table in data.get('tables', []):
                if isinstance(table, dict) and '每日收盤行情' in str(table.get('title', '')) and table.get('date') is not None:
                    response_dates.append(str(table['date']).strip())
            expected_dates = {roc_date, dt.strftime('%Y%m%d'), dt.strftime('%Y/%m/%d'), dt.strftime('%Y-%m-%d')}
            if any(value not in expected_dates for value in response_dates):
                self.failure_reason = 'category=payload_date exception_type=DateMismatch'
                logger.warning(
                    "TPEX 回應日期不符 date=%s response_dates=%s stage=payload_date http_status=200 attempt=%s/3 exception_type=DateMismatch",
                    date, response_dates, attempt,
                )
                return None
            quote_tables = [table for table in data.get('tables', [])
                            if isinstance(table, dict) and '每日收盤行情' in str(table.get('title', ''))]
            if len(quote_tables) == 1:
                table = quote_tables[0]
                if (data.get('stat') == 'ok'
                        and str(data.get('date', '')).strip() in expected_dates
                        and str(table.get('date', '')).strip() in expected_dates
                        and str(table.get('title', '')).strip() == '上櫃股票每日收盤行情(不含定價)'
                        and type(table.get('totalCount')) is int and table['totalCount'] == 0
                        and table.get('data') == []):
                    self.failure_reason = None
                    logger.info('TPEX 官方回覆無符合資料 date=%s', date)
                    return None
            df = self._extract_quote_table(data)
            if df is None or df.empty:
                if attempt > 1:
                    logger.warning("TPEX 重試後無有效行情 date=%s stage=quote_parse attempt=%s/3", date, attempt)
                return None
            
            df['stock_id'] = df['stock_id'].str.strip()
            df['stock_name'] = df['stock_name'].str.strip()
            df = df[df['stock_id'].str.match(r'^\d{4}$')]
            
            for col in ['open', 'high', 'low', 'close', 'volume', 'value']:
                df[col] = df[col].astype(str).str.replace(',', '').replace('---', 'NaN').replace('--', 'NaN')
                df[col] = pd.to_numeric(df[col], errors='coerce')
            
            df = df.dropna(subset=['close'])
            if df.empty:
                if attempt > 1:
                    logger.warning("TPEX 重試後無有效行情 date=%s stage=quote_filter attempt=%s/3", date, attempt)
                return None
            df['date'] = dt
            self.failure_reason = None
            
            self.data_source_log.append({
                'date': date,
                'source': 'TPEX',
                'records': len(df),
                'status': 'success',
                'method': 'requests_fallback' if attempt == 3 else 'aiohttp',
            })
            if attempt > 1:
                logger.info("TPEX 重試成功 date=%s attempt=%s/3 records=%s", date, attempt, len(df))
            
            return df
            
        except Exception as e:
            self.failure_reason = f'category=payload exception_type={type(e).__name__}'
            logger.error(f"擷取 TPEX {date} 失敗: {e}")
            return None

    def _extract_quote_table(self, data: dict) -> Optional[pd.DataFrame]:
        """解析 TPEx 新舊版日行情格式。"""
        if 'aaData' in data and data['aaData']:
            df = pd.DataFrame(data['aaData'])
            if df.shape[1] < 10:
                return None
            # 0: 代號, 1: 名稱, 2: 收盤, 4: 開盤, 5: 最高, 6: 最低, 7: 成交股數, 8: 成交金額
            df = df.iloc[:, [0, 1, 4, 5, 6, 2, 7, 8]]
            df.columns = ['stock_id', 'stock_name', 'open', 'high', 'low', 'close', 'volume', 'value']
            return df

        for table in data.get('tables', []):
            title = str(table.get('title', ''))
            fields = table.get('fields', [])
            rows = table.get('data', [])
            if "每日收盤行情" not in title or not fields or not rows:
                continue
            df = pd.DataFrame(rows, columns=[str(field).strip() for field in fields])
            col_map = {
                "代號": "stock_id",
                "名稱": "stock_name",
                "開盤": "open",
                "開盤 ": "open",
                "最高": "high",
                "最高 ": "high",
                "最低": "low",
                "收盤": "close",
                "收盤 ": "close",
                "成交股數": "volume",
                "成交股數  ": "volume",
                "成交金額(元)": "value",
                "成交金額(元) ": "value",
                "成交筆數": "transactions",
            }
            df = df.rename(columns={col: col_map[col] for col in df.columns if col in col_map})
            required = {'stock_id', 'stock_name', 'open', 'high', 'low', 'close', 'volume', 'value'}
            if required.issubset(df.columns):
                return df[['stock_id', 'stock_name', 'open', 'high', 'low', 'close', 'volume', 'value']]
        return None


class DataFetcherOrchestrator:
    """資料擷取協調器 (Async 版本)"""
    
    def __init__(self, data_dir: str = "data/raw"):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.all_source_logs = []
        self.reused_daily_close = None
        self.reused_dates = []
        self.fetched_dates = []
        
        # 建立限流器 (Semaphore) - TWSE RWD 在全量回補時對併發很敏感，先以單日序列化確保資料完整。
        self.semaphore = asyncio.Semaphore(1)
        self.day_delay_seconds = float(os.getenv("TOP10_FETCH_DAY_DELAY_SECONDS", "3.0"))

    async def _fetch_day_data(self, session: aiohttp.ClientSession, date: datetime) -> List[pd.DataFrame]:
        """單日資料抓取任務 (TWSE + TPEX 並行)"""
        date_str = date.strftime('%Y%m%d')
        async with self.semaphore:
            # 建立單日抓取器
            twse = AsyncTWSEFetcher(session)
            tpex = AsyncTPEXFetcher(session)
            
            # 並行抓取 TWSE 和 TPEX
            # 這裡我們為了禮貌，TWSE 和 TPEX 雖然是不同站，但為了穩定性，還是稍微錯開一點點或允許並行
            # 考慮到不同網域，可以並行
            results = await asyncio.gather(
                twse.fetch_daily_quotes(date_str),
                tpex.fetch_daily_quotes(date_str)
            )
            
            # 休市／無行情仍可為 None；明確擷取失敗不得悄悄變成單市場資料。
            for market, fetcher in (('TWSE', twse), ('TPEX', tpex)):
                if fetcher.failure_reason:
                    raise RuntimeError(f'QUOTE_ACQUISITION_FAILED market={market} date={date_str} {fetcher.failure_reason}')

            valid_dfs = []
            if results[0] is not None and not results[0].empty:
                results[0]['market'] = 'TWSE'
                valid_dfs.append(results[0])
                # 收集 log
                self.all_source_logs.extend(twse.data_source_log)
                
            if results[1] is not None and not results[1].empty:
                results[1]['market'] = 'TPEX'
                valid_dfs.append(results[1])
                # 收集 log
                self.all_source_logs.extend(tpex.data_source_log)

            if self.day_delay_seconds > 0:
                await asyncio.sleep(self.day_delay_seconds)
            
            return valid_dfs

    async def _run_async_fetch(self, start_date: str, end_date: str) -> pd.DataFrame:
        """非同步主迴圈"""
        date_range = pd.date_range(start=start_date, end=end_date, freq='B')
        requested = {date.strftime('%Y-%m-%d') for date in date_range}
        reused = set(self.reused_dates) & requested
        reused.discard(pd.Timestamp(end_date).strftime('%Y-%m-%d'))
        date_range = [date for date in date_range if date.strftime('%Y-%m-%d') not in reused]
        self.fetched_dates = [date.strftime('%Y-%m-%d') for date in date_range]
        logger.info(f"計畫擷取: {start_date} ~ {end_date} ({len(date_range)} 天) - Async Mode")
        
        connector = aiohttp.TCPConnector(limit=5) # 限制全域連線數
        async with aiohttp.ClientSession(connector=connector) as session:
            tasks = [asyncio.create_task(self._fetch_day_data(session, date)) for date in date_range]
            all_results = []
            try:
                for future in tqdm.as_completed(tasks, desc="非同步資料回補中"):
                    day_dfs = await future
                    all_results.extend(day_dfs)
            finally:
                # 首個失敗與外部取消均收回所有日期；不依賴呼叫端 event loop 幫忙清理。
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        if self.reused_daily_close is not None:
            fresh = pd.concat(all_results, ignore_index=True) if all_results else pd.DataFrame()
            if fresh.empty or not {'date', 'market'}.issubset(fresh.columns):
                raise RuntimeError(f'QUOTE_END_DATE_INCOMPLETE date={end_date}')
            observed_dates = pd.to_datetime(fresh['date'], errors='coerce')
            end_markets = set(fresh.loc[observed_dates == pd.Timestamp(end_date), 'market'])
            if not {'TWSE', 'TPEX'}.issubset(end_markets):
                raise RuntimeError(f'QUOTE_END_DATE_INCOMPLETE date={end_date}')

        if self.reused_daily_close is not None and not self.reused_daily_close.empty:
            cached = self.reused_daily_close[pd.to_datetime(self.reused_daily_close['date']).dt.strftime('%Y-%m-%d').isin(reused)]
            if not cached.empty:
                all_results.append(cached)
        if not all_results:
            logger.error("未擷取到任何有效資料。")
            return pd.DataFrame()
            
        return pd.concat(all_results, ignore_index=True)

    def fetch_historical_data(self, start_date: str, end_date: str, delay: float = 3.0) -> pd.DataFrame:
        """
        同步接口 (與舊版相容)，內部呼叫 async 邏輯
        """
        try:
            # 嘗試使用現有的 loop，如果沒有則建立新的
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            
            if loop and loop.is_running():
                # 如果已經在 async 環境中 (例如被 async function 呼叫)
                # 這裡可能需要 nest_asyncio，但為了簡單，假設這是 top-level call
                logger.warning("Detected running event loop, careful with blocking calls.")
                # 若確實需要，應使用 await self._run_async_fetch(...) 
                # 但為了維持介面相容性 (return DataFrame)，這裡可能比較尷尬
                # 暫時假設都在 main script 最外層執行
                return asyncio.run(self._run_async_fetch(start_date, end_date))
            else:
                return asyncio.run(self._run_async_fetch(start_date, end_date))
                
        except Exception as e:
            logger.error(f"Async fetch failed: {e}")
            # 保留市場、日期與失敗分類，避免下游只看到空表缺欄位。
            raise
            
        finally:
            # Save logs or cleanup (optional)
            pass

    # --- 為了相容性保留的方法 ---
    def fetch_suspended_stocks_list(self) -> List[str]:
        return []

    def fetch_revenue_batch(self, start_date: str, end_date: str, save_to_disk: bool = True) -> pd.DataFrame:
        return pd.DataFrame()

    def get_data_quality_report(self) -> pd.DataFrame:
        return pd.DataFrame(self.all_source_logs)
