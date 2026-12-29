"""Polling adapter for the engine's per-request stream telemetry endpoint."""
import json
import threading
import time
import urllib.error
import urllib.request


class StreamTelemetrySource(threading.Thread):
    """Keep SparkDeck's eight stream buttons close to the engine's live requests."""

    def __init__(self, store, base_url, interval=1.0):
        super().__init__(daemon=True, name="stream-telemetry")
        self.store = store
        self.base_url = base_url.rstrip("/")
        self.interval = interval

    def poll(self, opener):
        try:
            with opener.open(self.base_url + "/streams", timeout=1) as response:
                if not 200 <= response.status < 300:
                    return False
                payload = json.loads(response.read())
        except (OSError, ValueError, urllib.error.URLError):
            return False
        if not isinstance(payload, dict) or not isinstance(payload.get("streams"), list):
            return False
        self.store.update_streams(payload)
        self.store.mark()
        return True

    def run(self):
        opener = urllib.request.build_opener()
        while True:
            self.poll(opener)
            time.sleep(self.interval)
