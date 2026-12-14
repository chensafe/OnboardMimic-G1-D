"""Explicit Linux workstation entry. No changes to default OM service selection."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zmq
from onboardmimic.console.server import make_server
from .station import Station


def launch(config, runtime, stack):
    port, lab_port = config.get('port',8769), config.get('lab_port',8773)
    if port == lab_port or any(type(p) is not int or not 1024 <= p <= 65535 for p in (port,lab_port)):
        raise ValueError('choose two different workstation ports')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',lab_port))
    session = uuid.uuid4().hex
    simulated = config['mode']=='simulate'
    if not simulated:
        config['pico_status_file'] = str(runtime/'pico.json')
        config['xr'] = str(Path(config['xr']).expanduser().resolve())
        sys.path.append(config['xr'])
    station = Station(config, session)
    if station.robot: stack.callback(station.robot.close)
    server = stack.enter_context(make_server(station, port=port))
    publisher = stack.enter_context(zmq.Context.instance().socket(zmq.PUB))
    publisher.linger = 0
    publisher.sndhwm = 4
    channel = publisher.bind_to_random_port('tcp://127.0.0.1')
    token = runtime/'lab.token'
    token.write_text(uuid.uuid4().hex)
    token.chmod(0o600)
    origin = 'http://127.0.0.1:'+str(port)
    lab = dict(capture_adapter='g1d-unifolm-v1', simulated=simulated, session_id=session,
               same_host=True, telemetry_endpoint='tcp://127.0.0.1:'+str(channel),
               root=str(Path(config['root']).expanduser().resolve()), export=config.get('export'),
               gateway=origin, token_file=str(token))
    services = []
    def start(module, *args):
        child = subprocess.Popen([sys.executable, '-m', module, *args])
        services.append(child)
        def close():
            if child.poll() is None:
                child.terminate()
                child.wait()
        stack.callback(close)
    stopped = threading.Event()
    if not simulated:
        lab['pico_status_file'] = config['pico_status_file']
        start('onboardmimic.inputs.pico.receiver','--source','sdk','--controllers-only',
              '--duration','0','--status',lab['pico_status_file'])
        threading.Thread(target=station.cameras.receive, args=(config['pc2'],stopped),daemon=True).start()
    path = runtime/'lab.json'
    path.write_text(json.dumps(lab))
    sock = runtime/'collector.sock'
    start('onboardmimic_lab.collector_service','--config',path,'--socket',sock)
    start('onboardmimic_lab.console','--collector-socket',sock,'--port',str(lab_port),'--embed-origin',origin,'--g1d')
    threading.Thread(target=server.serve_forever,daemon=True).start()
    stack.callback(server.shutdown)
    stack.callback(stopped.set)
    stack.callback(station.fault,'shutdown')
    print('G1-D', config['mode'], origin, flush=True)
    while not stopped.is_set():
        if any(child.poll() is not None for child in services):
            raise RuntimeError('required workstation service exited')
        start_time = time.monotonic()
        try:
            frame = station.tick()
            if frame:
                row, images = frame
                header = json.dumps(row,allow_nan=False).encode()
                publisher.send_multipart([b'g1d/v1',header,*images])
        except Exception as exc:
            station.fault(exc)
            stopped.wait(.05)
        period = 1/30 if simulated else .004
        stopped.wait(max(0, start_time+period-time.monotonic()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--commissioned',action='store_true',help='site checks complete, permit manual hardware enable')
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if config.get('mode') == 'hardware' and not args.commissioned:
        parser.error('hardware requires site commissioning, use preview for read-only checks')
    def stop(*_): raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, stop)
    try:
        with tempfile.TemporaryDirectory(prefix='g1d-') as tmp, ExitStack() as stack:
            launch(config, Path(tmp), stack)
    except KeyboardInterrupt:
        pass


if __name__=='__main__':
    main()
