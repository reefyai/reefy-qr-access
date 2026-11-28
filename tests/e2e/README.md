# qr-access e2e tests

Pytest + Playwright (headless chromium) covering Buildium sync (API-level) and
dashboard UI rendering. Buildium HTTP is mocked via `responses`, so tests
never touch the real API.

## Setup

```bash
python3 -m venv .venv-e2e
. .venv-e2e/bin/activate
pip install -r tests/e2e/requirements.txt
playwright install chromium
```

## Run

```bash
. .venv-e2e/bin/activate
pytest tests/e2e/ -v
```

API-only (skip the browser tests):

```bash
pytest tests/e2e/test_sync_api.py -v
```

## What's covered

- `test_sync_api.py` (7 tests): first sync creates, second sync is idempotent,
  disappeared user inactivates + tokens revoke, reappeared user reactivates
  but tokens stay revoked, manual users untouched, bad creds rejected without
  saving, version endpoint live.
- `test_dashboard_ui.py` (4 tests): Settings shows version, dashboard renders
  Buildium badges + phone/unit columns, inactive users get the greyed-out
  styling, full Save & Sync flow works through the UI.

## Intel GPU CPU regression

`cpu_efficiency.py` exercises the production RTSP reader, 10 FPS scheduler,
OpenVINO detector, QR decoder and SQLite authorization/audit path. All video,
users and tokens are synthetic; only the actuator is an in-process fixture.
The stream alternates clear, rotated, small/dim, denied and blank presentations.
Latency starts at the first decoded frame of a presentation and ends at the
first QR decision (or synthetic grant), including the scheduler and QR work.
It does not measure a physical camera's exposure or a real relay/network delay.

`tools/qualify_cpu.py:run` is the native operator entry point, called through
an approved protected hardware role and its pinned SSH connection. Supply an
immutable published image, its existing vendor model cache, a source snapshot,
the pinned MediaMTX fixture binary and an outside-repository output directory.
Run profiles named `baseline` (published app source), `fixed` (committed source)
and `restored` (published source again). Runtime module hashes prove the source
selection. Ordinary image-build tests include the assertion oracle and actual
QR corpus checks; hardware execution remains an explicit native gate.

Each measured profile lasts 60 seconds after stream/model warmup. The fixed
profile must sustain at least 9 measured FPS at the unchanged 10 FPS target,
use at most one CPU core including its decode child, improve CPU by at least
25 percent against both controls, miss no eligible QR presentations, make no
wrong decodes or grants, and retain both blank and denied-token coverage.
Presentation p95 must stay below 500 ms and complete-loop processing p95 below
100 ms, with no meaningful latency/throughput regression against either control.
The unmodified controls must reproduce the CPU budget failure. Accuracy,
source selection and cleanup checks stay strict for every profile.

Native containers use no external network or published ports and only receive
Intel GPU access. Their private test volumes are removed by exact ownership
labels; peer container epochs must be unchanged. Do not pass live door config,
credentials or camera URLs. Preserve JSON results and synthetic logs privately
alongside the exact source commit and image digest.

The optional `microprofile()` diagnostic changes PyTorch and OpenCV pool sizes
one at a time. It identifies the CPU pool responsible but cannot substitute for
the RTSP accuracy/latency qualification.
