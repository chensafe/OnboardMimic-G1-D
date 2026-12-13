import unittest
import numpy as np
from g1d_station.teleop import Follow, fingers, pose_matrix


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.follow = Follow()
        self.pose = dict(pose=[0, 0, 0, 0, 0, 0, 1], trigger=0, squeeze=0)
        self.inputs = [self.pose, self.pose.copy()]
        self.q = np.zeros(14)
        self.fk = lambda q: [np.eye(4), np.eye(4)]

    def test_mapping(self):
        self.assertEqual(fingers(.5, .3), [0, .7, .3, .5, .5, .5])
        self.assertEqual(fingers(1, 1), [.98, .7, .98, .98, .98, .98])
        self.assertRaises(ValueError, fingers, -1, 0)
        self.assertRaises(ValueError, pose_matrix, [0]*7)

    def test_manual_alignment_and_fault_latch(self):
        f = self.follow
        self.assertRaises(ValueError, f.enable)
        f.align(self.inputs, self.fk(self.q))
        self.assertFalse(f.enabled)
        f.enable()
        def solve(targets, q):
            np.testing.assert_allclose(targets[0], np.eye(4))
            return q
        np.testing.assert_array_equal(f.step(self.inputs, self.q, solve)[0], self.q)
        self.pose['pose'][2] = .01
        self.assertAlmostEqual(f.targets(self.inputs)[0][0, 3], .01)
        for value in (np.full(14, np.nan), np.ones(14), None):
            f.align(self.inputs, self.fk(self.q))
            f.enable()
            with self.assertRaises(ValueError):
                f.step(self.inputs, self.q, lambda targets, q: value)
            self.assertFalse(f.enabled)
            self.assertRaises(ValueError, f.enable)
        f.align(self.inputs, self.fk(self.q))
        f.enable()
        self.pose['pose'][2] = 1
        self.assertRaises(ValueError, f.step, self.inputs, self.q, solve)
        self.assertFalse(f.enabled)
