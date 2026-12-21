# Production deployment: skulgen.com on the shared VPS

This backend is deployed at `/opt/skulgen/backend` on `159.198.75.103`
(`server1.tgcg.online`), a VPS shared with an unrelated, already-live
production app (TGCG). Everything below is scoped to stay fully isolated from
it — a separate Linux user, a separate Postgres database, a separate
systemd service on a different port, and a separate nginx server block.
Nothing here was done to, or needs to touch, anything under `/opt/tgcg`,
TGCG's `tgcg-api.service`, or the `tgcg` Postgres role/database.

## Layout

| What | Where |
| --- | --- |
| Code | `/opt/skulgen/backend` (git clone of this repo, `origin/main`) |
| Linux user | `skulgen` (system user, `/sbin/nologin`, owns `/opt/skulgen`) |
| Python | `/opt/skulgen/backend/.venv` (python3.12) |
| Env file | `/opt/skulgen/backend/.env` (mode 600, owned by `skulgen`) |
| Postgres | database `skulgen`, role `skulgen`, same Postgres 16 server as `tgcg` |
| App process | `skulgen-api.service` (systemd), gunicorn bound to `127.0.0.1:8001` |
| Static files | `/opt/skulgen/backend/staticfiles` (nginx serves `/static/` directly) |
| Uploaded files | `/opt/skulgen/backend/media` — `MEDIA_LOCAL_ROOT` in `.env` must point here: it is the only directory the hardened units may write to (`ReadWritePaths`), and nginx refuses `/media/`, so files (passport photographs among them) are only ever served through the API's own permission checks |
| nginx | `/etc/nginx/conf.d/skulgen.conf` |
| TLS | `/etc/letsencrypt/live/skulgen.com/` (one cert covering skulgen.com, www, api, admin, app); certbot's own systemd timer renews it |
| Cache | Valkey (Redis-compatible), `valkey.service`, `127.0.0.1:6379`, password in `/opt/skulgen/backend/.env`'s `REDIS_URL` — shared with nothing else on this box |

## Postgres authentication

The server's default `pg_hba.conf` uses `ident` for TCP connections on
127.0.0.1, which Django/psycopg cannot satisfy (there is no identd running).
Rather than change that default (which TGCG's own connection method may rely
on), two narrow rules were inserted **before** the generic `ident` rules,
scoped only to `skulgen`/`skulgen`:

```
host    skulgen         skulgen         127.0.0.1/32            scram-sha-256
host    skulgen         skulgen         ::1/128                 scram-sha-256
```

Applied with `pg_ctl reload` (a config reload, not a server restart — TGCG's
connections were never interrupted). A backup of the original file is at
`/var/lib/pgsql/data/pg_hba.conf.bak-skulgen-<timestamp>`.

## systemd unit

`/etc/systemd/system/skulgen-api.service` mirrors TGCG's own unit's hardening
(`ProtectSystem=strict`, `NoNewPrivileges`, `PrivateTmp`, `UMask=0077`,
`ReadWritePaths` limited to the `media` directory), with its own
`RuntimeDirectory=skulgen`, its own `User=skulgen`, and `--bind 127.0.0.1:8001`
(TGCG owns 8000). `systemctl status skulgen-api.service` / `journalctl -u
skulgen-api.service` for logs.

## nginx

`/etc/nginx/conf.d/skulgen.conf` has the HTTP (port 80) block serving the
ACME challenge and redirecting everything else to HTTPS, followed by the
HTTPS server blocks for `api.skulgen.com`, `admin.skulgen.com`, `privacy.skulgen.com` (static, the privacy policy) and
`console.skulgen.com` (all proxying to `127.0.0.1:8001` — `console.skulgen.com`
redirects `/` to `/console/`, same pattern as `admin.skulgen.com` and `/admin/`)
— also kept here as `deploy/nginx-skulgen-https.conf`, the exact text appended
to the live file.

`skulgen.com`, `www.skulgen.com` and `app.skulgen.com` have DNS and will be
covered by the TLS cert, but have no nginx server block yet: there is no
content to serve there (the marketing site and a future web build don't
exist yet). Unmatched HTTPS traffic falls through to the server's existing
default `444` block, the same as any other unmatched host on this box.

## What a redeploy looks like

```
cd /opt/skulgen/backend
git pull
sudo -u skulgen .venv/bin/pip install -r requirements.txt
sudo -u skulgen .venv/bin/python manage.py migrate --noinput
sudo -u skulgen .venv/bin/python manage.py collectstatic --noinput
systemctl restart skulgen-api.service
```

## Releasing the app: every release blocks the one before

