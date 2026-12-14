import copy
import json
import time
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock
import cv2
import numpy as np
from g1d_station.cameras import split_head, CameraSet
from g1d_station.robot import Feedback, limited
from g1d_station.station import Station
from onboardmimic_lab.adapters.g1d_capture import Episode, validate_frame
from onboardmimic_lab.controller_input import read_controllers
from onboardmimic_lab.dataset_io import write_json
from onboardmimic_lab.g1d_export import Batches
from onboardmimic.inputs.pico.receiver import Monitor, write_status


class StationTests(unittest.TestCase):
    def test_export_rejects_inconsistent_snapshot_before_conversion(self):
        station = Station({'mode':'simulate'}, 'x'*32)
        station.tick()
        station.command({'action':'align'})
        station.command({'action':'enable'})
        frame, images = station.tick()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            episode = Episode(root/'raw/pick/episode_0000', dict(
                id='a', task_id='pick', episode_index=0, task='pick', task_name='cup',
                simulated=True, session_id=station.session))
            for i in range(31):
                row = copy.deepcopy(frame)
                row['monotonic_ns'] += i*33_333_333
                for camera in row['cameras']:
                    camera.update(received_ns=row['monotonic_ns'], source=row['monotonic_ns'])
                for key in ('states', 'actions'):
                    row[key]['unifolm']['timestamp'] += i/30
                episode.append(row, images)
            episode.finish(None)
            episode.meta['status'] = 'success'
            write_json(episode.path/'manifest.json', episode.meta)
            (root/'quality/pick').mkdir(parents=True)
            write_json(root/'quality/pick/episode_0000.json', episode.meta)
            batches = Batches(root, dict(training=tmp, xr=tmp, python='unused'))
            path = episode.path/'data.json'
            original = json.loads(path.read_text())
            for problem in ('frame count', 'session', 'source', 'manifest'):
                with self.subTest(problem=problem):
                    data = copy.deepcopy(original)
                    if problem == 'frame count':
                        data['data'].pop()
                    elif problem == 'session':
                        data['data'][0]['session_id'] = 'other'
                    elif problem == 'source':
                        data['info']['simulated'] = False
                    else:
                        write_json(episode.path/'manifest.json', dict(episode.meta, id='other'))
                    write_json(path, data)
                    batches.start(['a'])
                    batches.close()
                    job = batches.status()[-1]
                    self.assertEqual(job['state'], 'failed')
                    self.assertEqual(job['stage'], 'snapshot')
                    self.assertIn(problem, job['error'])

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
        self.assertTrue(cameras.ready(100000100))
        self.assertFalse(cameras.ready(100000101))
        self.assertFalse(cameras.ready(99))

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

    def test_camera_arrival_during_tick(self):
        s = Station({'mode':'simulate'}, 'x'*32)
        s.tick()
        s.command({'action':'align'})
        s.command({'action':'enable'})
        inputs = s.inputs
        def during_read():
            s.cameras.update(2, s.samples[2:3], time.monotonic_ns())
            return inputs
        s.read_inputs = during_read
        row, images = s.tick()
        self.assertFalse(validate_frame(row, images))
        self.assertGreaterEqual(row['monotonic_ns'], row['cameras'][2]['received_ns'])

    def test_feedback_and_controller_snapshot_times(self):
        s = Station({'mode':'simulate'}, 'x'*32)
        s.tick()
        stream = dict(payload=s.inputs[0], source_timestamp_ns=1, fresh=True, age_ms=0)
        packet = dict(data_source='sdk', receiver_running=True, receiver_session='abc',
                      streams=dict(left_controller=stream, right_controller=stream))
        s.sim = False
        s.robot = Mock()
        s.robot.feedback = Feedback()
        s.pico = Mock()
        def receive():
            return json.dumps(dict(packet, updated_monotonic_ns=time.monotonic_ns()))
        s.pico.read_text.side_effect = receive
        fb = s.robot.feedback
        fb.update('body', [0]*35, time.monotonic_ns(), 1)
        for side in ('left','right'):
            fb.update(side, [0]*6, time.monotonic_ns())
        s.tick()
        self.assertTrue(s.status()['ready'])
        packet['receiver_session'] = 'def'
        with self.assertRaisesRegex(ValueError, 'reconnected'):
            s.tick()
        stream['age_ms'] = 101
        with self.assertRaisesRegex(ValueError, 'missing left'):
            s.tick()
        s.robot.output.send.assert_not_called()

    def test_dual_controller_station_and_record_shortcut(self):
        s = Station({'mode':'simulate'}, 'x'*32)
        s.sim = False
        monitor = Monitor({}, controllers_only=True)
        sample = {side+'_controller': dict(timestamp_ns=i+10, pose=[i,0,0,0,0,0,1],
                                          trigger=.2+i*.5, squeeze=.4, primary=bool(i))
                  for i, side in enumerate(('left','right'))}
        with tempfile.TemporaryDirectory() as tmp:
            s.pico = Path(tmp)/'pico.json'
            def publish(elapsed):
                status = monitor.ingest(sample, elapsed)
                write_status(s.pico, dict(status, data_source='sdk', receiver_running=True))
            publish(0)
            inputs = s.read_inputs()
            self.assertEqual(s.stamps, [10,11])
            self.assertEqual([i['trigger'] for i in inputs], [.2,.7])
            buttons = read_controllers(s.pico)
            self.assertTrue(buttons['right']['primary'])
            self.assertFalse(buttons['left']['primary'])
            s.follow.align(inputs, [np.eye(4),np.eye(4)])
            s.follow.enable()
            sample['right_controller']['timestamp_ns'] += 1
            publish(.101)
            with self.assertRaisesRegex(ValueError, 'missing left') as error:
                s.read_inputs()
            s.fault(error.exception)
            self.assertFalse(s.follow.enabled)
            self.assertIsNone(s.follow.origin)
            self.assertNotIn('left', read_controllers(s.pico))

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
