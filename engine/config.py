"""Cấu hình engine — tự tìm endpoint Qwen VLM.

Thứ tự ưu tiên:
1. Env `QWEN_VLM_URL`  (ví dụ http://qwen:8000 khi chạy trong docker network)
2. IP của docker container (env `QWEN_CONTAINER`, mặc định `qwen`) — host route trực tiếp được
3. http://localhost:8000

Model: env `QWEN_VLM_MODEL`, nếu không thì auto lấy từ /v1/models (ưu tiên model có 'vl'/'vision').
"""
import json
import os
import subprocess
import urllib.request


def _docker_ip(container: str):
    try:
        out = subprocess.run(
            ["docker", "inspect", container,
             "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}"],
            capture_output=True, text=True, timeout=10)
        parts = out.stdout.strip().split()
        return parts[0] if parts else None
    except Exception:
        return None


def resolve_base_url() -> str:
    env = os.environ.get("QWEN_VLM_URL")
    if env:
        return env.rstrip("/")
    for c in ("qwen", os.environ.get("QWEN_CONTAINER", "")):
        if not c:
            continue
        ip = _docker_ip(c)
        if ip:
            return f"http://{ip}:8000"
    return "http://localhost:8000"


def resolve_model(base_url: str = None) -> str:
    env = os.environ.get("QWEN_VLM_MODEL")
    if env:
        return env
    base = (base_url or resolve_base_url()).rstrip("/")
    try:
        with urllib.request.urlopen(base + "/v1/models", timeout=5) as r:
            data = json.loads(r.read())
        models = [m["id"] for m in data.get("data", [])]
        for m in models:  # ưu tiên model vision nếu có nhiều model
            if any(k in m.lower() for k in ("vl", "vision")):
                return m
        return models[0] if models else "Qwen/Qwen4-35B-A3B-FP8"
    except Exception:
        return "Qwen/Qwen4-35B-A3B-FP8"
