import copy
import tempfile
import time
import unittest
from pathlib import Path
import cv2
import numpy as np
from g1d_station.cameras import split_head, CameraSet
from g1d_station.robot import Feedback, limited
from g1d_station.station import Station
from onboardmimic_lab.adapters.g1d_capture import validate_frame


class StationTests(unittest.TestCase):
    def test_stereo_and_stale(self):
        image = np.zeros((480,1280,3), np.uint8)
        image[:,640:] = 255
        left, right = split_head(cv2.imencode('.jpg', image)[1].tobytes())
        self.assertNotEqual(left, right)
        cameras = CameraSet()
        cameras.update(0, [left, right], 100)
        self.assertIsNone(cameras.take(100))
        cameras.update(2, [left], 100)
        cameras.update(3, [right], 100)
        self.assertIsNotNone(cameras.take(100))
        self.assertIsNone(cameras.take(101))
        self.assertFalse(cameras.ready(200000000))

    def test_stale_hand_and_rate_limit(self):
        fb = Feedback()
        fb.update('body', [0]*35, 100, 3)
        fb.update('left', [0]*6, 100)
        self.assertRaises(ValueError, fb.read, 100)
        fb.update('right', [0]*6, 100)
        fb.read(100)
        fb.update('body', [0]*35, 200000000, 3)
        self.assertRaises(ValueError, fb.read, 200000000)
        self.assertAlmostEqual(limited(np.zeros(14), np.ones(14), .004)[0], .002)

    def test_preview_and_disconnect(self):
        s = Station({'mode':'simulate'}, 'x'*32)
        self.assertRaises(ValueError, s.command, {'action':'enable'})
        s.tick()
        self.assertFalse(s.status()['lab']['record_ready'])
        s.command({'action':'align'})
        s.command({'action':'enable'})
        row, images = s.tick()
        self.assertTrue(row['simulated'])
        self.assertFalse(validate_frame(row, images))
        self.assertRaises(ValueError, validate_frame, row, images, row)
        self.assertRaises(ValueError, validate_frame, row, images[:-1])
        bad = copy.deepcopy(row)
        bad['states']['left_ee']['qpos'] = []
        self.assertRaises(ValueError, validate_frame, bad, images)
        row['actions']['unifolm']['valid']['ee_pose'] = False
        self.assertIn('actions.ee_pose', validate_frame(row, images))
        s.fault('tracking lost')
        s.tick()
        self.assertRaises(ValueError, s.command, {'action':'enable'})
        self.assertFalse(s.status()['lab']['record_ready'])
