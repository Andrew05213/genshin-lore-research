"""Fixed R0/Quest overlap; every dependent stage still requires qualification."""
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

import pytest

from scripts import build


def job(tmp_path,events):
    return SimpleNamespace(version="7.1",output=tmp_path,source=tmp_path/'source',history=None,
        core=lambda:events.append('core'),r0=lambda:events.append('r0'),
        readable=lambda:events.append('readable'),
        dependency_inputs=lambda name:events.append('qualified '+name))


def test_serial_path_keeps_stage_order_without_starting_worker(tmp_path,monkeypatch):
    events=[]; j=job(tmp_path,events)
    monkeypatch.setattr(build.subprocess,'Popen',lambda *a,**kw:pytest.fail('serial spawned a worker'))
    build.run_stages(j,('core','r0','readable'),0,1)
    assert events==['core','r0','readable']
    assert not list(tmp_path.glob('r0-worker-*'))


def test_real_worker_overlaps_main_and_joins_before_consumer(tmp_path,monkeypatch):
    root=tmp_path/'implementation'; (root/'scripts').mkdir(parents=True)
    (root/'scripts/build.py').write_text('''import argparse,time
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--output-root');a,_=p.parse_known_args()
out=Path(a.output_root);(out/'worker-start').touch()
end=time.monotonic()+5
while not (out/'parent-start').exists():
 if time.monotonic()>end:raise SystemExit(3)
 time.sleep(.01)
(out/'worker-complete').touch()
''')
    events=[];j=job(tmp_path,events)
    def core():
        (tmp_path/'parent-start').touch()
        end=time.monotonic()+5
        while not (tmp_path/'worker-start').exists():
            if time.monotonic()>end:pytest.fail('worker not concurrent')
            time.sleep(.01)
        events.append('core')
    def qualify(name):
        assert (tmp_path/'worker-complete').exists()
        events.append('qualified '+name)
    j.core=core;j.dependency_inputs=qualify
    monkeypatch.setattr(build,'ROOT',root)
    build.run_stages(j,('core','r0','readable'),0,2)
    assert events==['core','qualified r0','readable']
    receipt=json.loads(next(tmp_path.glob('r0-worker-*.json')).read_text())
    assert receipt['worker_returncode']==0 and receipt['parent_completed']
    assert Path(receipt['stdout']).exists() and Path(receipt['stderr']).exists()


class Worker:
    def __init__(self,args,**kwargs):
        self.args=args;self.pid=123;self.returncode=None;self.terminated=False;self.killed=False
    def poll(self):return self.returncode
    def wait(self,timeout=None):
        if self.returncode is None:self.returncode=0
        return self.returncode
    def terminate(self):self.terminated=True;self.returncode=-15
    def kill(self):self.killed=True;self.returncode=-9


class Tree:
    def __init__(self,worker):self.process=worker
    def stop(self):
        if self.process.poll() is None:self.process.terminate()
        self.process.wait()


def fake_tree(*args,**kwargs):return Tree(Worker(*args,**kwargs))


