# Desk panel (ESP32 CYD, 3 pages): design

Approved by the user on 2026-12-02 ("ตามนี้เลย", option A).

## Hardware

ESP32-2432S028R ("Cheap Yellow Display"): ESP32-D0WD-V3, 4 MB flash, no PSRAM, USB CH340 on COM4.
Screen ILI9341 320x240, touch XPT2046, RGB LED on the back. Stock flash backed up at
`C:\Users\user\Desktop\cyd-backup\cyd-stock-flash-4MB.bin` (restore:
`python -m esptool --port COM4 -b 460800 write-flash 0 <that file>`).

## Data flow

The panel talks only to the Pi (192.168.1.109, never changes). It does not talk to the PC,
because the PC IP changes often and the PC firewall would need another rule.

- The PC service `claude-monitor` posts the Claude usage to the Pi each time it gets a new value:
  `POST http://192.168.1.109:9101/usage` with header `X-Desk-Token`.
- The existing Pi service `pistats` (port 9101) gains `POST /usage` and `GET /desk`.
  `GET /desk` returns everything the three pages need, in one JSON.
- The Pi checks its services and websites every 60 s and the gold price every 5 min,
  in background threads. `GET /desk` never waits on a check.

## Page 1: Claude usage

5h and 7d percent with bars, reset time for each (7d with the Thai day name), the pet line
`Byte: baby`, and the update time.

## Page 2: BKK SmartStreet status

- systemd units (9): bkk-production, bkk-enviro, bkk-monitor-web, bkk-monitor-collector,
  bkk-camera-status, line-bot, cloudflared, view-port-agent, pistats.
- Docker containers (3): thai-ocr, openplot-api, openplot-web.
- Public websites through the tunnel (4): https://bkksmartstreet.com,
  https://bkksmartstreet.com/enviro, https://ocr.bkksmartstreet.com,
  https://openplot.bkksmartstreet.com. Status below 400 is up; redirects are not followed.
- A headline `ALL OK 16/16` (or the count that is up), the items, and Pi temperature, CPU,
  RAM and uptime.

## Page 3: Gold price

From `https://www.goldtraders.or.th/api/GoldPrices/Latest`: gold bar 96.5% buy
(`bL_BuyPrice`) and sell (`bL_SellPrice`), change today (`priceChangeFromPrevDayLast`),
spot (`goldSpot`) and baht per USD (`bahtPerUSD`), and the time (`asTime`).

## Panel behaviour

- Polls `GET http://192.168.1.109:9101/desk` every 10 s.
- Tap the screen for the next page. With no tap for 30 s it moves to the next page by itself.
- When anything on page 2 is down, or the Pi does not answer, it jumps to page 2 and the RGB
  LED turns red. Otherwise the LED is off.
- First boot opens Wi-Fi AP `DeskPanel` to enter the Wi-Fi password from a phone.
  Firmware updates over Wi-Fi through `/update`.
- Layout 320x240 landscape. Every page shows the update time in the bottom corner. Data older
  than 15 min is drawn grey with the word `STALE`.
- Thai labels as on the approved mock-up (ราคาทอง, ทองแท่ง 96.5%, รับซื้อ, ขายออก, วันนี้, อัปเดต,
  day names).

## Approved mock-up

```
┌ CLAUDE USAGE ●○○ ┐ ┌ BKK SMARTSTREET ○●○┐ ┌ ราคาทอง  ○○●     ┐
│ 5h  ██░░░░░  6%  │ │ ● ALL OK  12/12    │ │ ทองแท่ง 96.5%     │
│     reset 21:30  │ │ ● production ● ocr │ │ รับซื้อ  58,300    │
│ 7d  ████░░░ 20%  │ │ ● enviro  ● openplt│ │ ขายออก  58,500    │
│     reset อา 12:00│ │ ● tunnel  ● line   │ │ วันนี้ ▼ -50       │
│ Byte: baby       │ │ Pi 50°C CPU 28%    │ │ Spot $3,624 34.09฿│
│ อัปเดต 17:03     │ │ RAM 46% up 19h     │ │ อัปเดต 16:51      │
└──────────────────┘ └────────────────────┘ └───────────────────┘
```

(The mock-up said 12/12; the real list has 16 items.)
