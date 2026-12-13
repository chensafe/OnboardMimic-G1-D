"""Collector-owned PICO shortcuts, adapted from OpenLambda robot004 controller input.

Recordings retain the native capture/export contract. Only X requests an OM mode
change; this adapter cannot start a WBC or publish joint/hand targets.
"""
import json
import math
from pathlib import Path
import threading
import time


class ButtonEdge:
    def __init__(self):
        self.reset()

    def reset(self):
        self.stamp = None
        self.session = None
        self.seen = 0.
        self.armed = False
        self.last_fire = -1e9

    def update(self, sample, now):
        if not sample:
            self.reset()
            return False
        stamp = sample['stamp']
        if (sample.get('session') != self.session or
                self.stamp is not None and (stamp < self.stamp or now-self.seen > .3)):
            self.reset()
        self.session = sample.get('session')
        if stamp == self.stamp:
            if now-self.seen > .2:
                self.reset()
            return False
        self.stamp, self.seen = stamp, now
        if not sample['primary']:
            self.armed = True
            return False
        fire = self.armed and now-self.last_fire >= .4
        self.armed = False
        if fire:
            self.last_fire = now
        return fire


def read_controllers(path, now_ns=None):
    now_ns = time.monotonic_ns() if now_ns is None else now_ns
    data = json.loads(Path(path).read_text())
    updated = data.get('updated_monotonic_ns')
    if (data.get('data_source') != 'sdk' or data.get('receiver_running') is not True
            or type(updated) is not int or not 0 <= now_ns-updated <= 250_000_000):
        raise ValueError('PICO 接收状态过期 / PICO receiver status is stale')
    result = {}
    for side in ('left', 'right'):
        stream = data.get('streams', {}).get(side+'_controller', {})
        payload = stream.get('payload') or {}
        age, stamp = stream.get('age_ms'), stream.get('source_timestamp_ns')
        trigger = payload.get('trigger')
        if (stream.get('fresh') is True and type(age) in (int, float) and math.isfinite(age)
                and 0 <= age+(now_ns-updated)/1e6 <= 200
                and type(stamp) is int and stamp > 0 and type(payload.get('primary')) is bool
                and type(trigger) in (int, float) and math.isfinite(trigger) and 0 <= trigger <= 1):
            result[side] = dict(stamp=stamp, primary=payload['primary'], trigger=trigger,
                                session=data.get('receiver_session'),
                                valid_until=updated/1e9+.2-age/1000)
    return result


