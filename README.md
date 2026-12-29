# SparkDeck

SparkDeck turns an Elgato Stream Deck Plus into a status dashboard for a Linux
host. It shows system vitals, inference engine metrics (read straight from the
engine's HTTP API), and Hermes gateway health. The web editor configures each
page's eight keys, four dial gauges, and static touch strip.

The frame SparkDeck renders and pushes to the deck:

![Deck frame](docs/screenshots/deck.png)

The bottom touchscreen strip (800×100) carries the dial gauges and a static
metrics row:

![Touchscreen strip](docs/screenshots/touchscreen.png)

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
SparkDeck needs permission to access the device through libusb. Dial gauges
appear on the touch strip above each physical control. To run the whole thing
in a container instead, see [Run with Docker](#run-with-docker).

## Run with Docker

The image is based on `python:3.12-slim` and already installs `libusb` and
the DejaVu fonts, so the host needs nothing but Docker:

```bash
docker build -t sparkdeck .
```

Run it on the machine the Stream Deck Plus is plugged into:

```bash
docker run -d --name sparkdeck \
  --restart unless-stopped \
  --network host \
  --device /dev/bus/usb \
  -v ~/.config/sparkdeck:/root/.config/sparkdeck \
  sparkdeck
```

What each flag is for:

| Flag | Why |
| --- | --- |
| `--network host` | The editor/API listen on port 5660, and the sparkDash WebSocket defaults to `ws://127.0.0.1:5555/ws`. Host networking lets both reach the host loopback. |
| `--device /dev/bus/usb` | Gives pyusb/libusb access to the Stream Deck. Drop this flag on machines without a deck: the daemon logs `real deck unavailable` and falls back to mock mode, so the editor keeps working. |
| `-v ~/.config/sparkdeck:/root/.config/sparkdeck` | Keeps `deck.json` across rebuilds and redeploys. The daemon runs as root inside the container, so it reads the config from `/root/.config/sparkdeck`. |

Open `http://<host>:5660` for the editor. The editor and its write API are
unauthenticated, so keep the port on a trusted network or firewall it.

Pass per-deployment settings with `-e` on the `docker run` line:

```bash
  -e SPARKDASH_TOKEN=… \
  -e SPARKDECK_SPARKDASH=ws://100.93.92.100:5555/ws \
```

(See [Configuration](#configuration) for the full list.)

### GPU readings inside the container

The slim image ships no `nvidia-smi`, so power-limit and clock-throttle
readings are skipped by default. On a Docker install with the NVIDIA CDI
hook enabled, add `--device nvidia.com/gpu=all` to expose the GPU and driver
tooling to the container. All other metrics work without it.

### Updating a deployment

`docker restart` reruns the old image. To ship new code, rebuild and
recreate — the layout survives because it lives in the mounted volume:

```bash
docker build -t sparkdeck .
docker rm -f sparkdeck
docker run -d --name sparkdeck --restart unless-stopped --network host \
  --device /dev/bus/usb -v ~/.config/sparkdeck:/root/.config/sparkdeck sparkdeck
```

## Web editor

![Web editor — live deck view](docs/screenshots/editor.png)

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
or a fill meter. Every metric carries a value type, and the style picker only
offers views that are honest for it: gauges (ring, needle, segments, fill,
bar) appear for percentages, bounded counters, and values that start at 0,
rise, and return to 0 — while monotonic counters and uncalibrated numbers
(latency, free space, forecasts) get number, sparkline, heatmap, or split
instead. Press a key on the physical deck to cycle compatible views
for that metric without changing the saved style. Use yellow and red thresholds
in the key editor to tune the color ramp for your own workload. A heatmap shows the peak in each of twelve time buckets,
with darker empty buckets for periods without samples. History accumulates
in memory while SparkDeck is running.

On Stream Deck Plus, turn the first dial to browse pages and press it to return
to the first page. Use Previous and Next in the web editor's Live deck section
to change the physical deck page from your browser. The second dial locks or
unlocks the screen (press) so automatic page switching leaves it alone; the
third changes the page's theme (turn) or toggles the swipe animation between
pages (press); the fourth adjusts brightness, and pressing it restores the
saved setting.
All pages share the same editor, including the default monitoring layouts.
Use Restore missing defaults to recover removed monitoring pages.

Page changes can animate: the outgoing page's pixels swipe out of view and
the incoming page's pixels swipe in — leftward when moving to the next page,
rightward when moving back. The swipe takes about a quarter second and dial
three toggles it on or off.

SparkDeck can also pick the screen for you. Every tick, each page is scored on
how interesting it currently is: the Hermes agent is decoding or the gateway
is down, the engine is serving batch-scale requests, the GPU is throttling or
running hot, network traffic or gateway probe failures spike, the disk is
under I/O pressure or filling up, or CPU/memory/load runs high. The deck
switches to the most interesting page — with a score floor, a switching
margin, and a 20-second dwell so it never flaps — and flashes "Auto page" in
the navigation bar when it does. Press dial two to lock the current screen;
the bar then reads "· LOCKED" until you unlock it. Manual dialing always
works and briefly suppresses automatic switching.

The Inference page shows a static overview strip and an engine health tile.
The tile checks the engine directly (Tessera or vLLM-style HTTP API) and
tracks uptime from its process-start metric or observed restarts. Set
`SPARKDECK_INFERENCE_URL` if the engine is on a different address.

### Per-stream decode telemetry

The **Streams** page assigns each active engine request to one of eight keys
(`S1`–`S8`). Keys show decode tok/s, time to first token (TTFT), and prompt
context tokens; a request keeps its slot until it finishes. The bottom strip
shows active and queued streams, aggregate decode throughput, and the last
request's TTFT and context. SparkDeck polls the engine's `GET /streams`
telemetry endpoint once per second. Latency p95 remains available in the metric
picker when sparkDash supplies it. GPU headroom
uses the 70 °C warning point and the reported power limit. On systems with
`nvidia-smi`, SparkDeck can also read driver clock-limit reasons (see
[Docker GPU readings](#gpu-readings-inside-the-container)). Unsupported readings appear as dashes.

Network probe failure rate and jitter cover up to the last 60 gateway probes.
Disk Pressure tracks the filesystem containing the config directory by default.
Set `SPARKDECK_DISK_PATH` to monitor a different mounted path. The fill estimate
needs at least five minutes of observations and 64 MiB of net growth.
