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
Dial readings are displayed as gauges. Dial presses and turns are not bound
to actions.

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
