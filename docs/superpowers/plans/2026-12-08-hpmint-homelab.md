# HP Mint Home-Lab Roles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the HP Mint laptop (192.168.1.127) five jobs: test server :8001, internal monitoring with phone alerts, backup heartbeats plus a nightly PC backup, a manual standby for the Pi's public site (BKK + ENVIRO), and web UI builds. Also free RAM on the Pi.

**Architecture:** All HP Mint files live in the repo under `launch/hpmint/` and are installed by one script. Code and data on HP Mint live under `/srv/bkk/` on its 1 TB HDD. The standby copies its code and data each night from the existing NAS mirror (`/srv/nas/pi-backup/`, filled by `pi-backup.sh` at 04:00). It runs only when a person types `failover-up`. Uptime Kuma 1.23.17 (Docker, :3001) checks everything and alerts through ntfy.sh.

**Tech Stack:** bash, systemd units, Python 3.12 venv, `uptime-kuma-api` (Python, socket.io), cloudflared, Node LTS, PowerShell + Windows `tar`/`ssh` on the PC.

**Spec:** the decisions the user confirmed on 2026-12-08 (conversation); summary in Global Constraints.

## Global Constraints

- HP Mint: SSH `user@192.168.1.127`, key `~/.ssh/hpmint_ed25519` (PC), passwordless sudo. 2-core A9, 7.2 GB RAM, no GPU. No CPU-heavy job may run 24/7 (CPU reaches 85 °C within a minute).
- Pi: SSH `test@192.168.1.109`, key `~/.ssh/bkkpi_ed25519` (PC) or `/home/user/.ssh/pi_backup_ed25519` (HP Mint), passwordless sudo. Production must not change, except for closing Chromium (Task 7).
- PC: 192.168.1.105, AI worker :8100.
- Test server: AI off, YOLO off, BMA fetching off (same `Environment=` lines as `launch/pi/bkk-test.service`). Data is a copy of the latest NAS backup.
- Alerts: ntfy.sh topic `bkk-` + 16 random hex characters. Keep the topic in `/srv/bkk/secrets/ntfy-topic` (mode 600), never in git.
- Backups: `pi-backup.sh` and the PC pull each send a Kuma push heartbeat (up on success, down on failure). Alert if no heartbeat arrives in 26 h.
- PC backup: `weights/`, `.env` and `launch/` (no logs, no `__pycache__`), nightly to `/srv/pc-backup/` (mode 700, not a Samba share). Keep 14 days.
- Failover: manual only. Scope is BKK (tunnel origin `http://127.0.0.2:8000`) and ENVIRO (`^/enviro(/|$)` → `http://127.0.0.1:5050`). Every other hostname or path returns 404. Two cloudflared connectors must never run at the same time. HP Mint data from a failover is kept and not merged back.
- Secrets (`.env`, tunnel credentials, Kuma password) are never printed, logged or committed.
- Work on branch `feat/hpmint-homelab` in worktree `E:\new_ccty_bangkok-hpmint`.

## Review Focus

1. Pi reboots during a failover and its cloudflared starts by itself, so both tunnels run. Expected: the guard timer stops the Pi's cloudflared within 1 min and sends an ntfy alert (Task 5 test).
2. `failover-up` is run while the Pi is healthy. Expected: it refuses and changes nothing unless `--force` is given (Task 5 test).
3. The nightly standby sync runs during an active failover. Expected: it skips and logs why, and never overwrites live standby data (Task 4 test).
4. The NAS free space falls below 20 GB, or the PC backup can't reach HP Mint. Expected: the heartbeat goes down and ntfy alerts. The PC backup never deletes old sets when a new set failed (Task 3 test).
5. Test server and standby run at the same time on 7.2 GB RAM. Expected: `failover-up` stops `bkk-test` first (Task 5 test).

---

## File Structure

