"""Collector-owned recording lifecycle and explicitly enabled PICO shortcuts."""
import fcntl
import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from .dataset import write_json
from .adapters.capture import capture_adapter
from .tasks import Tasks, identity, episode_numbers, reserve_episode


def load_config(path):
    path = Path(path).resolve()
    return validate_config(json.loads(path.read_text()), path.parent)


def validate_config(value, base=None):
    from .adapters.capture import validate_capture_config
    return validate_capture_config(value, base)


class Collector:
    def __init__(self, config, runtime_status, worker=None, exporter=None):
        self.config = dict(config)
        self.runtime_status = runtime_status
        self.adapter = capture_adapter(config)
        self.worker = worker or (lambda raw: self.adapter.record(self, raw))
        self.root = Path(config["root"])
        self.g1d = self.adapter.id == 'g1d-unifolm-v1'
        if self.g1d:
            self.adapter.check_root(self.root, config['simulated'])
        elif (self.root/'.g1d-source').exists():
            raise ValueError('G1-D data requires a dedicated collector')
        for name in ("pending", "episodes", "discarded"):
            (self.root/name).mkdir(parents=True, exist_ok=True)
        self.process_lock = (self.root/".collector.lock").open("a")
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.process_lock.close()
            raise ValueError("another collector owns this dataset root")
        self.lock = threading.RLock()
        self.tasks = Tasks(self.root)
        self.task_id = None
        selection = self.root/'selected-task.json'
        if selection.exists():
            self.task_id = json.loads(selection.read_text()).get('task_id')
        from .operation_voice import RecordingVoice
        self.voice = RecordingVoice(getattr(runtime_status, 'notify_recording', None))
        self.voice_recording = False
        self.stop_event = threading.Event()
        self.thread = None
        self.state, self.error, self.episode_id = "idle", "", None
        self.counts, self.started = {}, None
        self.incidents = None
        self.camera = None
        if worker is None and self.adapter.id in ('reference-v1', 'sonic-native-v2'):
            from .camera_ingress import CameraIngress
            self.camera = CameraIngress(config['camera_port'])
        # Recovered unfinished captures are never silently accepted for training.
        for directory in (self.root/"pending").iterdir():
            if not directory.is_dir():
                continue
            manifest = directory/"manifest.json"
            if manifest.exists():
                value = json.loads(manifest.read_text())
                if value.get("status") == "recording":
                    value.update(status="failed", error="collector exited during capture")
                    write_json(manifest, value)
                elif self.g1d and value.get("status") == "success":
                    value["status"] = "review"
                    write_json(manifest, value)
                elif value.get("status") == "raw_saved":
                    directory.rename(self.root/"episodes"/directory.name)
                elif value.get("status") == "saved":
                    value.update(status="review", error="save promotion interrupted; retry save")
                    write_json(manifest, value)

        if self.g1d:
            from .g1d_export import Batches
            self.adapter.recover(self.root)
            self.exports = Batches(self.root, config.get('export'))
        else:
            from .export_jobs import ExportJobs
            self.exports = ExportJobs(self.root, lambda: self.state in ("arming", "recording", "stopping"), exporter)
        from .controller_input import ControllerInput
        self.controllers = ControllerInput(self, config.get('pico_status_file'), runtime_status)
        if config.get('pico_status_file'):
            self.controllers.start()

    def recording_started(self, now):
        # Called only once both robot feedback and video are fresh.
        with self.lock:
            if self.state != 'arming': return
            self.state, self.started = 'recording', now
            self.voice_recording = True
            self.voice.notify('start', self.episode_id)

    def recording_stopped(self):
        if self.voice_recording:
            self.voice_recording = False
            self.voice.notify('stop', self.episode_id)

    def status(self):
        with self.lock:
            numbers = episode_numbers(self.root)
            pending = []
            for d in sorted((self.root/"pending").iterdir()):
                if d.is_dir() and (d/"manifest.json").exists():
                    m = json.loads((d/"manifest.json").read_text())
                    pending.append(dict(id=d.name, status=m["status"], task=m.get("task", ""), episode_index=numbers.get(d.name,{}).get('index')))
            extra = self.adapter.summary(self) if self.g1d else {}
            return dict(**extra, enabled=True, capture_adapter=self.adapter.id, state=self.state, error=self.error, episode_id=self.episode_id,
                        controllers=self.controllers.status(),
                        discontinuities=self.incidents.snapshot() if self.incidents else dict(count=0,recent=[]),
                        counts=dict(self.counts), pending=pending, exports=self.exports.status(), tasks=self.tasks.list(), task_id=self.task_id,
                        episode_index=numbers.get(self.episode_id,{}).get('index'),
                        camera=self.camera.status() if self.camera else dict(ready=False, error='not_monitored'),
                        elapsed_s=round(time.monotonic()-self.started, 1) if self.started else 0)

    def command(self, request):
        action = request.get("action")
        with self.lock:
            if action == 'controller_input':
                self.controllers.configure(request)
            elif action == 'controller_draft':
                self.controllers.configure_draft(request)
            elif action == 'controller_target':
                self.controllers.configure_target(request)
            elif self.g1d and action in ('save', 'discard', 'export', 'retry_export'):
                self.adapter.command(self, request)
            elif action == "start":
                if self.g1d and self.exports.busy():
                    raise ValueError('export in progress')
                if self.state not in ("idle", "saved", "discarded") or self.status()["pending"]:
                    raise ValueError("save/discard the pending episode before starting another")
                person = request.get('collector_name', '')
                if not isinstance(person, str) or len(person) > 100:
                    raise ValueError('invalid collector name')
                adapter_metadata = self.adapter.metadata(self.config, self.runtime_status())
                if shutil.disk_usage(self.root).free < 2*1024**3:
                    raise ValueError("at least 2 GiB free disk space is required")
                if self.g1d and not request.get('task_id') and not str(request.get('task_description','')).strip():
                    raise ValueError('task goal required')
                task = self.tasks.resolve(request)
                if self.g1d and not task['description']:
                    raise ValueError('task goal required')
                self.task_id = task['id']
                self.controllers.target = dict(task_id=self.task_id, collector_name=person.strip())
                write_json(self.root/'selected-task.json', dict(task_id=self.task_id))
                self.episode_id = uuid.uuid4().hex
                episode_index = reserve_episode(self.root, self.task_id, self.episode_id)
                metadata = dict(adapter_metadata, id=self.episode_id, task=task['description'],
                                episode_index=episode_index,
                                task_id=self.task_id, task_name=task['name'], task_description=task['description'], collector_name=person.strip(), created_realtime_ns=time.time_ns(),
                                recorder_boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip())
                if self.g1d:
                    metadata['steps'] = task.get('steps', '')
                self.state, self.error, self.counts, self.started = "arming", "", {}, None
                self.incidents = None
                self.stop_event.clear()
                self.thread = threading.Thread(target=self._run, args=(metadata,), daemon=True)
                self.thread.start()
            elif action == "stop":
                if self.state not in ("arming", "recording", "stopping"):
                    raise ValueError("no active capture")
                self.state = "stopping"
                self.stop_event.set()
                self.recording_stopped()
            elif action == "select":
                if self.state not in ("idle", "saved", "discarded"):
                    raise ValueError("another episode is selected")
                episode_id = request.get("id", "")
                if not isinstance(episode_id, str) or len(episode_id) != 32 or any(c not in "0123456789abcdef" for c in episode_id):
                    raise ValueError("invalid episode id")
                path = self.root/"pending"/episode_id/"manifest.json"
                value = json.loads(path.read_text())
                self.episode_id, self.state = episode_id, value["status"]
                self.task_id = identity(value)['id']
                self.error, self.counts = value.get("error") or "", value.get("counts", {})
            elif action == "save":
                if self.state != "review":
                    raise ValueError("only a completed capture can be saved")
                self.state, self.error = "saving", ""
                self.thread = threading.Thread(target=self._save, daemon=True)
                self.thread.start()
            elif action == "retry_export":
                self.exports.retry(request.get("id"))
            elif action == "discard":
                if self.state not in ("review", "failed"):
                    raise ValueError("stop capture before discarding")
                path = self.root/"pending"/self.episode_id
                if path.exists():
                    value = json.loads((path/"manifest.json").read_text())
                    value["status"] = "discarded"
                    write_json(path/"manifest.json", value)
                    path.rename(self.root/"discarded"/self.episode_id)
                self.state, self.started = "discarded", None
            else:
                raise ValueError("unknown collection action")
            return self.status()

    def _run(self, metadata):
        raw = None
        error = None
        try:
            raw = self.adapter.raw_episode(self.root/"pending"/self.episode_id, metadata)
            if hasattr(raw, 'incidents'):
                from .capture_incidents import CaptureIncidents
                diagnostics=CaptureIncidents(self.root/'diagnostics'/self.episode_id,metadata)
                raw.incidents=diagnostics
                with self.lock:self.incidents=diagnostics
            self.worker(raw)
        except Exception as exc:
            error = str(exc)
            if raw and getattr(raw, "incidents", None) and raw.previous:
                raw.incidents.submit(raw.previous,raw.diagnostic_context.pop('rejected_controller_sample',None),time.monotonic_ns(),reason=error,
                                     context=dict(raw.diagnostic_context))
        finally:
            with self.lock:
                self.recording_stopped()
            if raw:
                try:
                    raw.finish(error)
                except Exception as exc:
                    error = "finalization failed: " + str(exc)
            if raw and getattr(raw, "incidents", None):raw.incidents.close()
            with self.lock:
                self.state = "failed" if error else "review"
                self.error = error or ""
                self.started = None

    def _save(self):
        # Raw finish already fsyncs and hashes every stream. Verify before promotion;
        # video decoding/alignment is not on this critical path.
        try:
            from .dataset import verify_raw
            episode_id = self.episode_id
            path = self.root/"pending"/episode_id
            value = verify_raw(path)
            value.update(status="raw_saved", export=dict(state="queued"))
            write_json(path/"manifest.json", value)
            with self.lock:
                destination = self.root/"episodes"/episode_id
                path.rename(destination)
                # Persist the rename before acknowledging raw data saved.
                import os
                try:
                    for directory in (self.root/"pending", self.root/"episodes"):
                        fd = os.open(directory, os.O_RDONLY|os.O_DIRECTORY)
                        try: os.fsync(fd)
                        finally: os.close(fd)
                except Exception:
                    destination.rename(path)
                    raise
                self.exports.enqueue(destination)
                self.state = "saved"
        except Exception as exc:
            with self.lock:
                self.state, self.error = "review", str(exc)

    def close(self):
        self.controllers.close()
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=130)
            if self.thread.is_alive():
                raise RuntimeError("collector worker has not stopped")
        self.voice.close()
        self.exports.close()
        self.process_lock.close()
        if self.camera:self.camera.close()
