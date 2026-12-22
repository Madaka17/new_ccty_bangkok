"""One AI-page stream per camera a visitor picks, all on the main detector's YOLO models (the engine).

The main detector keeps the camera the operator switched to. Every other camera gets an extra stream at half the
main frame rate (the GPU is shared with the camera scan); an extra stream ends itself when nobody watches it."""
import threading

from backend.vision.yolo_detector import VehicleDetectorYOLO11x

VIEWER_FPS = 5.0
IDLE_S = 10.0      # an extra stream nobody watches gives its GPU share back this soon


class LiveStreams:
    def __init__(self, main, max_streams):
        self.main = main
        self.max_streams = max_streams      # extra streams the GPU can take besides the main one
        self.streams = []           # extra streams, one per camera
        self.lock = threading.Lock()

    def get(self, camid):
        """The stream already showing this camera: the main detector, or an extra one. None when none runs."""
        if self.main.is_running and self.main.latest_stats.get('camid') == camid:
            return self.main
        for s in self.streams:
            if s.is_running and s.latest_stats.get('camid') == camid:
                return s
        return None

    def full(self):
        return sum(s.is_running for s in self.streams) >= self.max_streams

    def main_took(self, camid):
        """The main detector shows this camera now: end its extra stream, or its vehicles are counted twice."""
        for s in list(self.streams):
            if s.latest_stats.get('camid') == camid:
                s.stop()

    def open(self, cam):
        """The stream of this camera, started when it is not running yet. None when the camera has no stream URL or
        the GPU is full."""
        url = cam.get('hls_url') or cam.get('vdourl')
        with self.lock:
            running = self.get(cam['camid'])
            if running is not None:
                running.mark_viewer()
                return running
            if not url or self.full():
                return None
            self.streams = [s for s in self.streams if s.is_running]
            main = self.main
            stream = VehicleDetectorYOLO11x(model_path=main.model_path, target_fps=min(VIEWER_FPS, main.target_fps),
                                            conf_threshold=main.conf_threshold, vehicle_log=main.vehicle_log,
                                            load_models=False, engine=main)
            stream.LIVE_IDLE_S = IDLE_S
            stream.incidents = main.incidents
            stream.violations = main.violations
            stream.mark_viewer()
            stream.start_stream(url, cam)
            self.streams.append(stream)
            return stream
