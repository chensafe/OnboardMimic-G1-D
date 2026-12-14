"""Publish immutable G1-D batches only after external conversion and validation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import uuid
from .dataset_io import write_json


class Batches:
    def __init__(self, root, config):
        self.root, self.config = root, config
        self.thread = None
        self.jobs = root/'batches'
        self.jobs.mkdir(exist_ok=True)
        for job in self.status():
            if job['state'] == 'running':
                self.update(job, state='failed', error='interrupted export')

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def status(self):
        return [json.loads(p.read_text()) for p in sorted(self.jobs.glob('*.json'), key=os.path.getmtime)]

    def update(self, job, **changes):
        job.update(changes)
        write_json(self.jobs/(job['id']+'.json'), job)

    def retry(self, job_id):
        for job in self.status():
            if job['id'] == job_id and job['state'] == 'failed':
                return job['ids']
        raise ValueError('unknown failed batch')

    def start(self, ids):
        if self.busy() or not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
            raise ValueError('select unique episodes while idle')
        records = [json.loads(p.read_text()) for p in (self.root/'quality').glob('*/*.json')]
        rows = [m for m in records if m['id'] in ids and m['status']=='success' and not m['issues']]
        if len(rows) != len(ids) or len({m['task_id'] for m in rows}) != 1:
            raise ValueError('select successful episodes of one task')
        if not self.config:
            raise ValueError('configure the UnifoLM converter first')
        rows.sort(key=lambda m: m['episode_index'])
        job = dict(id=uuid.uuid4().hex, ids=[m['id'] for m in rows], task_id=rows[0]['task_id'],
                   state='running', stage='snapshot', indices=[m['episode_index'] for m in rows])
        self.update(job)
        self.thread = threading.Thread(target=self.run, args=(job, rows), daemon=True)
        self.thread.start()

    def run(self, job, records):
        log = self.jobs/(job['id']+'.log')
        try:
            config = self.config
            python, training, xr = (Path(config[k]).expanduser().absolute() for k in ('python','training','xr'))
            task = job['task_id']
            dest = self.root/'exports'/job['id']
            dest.parent.mkdir(exist_ok=True)
            env = dict(os.environ, PYTHONPATH=str(training), PYTHONDONTWRITEBYTECODE='1', HF_HUB_OFFLINE='1')
            with tempfile.TemporaryDirectory(dir=self.root) as tmp, log.open('w') as stream:
                raw, out = Path(tmp)/'snapshot', Path(tmp)/'output'
                counts = []
                for i, record in enumerate(records):
                    idx = record['episode_index']
                    src = self.root/'raw'/task/('episode_%04d'%idx)
                    copy = raw/task/('episode_%04d'%i)
                    shutil.copytree(src, copy)
                    if json.loads((copy/'manifest.json').read_text()) != record:
                        raise ValueError('raw manifest differs from reviewed episode')
                    data = json.loads((copy/'data.json').read_text())
                    if len(data['data']) != record['counts']['frames']:
                        raise ValueError('raw frame count differs from reviewed episode')
                    if data['info']['simulated'] is not record['simulated']:
                        raise ValueError('raw source differs from reviewed episode')
                    from .adapters.g1d_capture import validate_frame
                    previous = None
                    for n, row in enumerate(data['data']):
                        if row['session_id'] != record['session_id'] or row['simulated'] is not record['simulated']:
                            raise ValueError('wrong raw frame session or source')
                        paths = ['colors/%06d_color_%d.jpg'%(n,k) for k in range(4)]
                        if row['idx'] != n or any(row['colors']['color_'+str(k)] != p for k,p in enumerate(paths)):
                            raise ValueError('invalid raw frame index or path')
                        if validate_frame(row, [(copy/p).read_bytes() for p in paths], previous):
                            raise ValueError('raw validation failed')
                        previous = row
                    counts.append(len(data['data']))
                    for p in copy.rglob('*'):
                        if p.is_file(): p.chmod(0o400)
                if min(counts) < 30:
                    raise ValueError('at least 30 frames per episode required')
                def run(stage, *args):
                    self.update(job, stage=stage)
                    subprocess.run([python, *args], cwd=training, env=env, stdout=stream,
                                   stderr=subprocess.STDOUT, check=True, timeout=7200)
                run('convert', '-m', 'extensions.data.xr_to_lerobot', '--raw', raw, '--task', task,
                    '--out', out, '--urdf', xr/'assets/g1/g1_body29_hand14.urdf')
                dataset = out/'G1_DU10_BrainCo'/task
                run('decode', xr/'g1d_unifolm_example/validate_lerobot_dataset.py', dataset, '--decode-video')
                run('training', Path(__file__).with_name('g1d_training.py'), dataset,
                    xr/'g1d_unifolm_example/unitree_g1d.yaml', json.dumps(counts), dest/'G1_DU10_BrainCo'/task)
                write_json(out/'mapping.json', dict(ids=job['ids'], indices=job['indices'], frames=counts))
                out.rename(dest)
            self.update(job, state='published', path=str(dest), stage='complete')
        except Exception as exc:
            self.update(job, state='failed', error=str(exc)[:500], log=str(log))

    def close(self):
        if self.thread:
            self.thread.join()
