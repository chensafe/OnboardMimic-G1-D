"""Passive G1-D multipart telemetry. No robot SDK or control client."""
import json
import math
import shutil
import time
from pathlib import Path
from ..dataset_io import write_json

CAMERAS = ('head_stereo_left', 'head_stereo_right', 'wrist_left', 'wrist_right')
COMMON = dict(left_ee_pose_gripper_base=6, right_ee_pose_gripper_base=6, left_fig6d=6, right_fig6d=6)
DIMS = {'states': dict(COMMON, waist_state_joint=3, state_base_pose=7, state_base_rot=6, lift_height=1),
        'actions': dict(COMMON, waist_action_joint=3, action_base_pose=7, base_command=4)}
FLAGS = {'states': {'ee_pose', 'base_pose', 'base_rot', 'lift_height'},
         'actions': {'ee_pose', 'action_base_pose', 'base_command'}}


def validate_frame(row, images, previous=None):
    import cv2
    import numpy as np
    def vector(values, size, label):
        if len(values) != size or not all(type(v) in (float, int) and math.isfinite(v) for v in values):
            raise ValueError('invalid '+label)
    if len(images) != 4 or len(row['cameras']) != 4:
        raise ValueError('four views required')
    now = row['monotonic_ns']
    if previous and not 0 < now-previous['monotonic_ns'] <= 100_000_000:
        raise ValueError('frame clock regression or gap >100 ms')
    for i, (name, image, stamp) in enumerate(zip(CAMERAS, images, row['cameras'])):
        if stamp['role'] != name or not 0 <= now-stamp['received_ns'] <= 100_000_000:
            raise ValueError('stale or mismatched '+name)
        if previous and any(stamp[k] <= previous['cameras'][i][k] for k in ('source', 'received_ns')):
            raise ValueError('repeated or reversed '+name)
        decoded = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR)
        if not image.startswith(b'\xff\xd8') or not image.endswith(b'\xff\xd9') or decoded is None or decoded.shape != (480,640,3):
            raise ValueError('invalid JPEG '+name)
    issues = set()
    for key, dims in DIMS.items():
        node = row[key]
        u = node['unifolm']
        if not math.isfinite(u['timestamp']) or (previous and u['timestamp'] <= previous[key]['unifolm']['timestamp']):
            raise ValueError('invalid '+key+' timestamp')
        for name, size in dims.items():
            vector(u[name], size, name)
        for side in ('left', 'right'):
            vector(node[side+'_arm']['qpos'], 7, side+' arm')
            hand = node[side+'_ee']['qpos']
            vector(hand, 6, side+' hand')
            if hand != u[side+'_fig6d'] or min(hand) < 0 or max(hand) > 1:
                raise ValueError('invalid BrainCo '+side)
        flags = u['valid']
        issues.update(key+'.'+k for k in FLAGS[key].union(flags) if flags.get(k) is not True)
        for source in ('command_source', 'height_source'):
            if u['debug'].get(source) not in ('cmd', 'odom', 'state'):
                issues.add('missing '+source)
        pose = u['state_base_pose' if key == 'states' else 'action_base_pose']
        if abs(sum(x*x for x in pose[3:])-1) > .02:
            issues.add('invalid base quaternion')
    return issues


class Episode:
    def __init__(self, path, metadata):
        self.path = path
        self.meta = dict(metadata, status='recording')
        self.rows, self.issues, self.sources = [], set(), set()
        (path/'colors').mkdir(parents=True)
        write_json(path/'manifest.json', self.meta)
        self.journal = (path/'frames.jsonl').open('x')

    def append(self, row, images):
        self.issues.update(validate_frame(row, images, self.rows[-1] if self.rows else None))
        debug = row['actions']['unifolm']['debug']
        self.sources.add((debug.get('command_source'), debug.get('height_source')))
        row.update(idx=len(self.rows), colors={}, depths=None, tactiles=None, audios=None, sim_state=None)
        for i, image in enumerate(images):
            name = 'color_'+str(i)
            dest = 'colors/%06d_%s.jpg' % (row['idx'], name)
            (self.path/dest).write_bytes(image)
            row['colors'][name] = dest
        self.journal.write(json.dumps(row, allow_nan=False)+'\n')
        self.journal.flush()
        self.rows.append(row)

    def finish(self, error):
        self.journal.close()
        meta = self.meta
        if not self.rows:
            self.issues.add('no complete frames')
        if error:
            self.issues.add(error)
        hz = 0
        if len(self.rows)>1:
            hz = round((len(self.rows)-1)*1e9/(self.rows[-1]['monotonic_ns']-self.rows[0]['monotonic_ns']), 2)
        meta.update(status='failed' if error else 'review', error=error, issues=sorted(self.issues),
                    counts=dict(frames=len(self.rows), hz=hz), sources=list(self.sources))
        info = dict(version='1.0.0', image=dict(width=640, height=480, fps=30), simulated=meta['simulated'],
                    camera_map={'color_'+str(i): 'observation.images.'+role for i, role in enumerate(CAMERAS)},
                    unifolm=dict(version='1.0', state_keys=list(DIMS['states']), action_keys=list(DIMS['actions'])))
        text = dict(goal=meta['task'], desc=meta['task_name'], steps=meta.get('steps', ''))
        write_json(self.path/'data.json', dict(info=info, text=text, data=self.rows))
        write_json(self.path/'manifest.json', meta)
        (self.path/'frames.jsonl').unlink()


