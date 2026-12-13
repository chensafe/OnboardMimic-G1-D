"""G1-D feedback and optional, explicitly commissioned DDS output."""
import threading
import time
import numpy as np

SIDES = ('left', 'right')


def limited(q, target, dt):
    delta = target-q
    return q + delta/max(1., np.max(abs(delta))/(.5*min(dt, .01)))


class Feedback:
    def __init__(self):
        self.values = {}
        self.lock = threading.Lock()
        self.tick = None
        self.mode = None
        self.fault = ''

    def update(self, key, values, now, tick=None, mode=None):
        with self.lock:
            if key == 'body':
                if self.tick is not None and tick <= self.tick:
                    if tick < self.tick:
                        self.fault = 'robot clock regressed, restart station'
                    return
                if self.mode is not None and mode != self.mode:
                    self.fault = 'robot mode changed, restart station'
                self.tick, self.mode = tick, mode
            self.values[key] = now, np.asarray(values, dtype=float)

    def read(self, now=None):
        with self.lock:
            if now is None:
                now = time.monotonic_ns()
            if self.fault:
                raise ValueError(self.fault)
            result = []
            for key in ('body', *SIDES):
                stamp, value = self.values.get(key, (0, None))
                if value is None or not 0 <= now-stamp <= 100_000_000:
                    raise ValueError('missing or stale '+key+' feedback')
                if value.shape != ((35,) if key == 'body' else (6,)) or not np.isfinite(value).all():
                    raise ValueError('invalid '+key+' feedback')
                if key != 'body' and (value.min() < 0 or value.max() > 1):
                    raise ValueError('invalid BrainCo feedback')
                result.append(value)
            return result[0], np.stack(result[1:])


class Robot:
    def __init__(self, config, model):
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelSubscriber
        from unitree_sdk2py.idl.unitree_hg.msg.dds_ import LowState_
        from unitree_sdk2py.idl.unitree_go.msg.dds_ import MotorStates_
        from teleop.utils.unifolm_recorder import UnifolmRecorderAdapter
        ChannelFactoryInitialize(0, config['interface'])
        self.feedback = Feedback()
        self.recorder = UnifolmRecorderAdapter(model)
        self.subs = [ChannelSubscriber('rt/lowstate', LowState_)]
        self.subs[0].Init(self.body)
        for side in SIDES:
            sub = ChannelSubscriber(f'rt/brainco/{side}/state', MotorStates_)
            sub.Init(lambda msg, side=side: self.feedback.update(side, [s.q for s in msg.states], time.monotonic_ns()))
            self.subs.append(sub)
        self.output = Output(model) if config['mode'] == 'hardware' else None

    def body(self, msg):
        if any(m.motorstate for m in msg.motor_state[15:29]):
            self.feedback.fault = 'arm motor fault, inspect before restart'
        self.feedback.update('body', [s.q for s in msg.motor_state], time.monotonic_ns(), msg.tick, msg.mode_machine)

    def close(self):
        for sub in self.subs:
            sub.Close()
        self.recorder.close()


class Output:
    topics = ('rt/lowcmd', 'rt/brainco/left/cmd', 'rt/brainco/right/cmd')

    def __init__(self, model):
        from cyclonedds.builtin import BuiltinDataReader, BuiltinTopicDcpsPublication
        from cyclonedds.domain import DomainParticipant
        from cyclonedds.pub import DataWriter
        from cyclonedds.topic import Topic
        from unitree_sdk2py.idl.unitree_hg.msg.dds_ import LowCmd_
        from unitree_sdk2py.idl.unitree_go.msg.dds_ import MotorCmds_
        from unitree_sdk2py.idl.default import unitree_hg_msg_dds__LowCmd_, unitree_go_msg_dds__MotorCmd_
        from unitree_sdk2py.utils.crc import CRC
        self.model, self.crc = model, CRC()
        self.participant = DomainParticipant(0)
        self.discovery = BuiltinDataReader(self.participant, BuiltinTopicDcpsPublication)
        self.writers = [DataWriter(self.participant, Topic(self.participant, topic, msg))
                        for topic, msg in zip(self.topics, (LowCmd_, MotorCmds_, MotorCmds_))]
        self.own = {writer.get_guid() for writer in self.writers}
        self.discovered = set()
        self.since = time.monotonic()
        self.arm = unitree_hg_msg_dds__LowCmd_()
        self.hands = [MotorCmds_([unitree_go_msg_dds__MotorCmd_() for _ in range(6)]) for _ in SIDES]
        self.sequence = 0
        self.last_arm = None

    def check_owner(self):
        for info in self.discovery.take(1024):
            if info.topic_name in (*self.topics, 'rt/arm_sdk'):
                self.discovered.add(info.key)
        if self.discovered - self.own:
            raise ValueError('other motion publisher observed, restart after resolving conflict')
        if self.discovered != self.own or time.monotonic()-self.since < 2:
            raise ValueError('waiting for DDS ownership verification')

    def send(self, body, hands, sol, target, mode, dt, deadline):
        self.check_owner()
        measured = body[15:29]
        previous = measured if self.last_arm is None else self.last_arm
        q = limited(previous, sol, dt)
        if np.max(abs(q-measured)) > .05:
            raise ValueError('arm feedback lag')
        if np.any(q < self.model.model.lowerPositionLimit) or np.any(q > self.model.model.upperPositionLimit):
            raise ValueError('arm limit')
        tau = self.model.pin.computeGeneralizedGravity(self.model.model, self.model.data, q)
        if not np.isfinite(tau).all() or np.any(abs(tau) > self.model.model.effortLimit):
            raise ValueError('invalid gravity compensation')
        self.arm.mode_machine = mode
        for i, joint in enumerate(self.arm.motor_cmd[15:29]):
            joint.mode, joint.q, joint.tau = 1, float(q[i]), float(tau[i])
            joint.kp, joint.kd = (40., 1.5) if i%7 >= 4 else (80., 3.)
        self.arm.crc = self.crc.Crc(self.arm)
        bounded = hands + np.clip(np.asarray(target)-hands, -dt, dt)
        for msg, values in zip(self.hands, bounded):
            for cmd, value in zip(msg.cmds, values):
                cmd.q, cmd.dq = float(value), 1.
        for writer, msg in zip(self.writers, (self.arm, *self.hands)):
            if time.monotonic_ns() > deadline:
                raise ValueError('missed output deadline')
            writer.write(msg)
        self.last_arm = q
        self.sequence += 1
        return dict(sequence=self.sequence, arm=q.tolist(), hands=bounded.tolist(), sent_ns=time.monotonic_ns())
