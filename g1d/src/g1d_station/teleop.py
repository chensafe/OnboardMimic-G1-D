"""Dual-controller relative alignment in the reduced G1-D arm base frame."""
import numpy as np
from scipy.spatial.transform import Rotation

# Unity right/up/forward -> robot forward/left/up (change of handedness).
BASIS = np.array([[0, 0, 1], [-1, 0, 0], [0, 1, 0]])


def fingers(trigger, squeeze):
    if not (0 <= trigger <= 1 and 0 <= squeeze <= 1):
        raise ValueError('invalid PICO trigger or grip')
    return [min(.98, max(0., 2*trigger-1)), min(.7, 2*trigger),
            min(.98, squeeze)] + [min(.98, trigger)]*3


def pose_matrix(pose):
    p = np.asarray(pose, dtype=float)
    if p.shape != (7,) or not np.isfinite(p).all() or not .99 <= np.linalg.norm(p[3:]) <= 1.01:
        raise ValueError('invalid controller pose')
    out = np.eye(4)
    out[:3, 3] = BASIS @ p[:3]
    out[:3, :3] = BASIS @ Rotation.from_quat(p[3:]).as_matrix() @ BASIS.T
    return out


class Follow:
    def __init__(self):
        self.stop()

    def stop(self):
        self.enabled = False
        self.origin = None

    def align(self, inputs, wrists):
        self.stop()
        if len(inputs) != 2 or len(wrists) != 2:
            raise ValueError('both controllers and wrists required')
        self.origin = [(pose_matrix(i['pose']), w.copy()) for i, w in zip(inputs, wrists)]

    def enable(self):
        if not self.origin or self.enabled:
            raise ValueError('align before enabling')
        self.enabled = True

    def targets(self, inputs):
        if not self.origin or len(inputs) != 2:
            raise ValueError('lost tracking or alignment')
        targets = []
        for i, (start, wrist) in zip(inputs, self.origin):
            current = pose_matrix(i['pose'])
            delta = current[:3, 3] - start[:3, 3]
            if np.linalg.norm(delta) > .45:
                raise ValueError('outside aligned workspace')
            target = wrist.copy()
            if np.linalg.norm(delta) > .002:
                target[:3, 3] += delta
            target[:3, :3] = current[:3, :3] @ start[:3, :3].T @ wrist[:3, :3]
            targets.append(target)
        return targets

    def step(self, inputs, q, solve):
        try:
            if not self.enabled:
                raise ValueError('follow disabled')
            sol = np.asarray(solve(self.targets(inputs), q), dtype=float)
            if sol.shape != (14,) or not np.isfinite(sol).all() or np.max(abs(sol-q)) > .35:
                raise ValueError('invalid or discontinuous IK')
            return sol, [fingers(i['trigger'], i['squeeze']) for i in inputs]
        except Exception:
            self.stop()
            raise


class ArmModel:
    """Same locked joints and 5 cm wrist-yaw offset as G1_29_ArmIK."""
    def __init__(self, urdf):
        import pinocchio as pin
        self.pin = pin
        model = pin.buildModelFromUrdf(str(urdf))
        names = [s+'_'+j+'_joint' for s in ('left', 'right') for j in
                 ('shoulder_pitch', 'shoulder_roll', 'shoulder_yaw', 'elbow',
                  'wrist_roll', 'wrist_pitch', 'wrist_yaw')]
        lock = [i for i in range(1, model.njoints) if model.names[i] not in names]
        self.model = pin.buildReducedModel(model, lock, pin.neutral(model))
        if list(self.model.names)[1:] != names or self.model.nq != 14:
            raise ValueError('unexpected G1-D joint order')
        self.data = self.model.createData()
        self.tip = pin.SE3(np.eye(3), np.array([.05, 0., 0.]))

    def fk(self, q):
        self.pin.forwardKinematics(self.model, self.data, np.asarray(q))
        return [(self.data.oMi[i]*self.tip).homogeneous.copy() for i in (7, 14)]

    def get_ee_pose6(self, q):
        return [np.r_[t[:3, 3], self.pin.rpy.matrixToRpy(t[:3, :3])] for t in self.fk(q)]

    def solve(self, targets, q):
        # Damped local Jacobian steps, seeded from measured joints, never from a stale solution.
        pin, model, data = self.pin, self.model, self.data
        x = q.copy()
        goals = [pin.SE3(t[:3, :3], t[:3, 3])*self.tip.inverse() for t in targets]
        for _ in range(16):
            pin.computeJointJacobians(model, data, x)
            errors = [pin.log6(data.oMi[j].actInv(goal)).vector for j, goal in zip((7, 14), goals)]
            if max(np.linalg.norm(e) for e in errors) < .001:
                return x
            jac = np.vstack([pin.getJointJacobian(model, data, j, pin.LOCAL) for j in (7, 14)])
            dx = jac.T @ np.linalg.solve(jac @ jac.T + .001*np.eye(12), np.concatenate(errors))
            x = np.clip(x + dx, model.lowerPositionLimit, model.upperPositionLimit)
        raise ValueError('dual arm IK did not converge')
