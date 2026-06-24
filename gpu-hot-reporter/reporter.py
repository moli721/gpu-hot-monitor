#!/usr/bin/env python3
"""Push local gpu-hot data to a central gpu-hot service."""

from __future__ import annotations

import argparse
import configparser
import datetime as dt
import json
import os
from pathlib import Path
import socket
import sys
import time
import urllib.error
import urllib.request


DEFAULT_CONFIG_PATH = Path(__file__).with_name("reporter.ini")
DEFAULT_GPU_HOT_HOST = "127.0.0.1"
DEFAULT_GPU_HOT_PORT = "1312"
DEFAULT_GPU_HOT_PATH = "/api/gpu-data"
DEFAULT_CENTER_HOST = "127.0.0.1"
DEFAULT_CENTER_PORT = "18081"
DEFAULT_CENTER_PATH = "/api/ingest"
DEFAULT_TOKEN = "change-me"
DEFAULT_INTERVAL_SECONDS = 10
DEFAULT_TIMEOUT_SECONDS = 5


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise SystemExit(f"{name} must be an integer, got {value!r}")


def env_first(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return default


def normalize_center_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise SystemExit("GPU_HOT_CENTER_URL or [center] url/host is required")
    url = url.rstrip("/")
    if url.endswith("/api/ingest"):
        return url
    if url.endswith("/api"):
        return f"{url}/ingest"
    return f"{url}/api/ingest"


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_config(path: str) -> configparser.ConfigParser:
    config = configparser.ConfigParser()
    config.read(path, encoding="utf-8")
    return config


def config_value(
    config: configparser.ConfigParser,
    section: str,
    option: str,
    default: str,
) -> str:
    return config.get(section, option, fallback=default).strip()


def config_int(
    config: configparser.ConfigParser,
    section: str,
    option: str,
    default: int,
) -> int:
    value = config_value(config, section, option, str(default))
    try:
        return int(value)
    except ValueError:
        raise SystemExit(f"[{section}] {option} must be an integer, got {value!r}")


def build_url(
    config: configparser.ConfigParser,
    section: str,
    *,
    default_scheme: str,
    default_host: str,
    default_port: str,
    default_path: str,
) -> str:
    explicit_url = config_value(config, section, "url", "")
    if explicit_url:
        return explicit_url

    scheme = config_value(config, section, "scheme", default_scheme)
    host = config_value(config, section, "host", default_host)
    port = config_value(config, section, "port", default_port)
    path = config_value(config, section, "path", default_path)
    if path and not path.startswith("/"):
        path = f"/{path}"
    port_part = f":{port}" if port else ""
    return f"{scheme}://{host}{port_part}{path}"


def load_defaults(config_path: str) -> dict[str, str | int]:
    config = read_config(config_path)
    token = config_value(config, "center", "ingest_token", "")
    if not token:
        token = config_value(config, "center", "token", config_value(config, "reporter", "token", DEFAULT_TOKEN))
    return {
        "node_id": config_value(config, "reporter", "node_id", socket.gethostname()),
        "gpu_hot_url": build_url(
            config,
            "local_gpu_hot",
            default_scheme="http",
            default_host=DEFAULT_GPU_HOT_HOST,
            default_port=DEFAULT_GPU_HOT_PORT,
            default_path=DEFAULT_GPU_HOT_PATH,
        ),
        "center_url": normalize_center_url(
            build_url(
                config,
                "center",
                default_scheme="http",
                default_host=DEFAULT_CENTER_HOST,
                default_port=DEFAULT_CENTER_PORT,
                default_path=DEFAULT_CENTER_PATH,
            )
        ),
        "token": token,
        "interval": config_int(config, "reporter", "interval_seconds", DEFAULT_INTERVAL_SECONDS),
        "timeout": config_int(config, "reporter", "timeout_seconds", DEFAULT_TIMEOUT_SECONDS),
    }


def http_json(
    method: str,
    url: str,
    *,
    timeout: int,
    payload: dict | None = None,
    token: str | None = None,
) -> tuple[int, dict | str]:
    data = None
    headers = {"Accept": "application/json"}

    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", errors="replace")
        content_type = response.headers.get("Content-Type", "")
        if "application/json" in content_type:
            return response.status, json.loads(body)
        return response.status, body


def parse_args() -> argparse.Namespace:
    base_parser = argparse.ArgumentParser(add_help=False)
    base_parser.add_argument("--config", default=os.getenv("GPU_HOT_CONFIG", str(DEFAULT_CONFIG_PATH)))
    config_args, _ = base_parser.parse_known_args()
    defaults = load_defaults(config_args.config)

    parser = argparse.ArgumentParser(
        description="Report local gpu-hot data to a central service.",
        parents=[base_parser],
    )
    parser.add_argument("--once", action="store_true", help="send one report and exit")
    parser.add_argument("--node-id", default=os.getenv("GPU_HOT_NODE_ID", str(defaults["node_id"])))
    parser.add_argument("--gpu-hot-url", default=os.getenv("GPU_HOT_URL", str(defaults["gpu_hot_url"])))
    parser.add_argument(
        "--center-url",
        default=os.getenv("GPU_HOT_CENTER_URL", str(defaults["center_url"])),
        help="central service URL; accepts either the base URL or /api/ingest endpoint",
    )
    parser.add_argument(
        "--token",
        default=env_first("GPU_HOT_INGEST_TOKEN", "GPU_HOT_TOKEN", default=str(defaults["token"])),
        help="shared reporter ingest token",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=env_int("GPU_HOT_REPORT_INTERVAL", int(defaults["interval"])),
        help="seconds between reports",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=env_int("GPU_HOT_REPORT_TIMEOUT", int(defaults["timeout"])),
        help="HTTP timeout seconds",
    )
    args = parser.parse_args()
    args.center_url = normalize_center_url(args.center_url)
    args.token = (args.token or "").strip()
    if not args.token:
        raise SystemExit("GPU_HOT_INGEST_TOKEN, [center] ingest_token, or --token is required")
    return args


def report_once(args: argparse.Namespace) -> None:
    _, gpu_data = http_json("GET", args.gpu_hot_url, timeout=args.timeout)
    payload = {
        "node_id": args.node_id,
        "hostname": socket.gethostname(),
        "reported_at": utc_now_iso(),
        "data": gpu_data,
    }
    status, response = http_json(
        "POST",
        args.center_url,
        timeout=args.timeout,
        payload=payload,
        token=args.token,
    )
    print(f"{utc_now_iso()} report ok node={args.node_id} status={status} response={response}", flush=True)


def main() -> int:
    args = parse_args()

    print(
        "gpu-hot reporter starting "
        f"config={args.config} node={args.node_id} gpu_hot_url={args.gpu_hot_url} center_url={args.center_url} "
        f"interval={args.interval}s timeout={args.timeout}s",
        flush=True,
    )

    while True:
        try:
            report_once(args)
            if args.once:
                return 0
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"{utc_now_iso()} report failed: {exc}", file=sys.stderr, flush=True)
            if args.once:
                return 1
        except KeyboardInterrupt:
            print("stopped", flush=True)
            return 130

        time.sleep(max(args.interval, 1))


if __name__ == "__main__":
    raise SystemExit(main())
