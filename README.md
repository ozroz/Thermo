# Thermo — Pico USB TC-08 Temperature Logger

Standalone temperature logger for a Raspberry Pi 5 + Pico USB TC-08. An armhf
`logger` container reads the thermocouples and POSTs readings to an arm64 `host`
container (FastAPI + SQLite + a static dashboard), all orchestrated by
`docker-compose`.

The reader sits behind one interface with two implementations selected by the
`TC08_DRIVER` env var: `fake` (synthetic sine + noise, for Mac development) and
`real` (the Pico `picosdk` driver, Pi-only). This lets the entire pipeline run
on a Mac before touching hardware.

## Local development (Mac, fake mode)

Run the two services natively without Docker:

```bash
python3 -m venv .venv && .venv/bin/pip install -r host/requirements.txt requests

# Terminal 1 - host API + dashboard
DB_PATH=data/thermo.db .venv/bin/python -m uvicorn host.app.main:app --port 8000

# Terminal 2 - fake logger feeding the host
TC08_DRIVER=fake HOST_INGEST_URL=http://127.0.0.1:8000/ingest \
  .venv/bin/python -m logger.app.main
```

Then open http://127.0.0.1:8000 for the dashboard.

Or with Docker (fake stack via the Mac override):

```bash
docker compose -f docker-compose.yml -f docker-compose.mac.yml up --build
```

## API

See [docs/SCHEMA.md](docs/SCHEMA.md) for the data model and endpoint contract
(`POST /ingest`, `GET /api/latest`, `/api/history`, `/api/download`, `/api/status`).

## Deploy to the Raspberry Pi via SSH

Deployment copies the repo to the Pi with `rsync` over SSH and builds/runs the
containers **on the Pi** (no registry or cross-build needed: the logger builds as
native armhf and the host as native arm64).

### Prerequisites (on the Mac, one-time)

1. Set up key-based SSH login so the deploy/bootstrap scripts run
   non-interactively:

```bash
ssh-copy-id pi@raspberrypi.local
```

2. Configure the deploy target:

```bash
cp deploy/.env.example deploy/.env
```

Then edit `deploy/.env`:

```bash
PI_USER=pi
PI_HOST=raspberrypi.local   # or the Pi's static IP if mDNS is unreliable
PI_DIR=~/Thermo
```

### First-time bootstrap (bare Pi)

A fresh Pi has nothing preinstalled. After configuring `deploy/.env` above, run
the one-time bootstrap to install Docker Engine + the Compose plugin and add
your user to the `docker` group:

```bash
./deploy/bootstrap.sh
```

This SSHes into the Pi (using `deploy/.env`) and runs the equivalent of:

```bash
curl -fsSL https://get.docker.com | sh
sudo apt-get install -y docker-compose-plugin
sudo usermod -aG docker "$USER"   # log out / back in afterwards
```

### Deploy

From the repo root on the Mac:

```bash
./deploy/deploy.sh
```

This will:

1. Load `deploy/.env` (`PI_USER`, `PI_HOST`, `PI_DIR`).
2. `rsync -az --delete` the repo to `PI_USER@PI_HOST:PI_DIR`, excluding
   `data/`, `.git/`, and `deploy/.env` (the SQLite volume in `data/` is never
   overwritten).
3. SSH in and run `docker compose build && docker compose up -d` using the
   production `docker-compose.yml` (not the Mac override).
4. Print `docker compose ps` and the latest logs to confirm.

### Verify

From the Mac, open the dashboard:

```
http://raspberrypi.local:8000
```

You should see live readings. Re-running `./deploy/deploy.sh` redeploys cleanly
and preserves logged data in the `data/` volume.

### Useful remote commands

```bash
# tail logs
ssh pi@raspberrypi.local "cd ~/Thermo && docker compose logs -f"

# restart the stack
ssh pi@raspberrypi.local "cd ~/Thermo && docker compose restart"

# stop the stack
ssh pi@raspberrypi.local "cd ~/Thermo && docker compose down"
```

### Troubleshooting

- `raspberrypi.local` not resolving: use the Pi's IP in `deploy/.env` instead.
- Permission denied on Docker: confirm your user is in the `docker` group (see
  prerequisites) and that you logged out/in.
- USB / TC-08 not detected: see the hardware bring-up notes; verify with `lsusb`
  on the Pi.

> Security note: the host binds `0.0.0.0` with no authentication. Keep this on a
> trusted LAN only — do not expose it to the public internet as-is.
