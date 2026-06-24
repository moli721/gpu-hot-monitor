#!/usr/bin/env bash
set -Eeuo pipefail

SERVICE_NAME="gpu-hot-center"
ENV_FILE="/etc/gpu-hot-hub.env"
AGENT_TOKENS_FILE="/etc/gpu-hot-hub.agent-tokens"
NGINX_SITE="/etc/nginx/sites-available/gpu-hot-hub"
NGINX_LINK="/etc/nginx/sites-enabled/gpu-hot-hub"
HTPASSWD_FILE="/etc/nginx/.gpu-hot-hub.htpasswd"
APP_PORT="8080"
PUBLIC_HTTP_PORT="${GPU_HOT_PUBLIC_HTTP_PORT:-18081}"

if [[ "${EUID}" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
        exec sudo bash "$0" "$@"
    fi
    echo "This script must run as root." >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"

log() {
    printf '\n[+] %s\n' "$*"
}

warn() {
    printf '\n[!] %s\n' "$*" >&2
}

backup_file() {
    local path="$1"
    if [[ -e "${path}" || -L "${path}" ]]; then
        cp -a "${path}" "${path}.bak.${TIMESTAMP}"
        echo "Backed up ${path} -> ${path}.bak.${TIMESTAMP}"
    fi
}

require_cmd() {
    local cmd="$1"
    if ! command -v "${cmd}" >/dev/null 2>&1; then
        echo "Missing required command: ${cmd}" >&2
        echo "Install it first, then rerun this deploy script." >&2
        exit 1
    fi
}

prompt_default() {
    local label="$1"
    local default_value="$2"
    local value
    read -r -p "${label} [${default_value}]: " value
    printf '%s' "${value:-${default_value}}"
}

prompt_secret_default_generated() {
    local label="$1"
    local generated="$2"
    local value
    read -r -s -p "${label} [auto-generate]: " value
    printf '\n' >&2
    printf '%s' "${value:-${generated}}"
}

confirm_default_yes() {
    local label="$1"
    local value
    read -r -p "${label} [Y/n]: " value
    case "${value}" in
        n|N|no|NO|No) return 1 ;;
        *) return 0 ;;
    esac
}

random_token() {
    openssl rand -hex 32
}

json_escape() {
    python3 -c 'import json,sys; print(json.dumps(sys.argv[1], ensure_ascii=False))' "$1"
}

detect_uvicorn() {
    local candidate=""
    if [[ -x "${PROJECT_DIR}/.venv/bin/uvicorn" ]]; then
        candidate="${PROJECT_DIR}/.venv/bin/uvicorn"
    elif [[ -x "${PROJECT_DIR}/gpu-hot-hub/bin/uvicorn" ]]; then
        candidate="${PROJECT_DIR}/gpu-hot-hub/bin/uvicorn"
    elif command -v uvicorn >/dev/null 2>&1; then
        candidate="$(command -v uvicorn)"
    fi
    printf '%s' "${candidate}"
}

write_env_file() {
    local admin_token="$1"
    local ingest_token="$2"
    local dashboard_user="$3"
    local dashboard_password="$4"

    log "Writing ${ENV_FILE}"
    backup_file "${ENV_FILE}"
    install -m 600 -o root -g root /dev/null "${ENV_FILE}"
    cat > "${ENV_FILE}" <<EOF
GPU_HOT_ADMIN_TOKEN=${admin_token}
GPU_HOT_INGEST_TOKEN=${ingest_token}
GPU_HOT_BASIC_AUTH_USER=${dashboard_user}
GPU_HOT_BASIC_AUTH_PASSWORD=${dashboard_password}
GPU_HOT_MAX_NODES=200
GPU_HOT_MAX_GPUS_PER_NODE=16
EOF
}

write_reporter_token_file() {
    local ingest_token="$1"

    log "Writing ${AGENT_TOKENS_FILE}"
    backup_file "${AGENT_TOKENS_FILE}"
    install -m 600 -o root -g root /dev/null "${AGENT_TOKENS_FILE}"
    cat > "${AGENT_TOKENS_FILE}" <<EOF
GPU_HOT_INGEST_TOKEN=${ingest_token}
EOF
}

