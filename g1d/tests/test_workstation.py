import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class WorkstationTest(unittest.TestCase):
    def test_preview_starts_original_receiver_in_dual_controller_mode(self):
        from g1d_station.__main__ import launch
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            cfg = dict(mode='preview', root=tmp, xr=tmp, lab_port=free_port())
            stack.enter_context(patch.object(sys, 'path', sys.path.copy()))
            stack.enter_context(patch('g1d_station.__main__.Station'))
            stack.enter_context(patch('g1d_station.__main__.make_server'))
            start = stack.enter_context(patch('g1d_station.__main__.subprocess.Popen', side_effect=InterruptedError))
            with self.assertRaises(InterruptedError):
                launch(cfg, Path(tmp), stack)
            command = start.call_args.args[0]
            self.assertEqual(command[2], 'onboardmimic.inputs.pico.receiver')
            self.assertIn('--controllers-only', command)

    def test_console_and_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = dict(mode='simulate', root=str(root/'data'), port=free_port(), lab_port=free_port())
            path = root/'config.json'
            path.write_text(json.dumps(cfg))
            proc = subprocess.Popen([sys.executable, '-m', 'g1d_station', '--config', str(path)])
            try:
                om, lab = ['http://127.0.0.1:'+str(cfg[k]) for k in ('port', 'lab_port')]
                def get(url):
                    with urlopen(url, timeout=3) as r:
                        return r.read()
                def query(url): return json.loads(get(url))
                def post(url, action, **kw):
                    base, route = (om, '/api/controller') if url==om else (lab, '/api/collection')
                    headers = {'Origin':base,'X-Control-Token':query(base+'/api/session')['token']}
                    return query(Request(base+route, data=json.dumps(dict(action=action, **kw)).encode(), headers=headers))
                for _ in range(120):
                    self.assertIsNone(proc.poll())
                    try:
                        if query(om+'/api/controller')['ready'] and query(lab+'/api/collection')['enabled']: break
                    except OSError: pass
                    time.sleep(.05)
                self.assertIn(b'G1-D', get(om+'/'))
                self.assertIn(b'g1d.js', get(lab+'/embed'))
                self.assertRaises(HTTPError, get, lab+'/api/replay')
                self.assertRaises(HTTPError, get, Request(om+'/api/controller',data=b'{}'))
                self.assertRaises(HTTPError, post, lab,'start',task_description='pick')
                self.assertRaises(HTTPError, post, om,'enable')
                post(om,'align')
                post(om,'enable')
                for i in range(4): self.assertTrue(get(om+'/api/view/'+str(i)).startswith(b'\xff\xd8'))
                task = None
                for n in range(3):
                    result = post(lab,'start',task_description='pick',task_id=task,steps='move')
                    task = result['task_id']
                    for _ in range(80):
                        status = query(lab+'/api/collection')
                        if status['counts'].get('frames',0)>=3: break
                        time.sleep(.03)
                    self.assertEqual(status['state'],'recording',status)
                    get(om+'/')
                    post(lab,'stop')
                    for _ in range(80):
                        status = query(lab+'/api/collection')
                        if status['state']=='review': break
                        time.sleep(.03)
                    self.assertEqual(status['state'],'review',status)
                    result = post(lab,'discard' if n==1 else 'save')
                self.assertEqual([r['status'] for r in result['records']], ['success','failed','success'])
                self.assertEqual(len(list(root.glob('data/raw/*/*/data.json'))), 3)
                self.assertRaises(HTTPError, post, lab,'export',ids=[r['id'] for r in result['records']])
                self.assertTrue(query(om+'/api/controller')['lab']['record_ready'])
                post(om,'stop')
            finally:
                if proc.poll() is None: proc.terminate()
                proc.wait(timeout=10)
            self.assertEqual(proc.returncode, 0)