The app tells the API which build it is and where it came from (`X-SkulGen-Channel`,
`X-SkulGen-Build`); `apps.releases.middleware` refuses any build older than the newest
release recorded for its channel (426 `update_required`), and the app then shows
"Update SkulGen" and nothing else. Builds before 28 do not send the headers and are
never blocked.

`deploy/release-app.sh BUILD VERSION APK_SHA256` does a whole release of the web app and
the APK (files, download page, then recording both), from uploads placed in `/root`; see
its header. By hand, record a release as the **last** step, once its files can be
downloaded, because everyone on an older build of that channel is blocked at that moment:

```
# web app: after the new build is in /var/www/skulgen-site/app
sudo -u skulgen .venv/bin/python manage.py record_app_release web 28 --app-version 1.0.0
# APK: after skulgen.com/download/ offers it
sudo -u skulgen .venv/bin/python manage.py record_app_release apk 28 --app-version 1.0.0
```

Google Play builds are made with `--dart-define=APP_CHANNEL=play` and recorded in the
console (Releases) only once Google shows the build as live. A release recorded by
mistake is withdrawn there, and the one before it applies again.

## Campaigns: the sender timer, and connecting SMS

Campaigns are written and sent from the console (Marketing). The pop-up shows at
once; inbox messages, emails and texts are made and sent by `send_campaigns`, run
every minute by `skulgen-campaigns.timer` (installed and enabled):

```
sudo cp deploy/skulgen-campaigns.service deploy/skulgen-campaigns.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now skulgen-campaigns.timer
systemctl list-timers skulgen-campaigns.timer
journalctl -u skulgen-campaigns.service -n 20     # "Started 1, sent or tried 40, finished 1."
```

Email goes through Brevo like every other email. Links and pictures in campaign
emails use `PUBLIC_BASE_URL` (default `https://api.skulgen.com`).

SMS goes through Termii. Until these three are in `/opt/skulgen/backend/.env`, the
console says SMS is not connected and refuses to send a campaign with SMS ticked:

```
TERMII_API_KEY=...          # Termii dashboard
TERMII_BASE_URL=https://... # your account's own base URL, on the Termii dashboard
TERMII_SENDER_ID=SkulGen    # must be approved by Termii first (3-11 letters)
# TERMII_CHANNEL=generic    # the default; promotional, no texts 8 PM-8 AM (MTN)
```

then `systemctl restart skulgen-api.service`. The timer reads `.env` on each run.

## Prepared but not installed: billing automation timers

`skulgen-roster-meters.{service,timer}` and `skulgen-billing-cycles.{service,timer}`
(kept here as the exact unit files to install) run `publish_roster_meters` daily at
01:45 and `run_billing_cycles` daily at 02:15 - roster meters must be fresh before a
billing cycle can issue an invoice, hence the ordering. Neither is installed or enabled
yet; commercial automatic invoicing stays off regardless (each plan's own
`BillingCyclePolicy.automatic_invoicing_enabled` is a separate, per-plan gate, off by
default, so installing these timers alone does not start charging anyone - but do not
install them without explicit authorization to activate billing automation). To install:

```
sudo cp deploy/skulgen-roster-meters.service deploy/skulgen-roster-meters.timer \
        deploy/skulgen-billing-cycles.service deploy/skulgen-billing-cycles.timer \
        /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now skulgen-roster-meters.timer skulgen-billing-cycles.timer
```

## Media worker

`skulgen-media-jobs.service` runs `manage.py run_media_jobs --loop` all the
time: it verifies uploads, builds thumbnails, retries what failed and purges
retired files' bytes. The API still runs a few seconds of that work itself
right after an upload (`MEDIA_INLINE_JOBS`), so a new photo is ready at once;
the worker takes everything else. Both claim jobs safely, never twice. It
restarts by itself if it stops, and is capped at 1 GB of memory.

```
sudo install -m 644 deploy/skulgen-media-jobs.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now skulgen-media-jobs.service
```

It is tied to the API (`PartOf=`, `WantedBy=skulgen-api.service`): a redeploy's
`systemctl restart skulgen-api.service` restarts the worker too, so it never
keeps running old code, and starting or stopping the API does the same to it.
`journalctl -u skulgen-media-jobs.service` for its log.

