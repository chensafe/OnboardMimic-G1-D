import unittest
from unittest.mock import Mock

from onboardmimic.inputs.pico.receiver import Monitor, ROLES, SDKReader


class ControllerPoseTests(unittest.TestCase):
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