write_systemd_service() {
    local service_file="/etc/systemd/system/${SERVICE_NAME}.service"

    log "Writing ${service_file}"
    backup_file "${service_file}"
    cat > "${service_file}" <<EOF
[Unit]
Description=GPU Hot Hub Dashboard Center
After=network.target

[Service]
User=${APP_USER}
Group=${APP_GROUP}
WorkingDirectory=${PROJECT_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${UVICORN_BIN} center:app --host 127.0.0.1 --port ${APP_PORT}

NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=${PROJECT_DIR}

Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
}

write_nginx_http_config() {
    local domain="$1"
    local server_name="${domain:-_}"
    local listen_args="${PUBLIC_HTTP_PORT}"

    if [[ -z "${domain}" ]]; then
        listen_args="${PUBLIC_HTTP_PORT} default_server"
    fi

    log "Writing HTTP Nginx config"
    backup_file "${NGINX_SITE}"
    cat > "${NGINX_SITE}" <<EOF
limit_req_zone \$binary_remote_addr zone=gpu_hot_ingest:10m rate=5r/s;
limit_req_zone \$binary_remote_addr zone=gpu_hot_ui:10m rate=10r/s;

upstream gpu_hot_hub_app {
    server 127.0.0.1:${APP_PORT};
    keepalive 16;
}

server {
    listen ${listen_args};
    server_name ${server_name};

    client_max_body_size 1m;
    server_tokens off;

    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "no-referrer" always;
    add_header X-Frame-Options "DENY" always;

    location ^~ /.well-known/acme-challenge/ {
        auth_basic off;
        root /var/www/html;
    }

    auth_basic "GPU Hot Hub";
    auth_basic_user_file ${HTPASSWD_FILE};

    location = /api/ingest {
        auth_basic off;
        limit_except POST { deny all; }
        limit_req zone=gpu_hot_ingest burst=30 nodelay;

        proxy_pass http://gpu_hot_hub_app;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location = /docs { return 404; }
    location = /redoc { return 404; }
    location = /openapi.json { return 404; }

    location / {
        limit_req zone=gpu_hot_ui burst=60 nodelay;

        proxy_pass http://gpu_hot_hub_app;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Authorization "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF
}

write_nginx_https_config() {
    local domain="$1"

    log "Writing HTTPS Nginx config"
    backup_file "${NGINX_SITE}"
    cat > "${NGINX_SITE}" <<EOF
limit_req_zone \$binary_remote_addr zone=gpu_hot_ingest:10m rate=5r/s;
limit_req_zone \$binary_remote_addr zone=gpu_hot_ui:10m rate=10r/s;

upstream gpu_hot_hub_app {
    server 127.0.0.1:${APP_PORT};
    keepalive 16;
}

server {
    listen 80;
    server_name ${domain};

    location ^~ /.well-known/acme-challenge/ {
        auth_basic off;
        root /var/www/html;
    }

    location / {
        return 301 https://\$host\$request_uri;
    }
}

server {
    listen 443 ssl http2;
    server_name ${domain};

    ssl_certificate /etc/letsencrypt/live/${domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/${domain}/privkey.pem;

    client_max_body_size 1m;
    server_tokens off;

    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "no-referrer" always;
    add_header X-Frame-Options "DENY" always;

    auth_basic "GPU Hot Hub";
    auth_basic_user_file ${HTPASSWD_FILE};

    location = /api/ingest {
        auth_basic off;
        limit_except POST { deny all; }
        limit_req zone=gpu_hot_ingest burst=30 nodelay;

        proxy_pass http://gpu_hot_hub_app;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location = /docs { return 404; }
    location = /redoc { return 404; }
    location = /openapi.json { return 404; }

    location / {
        limit_req zone=gpu_hot_ui burst=60 nodelay;

        proxy_pass http://gpu_hot_hub_app;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Authorization "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF
}

configure_nginx_auth() {
    log "Configuring Nginx Basic Auth"
    backup_file "${HTPASSWD_FILE}"
    if command -v htpasswd >/dev/null 2>&1; then
        printf '%s\n' "${DASHBOARD_PASSWORD}" | htpasswd -ci "${HTPASSWD_FILE}" "${DASHBOARD_USER}" >/dev/null
    else
        local password_hash
        password_hash="$(printf '%s\n' "${DASHBOARD_PASSWORD}" | openssl passwd -apr1 -stdin)"
        install -m 640 -o root -g root /dev/null "${HTPASSWD_FILE}"
        printf '%s:%s\n' "${DASHBOARD_USER}" "${password_hash}" > "${HTPASSWD_FILE}"
    fi
    chmod 640 "${HTPASSWD_FILE}"
    if getent group www-data >/dev/null 2>&1; then
        chgrp www-data "${HTPASSWD_FILE}"
    fi
}

enable_nginx_site() {
    mkdir -p /etc/nginx/sites-enabled /etc/nginx/sites-available
    ln -sfn "${NGINX_SITE}" "${NGINX_LINK}"
    nginx -t
    systemctl enable --now nginx
    systemctl reload nginx
}

start_app_service() {
    log "Starting ${SERVICE_NAME}"
    systemctl daemon-reload
    systemctl enable --now "${SERVICE_NAME}"
    systemctl restart "${SERVICE_NAME}"
    systemctl --no-pager --full status "${SERVICE_NAME}" || true
}

issue_certificate_if_requested() {
    local domain="$1"
    local email="$2"

    if [[ -z "${domain}" ]]; then
        warn "No domain provided. Keeping HTTP-only Nginx config. HTTPS requires a domain and public reachability."
        return
    fi

    if ! command -v certbot >/dev/null 2>&1; then
        warn "certbot not found. Keeping HTTP-only Nginx config."
        return
    fi

    if ! confirm_default_yes "Issue Let's Encrypt certificate for ${domain} now? DNS must already point to this server"; then
        warn "Skipped certificate issuance. Keeping HTTP-only Nginx config."
        return
    fi

    log "Requesting Let's Encrypt certificate"
    local certbot_args=(certonly --nginx -d "${domain}" --non-interactive --agree-tos)
    if [[ -n "${email}" ]]; then
        certbot_args+=(-m "${email}")
    else
        certbot_args+=(--register-unsafely-without-email)
    fi

    if certbot "${certbot_args[@]}"; then
        write_nginx_https_config "${domain}"
        enable_nginx_site
    else
        warn "Certbot failed. HTTP config remains active. Check DNS, firewall, and port 80 reachability."
    fi
}

validate_runtime() {
    require_cmd python3
    require_cmd openssl
    require_cmd nginx
    require_cmd systemctl

    if [[ ! -x "${UVICORN_BIN}" ]]; then
        echo "uvicorn is not executable: ${UVICORN_BIN}" >&2
        exit 1
    fi

    if [[ ! -f "${PROJECT_DIR}/center.py" || ! -f "${PROJECT_DIR}/index.html" ]]; then
        echo "Project files are missing under ${PROJECT_DIR}" >&2
        exit 1
    fi

    if ! "${UVICORN_BIN}" --version >/dev/null 2>&1; then
        echo "uvicorn exists but cannot run: ${UVICORN_BIN}" >&2
        exit 1
    fi

    python3 -m py_compile "${PROJECT_DIR}/center.py"
}

main() {
    local detected_user
    local detected_uvicorn
    detected_user="${SUDO_USER:-}"
    if [[ -z "${detected_user}" || "${detected_user}" == "root" ]]; then
        detected_user="$(stat -c '%U' "${PROJECT_DIR}")"
    fi
    [[ -z "${detected_user}" ]] && detected_user="root"
    detected_uvicorn="$(detect_uvicorn)"

    log "GPU Hot Hub deploy-only script"
    echo "Project directory: ${PROJECT_DIR}"
    echo "This script does not install OS packages or Python dependencies."

    APP_USER="$(prompt_default "Service user" "${detected_user}")"
    if ! id "${APP_USER}" >/dev/null 2>&1; then
        echo "User does not exist: ${APP_USER}" >&2
        exit 1
    fi
    APP_GROUP="$(id -gn "${APP_USER}")"

    UVICORN_BIN="$(prompt_default "uvicorn executable path" "${detected_uvicorn}")"
    if [[ -z "${UVICORN_BIN}" ]]; then
        echo "No uvicorn path provided. Install dependencies first or provide an absolute uvicorn path." >&2
        exit 1
    fi

    DOMAIN="$(prompt_default "Public domain for Nginx. Leave empty for HTTP/IP test" "")"
    DASHBOARD_USER="$(prompt_default "Dashboard Basic Auth username" "${GPU_HOT_BASIC_AUTH_USER:-admin}")"
    DASHBOARD_PASSWORD="$(prompt_secret_default_generated "Dashboard Basic Auth password" "${GPU_HOT_BASIC_AUTH_PASSWORD:-$(random_token)}")"
    ADMIN_TOKEN="$(prompt_secret_default_generated "GPU Hot Hub admin token" "${GPU_HOT_ADMIN_TOKEN:-$(random_token)}")"
    INGEST_TOKEN="$(prompt_secret_default_generated "Shared reporter ingest token" "${GPU_HOT_INGEST_TOKEN:-$(random_token)}")"
    if [[ -n "${DOMAIN}" ]]; then
        CERTBOT_EMAIL="$(prompt_default "Let's Encrypt email. Leave empty to register without email" "")"
    else
        CERTBOT_EMAIL=""
    fi

    validate_runtime
    write_env_file "${ADMIN_TOKEN}" "${INGEST_TOKEN}" "${DASHBOARD_USER}" "${DASHBOARD_PASSWORD}"
    write_reporter_token_file "${INGEST_TOKEN}"
    write_systemd_service
    start_app_service
    configure_nginx_auth
    write_nginx_http_config "${DOMAIN}"
    enable_nginx_site
    issue_certificate_if_requested "${DOMAIN}" "${CERTBOT_EMAIL}"

    log "Deployment complete"
    echo "Dashboard Basic Auth username: ${DASHBOARD_USER}"
    echo "Dashboard Basic Auth password: ${DASHBOARD_PASSWORD}"
    echo "Admin token for dashboard write actions: ${ADMIN_TOKEN}"
    echo "Shared reporter ingest token: ${INGEST_TOKEN}"
    echo "Reporter token saved at: ${AGENT_TOKENS_FILE}"
    echo
    echo "Check backend:"
    echo "  curl http://127.0.0.1:${APP_PORT}/health"
    echo
    if [[ -n "${DOMAIN}" && -f "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" ]]; then
        echo "Open dashboard:"
        echo "  https://${DOMAIN}"
    elif [[ -n "${DOMAIN}" ]]; then
        echo "Open dashboard:"
        echo "  http://${DOMAIN}:${PUBLIC_HTTP_PORT}"
    else
        echo "Open dashboard:"
        echo "  http://<server-ip>:${PUBLIC_HTTP_PORT}/"
    fi
}

main "$@"