Video previews come from `ffmpeg` (`/usr/bin/ffmpeg`, EPEL's `ffmpeg-free` with
Cisco's `openh264` for H.264), installed with:

```
sudo dnf install --enablerepo=crb --setopt=install_weak_deps=False ffmpeg-free openh264
```

(`--enablerepo=crb` only for that install: EPEL's `rubberband` needs `ladspa`
from AlmaLinux's CRB; CRB stays disabled.) It reads H.264 (most phone videos),
VP8/VP9, AV1, MPEG-4 and ProRes, but not HEVC/H.265 (iPhones' default): such a
video, like a damaged one, stays available with no preview - never failed.

## Smart Money Collection worker

`skulgen-collection-jobs.service` runs `manage.py run_collection_jobs --loop`:
it makes and retires families' collection accounts (school-fees accounts from
collection batches, and store accounts for things bought from the school store
on the family's account), retries provider calls that timed out, ends grace
periods that are over and looks again at planned provider switches. The API
still makes an account straight after a request when it can
(`SMART_COLLECTION_INLINE_JOBS`); the worker does the rest. Every provider call
carries the same idempotency key on each try, so a job is never done twice.

It also looks after parents' store orders: an order with nothing paid towards
it is cancelled 7 days after it was placed, so its held items go back on the
shelf, and the family is reminded the day before. An order that is partly paid
is left alone. Each round logs how many it cancelled.

```
sudo install -m 644 deploy/skulgen-collection-jobs.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now skulgen-collection-jobs.service
```

Like the media worker it is tied to the API, restarts by itself, and logs to
`journalctl -u skulgen-collection-jobs.service`.

## Backups

Every night at 03:00 UTC (04:00 in Nigeria) `skulgen-backup.timer` runs
`/usr/local/sbin/skulgen-backup` (`deploy/skulgen-backup.sh`), which makes
`/var/backups/skulgen/<UTC time>/` (root only) holding the whole `skulgen`
database (`skulgen.dump`), every uploaded file (`media.tar.gz`), the server
settings needed to rebuild SkulGen (`config.tar.gz`: `.env` with its secrets,
the nginx site, the `skulgen-*` systemd units), a `manifest.txt` and
`SHA256SUMS`. `/var/backups/skulgen/latest` points at the newest. It keeps every
night for 14 days, Sundays for 8 weeks and the 1st of each month for 6 months,
and refuses to run if it would leave less than 20 GB free on the disk the other
sites share. It reads only SkulGen's own database, files and settings.

If a backup fails, `skulgen-backup-alert.service` emails `OPS_ALERT_EMAIL`
(hello@skulgen.com) the failed run's log lines through Brevo.

Install or update (after `git pull`):

```
sudo install -m 700 deploy/skulgen-backup.sh /usr/local/sbin/skulgen-backup
sudo install -d -m 700 /var/backups/skulgen
sudo install -m 644 deploy/skulgen-backup.service deploy/skulgen-backup.timer \
        deploy/skulgen-backup-alert.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now skulgen-backup.timer
```

Run one now: `sudo systemctl start skulgen-backup.service`; see how it went:
`journalctl -u skulgen-backup.service -n 20`.

### Restoring

Check the copy first: `cd /var/backups/skulgen/latest && sha256sum -c SHA256SUMS`.

- **Database** (stop the API and the timers first so nothing writes meanwhile:
  `systemctl stop skulgen-api.service skulgen-campaigns.timer`):

  ```
  sudo -u postgres dropdb skulgen
  sudo -u postgres createdb -O skulgen skulgen
  sudo -u postgres pg_restore -d skulgen /var/backups/skulgen/latest/skulgen.dump
  ```

  On a new server, create the role first with the password in the backed-up
  `.env`'s `DATABASE_URL`: `sudo -u postgres createuser -P skulgen`.
- **Uploaded files**: `sudo tar -C /opt/skulgen/backend -xzf .../media.tar.gz`,
  then `sudo chown -R skulgen:skulgen /opt/skulgen/backend/media`.
- **Settings**: `tar -tzf .../config.tar.gz` lists them; extract only what you
  need, e.g. `sudo tar -C / -xzf .../config.tar.gz opt/skulgen/backend/.env`.

Then `systemctl start skulgen-api.service skulgen-campaigns.timer`.

## Not yet wired up here

- **Background workers** `run_mandate_jobs --loop`, `run_collection_jobs --loop`
  and `expire_transferverify_alerts` — see the "Process types" section of the
  main `README.md`. None of these have a systemd unit or cron entry on this
  server yet.
- **Malware scanning**: `clamscan` is not installed, so uploads verify without
  a scan (the media service's own fallback; it starts scanning the day the
  binary is on the PATH).
- **Off-site copies** of the nightly backups (see "Backups") — they are on this
  server's own disk only, so they do not survive losing the server itself.
- A firewall layer on this VPS (`firewalld`/`ufw`) is inactive; whatever
  network-level filtering exists is at the cloud provider, outside this
  repo's scope to change.
