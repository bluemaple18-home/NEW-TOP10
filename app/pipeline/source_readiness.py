"""當日法人尚未發布時，在既有受監控的 ETL 內有界等待。"""
from datetime import datetime, timedelta
import hashlib
import json
import logging
import time
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from app.finmind_integrator import (
    FINMIND_TOP_N, FinMindIntegrator, FinMindQuotaError, InstitutionalDataError,
    preflight_finmind_quota,
)

TAIPEI = ZoneInfo("Asia/Taipei")
ENDPOINT = "https://api.finmindtrade.com/api/v4/data"
logger = logging.getLogger(__name__)


def _now():
    return datetime.now(TAIPEI)


def _wait_until(target, deadline, *, now, sleep):
    if target > deadline:
        raise InstitutionalDataError("法人來源恢復超出當日等待期限")
    logger.info("法人來源等待，自動續查時間=%s", target.isoformat())
    while True:
        remaining = (target - now()).total_seconds()
        if remaining <= 0:
            break
        sleep(min(30, remaining))
    if now() > deadline:
        raise InstitutionalDataError("法人來源恢復已超出當日等待期限")


def _probe(stock_id, day, token, *, get):
    response = get(
        ENDPOINT,
        params={"dataset": "TaiwanStockInstitutionalInvestorsBuySell",
                "data_id": stock_id, "start_date": day, "end_date": day},
        headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("status") != 200 or not isinstance(payload.get("data"), list):
        raise InstitutionalDataError("法人發布預檢回應契約無效")
    rows = payload["data"]
    if not rows:
        return {"stock_id": stock_id, "ready": False}
    frame = pd.DataFrame(rows)
    if not {"date", "stock_id"}.issubset(frame.columns):
        raise InstitutionalDataError("法人發布預檢缺日期或股票身分")
    if (not frame["date"].eq(day).all() or not frame["stock_id"].astype(str).eq(stock_id).all()):
        raise InstitutionalDataError("法人發布預檢日期或股票身分不符")
    normalized = FinMindIntegrator(offline=True)._normalize_institutional(frame)
    return {"stock_id": stock_id, "ready": len(normalized) == 1,
            "raw_sha256": hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}


def _temporary_quota_failure(exc):
    """保留 TLS／身分與格式錯誤；只重試已分類的暫時傳輸。"""
    if exc.reason_code != "FINMIND_QUOTA_PRECHECK_UNAVAILABLE":
        return False
    cause = exc.__cause__
    return (not isinstance(cause, requests.exceptions.SSLError)
            and (isinstance(cause, (requests.Timeout, requests.ConnectionError))
                 or exc.quota.get("http_status") in {429, 500, 502, 503, 504}))


def wait_for_institutional_publication(frame, end_date, receipt, token, *,
                                     now=_now, sleep=time.sleep, get=requests.get,
                                     quota_check=preflight_finmind_quota):
    """先探測雙市場當日法人；樣本就緒後仍須通過原全股票／全窗口驗證。"""
    day = pd.Timestamp(end_date).date()
    current = now()
    if day > current.date():
        raise InstitutionalDataError("法人發布預檢不得使用未來交易日")
    if day < current.date():
        receipt.update(status="historical_no_publication_wait")
        return
    if current.hour < 13 or (current.hour == 13 and current.minute < 30):
        raise InstitutionalDataError("尚未收盤，不以盤中資料作當日發布預檢")
    deadline = current.replace(hour=21, minute=30, second=0, microsecond=0)
    publication = current.replace(hour=20, minute=5, second=0, microsecond=0)
    latest = frame[pd.to_datetime(frame["date"]).dt.date.eq(day)]
    scores = frame.groupby("stock_id")["volume"].mean() * frame.groupby("stock_id")["close"].mean()
    # 探測來源發布狀態不限制在 top 200；主擷取股票池仍由原 integrator 決定。
    candidates = latest.copy()
    candidates["_liquidity"] = candidates["stock_id"].map(scores)
    probes = candidates.sort_values("_liquidity", ascending=False).drop_duplicates("market")
    if set(probes["market"]) != {"TWSE", "TPEX"}:
        raise InstitutionalDataError("法人發布預檢缺當日上市／上櫃行情")
    ids = probes["stock_id"].astype(str).tolist()
    receipt.update(status="checking", trade_date=day.isoformat(), attempts=[],
                   publication_reference="https://finmind.github.io/tutor/TaiwanMarket/Chip/",
                   deadline=deadline.isoformat())
    publication_checks = transport_failures = quota_waits = 0
    # 三類各有界；斷線恢復不會吃掉首次未公布後的晚間檢查。
    for _ in range(7):
        if now() > deadline:
            raise InstitutionalDataError("法人來源恢復已超出當日等待期限")
        try:
            # 每輪重新量額度，保留原 400 次擷取、SDK 成本及本輪兩次探測。
            quota = quota_check(token, FINMIND_TOP_N * 2 + len(ids))
        except FinMindQuotaError as exc:
            if _temporary_quota_failure(exc):
                transport_failures += 1
                if transport_failures >= 3:
                    raise
                receipt["attempts"].append({"at": now().isoformat(), "reason": "quota_transport"})
                _wait_until(now() + timedelta(seconds=60), deadline, now=now, sleep=sleep)
                continue
            if exc.reason_code != "FINMIND_QUOTA_INSUFFICIENT":
                raise
            quota_waits += 1
            if quota_waits >= 3:
                raise
            try:
                target = datetime.fromisoformat(exc.quota["next_available_time"])
                target = target.replace(tzinfo=TAIPEI) if target.tzinfo is None else target.astimezone(TAIPEI)
            except (KeyError, TypeError, ValueError) as invalid:
                raise InstitutionalDataError("額度恢復時間無法驗證") from invalid
            if target <= now():
                raise InstitutionalDataError("額度恢復時間已過但額度仍不足")
            receipt["attempts"].append({"at": now().isoformat(), "reason": exc.reason_code})
            _wait_until(target + timedelta(seconds=5), deadline, now=now, sleep=sleep)
            continue
        try:
            result = [_probe(sid, day.isoformat(), token, get=get) for sid in ids]
            publication_checks += 1
            ready = all(row["ready"] for row in result)
            receipt["attempts"].append({"at": now().isoformat(), "probes": result})
            if ready:
                receipt["status"] = "ready_for_full_validation"
                return quota
            if publication_checks >= 3:
                break
            target = max(publication, now() + timedelta(minutes=5))
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError):
            transport_failures += 1
            receipt["attempts"].append({"at": now().isoformat(), "reason": "transport"})
            target = now() + timedelta(seconds=60)
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code not in {429, 500, 502, 503, 504}:
                raise
            transport_failures += 1
            receipt["attempts"].append({"at": now().isoformat(), "reason": "temporary_http"})
            target = now() + timedelta(seconds=60)
        if transport_failures >= 3:
            break
        receipt["status"] = "waiting"
        _wait_until(target, deadline, now=now, sleep=sleep)
    receipt["status"] = "unavailable"
    raise InstitutionalDataError("法人來源三輪預檢未齊；保留缺口並停止發布")
