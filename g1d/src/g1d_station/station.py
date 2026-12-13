"""Workstation control loop. HTTP handlers never publish targets."""
import json
from pathlib import Path
import secrets
import threading
import time
import cv2
import numpy as np
from onboardmimic.console.lab_embed import describe
from .cameras import CameraSet, jpeg, ROLES
from .teleop import ArmModel, Follow
from .robot import Robot, SIDES


def fields(q, hands, body, unifolm):
    result = dict(body=dict(qpos=list(body)), unifolm=unifolm)
    for i, side in enumerate(SIDES):
        result[side+'_arm'] = dict(qpos=q[7*i:7*i+7].tolist(), qvel=[], torque=[])
        result[side+'_ee'] = dict(qpos=list(map(float,hands[i])), qvel=[], torque=[])
    return result


def synthetic(hands):
    t = time.time()
    pose = [0.,0.,.77,0.,0.,0.,1.]
    shared = dict(timestamp=t, left_ee_pose_gripper_base=[.33,.1,.48,0.,0.,0.],
                  right_ee_pose_gripper_base=[.33,-.1,.48,0.,0.,0.],
                  left_fig6d=hands[0].tolist(), right_fig6d=hands[1].tolist(),
                  debug=dict(command_source='odom', height_source='state', synthetic=True))
    return (dict(shared, waist_state_joint=[0.]*3, state_base_pose=pose,
                 state_base_rot=[0.,0.,-1.,0.,0.,0.], lift_height=[.52],
                 valid=dict(ee_pose=True, base_pose=True, base_rot=True, lift_height=True)),
            dict(shared, waist_action_joint=[0.]*3, action_base_pose=pose, base_command=[0.,0.,0.,.52],
                 valid=dict(ee_pose=True, base_command=True, action_base_pose=True)))


class Station:
    workstation = True

    def __init__(self, config, session):
        self.session = session
        self.mode = config['mode']
        if self.mode not in ('simulate','preview','hardware'):
            raise ValueError('unknown deployment mode')
        self.sim = self.mode == 'simulate'
        self.token = secrets.token_urlsafe(32)
        self.lab_embed = describe('http://127.0.0.1:%d/embed'%config.get('lab_port',8773))
        self.static = Path(__file__).parent/'static'
        self.lock = threading.RLock()
        self.cameras = CameraSet()
        self.follow = Follow()
        self.last = self.frame_time = 0
        self.error = 'waiting for devices'
        self.inputs = None
        self.source = None
        self.stamps = []
        self.robot = None
        if self.sim:
            self.samples = []
            for i, role in enumerate(ROLES):
                img = np.full((480,640,3), (47+i*9,34+i*10,21+i*7), np.uint8)
                for x in range(0,640,40): cv2.line(img,(x,0),(x,480),(74,63,47))
                for y in range(0,480,40): cv2.line(img,(0,y),(640,y),(74,63,47))
                cv2.drawMarker(img,(320,240),(152,223,126),cv2.MARKER_CROSS,80,2)
                cv2.putText(img, 'SIM  /  '+role, (32,440), cv2.FONT_HERSHEY_SIMPLEX,.9,(218,223,226),2)
                self.samples.append(jpeg(img))
        else:
            self.pico = Path(config['pico_status_file'])
            self.model = ArmModel(Path(config['xr'])/'assets/g1/g1_body29_hand14.urdf')
            self.robot = Robot(config, self.model)

    def read_inputs(self):
        if self.sim:
            return [dict(pose=[0.,0.,0.,0.,0.,0.,1.], trigger=0., squeeze=0.) for _ in SIDES]
        data = json.loads(self.pico.read_text())
        now = time.monotonic_ns()
        updated = data['updated_monotonic_ns']
        if (data['data_source'] != 'sdk' or data['receiver_running'] is not True
                or not 0 <= now-updated <= 100_000_000):
            raise ValueError('PICO receiver stale')
        inputs, stamps = [], []
        for side in SIDES:
            stream = data['streams'][side+'_controller']
            if (not stream['fresh'] or not 0 <= stream['age_ms']+(now-updated)/1e6 <= 100
                    or not {'squeeze','pose','trigger'} <= set(stream['payload'] or {})):
                raise ValueError('missing '+side+' controller pose or grip')
            inputs.append(stream['payload'])
            stamps.append(stream['source_timestamp_ns'])
        session = data['receiver_session']
        changed = self.source is not None and (session != self.source or any(a < b for a,b in zip(stamps,self.stamps)))
        self.source, self.stamps = session, stamps
        if changed:
            raise ValueError('PICO reconnected')
        return inputs

    def fault(self, reason):
        with self.lock:
            self.follow.stop()
            self.inputs = None
            self.error = str(reason)

    def status(self):
        with self.lock:
            now = time.monotonic_ns()
            ready = self.inputs is not None and now-self.last < 100_000_000
            active = ready and self.follow.enabled
            ages, cameras_ready = self.cameras.status()
            return dict(backend='g1d', robot_id='unitree_g1d', state='active' if active else 'stopped',
                        input_mode='PICO', mode=self.mode, aligned=self.follow.origin is not None,
                        ready=ready, error=self.error or self.cameras.error,
                        camera_ms=[round(v, 1) if v is not None else None for v in ages], inputs=self.inputs if ready else None,
                        lab=dict(session_id=self.session, record_ready=active and cameras_ready))

    def command(self, request):
        with self.lock:
            action = request.get('action')
            if action == 'stop':
                self.follow.stop()
            elif not self.status()['ready']:
                raise ValueError('devices not ready')
            elif action == 'align' and not self.follow.enabled:
                wrists = [np.eye(4), np.eye(4)] if self.sim else self.model.fk(self.q)
                self.follow.align(self.inputs, wrists)
            elif action == 'enable' and self.mode != 'preview':
                if not self.cameras.ready():
                    raise ValueError('four fresh cameras required')
                if not self.sim:
                    self.robot.output.check_owner()
                self.follow.enable()
                if not self.sim:
                    self.robot.output.last_arm = None
            else:
                raise ValueError('unsupported command or read-only preview')
            return self.status()

    def tick(self):
        with self.lock:
            now = time.monotonic_ns()
            if self.follow.enabled and not self.sim and now-self.last > 30_000_000:
                raise ValueError('control loop stalled')
            if self.sim:
                self.cameras.update(0, self.samples, now)
                body, hands = np.zeros(35), np.zeros((2,6))
            else:
                body, hands = self.robot.feedback.read()
            self.inputs = self.read_inputs()
            self.q = body[15:29]
            dt = min(.01, (now-self.last)/1e9)
            self.last, self.error = now, ''
            if not self.follow.enabled:
                return
            if not self.cameras.ready():
                raise ValueError('camera stale')
            solve = (lambda targets, q: q) if self.sim else self.model.solve
            sol, target = self.follow.step(self.inputs, self.q, solve)
            sent = None
            if not self.sim:
                sent = self.robot.output.send(body, hands, sol, target, self.robot.feedback.mode, dt, now+20_000_000)
            if now-self.frame_time < 30_000_000:
                return
            views = self.cameras.take()
            if not views:
                return
            self.frame_time = now
            stamps, images, captured_ns = views
            state, action = synthetic(hands) if self.sim else self.robot.recorder.build(
                self.q, sol, *hands, *target, current_body_state=body)
            row = dict(session_id=self.session, simulated=self.sim, monotonic_ns=captured_ns, cameras=stamps,
                       states=fields(self.q, hands, body, state), actions=fields(sol, target, action['waist_action_joint'], action),
                       controller_timestamp_ns=self.stamps, dispatched=sent)
            return row, images