class G1DCapture:
    id = 'g1d-unifolm-v1'
    raw_episode = Episode

    def check_root(self, root, simulated):
        root.mkdir(parents=True, exist_ok=True)
        marker = root/'.g1d-source'
        source = 'simulation' if simulated else 'hardware'
        if not marker.exists() and not any(root.iterdir()):
            marker.write_text(source)
        if not marker.exists() or marker.read_text() != source:
            raise ValueError('use a separate, empty G1-D dataset root for each source')

    def recover(self, root):
        # A crash between the raw directory rename and the quality write leaves
        # the operator decision in the raw manifest. Never replace an existing review.
        for manifest in (root/'raw').glob('*/episode_*/manifest.json'):
            episode = manifest.parent
            quality = root/'quality'/episode.parent.name/(episode.name+'.json')
            if not quality.exists():
                quality.parent.mkdir(parents=True, exist_ok=True)
                write_json(quality, json.loads(manifest.read_text()))

    def metadata(self, config, status):
        lab = status.get('lab', {})
        if (status.get('backend') != 'g1d' or lab.get('session_id') != config['session_id']
                or lab.get('record_ready') is not True):
            raise ValueError('G1-D session mismatch or not ready')
        return dict(session_id=config['session_id'], simulated=config['simulated'], capture_adapter=self.id)

    def record(self, c, raw):
        import zmq
        with zmq.Context.instance().socket(zmq.SUB) as sub:
            sub.setsockopt(zmq.SUBSCRIBE, b'g1d/v1')
            sub.setsockopt(zmq.RCVHWM, 5)
            sub.connect(c.config['telemetry_endpoint'])
            deadline = time.monotonic()+3
            while not c.stop_event.is_set():
                if time.monotonic() > deadline:
                    raise ValueError('G1-D telemetry timeout')
                if not sub.poll(40):
                    continue
                topic, header, *images = sub.recv_multipart()
                row = json.loads(header)
                if (topic != b'g1d/v1' or row['session_id'] != c.config['session_id']
                        or row['simulated'] is not c.config['simulated']
                        or not 0 <= time.monotonic_ns()-row['monotonic_ns'] <= 200_000_000):
                    raise ValueError('wrong or stale G1-D session')
                raw.append(row, images)
                if len(raw.rows) == 1:
                    c.recording_started(time.monotonic())
                c.counts = dict(frames=len(raw.rows), issues=sorted(raw.issues), sources=list(raw.sources))
                deadline = time.monotonic()+.3

    def summary(self, c):
        records = [json.loads(p.read_text()) for p in sorted((c.root/'quality').glob('*/*.json'))]
        return dict(records=records, root=str(c.root), free_gib=round(shutil.disk_usage(c.root).free/2**30, 1))

    def command(self, c, request):
        action = request['action']
        if action in ('export', 'retry_export'):
            if c.state not in ('idle', 'saved', 'discarded'):
                raise ValueError('finish recording and review first')
            c.exports.start(request['ids'] if action == 'export' else c.exports.retry(request['id']))
            return
        if c.state not in ('review', 'failed'):
            raise ValueError('finish recording first')
        path = c.root/'pending'/c.episode_id
        m = json.loads((path/'manifest.json').read_text())
        if action == 'save' and c.state != 'review':
            raise ValueError('failed recording cannot be marked successful')
        m['status'] = 'failed' if action == 'discard' else ('review' if m['issues'] else 'success')
        name = 'episode_%04d' % m['episode_index']
        raw = c.root/'raw'/m['task_id']/name
        quality = c.root/'quality'/m['task_id']/(name+'.json')
        raw.parent.mkdir(parents=True, exist_ok=True)
        quality.parent.mkdir(parents=True, exist_ok=True)
        write_json(path/'manifest.json', m)
        path.rename(raw)
        write_json(quality, m)
        c.state = 'saved' if action == 'save' else 'discarded'
