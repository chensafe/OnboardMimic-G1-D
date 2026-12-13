"""Offline dual-controller tracking check. Inputs, feedback and writers stay in memory."""
import argparse
from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET
from unittest.mock import Mock

import mujoco as mj
import numpy as np
from scipy.spatial.transform import Rotation

from g1d_station.robot import Output
from g1d_station.teleop import ArmModel, Follow


def plant(path, names):
    root = ET.parse(path).getroot()
    # Preserve link inertias. The G1-D reference hand is not the BrainCo hand.
    for link in root.findall('link'):
        for child in list(link):
            if child.tag in ('visual', 'collision'):
                link.remove(child)
    for joint in root.findall('joint'):
        if joint.get('name') not in names:
            joint.set('type', 'fixed')
    model = mj.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'))
    assert [model.joint(i).name for i in range(model.njnt)] == names
    model.opt.timestep = .0005
    return model


def wrists(data):
    mj.mj_kinematics(data.model, data)
    result = []
    for side in ('left', 'right'):
        body = data.body(side+'_wrist_yaw_link')
        rot = body.xmat.reshape(3,3)
        result.append(body.xpos + .05*rot[:,0])
    return np.array(result)


def controls(t):
    # A smooth reach and return, with independent finger and wrist inputs.
    a = .5 - .5*np.cos(2*np.pi*min(t/6, 1.))
    return [dict(pose=[sign*.015*a, .02*a, .035*a, *Rotation.from_rotvec([0, sign*.08*a, 0]).as_quat()],
                 trigger=a*grip, squeeze=a*(1-grip)) for sign, grip in ((-1,.8), (1,.4))]


def simulate(xr, urdf):
    arm = ArmModel(xr/'assets/g1/g1_body29_hand14.urdf')
    model = plant(urdf, list(arm.model.names)[1:])
    data = mj.MjData(model)
    data.qpos[:] = [-.85,.2,0,-.1,.1,.05,0, -.85,-.2,0,-.1,-.1,.05,0]
    mj.mj_forward(model, data)
    start = wrists(data)
    initial = arm.fk(data.qpos)
    origin = start - np.array([w[:3,3] for w in initial])
    np.testing.assert_allclose(origin[0], origin[1], atol=1e-6)
    np.testing.assert_allclose(data.qfrc_bias, arm.pin.computeGeneralizedGravity(arm.model, arm.data, data.qpos), atol=1e-5)
    follow = Follow()
    follow.align(controls(0), initial)
    follow.enable()
    # Exercise the real command computation without constructing a DDS participant.
    output = SimpleNamespace(model=arm, sequence=0, last_arm=None, check_owner=Mock(), crc=Mock(),
                             arm=SimpleNamespace(motor_cmd=[SimpleNamespace() for _ in range(35)]),
                             hands=[SimpleNamespace(cmds=[SimpleNamespace() for _ in range(6)]) for _ in range(2)],
                             writers=[Mock() for _ in range(3)])
    body, hands = np.zeros(35), np.zeros((2,6))
    previous = data.qpos.copy()
    errors, angles = [], []
    for i in range(1750):
        inputs = controls(i*.004)
        body[15:29] = data.qpos
        sol, target = follow.step(inputs, data.qpos, arm.solve)
        msg = Output.send(output, body, hands, sol, target, 0, .004, float('inf'))
        assert np.max(np.abs(np.array(msg['arm'])-previous)) <= .00200001
        previous = np.array(msg['arm'])
        assert np.max(np.abs(np.array(msg['hands'])-hands)) <= .00400001
        hands = np.array(msg['hands'])
        if i == 750:
            np.testing.assert_allclose(hands, [[.6,.7,.2,.8,.8,.8],[0,.7,.6,.4,.4,.4]], atol=.005)
        cmds = output.arm.motor_cmd[15:29]
        kp,kd,q,tau = np.array([(j.kp,j.kd,j.q,j.tau) for j in cmds]).T
        for _ in range(8):
            data.qfrc_applied[:] = kp*(q-data.qpos)-kd*data.qvel+tau
            mj.mj_step(model, data)
        assert np.all(data.qpos >= model.jnt_range[:,0]) and np.all(data.qpos <= model.jnt_range[:,1])
        targets = follow.targets(inputs)
        desired = np.array([t[:3,3] for t in targets]) + origin
        errors.append(np.linalg.norm(wrists(data)-desired, axis=1)*1000)
        for side, ref in zip(('left', 'right'), targets):
            rotation = data.body(side+'_wrist_yaw_link').xmat.reshape(3,3)
            angles.append(np.degrees(Rotation.from_matrix(rotation.T @ ref[:3,:3]).magnitude()))
    print('Simulated seconds', round(data.time, 3), 'steps', output.sequence)
    print('Left/right tracking error in mm (median, 95th percentile, max)')
    print(np.percentile(errors, [50,95,100], axis=0).round(3))
    print('Return error in mm', np.round(errors[-1], 3))
    print('Peak orientation error in degrees', round(max(angles), 3))
    assert np.max(errors) < 10 and max(errors[-1]) < 2 and max(angles) < 2
    body[15] += .1
    with np.testing.assert_raises_regex(ValueError, 'feedback lag'):
        Output.send(output, body, hands, sol, target, 0, .004, float('inf'))
    assert all(w.write.call_count == 1750 for w in output.writers)
    for inputs in (controls(0)[:1], controls(0)):
        try:
            follow.step(inputs, data.qpos, arm.solve)
        except ValueError:
            assert not follow.enabled and follow.origin is None
        else:
            raise AssertionError('lost tracking must latch a stop until manual realignment')
    # Near extension this reach must stop instead of publishing an invalid IK result.
    q = np.array([-1.5,.2,0,.5,.1,.05,0, -1.5,-.2,0,.5,-.1,.05,0])
    follow.align(controls(0), arm.fk(q))
    follow.enable()
    try:
        for i in range(61):
            q, _ = follow.step(controls(i*.05), q, arm.solve)
    except ValueError as exc:
        assert 'IK' in str(exc) and not follow.enabled and follow.origin is None
    else:
        raise AssertionError('expected unreachable target to stop following')
    print('PASS tracking, hand targets, limits, tracking loss and unreachable target')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('run this check without Python optimization')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--xr', type=Path, required=True)
    parser.add_argument('--g1d-urdf', type=Path, required=True)
    args = parser.parse_args()
    simulate(args.xr, args.g1d_urdf)
