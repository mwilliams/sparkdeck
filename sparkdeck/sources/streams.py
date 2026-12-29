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
        self.failures = 0

    def _fail(self, immediate=False):
        self.failures += 1
        if immediate or self.failures >= 3:
            self.store.invalidate_streams()
        return False

    def poll(self, opener):
        try:
            with opener.open(self.base_url + "/streams", timeout=1) as response:
                if not 200 <= response.status < 300:
                    return self._fail(immediate=response.status == 404)
                payload = json.loads(response.read())
        except urllib.error.HTTPError as error:
            return self._fail(immediate=error.code == 404)
        except (OSError, ValueError, urllib.error.URLError):
            return self._fail()
        if not isinstance(payload, dict) or not isinstance(payload.get("streams"), list):
            return self._fail()
        self.failures = 0
        self.store.update_streams(payload)
        self.store.mark()
        return True

    def run(self):
        opener = urllib.request.build_opener()
        while True:
            self.poll(opener)
            time.sleep(self.interval)
