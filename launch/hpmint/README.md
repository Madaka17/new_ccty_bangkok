# HP Mint home lab

## Overview

The HP Mint laptop (Linux Mint 22.3, 192.168.1.127) runs jobs that support the
BKK StreetSmart site. It hosts a test copy of the site, watches the live
server (the Acer, 192.168.1.129), keeps backups, and holds a standby copy of the site.
Push alerts go to the phone through ntfy.

## Test server

The test server runs on port 8001 at http://192.168.1.127:8001 (LAN only).
It runs from `/srv/bkk/test` on branch `mint-test`. It uses the shared venv at
`/srv/bkk/venv`. YOLO, BMA fetching and AI are off. Data lives in
`/srv/bkk/test/instances/test`.

### Deploy a branch to test

Push the branch from the PC, then build the web UI and restart the server.
Run these on the PC:

```
# One-time: the key for this host is ~/.ssh/hpmint_ed25519.
# Set it for git pushes instead of editing ~/.ssh/config.
export GIT_SSH_COMMAND="ssh -i ~/.ssh/hpmint_ed25519 -o BatchMode=yes"

git push hpmint <branch>:mint-test
```

Then run these on HP Mint (`ssh -i ~/.ssh/hpmint_ed25519 user@192.168.1.127`):

```
cd /srv/bkk/test
git checkout mint-test
bash /srv/bkk/test/launch/hpmint/build_web.sh /srv/bkk/test /srv/bkk/test/instances/test
sudo systemctl restart bkk-test
curl -s http://127.0.0.1:8001/healthz
```

`git push` to `mint-test` works because the clone has
`receive.denyCurrentBranch=updateInstead`. The working tree updates with the
push. The `.env` file in the clone is not in git, so a push never changes it.

### Reset the data from production

Only do this when the test server is stopped. It copies the production
instance and data from the NAS mirror. Full copies, no hardlinks.

```
sudo systemctl stop bkk-test
bash /srv/bkk/test/launch/hpmint/seed-test.sh
sudo systemctl start bkk-test
```

`seed-test.sh` refuses to run while `bkk-test` is active.

### Unit and install

`install.sh` copies `bkk-test.service` to `/etc/systemd/system` and reloads
systemd. It does not enable the unit, so the test server does not start at
boot. Start it by hand with `sudo systemctl start bkk-test`.

The Node.js LTS step only runs when `node` is missing.

## Monitoring

_To be written in a later task._

## Backups

_To be written in a later task._

## Failover

Not built yet: there is no `failover-up` command. `standby-sync` keeps the copy and
`install.sh` installs the `bkk-standby` units, but nothing moves the public tunnel.
Never start the standby units while the Acer serves the site.

## Monitor

_To be written in a later task._