```
launch/hpmint/
  README.md                 runbook: what runs on HP Mint, how to deploy test, how to fail over and back
  install.sh                idempotent installer: dirs, venvs, units, cloudflared, Node (run on HP Mint with sudo)
  bkk-test.service          test server :8001 (from /srv/bkk/test)
  bkk-standby.service       standby BKK :8000 (from /srv/bkk/standby), not enabled
  bkk-standby-enviro.service standby ENVIRO :5050, not enabled
  cloudflared-standby.yml   tunnel ingress for the standby (BKK + ENVIRO only)
  pi-backup.sh              the existing /home/user/bin/pi-backup.sh, now in git, plus heartbeat
  standby-sync.sh           nightly code + data copy from the NAS mirror into /srv/bkk/standby
  failover.sh               failover-up | failover-down | failover-guard | status
  failover-guard.service/.timer  every 60 s during a failover: keep the Pi tunnel stopped
  seed-test.sh              copy the latest NAS data into /srv/bkk/test/instances/test
  build_web.sh              npm ci + vite build into a given instance's dist
  kuma_setup.py             idempotent: ntfy notification + all monitors in Uptime Kuma
  notify.sh                 send one ntfy message (used by the scripts)
  tests/                    bats-free plain bash tests: test_failover.sh, test_standby_sync.sh, test_pc_backup.ps1
launch/pc/
  pc_backup_to_mint.ps1     nightly PC backup + heartbeat
```

Modified: the PC script behind the task "BKK StreetSmart pull Pi backup" (implementer locates it with `schtasks /query /tn "BKK StreetSmart pull Pi backup" /v /fo list`) gets a heartbeat.

---

### Task 1: Base layout, notify helper, ntfy topic

**Files:** Create `launch/hpmint/install.sh` (first part), `launch/hpmint/notify.sh`, `launch/hpmint/README.md` (skeleton).

