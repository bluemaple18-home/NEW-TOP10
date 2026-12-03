"""原恢復入口的隔離交易、保留式退役與失敗補償驗收。"""
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace, FunctionType

import pytest

PROJECT = Path(__file__).parents[1]
CONTROL = PROJECT / '.work/fog-meter-recovery-20261126/apply_and_retire.py'


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tmp_path(tmp_path_factory, request):
    """不建立 pytest current symlink；不放寬原 lifecycle 上限。"""
    return tmp_path_factory.mktemp('recover-' + hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:20], numbered=False)


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    c = load(CONTROL, 'recovery_' + tmp_path.name.replace('-', '_'))
    assert c.B is None and c.old is None
    roots = {role: tmp_path / role for role in ('main', 'runtime', 'daily')}
    k = tmp_path / 'request'
    k.mkdir()
    monkeypatch.setattr(c, 'ROOTS', roots)
    monkeypatch.setattr(c, 'R', roots['runtime'])
    monkeypatch.setattr(c, 'REQUEST_DIR', k)
    monkeypatch.setattr(c, 'CORE', tmp_path / 'core/runtime_cache_capacity_gate.py')
    monkeypatch.setattr(c, 'INSTALLED', tmp_path / 'installed')
    monkeypatch.setattr(c, 'GUARD', c.R / 'logs/storage_safety/fog-research-worker.lock')
    monkeypatch.setattr(c, 'MARKER', c.R / 'logs/storage_safety/restart_denied/fog-research-worker.json')
    monkeypatch.setattr(c, 'DEPENDENCY_SHA256', {})

    def put(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode())

    def document(path, value):
        put(path, json.dumps(value, sort_keys=True).encode())

    files = []
    for role, root in roots.items():
        source = root / 'app/storage_safety.py'
        put(source, role + '-before')
        preimage = k / 'preimages' / role / 'app/storage_safety.py'
        put(preimage, source.read_bytes())
        put(k / 'candidate' / role / 'app/storage_safety.py', role + '-after')
        files.append(dict(role=role, path=str(source), relative='app/storage_safety.py', before=c.sha(source), preimage=str(preimage)))
    primitive_path = Path('/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/review-a/evidence/marker-primitives-a-20261119-01/validation_evidence/marker_primitives.py')
    primitive = load(primitive_path, 'primitive_' + tmp_path.name.replace('-', '_'))
    events = []
    state = {'stopped': False, 'capacity': 'PASS', 'pg_calls': 0}

    @contextmanager
    def guard_lock():
        fd = os.open(c.GUARD, os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield fd
        finally:
            os.close(fd)

    def durable(path, raw):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, raw)
            os.fsync(fd)
        finally:
            os.close(fd)

    def lc(action, *args):
        events.append(action)
        if action in ('disable', 'bootout'):
            state['stopped'] = True
        if action == 'print-disabled':
            text = '"com.new-top10.fog-research-worker" => ' + ('disabled' if state['stopped'] else 'enabled')
            return SimpleNamespace(returncode=0, stdout=text, stderr='')
        return SimpleNamespace(returncode=113 if state['stopped'] else 0,
                               stdout=str(c.R / 'scripts/run_with_storage_guard.sh'), stderr='')

    old = SimpleNamespace(guard_lock=guard_lock, durable=durable,
                          save=lambda path, value: durable(path, (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()),
                          lc=lc, TARGET='gui/501/com.new-top10.fog-research-worker', CONTROL={}, RUNTIME_GUARD=None)
    u = SimpleNamespace(old=old, primitive=primitive, BASE={'source_pins': {}, 'other_installed_plists': {}},
                        native_capacity=lambda: {'decision': state['capacity']})
    actual_load = c.load
    monkeypatch.setattr(c, 'load', lambda name, path: u if name == '_retained_unthrottle_control' else actual_load(name, path))
    native_pg = c.fresh_process_group
    monkeypatch.setattr(c, 'fresh_process_group', lambda root: state.__setitem__('pg_calls', state['pg_calls'] + 1))
    c.u = u
    for dep in c.required_dependencies():
        path = Path(dep)
        if not path.exists():
            put(path, 'dependency')
    policies = []
    for root in roots.values():
        path = root / 'docs/operations/top10-storage-policy.json'
        put(path, '{}')
        policies.append(dict(path=str(path), sha256=c.sha(path)))
    plists = []
    for path in [roots[role] / 'scripts/com.new-top10.fog-research-worker.plist' for role in ('main', 'runtime')] + [c.INSTALLED / 'com.new-top10.fog-research-worker.plist']:
        put(path, 'fixed-plist')
        plists.append(dict(path=str(path), before=c.sha(path)))
    put(c.GUARD, '')
    locks = []
    for name, layout in c.LOCK_LAYOUT.items():
        path = c.R / 'logs' / name
        path.mkdir()
        values = {'pid': '99999999\n', 'start_token': '1.000001\n', 'owner': 'fog_worker\n'}
        leaves = {}
        for leaf in layout:
            put(path / leaf, values[leaf])
            leaves[leaf] = {**c.identity((path / leaf).stat()), 'content': values[leaf]}
        locks.append(dict(path=str(path), **c.identity(path.stat(), True), files=leaves))
    root = dict(job='fog-research-worker', status='STOPPED', child_spawned=True, child_pid=99999999,
                invocation_id='fixture-1', reasons=['METER_PATHS_PROBE_DEADLINE_EXCEEDED'],
                restart_denied_reason=['METER_PATHS_PROBE_DEADLINE_EXCEEDED'],
                internal_error={'type': 'StorageObservationError'}, final_process_group_quiescent=True,
                samples=[{'phase': 'live', 'rss_bytes': 1024, 'swap_bytes': 0}],
                summary={'unknown_changed_paths': [], 'registered_unmetered_changed_paths': []},
                process_group_identity={'leader_pid': 99999999, 'group_id': 99999999, 'session_id': 99999999, 'leader_start_token': 'libproc:1.000001'})
    archive = c.R / 'logs/storage_safety/receipts/fog-research-worker/fixture-1.json'
    document(archive, root)
    marker = dict(job=root['job'], reasons=root['reasons'], root_receipt=root,
                  root_receipt_path=str(archive.relative_to(c.R)), root_receipt_sha256=c.sha(archive), root_invocation_id=root['invocation_id'])
    document(c.MARKER, marker)
    baseline = dict(schema='fog-meter-recovery.v1', files=files, plists=plists,
                    core=str(c.CORE), core_sha256=c.sha(c.CORE),
                    denial=dict(path=str(c.MARKER), sha256=c.sha(c.MARKER), **c.identity(c.MARKER.stat())),
                    guard_lock=dict(path=str(c.GUARD), **c.identity(c.GUARD.stat())),
                    root_receipt=dict(path=str(archive), sha256=c.sha(archive)), policies=policies,
                    dependencies={p: c.sha(p) for p in c.required_dependencies()}, worker_locks=locks)
    document(k / 'baseline.json', baseline)
    baseline_sha = c.sha(k / 'baseline.json')
    frozen = dict(schema='fog-meter-freeze.v1', files={str(k / 'candidate' / role / 'app/storage_safety.py'): c.sha(k / 'candidate' / role / 'app/storage_safety.py') for role in roots}, control_sha256=c.sha(CONTROL), baseline_sha256=baseline_sha)
    document(k / 'candidate-freeze.json', frozen)
    verdict = dict(schema='fog-meter-verdicts.v1', a='GO', b='GO', cc='GO', reviewer_a='fixture-A', reviewer_b='fixture-B', candidate_files=frozen['files'],
                   control_sha256=frozen['control_sha256'], baseline_sha256=baseline_sha, freeze_sha256=c.sha(k / 'candidate-freeze.json'))
    cc = {'decision': 'GO', **{key: verdict[key] for key in ('candidate_files', 'control_sha256', 'baseline_sha256', 'freeze_sha256')}}
    document(k / 'cc.json', cc)
    verdict['cc_evidence'] = dict(path=str(k / 'cc.json'), sha256=c.sha(k / 'cc.json'))
    document(k / 'final-verdicts.json', verdict)
    c.configure_request(k, baseline_sha)
    return SimpleNamespace(c=c, k=k, baseline=baseline, document=document, state=state, events=events,
                           native_pg=native_pg, marker_raw=c.MARKER.read_bytes(), before={row['path']: Path(row['path']).read_bytes() for row in files})


def test_original_entry_quarantines_without_deleting(recovery):
    x, c = recovery, recovery.c
    c.apply_main()
    assert not c.MARKER.exists() and c.retired.read_bytes() == x.marker_raw
    assert (x.k / 'apply-success.json').exists() and x.state['pg_calls'] >= 2
    for row in x.baseline['files']:
        assert Path(row['path']).read_text() == row['role'] + '-after'
    for row in x.baseline['worker_locks']:
        assert not Path(row['path']).exists()
        retained = list(Path(row['path']).parent.glob(Path(row['path']).name + '.retired.*'))
        assert len(retained) == 1
        assert retained[0].stat().st_ino == row['inode']
    with pytest.raises(RuntimeError):
        c.apply_main()


@pytest.mark.parametrize('point', ['source_stage_created', 'source_applied:main', 'source_applied:runtime', 'source_applied:daily',
    'worker_renamed:fog_research_worker.lock', 'worker_retired:research_queue_owner.lock',
    'marker_retired', 'success_receipt_saved', 'final_fsync', 'marker_directory_closed', 'guard_closed'])
def test_original_entry_rolls_back_each_side_effect(recovery, monkeypatch, point):
    x, c = recovery, recovery.c
    fired = []
    def fail(stage):
        if stage == point and not fired:
            fired.append(stage)
            raise RuntimeError('fixture fault')
    monkeypatch.setattr(c, 'fault_hook', fail)
    with pytest.raises(RuntimeError):
        c.apply_main()
    assert fired and c.MARKER.read_bytes() == x.marker_raw
    assert not c.retired.exists()
    assert not (x.k / 'apply-success.json').exists()
    for path, before in x.before.items():
        assert Path(path).read_bytes() == before
    for row in x.baseline['worker_locks']:
        c.verify_worker_lock(row)
    assert not x.state['stopped']


@pytest.mark.parametrize('problem', ['cc', 'reviewer', 'candidate', 'marker', 'zero-live', 'capacity', 'source', 'worker-leaf'])
def test_original_entry_denies_before_retirement(recovery, problem):
    x, c = recovery, recovery.c
    if problem in {'cc', 'reviewer'}:
        p = x.k / 'final-verdicts.json'; value = json.loads(p.read_text())
        value['cc' if problem == 'cc' else 'reviewer_b'] = 'PENDING' if problem == 'cc' else value['reviewer_a']
        x.document(p, value)
    elif problem == 'candidate':
        (x.k / 'candidate/runtime/app/storage_safety.py').write_text('drift')
    elif problem == 'marker':
        c.MARKER.write_text('{}')
    elif problem == 'zero-live':
        raw = json.loads(x.marker_raw); raw['root_receipt']['samples'] = []
        # 獨立驗證零 live 的純原因，保留 archive/hash 一致性。
        archive = Path(x.baseline['root_receipt']['path']); x.document(archive, raw['root_receipt'])
        raw['root_receipt_sha256'] = c.sha(archive); x.document(c.MARKER, raw)
        c.B['root_receipt']['sha256'] = c.sha(archive); c.B['denial']['sha256'] = c.sha(c.MARKER)
        with pytest.raises(RuntimeError, match='零有效 live'):
            c.validate_marker(c.MARKER.read_bytes())
        return
    elif problem == 'capacity':
        x.state['capacity'] = 'NO_GO'
    elif problem == 'source':
        Path(x.baseline['files'][0]['path']).write_text('third-version')
    else:
        Path(x.baseline['worker_locks'][0]['path'], 'pid').write_text('1\n')
    before_marker = c.MARKER.read_bytes()
    with pytest.raises((RuntimeError, KeyError)):
        c.apply_main()
    assert c.MARKER.read_bytes() == before_marker and not c.retired.exists()
    assert not (x.k / 'apply-success.json').exists()


def test_signal_after_partial_apply_restores(recovery, monkeypatch):
    c = recovery.c
    def interrupt(point):
        if point == 'source_applied:runtime':
            signal.raise_signal(signal.SIGTERM)
    monkeypatch.setattr(c, 'fault_hook', interrupt)
    with pytest.raises(RuntimeError, match='signal'):
        c.apply_main()
    assert c.MARKER.read_bytes() == recovery.marker_raw
    assert all(Path(path).read_bytes() == raw for path, raw in recovery.before.items())


def test_fresh_native_gate_refuses_actual_live_owner(recovery, monkeypatch):
    x, c = recovery, recovery.c
    root = json.loads(x.marker_raw)['root_receipt']
    pid = os.getpid()
    root['child_pid'] = pid
    root['process_group_identity'] = dict(leader_pid=pid, group_id=pid, session_id=pid, leader_start_token='libproc:1.000001')
    monkeypatch.setattr(c, 'worker_token', lambda: (pid, '1.000001'))
    with pytest.raises(RuntimeError, match='仍活著'):
        x.native_pg(root)
    assert c.MARKER.read_bytes() == x.marker_raw


def test_exclusive_source_stage_preserves_foreign_file(recovery, monkeypatch):
    c = recovery.c
    monkeypatch.setattr(c.uuid, 'uuid4', lambda: SimpleNamespace(hex='0' * 32))
    source = Path(recovery.baseline['files'][0]['path'])
    stage = source.with_name('.' + source.name + '.timeout-skip-stage-' + '0' * 32)
    stage.write_bytes(b'foreign')
    with pytest.raises(FileExistsError):
        c.replace_bytes(source, b'new', c.sha(source))
    assert stage.read_bytes() == b'foreign'
    assert source.read_bytes() == recovery.before[str(source)]


def test_rollback_preserves_third_source_and_stops_only_fog(recovery, monkeypatch):
    x, c = recovery, recovery.c
    foreign = Path(x.baseline['files'][0]['path'])
    def fail(point):
        if point == 'source_applied:runtime':
            foreign.write_bytes(b'third-version')
            raise RuntimeError('fixture competing source')
    monkeypatch.setattr(c, 'fault_hook', fail)
    with pytest.raises(RuntimeError):
        c.apply_main()
    assert foreign.read_bytes() == b'third-version'
    assert c.MARKER.read_bytes() == x.marker_raw
    assert x.state['stopped']
    assert 'disable' in x.events and 'bootout' in x.events
    failure = json.loads((x.k / 'apply-failure.json').read_text())
    assert failure['status'] == 'NO_GO' and failure['rollback_errors']


def test_rollback_preserves_new_marker_and_quarantined_original(recovery, monkeypatch):
    x, c = recovery, recovery.c
    def fail(point):
        if point == 'marker_retired':
            c.MARKER.write_bytes(b'new-marker')
            raise RuntimeError('fixture competing marker')
    monkeypatch.setattr(c, 'fault_hook', fail)
    with pytest.raises(RuntimeError):
        c.apply_main()
    assert c.MARKER.read_bytes() == b'new-marker'
    assert c.retired.read_bytes() == x.marker_raw
    assert x.state['stopped']


def test_guard_reacquire_failure_keeps_evidence_and_stops(recovery, monkeypatch):
    x, c = recovery, recovery.c
    original_lock = c.old.guard_lock
    entered = []
    @contextmanager
    def lock():
        if entered:
            raise BlockingIOError('fixture another guard owns lock')
        entered.append(True)
        with original_lock() as fd:
            yield fd
    monkeypatch.setattr(c.old, 'guard_lock', lock)
    def fail(point):
        if point == 'guard_closed':
            raise RuntimeError('fixture after guard close')
    monkeypatch.setattr(c, 'fault_hook', fail)
    with pytest.raises(RuntimeError):
        c.apply_main()
    assert x.state['stopped'] and c.retired.read_bytes() == x.marker_raw
    failure = json.loads((x.k / 'apply-failure.json').read_text())
    assert failure['status'] == 'NO_GO' and any('guard-restore' in item for item in failure['rollback_errors'])
    # 無法重新取鎖時不冒稱完整回復；先前 success 檔不可單獨當作接受證據。
    assert (x.k / 'apply-success.json').exists()


def test_unchanged_source_preserves_inode(recovery):
    c = recovery.c
    path = Path(recovery.baseline['files'][0]['path'])
    identity = path.stat().st_ino
    assert c.replace_bytes(path, path.read_bytes(), c.sha(path)) is False
    assert path.stat().st_ino == identity


@pytest.mark.parametrize('role', ['runtime', 'daily'])
@pytest.mark.parametrize('phase', ['live', 'final', 'zero-live'])
def test_both_frozen_runtime_variants_keep_meter_contract(tmp_path, monkeypatch, role, phase):
    package = Path('/Volumes/VibeCode/Development/TOP10-Checks/FOG-LIVE-REPAIR-20261119/post-reboot/timeout-recovery-20261123/meter-recovery-20261126')
    variant = load(package / 'candidate' / role / 'app/storage_safety.py', 'variant_' + role)
    template = load(PROJECT / 'tests/test_fog_storage_observation_recovery.py', 'meter_template_' + role)
    if not hasattr(variant, '_BOOT_VOLUME_PATH'):
        # 舊 FOG 無此欄位；僅供共用 sampler 建構固定 fixture，guard 邏輯不變。
        monkeypatch.setattr(variant, '_BOOT_VOLUME_PATH', template.storage_safety._BOOT_VOLUME_PATH, raising=False)
        # 舊 FOG 的 ps 不可在 Seatbelt 內執行；重用現行原生 libproc 接縫，
        # 仍實際查 PID/start token/PGID/session，沒有把 quiescent mock 成 true。
        monkeypatch.setattr(variant, '_process_start_token', template.storage_safety._process_start_token)
        monkeypatch.setattr(variant, '_verified_process_group_members', template.storage_safety._verified_process_group_members)
    fn = template.test_fog_meter_timeout_retries_only_after_verified_cleanup
    values = {**fn.__globals__, 'storage_safety': variant, 'StorageObservationError': variant.StorageObservationError,
              'run_guarded_job': variant.run_guarded_job}
    evidence = Path(os.environ['TMP_ARTIFACT_ROOT']) / 'evidence' if os.environ.get('TMP_ARTIFACT_ROOT') else None
    original = evidence / f'meter-{phase}-none.json' if evidence else None
    if original and original.exists():
        original.rename(evidence / f'meter-main-{phase}-none.json')
    try:
        FunctionType(fn.__code__, values)(tmp_path, monkeypatch, phase, 'none')
    finally:
        if original and original.exists():
            original.rename(evidence / f'meter-{role}-{phase}-none.json')
