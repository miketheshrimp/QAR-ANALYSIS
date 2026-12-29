# QAR ANALYSIS

Daily QAR landing analysis for my own flights. Every day at noon it logs in to
the company QAR system (qar.hnair.net), extracts the previous day's flights,
downloads only the FINAL APP + FLARE,LANDING phases, and analyzes the segment
from radio altitude 200 ft to reverser deployment, producing a multi-panel
chart (height, vertical load, pitch, vertical speed with inverted axis,
IAS/GS vs Vref, WOW logic, spoiler/thrust lever/N1) plus a JSON summary.

## Components

- `qar_daily.py` — main script (Windows). Playwright + Edge drives the SSO
  login (captcha solved by a local OCR HTTP service on 127.0.0.1:9898, same
  one used by my TRAINGO automation), enumerates the previous Beijing day's
  flights in the 飞行品质监控总览 report, exports each flight's QAR xlsx via
  the site's `qaranalysis/exportByInfoNew.do` endpoint, then analyzes it.
  Dedupe state in `state.json`; outputs under `output/<UTC date>/`.
- `qar_chart.py` — xlsx analysis + chart rendering (pandas/matplotlib).
  Export file times are UTC; the chart axis shows Beijing time.
- `qar-daily-mac.sh` + `com.miketheshrimp.qar-daily.plist` — macOS
  LaunchAgent (11:55 daily) that starts the Parallels Win11 VM if stopped,
  runs `qar_daily.py`, copies chart/summary outputs to a shared folder, and
  stops the VM again only if it started it and no other automation is running.

## Credentials

No credentials in this repo. `qar_daily.py` reads
`{"username": "...", "password": "..."}` from `$QAR_CREDENTIALS_FILE` or
`~/qar-config.json` at runtime and never prints them.

## Site quirks worth knowing

- The report's 航班日期 is the UTC departure date. To cover one Beijing day,
  query UTC yesterday and the day before, dedupe, and filter by Beijing
  departure date.
- The flight list on first load contains stale fleet-default flights, not
  necessarily yours; selecting one yields empty segment options. Force the
  机型 (acType) dropdown to 全部 once to trigger a cascade refresh before
  enumerating flights.
- The export endpoint's `status` parameter is the list of *excluded* phases,
  not the selected ones.
- The export is a ~197-column variant: VREF, flap, wind, pitch, ACCVERT
  (8 Hz), CCPL (4 Hz) present; IVVR may be all-NaN, fall back to IVV_C.
- HEIGHT can go 1 → -1 → 0 at touchdown; detect touchdown as first
  HEIGHT <= 0 after HEIGHT > 0.

## Usage

```
python qar_daily.py                  # previous Beijing day
python qar_daily.py --date 2026-12-28  # single UTC date, no date filter
```

Requires: Python 3, playwright, pandas, matplotlib, openpyxl, pillow,
Microsoft Edge, and the local OCR service.

## Web viewer (qar.228311.xyz)

`qar_chart.analyze()` also writes a per-flight `*_data.json` (series,
events, summary) next to the PNG. After the daily run, the Mac script
builds an upload set with `qar-build-index.py` (flat `*_data.json` +
`index.json`) and rsyncs it to the VPS with a restricted rrsync
write-only key. `site/index.html` is a single static page (no build
step): flight list, stacked canvas panels mirroring the PNG chart,
per-panel/per-series toggle switches, and a long-press crosshair that
shows all values at that instant. The site sits behind a UUID path
(kept only in the live nginx config); no login.
