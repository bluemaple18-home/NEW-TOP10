"""T86 取得失敗的分類與既有完整性契約。"""

import json

import pytest
import requests

from app.tskg.twse_t86 import (
    ENDPOINT, T86AcquisitionError, T86SnapshotContractError, fetch_t86_snapshot,
    recover_t86_snapshot, write_t86_snapshot,
)
from tests.test_tskg_twse_t86 import payload


def sample():
    return fetch_t86_snapshot('2026-07-17', http_get=lambda *a, **kw: Response(),
                              retrieved_at='2026-07-20T10:00:00Z')


def test_historical_snapshot_is_reused_without_network(tmp_path):
    snapshot = sample()
    write_t86_snapshot(snapshot, tmp_path / 'twse_t86_2026-07-17.json')
    def forbidden(*a):
        raise AssertionError('不得重新抓取已驗歷史檔')
    assert recover_t86_snapshot('2026-07-17', tmp_path, fetch=forbidden, today='2026-12-01') == snapshot


def test_transient_recovers_and_only_validated_snapshot_is_saved(tmp_path):
    calls = []
    sleeps = []
    def fetch(day):
        calls.append(day)
        if len(calls) == 1:
            raise T86AcquisitionError(day, 'timeout')
        return sample()
    result = recover_t86_snapshot('2026-07-17', tmp_path, fetch=fetch, sleep=sleeps.append, today='2026-12-01')
    assert calls == ['2026-07-17'] * 2 and sleeps == [1]
    assert json.loads((tmp_path / 'twse_t86_2026-07-17.json').read_text()) == result


@pytest.mark.parametrize('category', ['timeout', 'connection', 'http_429', 'http_5xx', 'tls', 'http_other', 'invalid_json'])
def test_failed_acquisition_has_bounded_attempts_and_no_cache(tmp_path, category):
    calls = []
    def fetch(day):
        calls.append(day)
        raise T86AcquisitionError(day, category)
    with pytest.raises(T86AcquisitionError):
        recover_t86_snapshot('2026-07-17', tmp_path, fetch=fetch, sleep=lambda _: None, today='2026-12-01')
    assert len(calls) == (2 if category in {'timeout', 'connection', 'http_429', 'http_5xx'} else 1)
    assert not list(tmp_path.iterdir())


def test_current_date_never_reuses_or_overwrites_cache(tmp_path):
    path = tmp_path / 'twse_t86_2026-07-17.json'
    path.write_text('current-day old file')
    calls = []
    result = recover_t86_snapshot('2026-07-17', tmp_path, fetch=lambda d: calls.append(d) or sample(), today='2026-07-17')
    assert calls == ['2026-07-17'] and result == sample()
    assert path.read_text() == 'current-day old file'


@pytest.mark.parametrize('mutation', ['hash', 'date', 'symlink'])
def test_bad_history_is_rejected_without_network(tmp_path, mutation):
    path = tmp_path / 'twse_t86_2026-07-17.json'
    data = sample()
    if mutation == 'hash':
        data['records'][0]['foreign_ex_dealer_net_shares'] += 1
    elif mutation == 'date':
        path = tmp_path / 'twse_t86_2026-07-16.json'
    path.write_text(json.dumps(data))
    if mutation == 'symlink':
        path.rename(tmp_path / 'other.json')
        path.symlink_to(tmp_path / 'other.json')
    def forbidden(*a):
        raise AssertionError('壞資料不可連網掩蓋')
    with pytest.raises(T86SnapshotContractError):
        recover_t86_snapshot('2026-07-16' if mutation == 'date' else '2026-07-17',
                             tmp_path, fetch=forbidden, today='2026-12-01')


def test_complete_invalid_response_does_not_retry_or_cache(tmp_path):
    calls = []
    def fetch(day):
        calls.append(day)
        raise T86SnapshotContractError('單位不符')
    with pytest.raises(T86SnapshotContractError):
        recover_t86_snapshot('2026-07-17', tmp_path, fetch=fetch, today='2026-12-01')
    assert len(calls) == 1 and not list(tmp_path.iterdir())


class Response:
    def __init__(self, data=None, status=200):
        self.data = payload() if data is None else data
        self.status_code = status

    def raise_for_status(self):
        if self.status_code != 200:
            raise requests.HTTPError('secret should not leak', response=self)

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def test_primary_success_preserves_endpoint_and_timeout():
    calls = []
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()
    result = fetch_t86_snapshot('2026-07-17', http_get=get, retrieved_at='2026-07-20T10:00:00Z')
    assert len(calls) == 1
    assert calls[0][0] == ENDPOINT and calls[0][1]['timeout'] == 20
    assert result['source']['endpoint'] == ENDPOINT
    assert result['integrity']['row_count'] == 2


@pytest.mark.parametrize('failure,category', [
    (requests.Timeout('secret'), 'timeout'),
    (requests.ConnectionError('secret'), 'connection'),
    (Response(status=429), 'http_429'),
    (Response(status=503), 'http_5xx'),
    (Response(status=403), 'http_other'),
    (Response(data=json.JSONDecodeError('secret', '{', 1)), 'invalid_json'),
])
def test_primary_failure_is_bounded_and_sanitized(failure, category):
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        if isinstance(failure, Exception):
            raise failure
        return failure
    with pytest.raises(T86AcquisitionError) as exc:
        fetch_t86_snapshot('2026-07-17', http_get=get)
    assert calls == [ENDPOINT]
    assert f'date=2026-07-17 category={category}' in str(exc.value)
    assert 'secret' not in str(exc.value)


@pytest.mark.parametrize('mutation', [
    lambda p: p.update(date='20260716'),
    lambda p: p.update(hints='單位：元'),
    lambda p: p.update(fields=p['fields'][:-1]),
    lambda p: p['data'][0].__setitem__(4, '999'),
])
def test_complete_invalid_data_fails_without_retry(mutation):
    data = payload()
    mutation(data)
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return Response(data=data)
    with pytest.raises(T86SnapshotContractError):
        fetch_t86_snapshot('2026-07-17', http_get=get)
    assert calls == [ENDPOINT]
