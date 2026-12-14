import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from onboardmimic.inputs.pico import receiver
from onboardmimic.inputs.pico.receiver import Monitor, ROLES, SDKReader


class ControllerPoseTests(unittest.TestCase):
    def controllers(self):
        return SimpleNamespace(
            get_left_controller_timestamp_ns=lambda: 41, get_right_controller_timestamp_ns=lambda: 42,
            get_left_controller_pose=lambda: [-.2, 1, 0, 0, 0, 0, 1],
            get_right_controller_pose=lambda: [.2, 1, 0, 0, 0, 0, 1],
            get_left_trigger=lambda: .1, get_right_trigger=lambda: .9,
            get_left_grip=lambda: .4, get_right_grip=lambda: .6,
            get_X_button=lambda: False, get_A_button=lambda: True)

    def test_controller_only_without_body_sdk_or_tracker_config(self):
        sdk = self.controllers()
        reader = SDKReader(sdk, controllers_only=True)
        monitor = Monitor({}, controllers_only=True)
        sample = reader.read()
        self.assertEqual(set(sample), {'left_controller', 'right_controller'})
        status = monitor.ingest(sample, 0)
        self.assertEqual(status['missing_roles'], [])
        self.assertTrue(status['dual_controller_ready'])
        self.assertFalse(status['five_tracker_capture_ready'])
        self.assertFalse(status['body_capture_ready'])
        left, right = (status['streams'][s+'_controller']['payload'] for s in ('left', 'right'))
        self.assertEqual(left, dict(pose=sdk.get_left_controller_pose(), trigger=.1, squeeze=.4, primary=False))
        self.assertEqual(right, dict(pose=sdk.get_right_controller_pose(), trigger=.9, squeeze=.6, primary=True))
        sdk.get_right_grip = lambda: float('nan')
        sdk.get_right_controller_timestamp_ns = lambda: 43
        self.assertFalse(monitor.ingest(reader.read(), .01)['streams']['right_controller']['fresh'])
        sdk.get_right_grip = lambda: .6
        sdk.get_right_controller_timestamp_ns = lambda: 44
        status = monitor.ingest(reader.read(), .101)
        self.assertFalse(status['dual_controller_ready'])
        self.assertFalse(status['streams']['left_controller']['fresh'])
        self.assertTrue(status['streams']['right_controller']['fresh'])

    def test_slow_sdk_read_does_not_renew_controller_freshness(self):
        sdk = self.controllers()
        sdk.init, sdk.close = Mock(), Mock()
        clock = Mock()
        clock.monotonic.return_value = 1.
        clock.monotonic_ns.return_value = 1_000_000_000
        clock.time.return_value = 1.
        def slow_grip():
            clock.monotonic.return_value = 1.12
            clock.monotonic_ns.return_value = 1_120_000_000
            return .6
        sdk.get_right_grip = slow_grip
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'pico.json'
            argv = ['receiver', '--source', 'sdk', '--controllers-only', '--status', str(path), '--duration', '.1']
            snapshots = []
            clock.sleep.side_effect = lambda _: snapshots.append(json.loads(path.read_text()))
            with patch('sys.argv', argv), patch.object(receiver, 'time', clock), \
                    patch.object(receiver.importlib, 'import_module', return_value=sdk):
                receiver.main()
            status, = snapshots
            left = status['streams']['left_controller']
            self.assertEqual(left['age_ms'], 120)
            self.assertFalse(status['dual_controller_ready'])
            self.assertIsNone(left['payload'])
            self.assertFalse(json.loads(path.read_text())['receiver_running'])

    def test_missing_controller_sdk_method_is_reported(self):
        for name in ('get_left_controller_timestamp_ns', 'get_right_grip', 'get_A_button'):
            sdk = self.controllers()
            delattr(sdk, name)
            with self.assertRaisesRegex(RuntimeError, name):
                SDKReader(sdk, controllers_only=True)

    def test_optional_pose_and_grip_without_trackers(self):
        sdk = Mock()
        sdk.get_left_controller_timestamp_ns.return_value = 42
        sdk.get_left_trigger.return_value = .25
        sdk.get_X_button.return_value = True
        sdk.get_left_controller_pose.return_value = [0, 1, 2, 0, 0, 0, 1]
        sdk.get_left_grip.return_value = .75
        monitor = Monitor({'roles': dict.fromkeys(ROLES, '')})
        status = monitor.ingest(SDKReader(sdk).read(), 0)
        left = status['streams']['left_controller']
        self.assertEqual(left['source_timestamp_ns'], 42)
        self.assertEqual(left['payload']['squeeze'], .75)
        self.assertEqual(left['payload']['pose'], sdk.get_left_controller_pose.return_value)
        self.assertFalse(status['five_tracker_capture_ready'])
        for i, bad in enumerate((float('nan'), 2, None)):
            sdk.get_left_grip.return_value = bad
            sdk.get_left_controller_timestamp_ns.return_value = 43 + i
            left = monitor.ingest(SDKReader(sdk).read(), .01)['streams']['left_controller']
            self.assertEqual(left['payload'], {'primary': True, 'trigger': .25})
        sdk.get_left_controller_pose.side_effect = RuntimeError('old SDK')
        sdk.get_left_controller_timestamp_ns.return_value = 100
        left = monitor.ingest(SDKReader(sdk).read(), .02)['streams']['left_controller']
        self.assertEqual(left['payload'], {'primary': True, 'trigger': .25})
