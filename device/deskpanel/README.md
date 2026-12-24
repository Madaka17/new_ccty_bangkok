# DeskPanel firmware (ESP32-2432S028R, "Cheap Yellow Display")

A 320x240 desk panel that polls the Pi's `GET http://192.168.1.109:9101/desk` every 10 s and
shows three pages behind a tab bar at the top: **Claude**, **Status**, **PC**. Tap a tab to switch.
Pages auto-advance every 30 s with no tap; tapping a tab switches to it and restarts the 30 s.
When an alarm starts (rising edge, red LED) the panel jumps to the Status page once; the rotation
then continues normally.

## Touch calibration

Raw XPT2046 readings are uncalibrated. The mapping from raw reading to screen pixel is one pure
function, `rawToScreen` in `src/logic.cpp`, with named constants `TOUCH_X_MIN/MAX`,
`TOUCH_Y_MIN/MAX`, `TOUCH_SWAP_XY`, `TOUCH_INVERT_X/Y`. The starting values are the common
ESP32-2432S028R values for rotation 1 (raw x 200..3700, raw y 240..3800, no swap, no invert).
To check them on a board, tap the screen and open `http://<panel-ip>/status`: the `Last touch`
line shows the raw point, the mapped screen point and the tab. Adjust the constants if a tap lands
on the wrong tab. Taps outside the 24 px tab bar do nothing.

## What it shows

- **Claude** (page 0), CLAUDE USAGE: 5h and 7d usage bars (green under 70, yellow under 90, red from 90),
  reset times (7d with the Thai day name), the pet line `Byte: ...`, and the update time.
  When `/desk` sends `usage.stage` and `usage.mood`, a 100x100 animated cartoon cat is drawn in the
  lower right (`src/cat.cpp`, procedural, no bitmaps). It redraws every 100 ms through one sprite,
  only on this page. Stage 0 is a box with the kitten peeking out, 1 baby, 2 teen, 3 adult with a
  collar and bell. Older Pi output without those keys shows the text line only.
- **Status** (page 1), BKK SMARTSTREET: `ALL OK n/16` in green, or `DOWN n/16` in red, the status
  items in two columns with a green or red dot, and `Pi <temp> CPU <cpu> RAM <ram> up <uptime>`
  (`Pi offline` in red when the Pi cannot be reached).
- **PC** (page 2): CPU, RAM and GPU utilisation bars, RAM and VRAM as `used/total GB`, and the GPU
  temperature. Data comes from the `pc` object in `/desk`, pushed by the PC every 5 s. If the PC
  data is older than 30 s (the PC is off or asleep) the page shows `PC offline` in grey. That is
  not an alarm: the LED and the page jump ignore it. A null GPU value shows `--`.

A section whose data is missing shows `--`. A section older than 15 minutes is greyed out and
marked `STALE` in the bottom-left corner. The update time is in the bottom-right corner.

The RGB LED on the back is red while the status is an alarm (Pi unreachable, status missing, or
status not OK) and off otherwise.

## Build and test

Use the PlatformIO in the main project (`E:\new_ccty_bangkok\local\pio\.venv\Scripts\pio.exe`),
or any `pio` on the PATH.

```
pio run -d device/deskpanel -e cyd          # build the firmware
pio test -d device/deskpanel -e native      # native unit tests (model and logic)
```

## First flash over USB

The board is on COM4 (CH340). Plug it in and run:

```
pio run -d device/deskpanel -e cyd -t upload
```

## Later updates over Wi-Fi

The firmware runs an HTTP updater at `/update`, so there is no need for USB after the first flash.
From claude-monitor:

```
python scripts/flash.py <panel-ip> <path-to-firmware.bin>
```

The firmware `.bin` is in `device/deskpanel/.pio/build/cyd/firmware.bin`.

## Wi-Fi setup

On first boot, or after the saved network stops working, the panel opens an access point named
**DeskPanel** and shows `Wi-Fi setup: join DeskPanel` on the screen. Join it from a phone or PC,
open `192.168.4.1`, and pick the network. If nothing is configured within 180 s, the panel
restarts. If Wi-Fi stays down for 60 s, it tries to reconnect; after 5 minutes it restarts.

Plain-text status (firmware version, IP, last poll result, uptime, free heap) is at
`http://<panel-ip>/status`.

## Web remote

Open `http://<panel-ip>/` from a phone or PC. The panel's IP is shown on the boot splash for 5 s
(`DeskPanel`, firmware version and the address in large type); it is also shown small in grey at the
bottom of the BKK SMARTSTREET page.

The page shows the three sections (usage, status list, PC), which page the panel is showing,
whether the Pi is reachable, the alarm state, firmware, IP, uptime and free heap. It polls
`/api/state` every 5 s. Controls:

- Claude, Status, PC, previous and next. The panel redraws at once.
- Brightness slider (5 to 100 %). Saved in NVS and restored at boot; default 80 %.
- Reboot, after a confirmation. The panel restarts about 500 ms later.

There is no authentication, the same as `/update`: anyone on the LAN can use it.

Routes:

- `GET /`: the HTML page (about 5 KB, no external assets).
- `GET /api/state`: JSON with `page`, `brightness`, `pi_reachable`, `alarm`, `fw`, `ip`, `uptime_s`,
  `free_heap`, `since_poll_s` and `desk`, the last good `/desk` body (or `null`).
- `POST /api/page?n=0..2` or `POST /api/page?dir=next|prev`: 204, or 400 for a bad value.
- `POST /api/brightness?v=N`: 204. Values outside 0 to 100 are clamped to 5 to 100; a non-number
  is 400.
- `POST /api/reboot`: 204, then restart.

The backlight (GPIO 21) is PWM through LEDC at 5 kHz, 8 bit, after `tft.init()`.

## Restoring the stock firmware

The stock flash is backed up at `C:\Users\user\Desktop\cyd-backup\cyd-stock-flash-4MB.bin`.
To restore it:

```
python -m esptool --port COM4 -b 460800 write-flash 0 C:\Users\user\Desktop\cyd-backup\cyd-stock-flash-4MB.bin
```

## Dependency on `/desk`

The panel needs the Pi's `GET /desk` endpoint (in the `pistats` service on port 9101). The JSON is
parsed by `src/model.cpp`. A bad or partial response is ignored and the previous data stays on
screen. Three failed polls in a row (30 s) mark the Pi as unreachable.

## Source layout

- `src/main.cpp`: Wi-Fi, OTA endpoint, poll loop, touch, LED, redraw on change.
- `src/pages.cpp`: drawing only (no networking), including the boot splash.
- `src/remote.cpp`: web remote page and routes; calls hooks supplied by `main.cpp`.
- `src/model.cpp`, `src/logic.cpp`: parsing and pure logic, tested natively.
- `src/labels.h`: Thai and English label bitmaps, generated by `tools/make_labels.ps1`.
