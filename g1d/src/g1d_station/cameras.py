"""PC2 TeleImager JPEG streams. Source exposes no exposure timestamps."""
import threading
import time
import cv2
import numpy as np
import zmq

ROLES = ('head_stereo_left', 'head_stereo_right', 'wrist_left', 'wrist_right')


def jpeg(image):
    ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        raise ValueError('JPEG encoding failed')
    return data.tobytes()


def split_head(data):
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if frame is None or frame.shape != (480,1280,3):
        raise ValueError('expected 1280x480 stereo head image')
    return [jpeg(frame[:, :640]), jpeg(frame[:, 640:])]


class CameraSet:
    def __init__(self):
        self.frames = [None]*4
        self.last = [0]*4
        self.error = ''
        self.lock = threading.RLock()

    def update(self, first, images, now):
        with self.lock:
            for i, image in enumerate(images, first):
                self.frames[i] = (image, dict(role=ROLES[i], received_ns=now, source=now,
                                             clock='workstation_receive', device_timestamp=None))

    def ages(self, now=None):
        with self.lock:
            if now is None:
                now = time.monotonic_ns()
            return [None if f is None else (now-f[1]['received_ns'])/1e6 for f in self.frames]

    def status(self, now=None):
        ages = self.ages(now)
        return ages, all(age is not None and 0 <= age <= 100 for age in ages)

    def ready(self, now=None):
        return self.status(now)[1]

    def take(self, now=None):
        with self.lock:
            if now is None:
                now = time.monotonic_ns()
            if not self.ready(now):
                return None
            stamps = [f[1] for f in self.frames]
            if any(s['source'] <= old for s, old in zip(stamps, self.last)):
                return None
            self.last = [s['source'] for s in stamps]
            return stamps, [f[0] for f in self.frames], now

    def receive(self, host, stop):
        context = zmq.Context.instance()
        while not stop.is_set():
            sockets = {}
            try:
                with context.socket(zmq.REQ) as request:
                    request.linger = 0
                    request.connect(f'tcp://{host}:60000')
                    request.send(b'GET_DATA')
                    if not request.poll(1000):
                        raise ValueError('PC2 camera configuration timeout')
                    config = request.recv_json()
                if not config['head_camera']['binocular']:
                    raise ValueError('binocular head camera required')
                poller = zmq.Poller()
                for index, key in ((0,'head_camera'), (2,'left_wrist_camera'), (3,'right_wrist_camera')):
                    camera = config[key]
                    if not camera['enable_zmq']:
                        raise ValueError(key+' missing ZMQ stream')
                    sub = context.socket(zmq.SUB)
                    sockets[sub] = index
                    sub.conflate = 1
                    sub.subscribe(b'')
                    sub.connect(f"tcp://{host}:{int(camera['zmq_port'])}")
                    poller.register(sub, zmq.POLLIN)
                self.error = ''
                while not stop.is_set():
                    for sock, _ in poller.poll(50):
                        data = sock.recv()
                        now = time.monotonic_ns()
                        idx = sockets[sock]
                        if idx:
                            decoded = cv2.imdecode(np.frombuffer(data,np.uint8), cv2.IMREAD_COLOR)
                            if decoded is None or decoded.shape != (480,640,3):
                                raise ValueError(ROLES[idx]+' expected 640x480 JPEG')
                        self.update(idx, [data] if idx else split_head(data), now)
            except Exception as exc:
                self.error = str(exc)
                stop.wait(1)
            finally:
                for sock in sockets:
                    sock.close(0)