@pytest.mark.parametrize("ceiling,index_slots", [(2, 2), (6, 3)])
def test_adaptive_install_recovers_then_resamples_before_index(tmp_path, monkeypatch, ceiling, index_slots):
    events = []
    j = job(tmp_path, events)
    j.adaptive_jobs = True
    j.dependency_inputs = lambda *names: None
    j.index = lambda: events.append((j.index_jobs, j.overlap_embeddings))
    j.semantic = lambda: events.append("semantic")
    active = []
    tick = 0
    peak = 0

    def start(command, **kwargs):
        nonlocal peak
        worker = Worker(command)
        active.append(worker)
        peak = max(peak, len(active))
        events.append(command[command.index("--stage") + 1])
        if events[-1] == "core":
            assert command[command.index("--textmap-cache-mib") + 1] == "1024"
        return Tree(worker)

    def step(_):
        nonlocal tick
        if not tick:
            assert events == ["r0"]
        else:
            for worker in active:
                worker.returncode = 0
            active.clear()
        tick += 1

    monkeypatch.setattr(build, "WorkerTree", start)
    monkeypatch.setattr(build.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(build, "available_memory", lambda:
                        (3 if not tick else 8 if len(events) == 15 else 16) << 30)
    monkeypatch.setattr(build.time, "sleep", step)
    build.run_stages(j, build.STAGES, 1024, ceiling)
    assert peak == ceiling
    assert events[-2:] == [(index_slots, True), "semantic"]


def test_zero_exit_without_qualified_artifact_does_not_reach_consumer(tmp_path,monkeypatch):
    events=[];j=job(tmp_path,events)
    monkeypatch.setattr(build,'WorkerTree',fake_tree)
    def rejected(_):raise ValueError('no qualified artifact')
    j.dependency_inputs=rejected
    with pytest.raises(ValueError,match='no qualified artifact'):
        build.run_stages(j,('core','r0','readable'),0,2)
    assert events==['core']
    assert not json.loads(next(tmp_path.glob('r0-worker-*.json')).read_text())['parent_completed']


@pytest.mark.parametrize('failure', ['parent','worker'])
def test_failure_stops_before_consumers_and_retains_logs(tmp_path,monkeypatch,failure):
    events=[];j=job(tmp_path,events);workers=[]
    def spawn(*args,**kwargs):
        w=Worker(*args,**kwargs);workers.append(w);return Tree(w)
    monkeypatch.setattr(build,'WorkerTree',spawn)
    def core():
        if failure=='parent':raise RuntimeError('parent failed')
        workers[0].returncode=7
    j.core=core
    with pytest.raises(RuntimeError if failure=='parent' else subprocess.CalledProcessError):
        build.run_stages(j,('core','r0','readable'),0,2)
    assert not events
    assert workers[0].terminated == (failure=='parent')
    receipt=json.loads(next(tmp_path.glob('r0-worker-*.json')).read_text())
    assert not receipt['parent_completed']
    assert receipt['worker_returncode']!=0
    assert Path(receipt['stdout']).exists() and Path(receipt['stderr']).exists()


def test_three_jobs_qualifies_every_quest_output_before_continuing(tmp_path,monkeypatch):
    events=[];j=job(tmp_path,events);workers=[]
    def spawn(*args,**kwargs):
        w=Worker(*args,**kwargs);workers.append(w);return Tree(w)
    monkeypatch.setattr(build,'WorkerTree',spawn)
    j.dependency_inputs=lambda *names:events.extend('qualified '+n for n in names)
    j.quest=lambda:pytest.fail('parent duplicated Quest worker')
    build.run_stages(j,('core','quest','r0','readable'),0,3)
    assert len(workers)==2
    assert events==['core','qualified quest_talk','qualified quest_narrative',
                    'qualified native_message','qualified quest_review',
                    'qualified quest_review_binding','qualified talk_physical',
                    'qualified r0','readable']
    assert all(w.args[w.args.index('--jobs')+1]=='1' for w in workers)
    assert len(list(tmp_path.glob('*-worker-*.json')))==2


def test_second_spawn_failure_cancels_the_already_started_worker(tmp_path,monkeypatch):
    events=[];j=job(tmp_path,events);workers=[]
    def spawn(*args,**kwargs):
        if workers:raise OSError('second worker could not start')
        w=Worker(*args,**kwargs);workers.append(w);return Tree(w)
    monkeypatch.setattr(build,'WorkerTree',spawn)
    with pytest.raises(OSError,match='could not start'):
        build.run_stages(j,('core','quest','r0','readable'),0,3)
    assert not events
    assert workers[0].terminated
    records=[json.loads(p.read_text()) for p in tmp_path.glob('*-worker-*.json')]
    assert len(records)==2
    assert all(not r['parent_completed'] for r in records)
    assert any(r['worker_returncode'] is None for r in records)
    assert any(r['worker_tree_shutdown_completed'] is None for r in records)


def test_cleanup_error_does_not_leave_the_other_worker_running(tmp_path,monkeypatch):
    events=[];j=job(tmp_path,events);workers=[]
    def spawn(*args,**kwargs):
        w=Worker(*args,**kwargs);workers.append(w)
        if len(workers)==1:
            return SimpleNamespace(process=w,stop=lambda:(_ for _ in ()).throw(OSError('stop failed')))
        return Tree(w)
    monkeypatch.setattr(build,'WorkerTree',spawn)
    def fail():raise ValueError('parent stopped')
    j.core=fail
    with pytest.raises(RuntimeError,match='worker tree cleanup failed'):
        build.run_stages(j,('core','quest','r0','readable'),0,3)
    assert workers[1].terminated
    records=[json.loads(p.read_text()) for p in tmp_path.glob('*-worker-*.json')]
    assert len(records)==2 and all(not r['parent_completed'] for r in records)
    assert sorted(r['worker_tree_shutdown_completed'] for r in records)==[False,True]
    assert not events


@pytest.mark.parametrize('jobs',[0,5,-1,True])
def test_invalid_worker_budget_rejected_before_starting_anything(tmp_path,monkeypatch,jobs):
    events=[];j=job(tmp_path,events)
    monkeypatch.setattr(build.subprocess,'Popen',lambda *a,**kw:pytest.fail('invalid jobs started a worker'))
    with pytest.raises(ValueError,match='jobs'):
        build.run_stages(j,('core','r0','readable'),0,jobs)
    assert not events
    assert not list(tmp_path.glob('*-worker-*'))


@pytest.mark.parametrize('jobs', [2, 3])
def test_ready_codex_uses_freed_slot_and_is_qualified_before_consumer(tmp_path, monkeypatch, jobs):
    events=[]; j=job(tmp_path,events); workers=[]
    def spawn(*args, **kwargs):
        stage=args[0][args[0].index('--stage')+1]
        if stage=='codex':
            assert 'core' in events
        w=Worker(*args, **kwargs); workers.append(w); return Tree(w)
    monkeypatch.setattr(build,'WorkerTree',spawn)
    def core():
        events.append('core')
        workers[0].returncode=0  # R0 has finished, freeing one slot.
    j.core=core
    j.character=lambda:events.append('character')
    j.codex=lambda:pytest.fail('duplicate Codex execution')
    j.dependency_inputs=lambda *names:events.extend('qualified '+n for n in names)
    build.run_stages(j,('core','character','codex','r0','readable'),0,jobs)
    assert events==['core','character','qualified codexquest','qualified r0','readable']
    assert len(workers)==2
    assert json.loads(next(tmp_path.glob('codex-worker-*.json')).read_text())['parent_completed']


def test_codex_stays_serial_when_worker_slot_is_busy(tmp_path,monkeypatch):
    events=[]; j=job(tmp_path,events)
    monkeypatch.setattr(build,'WorkerTree',fake_tree)
    j.codex=lambda:events.append('codex')
    build.run_stages(j,('core','codex','r0','readable'),0,2)
    assert events==['core','codex','qualified r0','readable']
    assert not list(tmp_path.glob('codex-worker-*'))


def test_codex_failed_qualification_stops_before_index(tmp_path,monkeypatch):
    events=[]; j=job(tmp_path,events); workers=[]
    def spawn(*args,**kwargs):
        w=Worker(*args,**kwargs); workers.append(w); return Tree(w)
    monkeypatch.setattr(build,'WorkerTree',spawn)
    j.core=lambda:setattr(workers[0],'returncode',0)
    def qualify(name):
        if name=='codexquest':raise ValueError('Codex receipt drift')
    j.dependency_inputs=qualify
    j.index=lambda:pytest.fail('unqualified Codex reached index')
    with pytest.raises(ValueError,match='Codex receipt drift'):
        build.run_stages(j,('core','codex','r0','index'),0,2)
    assert not json.loads(next(tmp_path.glob('codex-worker-*.json')).read_text())['parent_completed']


@pytest.mark.parametrize("jobs,headroom", [(3, None), (4, 16 << 30), (6, 16 << 30), (4, 0)])
@pytest.mark.parametrize("semantic", [False, True])
def test_full_build_joins_only_qualified_dependencies(tmp_path, monkeypatch, semantic, jobs, headroom):
    monkeypatch.setattr(build, "available_memory", lambda: headroom)
    events = []
    active = set()
    qualified = set()
    j = job(tmp_path, events)
    j.index = lambda: events.append("index")
    j.semantic = lambda: events.append("semantic")

    def qualify(*names):
        qualified.update(names)

    def start(command, **kwargs):
        stage = command[command.index("--stage") + 1]
        if "--worker-group" in command:
            part = command[command.index("--worker-group") + 1]
            assert build.WORKER_GROUPS[part] == stage
            stage = part
        assert command[command.index("--jobs") + 1] == "1"
        assert command[command.index("--textmap-cache-mib") + 1] == ("512" if stage == "core" else "0")
        if stage == "event_sources":
            assert {"narrative_dialog", "narrative_reminder", "narrative_npc"} <= qualified
        if stage in ("event_quest", "quest_followup", "talk_physical"):
            assert {"quest_talk", "quest_narrative"} <= qualified
        if stage == "native_high_value":
            assert {"event_16", "quest_talk"} <= qualified
        if stage == "native_successor":
            assert {"event_13", "narrative_npc", "quest_talk", "quest_review_binding"} <= qualified
        if stage == "native_base":
            assert {"native_message", "quest_narrative", "quest_review_binding"} <= qualified
        if stage == "codex":
            assert "quest_codex_archive" in qualified
        if stage == "readable":
            assert {"document", "r0"} <= qualified
        active.add(stage)
        assert len(active) <= (1 if headroom == 0 else jobs)
        events.append(stage)
        worker = Worker(command)
        def poll():
            active.discard(stage)
            worker.returncode = 0
            return 0
        worker.poll = poll
        return Tree(worker)

    j.dependency_inputs = qualify
    monkeypatch.setattr(build, "WorkerTree", start)
    monkeypatch.setattr(build.time, "sleep", lambda _: None)
    selection = build.STAGES if semantic else build.STAGES[:-1]
    build.run_stages(j, selection, 512, jobs)
    if headroom != 0:
        assert events[:jobs] == ["r0", "quest_sources", "core", "narrative", "simple", "character"][:jobs]
    stages = (set(selection) - set(build.WORKER_GROUPS.values())) | set(build.WORKER_GROUPS)
    assert sorted(events) == sorted(stages)
    assert events[15:] == (["index", "semantic"] if semantic else ["index"])
    assert {"event_18", "native_high_value", "character_voice", "subtitle", "codexquest"} <= qualified
    assert len(list(tmp_path.glob("*-worker-*.json"))) == 15


@pytest.mark.parametrize("jobs", [3, 4, 6])
def test_parallel_source_failure_stops_siblings_and_blocks_index(tmp_path, monkeypatch, jobs):
    monkeypatch.setattr(build, "available_memory", lambda: None)
    j = job(tmp_path, [])
    workers = []
    def start(*args, **kwargs):
        worker = Worker(*args, **kwargs)
        if not workers:
            worker.returncode = 2
        workers.append(worker)
        return Tree(worker)
    j.index = lambda: pytest.fail("unverified worker reached index")
    monkeypatch.setattr(build, "WorkerTree", start)
    monkeypatch.setattr(build.time, "sleep", lambda _: None)
    with pytest.raises(subprocess.CalledProcessError):
        build.run_stages(j, build.STAGES, 0, jobs)
    assert len(workers) == jobs and all(worker.terminated for worker in workers[1:])
    assert all(not json.loads(p.read_text())["parent_completed"]
               for p in tmp_path.glob("*-worker-*.json"))
