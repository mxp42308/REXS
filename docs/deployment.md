# Deploy REXS on a Linux server

Use one Ubuntu 24.04 server with systemd, Caddy, Python 3.12, uv, Git, and zip
installed. Point a domain at the server. Allow inbound TCP ports 80 and 443.
Keep application port 8100 private. Run the commands from an administrative account.

## Install the project

Set the repository URL and hostname to your values:

```sh
REXS_REPOSITORY=https://github.com/YOUR-ACCOUNT/REXS.git
REXS_DOMAIN=rexs.example.com
sudo useradd --system --create-home --home-dir /var/lib/rexs --shell /usr/sbin/nologin rexs
sudo install -d -o rexs -g rexs /opt/rexs
sudo -u rexs git clone "$REXS_REPOSITORY" /opt/rexs
cd /opt/rexs
sudo -u rexs "$(command -v uv)" sync --locked --python 3.12
sudo /opt/rexs/.venv/bin/python -m playwright install-deps chromium
sudo -u rexs env PLAYWRIGHT_BROWSERS_PATH=/opt/rexs/browsers \
  /opt/rexs/.venv/bin/python -m playwright install chromium
```

Use a system-wide uv executable that the `rexs` user can access. The checked-in
registry is ready to load. Reimport it only when intentionally updating the source
workbook. The application user needs write access to `data/` for caches and memory.

## Configure secrets

```sh
sudo install -m 600 -o root -g root .env.example /etc/rexs.env
sudoedit /etc/rexs.env
```

Set `REXS_HOST` to the domain without a scheme or path. Set `REXS_PASSWORD` to a
random password of at least 16 characters. Set `TYPESAFE_API_KEY` for interpretation.
Keep `INVENTORY_BACKEND=local` for Chromium. Set the browser path to
`PLAYWRIGHT_BROWSERS_PATH=/opt/rexs/browsers`.

The systemd service reads `/etc/rexs.env`. It does not load the checkout's `.env`.
The hosted session cookie requires HTTPS. Do not disable hosted mode to test the
public endpoint.

## Start the service and HTTPS proxy

```sh
sudo install -m 644 deploy/rexs.service /etc/systemd/system/rexs.service
sudo systemctl daemon-reload
sudo systemctl enable --now rexs
sudo systemctl status rexs --no-pager
sed "s/REXS_PUBLIC_HOST/$REXS_DOMAIN/g" deploy/Caddyfile.template | sudo tee /etc/caddy/rexs.caddy >/dev/null
```

Add `import /etc/caddy/rexs.caddy` to `/etc/caddy/Caddyfile`. Preserve any existing
sites. Validate the configuration before reloading:

```sh
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
curl --fail --silent --show-error "https://$REXS_DOMAIN/login" -o /dev/null
```

Open the HTTPS URL and sign in. In the authenticated browser, open `/api/health`.
Expect `app` to be `ok`. Key presence and `inventory_ready` do not prove live
provider access. The health endpoint requires authentication in hosted mode.

## Verify inventory on the server

Use the service account and the same browser location:

```sh
sudo -u rexs env PLAYWRIGHT_BROWSERS_PATH=/opt/rexs/browsers \
  /opt/rexs/.venv/bin/python scripts/inventory_preflight.py https://www.wolfpointeast.com
```

This checks connectivity and Chromium launch. Complete the
[inventory validation gate](inventory-validation.md#deployment-gate) before
relying on extracted units. A successful HTTP response does not prove inventory
accuracy or complete pagination.

## Operate and update

Keep `--workers 1` in `deploy/rexs.service`. Login sessions and scan jobs are
process-local. Restarts sign users out and interrupt scans. Shared-password users
can access the same jobs. Multiple replicas need a separate state and identity design.

Inspect logs with `sudo journalctl -u rexs -n 100 --no-pager`.
Back up `/etc/rexs.env` securely and back up `data/` before updates. The repository
ignores runtime caches and property memory. Retain the deployed commit ID for rollback.
Wait for scans to finish, then stop the service, check out the reviewed release,
repeat the locked dependency and browser installation commands, and run the tests.
Start the service and repeat the authenticated health check. If the update fails,
restore the previous commit and its locked dependencies before restarting.

The [uv GitHub Actions guide](https://docs.astral.sh/uv/guides/integration/github/)
and [Playwright browser guide](https://playwright.dev/python/docs/browsers) describe
the dependency and browser installation commands used here.
