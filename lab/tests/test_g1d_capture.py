import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from onboardmimic_lab.collection import Collector, validate_config
from onboardmimic_lab.adapters.capture import capture_adapter


class G1DTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = dict(root=str(self.root), capture_adapter='g1d-unifolm-v1',
                           telemetry_endpoint='tcp://127.0.0.1:19212', same_host=True,
                           session_id='a'*32, simulated=True)

    def test_config_and_ownership(self):
        config = validate_config(self.config)
        adapter = capture_adapter(config)
        self.assertRaises(ValueError, adapter.metadata, config, {'backend': 'sonic'})
        self.assertRaises(ValueError, validate_config, dict(config, session_id=''))
        self.assertRaises(ValueError, validate_config, dict(config, telemetry_endpoint='tcp://host:23'))
        self.assertRaises(ValueError, capture_adapter, {'capture_adapter': 'g1d'})
        (self.root/'meta').mkdir()
        self.assertRaises(ValueError, Collector, config, lambda: {})

    def test_shortcut_stop_requires_review_and_never_selects_planner(self):
        c = Collector(validate_config(self.config), lambda: {}, worker=lambda raw: None)
        self.addCleanup(c.close)
        self.assertRaises(ValueError, Collector, dict(self.config, capture_adapter='reference-v1'), lambda: {})
        c.controllers.enabled = True
        c.state = 'recording'
        for stamp, pressed in enumerate((False, True, True)):
            sample = dict(stamp=stamp, primary=pressed)
            c.controllers.tick(dict(left=sample, right=sample), now=stamp*.08)
        self.assertEqual(c.state, 'stopping')
        self.assertIsNone(c.controllers.save_episode)
        self.assertFalse(c.controllers.error)

    def test_shortcut_status_written_during_read(self):
        from onboardmimic_lab.controller_input import read_controllers
        def receive():
            stream = dict(fresh=True, age_ms=0, source_timestamp_ns=1, payload=dict(trigger=0, primary=True))
            return json.dumps(dict(data_source='sdk', receiver_running=True, streams=dict(right_controller=stream),
                                   updated_monotonic_ns=time.monotonic_ns()))
        with patch.object(Path, 'read_text', side_effect=receive):
            self.assertTrue(read_controllers('pico.json')['right']['primary'])

    def test_interrupted_save_is_reviewable_and_quality_can_be_rebuilt(self):
        from onboardmimic_lab.dataset_io import write_json
        config = validate_config(self.config)
        c = Collector(config, lambda: {})
        c.close()
        task, eid = 'b'*32, 'c'*32
        meta = dict(task_id=task, id=eid, episode_index=0, status='success', task='pick', issues=[])
        pending = self.root/'pending'/eid
        pending.mkdir()
        write_json(pending/'manifest.json', meta)
        write_json(pending/'data.json', dict(data=[]))
        c = Collector(config, lambda: {})
        try:
            self.assertEqual(c.command(dict(action='select', id=eid))['state'], 'review')
            self.assertEqual(c.command(dict(action='save'))['state'], 'saved')
        finally:
            c.close()
        quality = self.root/'quality'/task/'episode_0000.json'
        quality.unlink()
        c = Collector(config, lambda: {})
        self.addCleanup(c.close)
        self.assertEqual(c.status()['records'], [meta])
        self.assertEqual(c.status()['pending'], [])

    def test_only_successful_same_task_batches(self):
        from onboardmimic_lab.g1d_export import Batches
        from onboardmimic_lab.dataset_io import write_json
        batch = Batches(self.root, None)
        for i, state in enumerate(['success', 'failed', 'success']):
            task = 'a'*32 if i < 2 else 'b'*32
            folder = self.root/'quality'/task
            folder.mkdir(parents=True, exist_ok=True)
            write_json(folder/('episode_%04d.json'%i), dict(id=str(i), status=state, task_id=task, issues=[]))
        for ids in ([], ['1'], ['0','2'], ['0','0'], ['unknown']):
            self.assertRaises(ValueError, batch.start, ids)
        self.assertRaisesRegex(ValueError, 'converter', batch.start, ['0'])
        self.assertFalse(batch.busy())
