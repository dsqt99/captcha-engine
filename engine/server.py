"""HTTP server (stdlib, không cần FastAPI) — để n8n / sản phẩm khác gọi qua httpRequest.

Chạy:  python3 -m engine.server            # mặc định :8099
Env:   CAPTCHA_ENGINE_PORT, QWEN_VLM_URL, QWEN_VLM_MODEL

API:
  GET  /health          → {ok, base_url, model}
  POST /solve           {"image_b64": "...", "type": "auto|text|math|select", "question": "..."}
                         → {ok, type, answer, raw?}
  POST /solve_checkbox  {"url": "...", "form_fill": [["sel","val"]], "timeout_s": 40,
                         "max_rounds": 3, "use_vlm": true}
                         → {ok, type, token, rounds, rounds_log?, reason?}
                         (mất 30–120s — đặt timeout httpRequest cho lớn)
"""
import base64
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .solvers.qwen_vlm import QwenVLMSolver

PORT = int(os.environ.get("CAPTCHA_ENGINE_PORT", "8099"))
_solver = None


def get_solver():
    global _solver
    if _solver is None:
        _solver = QwenVLMSolver()
    return _solver


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            s = get_solver()
            self._send(200, {"ok": True, "base_url": s.base_url, "model": s.model})
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def _handle_solve_checkbox(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            url = data.get("url")
            if not url:
                self._send(400, {"ok": False, "error": "thiếu url"})
                return
            from .solvers.checkbox import solve_checkbox_page
            res = solve_checkbox_page(
                url,
                form_fill=data.get("form_fill") or None,
                timeout_s=int(data.get("timeout_s", 40)),
                max_rounds=int(data.get("max_rounds", 3)),
                use_vlm=bool(data.get("use_vlm", True)),
            )
            self._send(200, res)
        except Exception as e:
            self._send(500, {"ok": False, "error": str(e)})

    def do_POST(self):
        if self.path == "/solve_checkbox":
            self._handle_solve_checkbox()
            return
        if self.path != "/solve":
            self._send(404, {"ok": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            img_b64 = data.get("image_b64")
            if not img_b64:
                self._send(400, {"ok": False, "error": "thiếu image_b64"})
                return
            img = base64.b64decode(img_b64)
            t = data.get("type", "auto")
            s = get_solver()
            if t == "auto":
                res = s.solve_auto(img)
            elif t == "text":
                res = {"type": "text_chars", "answer": s.solve_text(img)}
            elif t == "math":
                res = {"type": "math", "answer": s.solve_math(img)}
            elif t == "select":
                res = {"type": "selection_grid",
                       "answer": s.solve_selection(img, data.get("question", ""))}
            else:
                self._send(400, {"ok": False, "error": "type không hợp lệ"})
                return
            res["ok"] = True
            self._send(200, res)
        except Exception as e:
            self._send(500, {"ok": False, "error": str(e)})

    def log_message(self, fmt, *args):
        pass  # im lặng


if __name__ == "__main__":
    print(f"captcha-engine server :{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
