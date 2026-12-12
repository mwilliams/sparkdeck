# SparkDeck

SparkDeck turns an Elgato Stream Deck Plus into a status dashboard for a Linux
host. It shows system vitals, TensorFold engine metrics from sparkDash, and
Hermes gateway health. The web editor configures each page's eight keys, four
dial gauges, and static touch strip.

## Run locally

You need Python 3.11 or later and the DejaVu Sans fonts. On Ubuntu, install
`fonts-dejavu-core` and `libusb-1.0-0`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
SPARKDECK_CONFIG=/tmp/sparkdeck-preview/deck.json .venv/bin/python -m sparkdeck.daemon --mock --port 5661
```

Open [the local editor](http://localhost:5661). Mock mode needs no USB device.
Metrics from unavailable sources will appear empty. The editor and its write
API are unauthenticated and listen on all interfaces. Use a trusted network
or restrict access with a firewall.

Run without `--mock` to use a connected Stream Deck Plus. The user running
SparkDeck needs permission to access the device through libusb. Docker users
can build the included Dockerfile and grant the container USB access.
Dial gauges appear on the touch strip above each physical control.

## Web editor

The live view mirrors the last key and touchscreen images successfully sent
to a physical Stream Deck. In the layout editor, drag keys to swap them or
use the key inspector's position menu. Drag pages to reorder them or use
the arrow buttons. Each page can override the preset background, border,
accent, and detail colors. Changes reach the physical deck after saving.

The editor uses a vendored copy of Pico CSS. Its license is in
`ui/vendor/PICO-LICENSE.md`.

## Configuration

By default, layouts are stored in `~/.config/sparkdeck/deck.json`. Set
`SPARKDECK_CONFIG` to use another file. Edits preview in the browser before
saving, and the daemon reloads the saved layout automatically.

Set `SPARKDECK_SPARKDASH` to your sparkDash WebSocket URL if it differs from
`ws://127.0.0.1:5555/ws`. Set `SPARKDASH_TOKEN` in your environment if your
sparkDash instance requires a token.

## Contributing

Start with mock mode on a separate port and config path. The renderer lives
in `sparkdeck/render.py`, the HTTP API in `sparkdeck/server.py`, and the editor
in `ui/index.html`. Inspect key and strip PNGs through `GET /api/render` before
testing on hardware. Keep the touch strip static. For device changes, include
the tested hardware model and whether you exercised the pyusb transport.

## Live monitoring

Choose Neon Grid, Amber Terminal, or Glacier per editable page. A split key
shows two metrics. Numeric keys can also use rising segments, a needle gauge,
or a fill meter. Press a key on the physical deck to cycle compatible views
for that metric without changing the saved style. Use yellow and red thresholds
in the key editor to tune the color ramp for your own workload. A heatmap shows the peak in each of twelve time buckets,
with darker empty buckets for periods without samples. History accumulates
in memory while SparkDeck is running.

On Stream Deck Plus, turn the first dial to browse pages and press it to return
to the first page. Use Previous and Next in the web editor's Live deck section
to change the physical deck page from your browser. The second dial controls
the chart window and display mode, the third previews themes, and the fourth
adjusts brightness. Press dial three or four to restore its saved setting.
All pages share the same editor, including the default monitoring layouts.
Use Restore missing defaults to recover removed monitoring pages.

The Inference page shows a static overview strip and an engine health tile.
The tile checks TensorFold directly and shows uptime from its process-start
metric. Set `SPARKDECK_INFERENCE_URL` if the engine is on a different address.
Latency p95 remains available in the metric picker when sparkDash supplies it. GPU headroom
uses the 70 °C warning point and the reported power limit. On systems with
`nvidia-smi`, SparkDeck can also read driver clock-limit reasons. An
NVIDIA CDI-enabled Docker installation can expose those readings with
`--device nvidia.com/gpu=all`. Unsupported readings appear as dashes.

Network probe failure rate and jitter cover up to the last 60 gateway probes.
Disk Pressure tracks the filesystem containing the config directory by default.
Set `SPARKDECK_DISK_PATH` to monitor a different mounted path. The fill estimate
needs at least five minutes of observations and 64 MiB of net growth.