class ControllerInput:
    def __init__(self, collector, path, runtime):
        self.collector, self.path, self.runtime = collector, path, runtime
        self.enabled = False
        self.edges = {s: ButtonEdge() for s in ('left', 'right')}
        self.fresh = dict(left=False, right=False)
        self.result, self.error = '', ''
        self.source_error = ''
        self.target = dict(task_id=collector.task_id, collector_name='') if collector.task_id else {}
        self.save_episode = None
        self.closed = threading.Event()
        self.thread = None

    def status(self):
        return dict(configured=bool(self.path), enabled=self.enabled, fresh=dict(self.fresh),
                    result=self.result, error=self.source_error or self.error, task_id=self.target.get('task_id'),
                    collector_name=self.target.get('collector_name', ''), target=dict(self.target))

    def configure(self, request):
        c = self.collector
        enabled = request.get('enabled')
        if type(enabled) is not bool:
            raise ValueError('invalid controller input selection')
        if enabled:
            if not self.path:
                raise ValueError('未配置 PICO 手柄输入 / PICO controller input is not configured')
            if 'task_id' in request or 'task_name' in request:
                self.configure_target(request)
        self.enabled = enabled
        self.source_error = ''
        self.result, self.error = 'release_buttons', ''
        for edge in self.edges.values():
            edge.reset()

    def configure_target(self, request):
        c = self.collector
        if c.state not in ('idle', 'saved', 'discarded'):
            raise ValueError('请先完成当前采集 / Finish the current capture first')
        person = request.get('collector_name', '')
        if not isinstance(person, str) or len(person) > 100:
            raise ValueError('invalid collector name')
        task = c.tasks.resolve(request)
        self.target = dict(task_id=task['id'], collector_name=person.strip())
        c.task_id = task['id']

    def configure_draft(self, request):
        """Update the selected recording context without creating a task or episode."""
        if self.collector.state not in ('idle', 'saved', 'discarded'):
            raise ValueError('请先完成当前采集 / Finish the current capture first')
        fields = {}
        for key, limit in (('task_name',100), ('task_description',500), ('collector_name',100)):
            value = request.get(key, '')
            if not isinstance(value,str) or len(value)>limit:
                raise ValueError('invalid '+key)
            fields[key] = value.strip()
        if request.get('task_id'):
            task = self.collector.tasks.resolve(dict(task_id=request['task_id']))
            fields = dict(task_id=task['id'], collector_name=fields['collector_name'])
        self.target = fields
        self.collector.task_id = fields.get('task_id')

    @staticmethod
    def check_runtime(status):
        if status.get('state') != 'active' or status.get('backend') != 'sonic':
            raise ValueError('请先启动 SONIC / Start SONIC first')
        if status.get('input_mode') not in ('planner', 'pose') or status.get('control_owner'):
            raise ValueError('控制权正被占用 / Robot control is owned by another operation')
        if (status.get('execution') or {}).get('state') in ('starting', 'running', 'stopping'):
            raise ValueError('请先结束回放 / Finish replay first')

    def tick(self, samples, now=None):
        c = self.collector
        with c.lock:
            now = time.monotonic() if now is None else now
            samples = {s: v for s, v in samples.items() if now <= v.get('valid_until', float('inf'))}
            self.fresh = {s: s in samples for s in self.edges}
            if self.save_episode:
                if c.episode_id != self.save_episode or c.state in ('failed', 'discarded', 'saved'):
                    self.save_episode = None
                elif c.state == 'review':
                    self.save_episode = None  # Never retry a failed save on every poll.
                    c.command(dict(action='save'))
                    self.result = 'saving'
            for side, edge in self.edges.items():
                if not edge.update(samples.get(side) if self.enabled else None, now):
                    continue
                try:
                    g1d = getattr(c, 'g1d', False)
                    if g1d and side == 'left':
                        continue
                    if side == 'right' and c.state in ('arming', 'recording'):
                        c.command(dict(action='stop'))
                        self.save_episode = None if g1d else c.episode_id
                        self.result, self.error = 'stopping', ''
                        continue
                    if g1d:
                        if not self.target:
                            raise ValueError('select a task first')
                        c.command(dict(action='start', **self.target))
                        self.result, self.error = 'arming', ''
                        continue
                    status = self.runtime.controller()
                    self.check_runtime(status)
                    if side == 'left':
                        if status.get('mode_switch_pending') or not status.get('input_mode_switch_available'):
                            raise ValueError('当前不可切换模式 / Mode switching is unavailable')
                        mode = 'planner' if status['input_mode'] == 'pose' else 'pose'
                        self.runtime.select_mode(mode)
                        self.result = mode
                    else:
                        if not self.target:
                            raise ValueError('请先在 Lab 选择或填写任务 / Select or enter a task in Lab first')
                        if not c.camera or not c.camera.status().get('ready'):
                            raise ValueError('未收到相机视频 / No fresh camera video')
                        c.command(dict(action='start', **self.target))
                        self.target = dict(task_id=c.task_id, collector_name=self.target.get('collector_name',''))
                        self.result = 'recording'
                    self.error = ''
                except Exception as exc:
                    self.error = ('X: ' if side == 'left' else 'A: ')+str(exc)

    def start(self):
        def loop():
            while not self.closed.is_set():
                samples, source_error = {}, ''
                try:
                    samples = read_controllers(self.path) if self.enabled else {}
                except Exception:
                    source_error = 'PICO 接收状态不可用 / PICO receiver status unavailable'
                with self.collector.lock:
                    self.source_error = source_error
                try:
                    self.tick(samples)
                except Exception as exc:
                    with self.collector.lock:
                        self.fresh = dict(left=False, right=False)
                        for edge in self.edges.values():
                            edge.reset()
                        self.error = str(exc)
                self.closed.wait(.03 if self.enabled else .25)
        self.thread = threading.Thread(target=loop, daemon=True, name='lab-controller-input')
        self.thread.start()

    def close(self):
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=5)