**Interfaces:**
- Produces: `/srv/bkk/{test,standby,secrets,logs}`, `/srv/bkk/venv` (Python 3.12 venv with the repo's `requirements.txt` and CPU torch from `https://download.pytorch.org/whl/cpu`), `/srv/bkk/secrets/ntfy-topic`, `/usr/local/bin/bkk-notify <title> <message> [priority]`.

- [ ] **Step 1:** `install.sh` creates the folders (owner `user`, `secrets` mode 700). It writes the ntfy topic only if the file is missing (`bkk-$(openssl rand -hex 8)`). It builds `/srv/bkk/venv` only if it is missing.
- [ ] **Step 2:** `notify.sh` does `curl -fsS -H "Title: $1" -H "Priority: ${3:-default}" -d "$2" https://ntfy.sh/$(cat /srv/bkk/secrets/ntfy-topic)`, and exits 0 even when the network fails (logs to `/srv/bkk/logs/notify.log`).
- [ ] **Step 3:** Copy the files to HP Mint and run `sudo bash install.sh`. Verify: `bkk-notify "BKK test" "hello"` arrives at `https://ntfy.sh/<topic>/json?poll=1` (curl from the PC shows the message).
- [ ] **Step 4:** Commit `feat(hpmint): base layout and ntfy helper`.

### Task 2: Test server :8001 on HP Mint (with web build)

**Files:** Create `launch/hpmint/bkk-test.service`, `seed-test.sh`, `build_web.sh`. Extend `install.sh` (Node LTS from NodeSource; the unit is installed but not enabled at boot, like the Pi test).

**Interfaces:**
- Consumes: `/srv/bkk/venv` (Task 1).
- Produces: `/srv/bkk/test`, a git clone checked out on branch `mint-test`, with `receive.denyCurrentBranch=updateInstead`. The PC pushes to it after `git remote add hpmint user@192.168.1.127:/srv/bkk/test`. `build_web.sh <checkout> <instance-dir>` runs `npm ci` and `npm run build -- --outDir <instance-dir>/dist` in `<checkout>/web`.

- [ ] **Step 1:** `bkk-test.service`: copy of `launch/pi/bkk-test.service` with paths `/srv/bkk/test`, `INSTANCE_DIR=/srv/bkk/test/instances/test`, `BMA_DATA_DIR=/srv/bkk/test/instances/test/data`, `ExecStart=/srv/bkk/venv/bin/python server.py`, `User=user`, `MemoryHigh=1500M`, `MemoryMax=2G`. Keep every `Environment=` line that turns off AI, YOLO and BMA.
- [ ] **Step 2:** `seed-test.sh`: rsync `/srv/nas/pi-backup/new_ccty_bangkok/instances/production/` → `/srv/bkk/test/instances/test/`, excluding `cache/`, `dist/` and `*.log`. Then rsync `/srv/nas/pi-backup/data_smartstreet/` → `/srv/bkk/test/instances/test/data/`. Refuse to run while `bkk-test` is active.
- [ ] **Step 3:** Clone the repo into `/srv/bkk/test` from the NAS mirror (`git clone /srv/nas/pi-backup/new_ccty_bangkok /srv/bkk/test`) and copy the mirror's `.env`. Run `seed-test.sh`, `build_web.sh /srv/bkk/test /srv/bkk/test/instances/test`, then `sudo systemctl start bkk-test`.
- [ ] **Step 4:** Verify: `curl -s -o /dev/null -w "%{http_code}" http://192.168.1.127:8001/` → `200`. `/healthz` returns JSON. Wait 10 minutes: no BMA requests appear in the journal (`journalctl -u bkk-test | grep -ci bma` only shows startup lines), and RSS stays under 1.5 GB.
- [ ] **Step 5:** Write the "Deploy a branch to test" section of `README.md` (push to `hpmint`, build, restart). Commit `feat(hpmint): test server :8001 with local web build`.

### Task 3: Backup heartbeats and nightly PC backup

**Files:** Create `launch/hpmint/pi-backup.sh` (copy of the live `/home/user/bin/pi-backup.sh`), `launch/pc/pc_backup_to_mint.ps1`, `launch/hpmint/tests/test_pc_backup.ps1`. Modify the PC pull-task script.

**Interfaces:**
- Consumes: the Kuma push URLs from Task 6, stored in `/srv/bkk/secrets/kuma-push.env` (HP Mint: `PUSH_PI_BACKUP=`) and `%USERPROFILE%\.bkk\kuma-push.env` (PC: `PUSH_PC_PULL=`, `PUSH_PC_BACKUP=`). The scripts read them at runtime. A missing file means no heartbeat and no error.
- Produces: `/srv/pc-backup/<yyyy-MM-dd>.tgz` (owner user, mode 600, folder 700).

- [ ] **Step 1:** Write `tests/test_pc_backup.ps1`. Run with a fake target folder (`-Target local:C:\...\scratch`) and assert: (a) the archive contains `weights/`, `.env` and `launch/`, and no `__pycache__` or `*.log`; (b) with 16 old archives present, 14 remain after a successful run; (c) when archive creation fails (target missing), no old archive is deleted and the exit code is not 0.
- [ ] **Step 2:** Run it. Expected: FAIL (the script does not exist).
- [ ] **Step 3:** Implement `pc_backup_to_mint.ps1 [-Target <ssh|local:path>]`. Default target: `ssh user@192.168.1.127`. Stream `tar -czf - --exclude=__pycache__ --exclude=*.log weights .env launch` into `ssh ... "cat > /srv/pc-backup/.part && mv .part <date>.tgz"`. Prune to 14 only after the move succeeds. Send push `status=up` or `status=down&msg=<reason>`.
- [ ] **Step 4:** Run the test. Expected: PASS. Then run against HP Mint once and check `ls -la /srv/pc-backup`.
- [ ] **Step 5:** Register a daily 03:00 scheduled task "BKK PC backup to HP Mint" for the current user (`schtasks /create /sc daily /st 03:00`, no admin). If schtasks is refused, stop and report: the user must allow it.
- [ ] **Step 6:** `pi-backup.sh`: add a heartbeat at the end (`up` if `rc=0`, else `down` with the last `!!` line as the message). Install it to `/home/user/bin/pi-backup.sh` (back up the old file as `.bak-2026-12-08`). Add the same heartbeat to the PC pull script.
- [ ] **Step 7:** Verify: `sudo systemctl start pi-backup.service`, then the Kuma monitor "Pi backup → NAS" shows up. Commit `feat(hpmint): backup heartbeats and nightly PC backup`.

### Task 4: Standby install and nightly sync

**Files:** Create `bkk-standby.service`, `bkk-standby-enviro.service`, `standby-sync.sh`, `tests/test_standby_sync.sh`. Extend `install.sh` (ENVIRO venv at `/srv/bkk/standby/ENVIRO/.venv` from `ENVIRO/requirements.txt`; install both units, enabled=no).

**Interfaces:**
- Produces: `/srv/bkk/standby` (code + `.env` + `instances/production` + `data_smartstreet` copy). Lock file `/srv/bkk/FAILOVER_ACTIVE`. `standby-sync.sh` runs from `standby-sync.timer` at 05:30, after `pi-backup` at 04:00.
- Units: same `Environment=` lines as `launch/pi/bkk-production.service` and `bkk-enviro.service`, with paths under `/srv/bkk/standby`, `BMA_DATA_DIR=/srv/bkk/standby/data_smartstreet`, `ExecStart=/srv/bkk/venv/bin/python server.py`, `User=user`, `MemoryMax=3G`.

- [ ] **Step 1:** Test `test_standby_sync.sh` (temp dirs for source and target): (a) with `FAILOVER_ACTIVE` present, the target is unchanged and the log says `skipped: failover active`; (b) without it, a file that is new in the source appears in the target; (c) `vehicle_counts.db` is copied from the mirror's snapshot path `instances/production/vehicle_counts.db`.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement `standby-sync.sh [--src DIR] [--dst DIR]` (defaults: the NAS mirror and `/srv/bkk/standby`). Use rsync with `--delete` for code only (exclude `instances/`, `.venv/`, `ENVIRO/.venv/`). Use rsync without `--delete` for `instances/production/` and `data_smartstreet/`. Refuse when either standby unit is active.
- [ ] **Step 4:** Run the test. Expected: PASS. Run once for real, then start `bkk-standby` alone on HP Mint as a smoke test: `curl http://127.0.0.2:8000/healthz` → 200, then stop it. Do the same for ENVIRO: `curl http://127.0.0.1:5050/enviro/` → 200 or a redirect. The cloudflared connector stays off the whole time.
- [ ] **Step 5:** Commit `feat(hpmint): standby BKK + ENVIRO with nightly sync`.

### Task 5: Failover scripts and guard

**Files:** Create `failover.sh`, `failover-guard.service`, `failover-guard.timer`, `cloudflared-standby.yml`, `tests/test_failover.sh`. Extend `install.sh` (install the cloudflared .deb; copy the tunnel credentials JSON from the Pi `/etc/cloudflared/a9928534-a0be-43c1-95f2-9800bd6442f5.json` to `/etc/cloudflared/` on HP Mint, root 600; `cloudflared-standby.service` installed but not enabled).

**Interfaces:**
- `failover.sh up [--force]`, `failover.sh down`, `failover.sh guard`, `failover.sh status`; symlinks `/usr/local/bin/failover-up`, `failover-down`, `failover-status`.
- `PI_SSH` and `SYSTEMCTL` can be overridden by environment variables so the test can stub them.

- [ ] **Step 1:** `test_failover.sh` with stubbed `PI_SSH`/`SYSTEMCTL` that log calls: (a) `up` while the Pi answers and its cloudflared is `active` → exit 1, no `start` calls; (b) `up --force` → order: stop `bkk-test`, `touch FAILOVER_ACTIVE`, start `bkk-standby` + `bkk-standby-enviro`, wait for health, start `cloudflared-standby`, notify; (c) `up` while the Pi does not answer SSH → proceeds after the prompt `yes`; (d) `guard` with the lock present and the Pi cloudflared `active` → calls `sudo systemctl stop cloudflared` on the Pi and notifies; (e) `guard` without the lock → does nothing; (f) `down` → order: stop `cloudflared-standby` first, then the standby units, remove the lock, then start the Pi cloudflared over SSH and check that `https://bkksmartstreet.com/healthz` returns 200.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement `failover.sh` to the order in the test. In `up`: if the Pi is reachable, try `sudo systemctl stop cloudflared` on it before starting the standby connector. `guard` runs from the timer every 60 s and exits at once when the lock is missing.
- [ ] **Step 4:** Run the test. Expected: PASS.
- [ ] **Step 5:** Live drill at a quiet hour, **only after the user says go**: `failover-up --force`, then check that `https://bkksmartstreet.com/healthz` answers from HP Mint (the `cf-ray` hostname header differs, or the standby journal shows the request). Then `failover-down` and confirm the Pi serves again. Record how long the site was down.
- [ ] **Step 6:** README sections "Pi is down: switch to HP Mint" and "Pi is back: switch home", in short plain Thai first, then the commands. Commit `feat(hpmint): manual failover with tunnel guard`.

### Task 6: Uptime Kuma monitors

**Files:** Create `launch/hpmint/kuma_setup.py`.

**Interfaces:**
- Runs on HP Mint in `/srv/bkk/venv` with `pip install uptime-kuma-api`. Reads `KUMA_USER`/`KUMA_PASS` from the environment (the user's admin login; the implementer reads them from `~/homelab-secrets.txt` on HP Mint without printing them). Idempotent: monitors are matched by name, then updated or created.
- Produces the push URLs written to `/srv/bkk/secrets/kuma-push.env` and to the PC `%USERPROFILE%\.bkk\kuma-push.env`.

- [ ] **Step 1:** Monitors (interval 60 s unless stated otherwise; all use the ntfy notification "ntfy BKK"):
  - HTTP `Pi production` `http://192.168.1.109:8000/healthz`
  - HTTP `Pi ENVIRO` `http://192.168.1.109:5050/`
  - HTTP `PC AI worker` `http://192.168.1.105:8100/` (accept any status below 500)
  - HTTP keyword `Public site` `https://bkksmartstreet.com/healthz`, interval 300
  - HTTP `HP Mint test` `http://192.168.1.127:8001/healthz`, notifications off (test may be stopped)
  - DNS `DNS router` resolve `bkksmartstreet.com` via `192.168.1.1`, interval 300
  - Ping `Internet` `1.1.1.1`, interval 120
  - HTTP `BMA site`: the BMA home page URL from `backend/bma/` config (not a camera image), interval 600, one request only
  - Push `Pi backup → NAS`, `PC pull Pi backup` and `PC backup → HP Mint`, each with heartbeat interval 93600 s (26 h)
- [ ] **Step 2:** Run it twice. The second run must report `0 created`.
- [ ] **Step 3:** Verify: every HTTP, DNS and ping monitor is up in the Kuma UI or API. Stop `bkk-test` for 3 min and confirm that no ntfy message is sent (notifications are off for test). Then point a copy of `PC AI worker` at a closed port and confirm that the ntfy message arrives. Delete the copy afterwards.
- [ ] **Step 4:** Commit `feat(hpmint): Uptime Kuma monitors for BKK, network and backups`.

### Task 7: Free RAM on the Pi

- [ ] **Step 1:** Close Chromium on the Pi (`pkill -u test chromium`). It runs from a desktop session, not from autostart (checked 2026-12-08).
- [ ] **Step 2:** Verify: `free -m` "available" rises by about 900 MB, and `curl http://192.168.1.109:8000/healthz` returns 200.
### Task 7b: Move bkk-monitor (collector + web) to HP Mint

The Pi's server trusts only 127.0.0.1, and its `/api` answers 403 to the LAN (API_SESSION). So the HP Mint collector reaches the Pi through SSH port forwards, which arrive at the Pi's loopback. Test :8001 is now local on HP Mint.

**Files:** Modify `launch/monitor/monitor_checks.py`, `launch/yolo_status.py:46`, `launch/ai_status.py:30` (port mapping only). Create `launch/hpmint/bkk-monitor-tunnel.service`, `bkk-monitor-collector.service`, `bkk-monitor-web.service` (HP Mint copies, paths under `/srv/bkk/standby`, `User=user`). Test: `tests/test_monitor_linux.py` (extend).

**Interfaces:**
- Env `MONITOR_REMOTE=test@192.168.1.109` (unset = today's behaviour, every check local). Env `MONITOR_PORT_MAP=8000:18000,5050:15050` (remote port → local forwarded port).
- New `launch/port_map.py: local_port(port: int) -> int`: the mapped port from `MONITOR_PORT_MAP`, or the same port when it is not mapped. `yolo_status`, `ai_status` and `monitor_checks.http_up` build their 127.0.0.1 URLs with it.
- `_systemctl(verb, unit, run)`: when `MONITOR_REMOTE` is set and the unit is `bkk-production`, `bkk-enviro` or `cloudflared`, it runs `ssh -o BatchMode=yes <remote> systemctl <verb> <unit>`. `bkk-test` stays local.
- `camera_age()` and `camera_counts()`: when `MONITOR_REMOTE` is set, read `/mnt/ssd/new_ccty_bangkok/instances/production/camera_status.json` over SSH (`stat -c %Y` and `cat`), each at most once per round.
- `bkk-monitor-tunnel.service`: `ssh -N -o ServerAliveInterval=15 -o ExitOnForwardFailure=yes -L 127.0.0.1:18000:127.0.0.1:8000 -L 127.0.0.1:15050:127.0.0.1:5050 test@192.168.1.109`, `Restart=always`.

- [ ] **Step 1:** Tests in `tests/test_monitor_linux.py`: (a) with `MONITOR_PORT_MAP` unset, `port_map.local_port(8000) == 8000`; (b) with `8000:18000`, `local_port(8000) == 18000` and `local_port(8001) == 8001`; (c) with `MONITOR_REMOTE` set, `_systemctl("is-active", "cloudflared", run=fake)` calls `["ssh", "-o", "BatchMode=yes", "test@192.168.1.109", "systemctl", "is-active", "cloudflared"]`, and `_systemctl(..., "bkk-test", ...)` calls plain `systemctl`; (d) with `MONITOR_REMOTE` set, `camera_counts("bma")` parses the JSON returned by a fake SSH run.
- [ ] **Step 2:** Run `python -m pytest tests/test_monitor_linux.py tests/test_monitor_checks.py -q`. Expected: new tests FAIL, old tests PASS.
- [ ] **Step 3:** Implement the changes. Keep the Windows and plain-Pi paths unchanged.
- [ ] **Step 4:** Run all `tests/test_monitor_*.py`. Expected: PASS.
- [ ] **Step 5:** On HP Mint: install the three units and start them. Compare one round of `collector.py` on HP Mint with one on the Pi: same rows, same states. Then, on the user's go: `sudo systemctl disable --now bkk-monitor-collector bkk-monitor-web` on the Pi. The PC shortcut `ssh -L 8090:127.0.0.1:8090` now targets `user@192.168.1.127`. Update `launch/monitor` docs and `launch/pi/install_monitor_icon.sh` notes.
- [ ] **Step 6:** Commit `feat(monitor): run the collector on HP Mint, reaching the Pi over SSH forwards`.

### Task 8: Runbook, memory, PR

- [ ] **Step 1:** Finish `launch/hpmint/README.md`. Add one line in `docs/MIGRATE_MACHINE.md` that points to it.
- [ ] **Step 2:** Push the branch and open a PR. Merge only on the user's word.
