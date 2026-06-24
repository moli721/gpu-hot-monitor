# GPU Hot Hub

A lightweight centralized server for collecting and visualizing GPU telemetry from multiple compute nodes. Built with FastAPI.

## Security Model

Recommended production topology:

```text
public users / agents -> HTTPS 443 -> Nginx -> 127.0.0.1:8080 -> FastAPI
```

- FastAPI listens on `127.0.0.1` only.
- Nginx is the only public listener.
- Dashboard access is protected by Nginx Basic Auth.
- Node ingest uses Bearer tokens on `POST /api/ingest`.
- Dashboard write operations use `X-GPU-Hub-Admin-Token`.
- All reporter nodes can share one `GPU_HOT_INGEST_TOKEN`.

## Requirements

- Python 3.8+
- `pip install -r requirements.txt`
- Nginx for public deployment

## Deploy Scripts

If the server already has Nginx, Python dependencies, `uvicorn`, `openssl`, and optionally `certbot`, use the deploy-only script:

```bash
bash deploy/deploy-gpu-hot-hub.sh
```

It writes `/etc/gpu-hot-hub.env`, installs the systemd service, configures Nginx Basic Auth, enables the Nginx site, starts the service, and optionally requests a Let's Encrypt certificate. It does not install OS packages or Python dependencies.

If you also want the script to install OS packages and create a Python virtual environment, use:

```bash
bash deploy/install-gpu-hot-hub.sh
```

The shared reporter token is also saved to:

```text
/etc/gpu-hot-hub.agent-tokens
```

## Manual Configuration

Create an environment file:

```bash
sudo cp deploy/gpu-hot-hub.env.example /etc/gpu-hot-hub.env
sudo chmod 600 /etc/gpu-hot-hub.env
```

Generate strong tokens:

```bash
openssl rand -hex 32
```

Example `/etc/gpu-hot-hub.env`:

```bash
GPU_HOT_ADMIN_TOKEN=replace-with-admin-token
GPU_HOT_INGEST_TOKEN=replace-with-shared-reporter-token
GPU_HOT_BASIC_AUTH_USER=replace-with-dashboard-user
GPU_HOT_BASIC_AUTH_PASSWORD=replace-with-dashboard-password
GPU_HOT_MAX_NODES=200
GPU_HOT_MAX_GPUS_PER_NODE=16
```

`GPU_HOT_BASIC_AUTH_USER` and `GPU_HOT_BASIC_AUTH_PASSWORD` are used by the deploy scripts as defaults when creating the Nginx Basic Auth file. The FastAPI app itself does not read them for login.

Token values can also be stored as `sha256:<hex-digest>` so the environment file does not contain plaintext tokens. Agents and admins still send the original plaintext token.

```bash
printf %s 'your-token' | sha256sum
```

`GPU_HOT_NODE_TOKENS` is still supported as an optional advanced mode for per-node ingest tokens. `GPU_HOT_TOKEN` is accepted as a legacy alias for `GPU_HOT_INGEST_TOKEN`.

## Running Locally

Copy the local env template and set your own tokens:

```bash
cp .env.example .env
```

`uvicorn` does not automatically read `.env`; load the values in your shell first, or pass them inline:

```bash
GPU_HOT_ADMIN_TOKEN=admin-token \
GPU_HOT_INGEST_TOKEN=reporter-token \
uvicorn center:app --host 127.0.0.1 --port 8080
```

Open:

```text
http://127.0.0.1:8080
```

When editing aliases, GPU occupancy, GPU reservations, or deleting a node, the dashboard asks for `GPU_HOT_ADMIN_TOKEN`.

## Reporter Ingest Example

Every reporter uses the shared `GPU_HOT_INGEST_TOKEN`:

```bash
curl -X POST http://127.0.0.1:8080/api/ingest \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer reporter-token' \
  -d '{
    "node_id": "worker-a",
    "hostname": "worker-a",
    "data": {
      "gpus": {
        "0": {
          "utilization": 25,
          "memory_used": 1000,
          "memory_total": 24000,
          "temperature": 55,
          "power_draw": 120
        }
      }
    }
  }'
```

## systemd

Install the service after adjusting `User`, `Group`, and `WorkingDirectory` in `gpu-hot-center.service`:

```bash
sudo cp gpu-hot-center.service /etc/systemd/system/gpu-hot-center.service
sudo systemctl daemon-reload
sudo systemctl enable --now gpu-hot-center
```

The service intentionally runs Uvicorn on:

```text
127.0.0.1:8080
```

Do not expose this port directly to the public internet.

## Nginx Reverse Proxy

Install Basic Auth tooling and create a dashboard user:

```bash
sudo apt install nginx apache2-utils certbot python3-certbot-nginx
sudo htpasswd -c /etc/nginx/.gpu-hot-hub.htpasswd admin
```

Install the Nginx site:

```bash
sudo cp deploy/nginx-gpu-hot-hub.conf /etc/nginx/sites-available/gpu-hot-hub
sudo ln -s /etc/nginx/sites-available/gpu-hot-hub /etc/nginx/sites-enabled/gpu-hot-hub
```

Edit `/etc/nginx/sites-available/gpu-hot-hub` and replace:

- `gpu.example.com`

The default HTTP listener is `18081`, so the dashboard is available at:

```text
http://<server-ip>:18081/
```

To use another HTTP listener port with the deploy scripts, set `GPU_HOT_PUBLIC_HTTP_PORT` before running them.

Validate and reload:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

Firewall/security group should expose `18081/tcp` for HTTP access. Keep `8080/tcp` closed publicly because it is the private Uvicorn backend port.

If you later use Let's Encrypt HTTPS with a domain, you will also need `80/tcp` and `443/tcp` open for certificate issuance and HTTPS access.

If visiting `http://<server-ip>:18081/` does not hit GPU Hot Hub, confirm this site is enabled and reload Nginx:

```bash
sudo unlink /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
```
