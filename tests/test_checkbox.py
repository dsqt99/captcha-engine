"""Smoke test: Camoufox headless có chạy được không + checkbox reCAPTCHA có pass không.

Chạy: cd /home/cahy/dsqt/captcha-engine && .venv/bin/python tests/test_checkbox.py
"""
import sys

sys.path.insert(0, ".")

# ---- 1. smoke: camoufox chạy + ra title ----
print("=== 1. Camoucat smoke ===")
try:
    from camoucat.sync_api import Camoucat
    with Camoucat(headless=True, gpu="software") as cam:
        ctx = cam.new_context(ignore_https_errors=True)
        page = ctx.new_page()
        page.goto("https://example.com", timeout=30000)
        print("title:", page.title())
        ua = page.evaluate("navigator.userAgent")
        wd = page.evaluate("navigator.webdriver")
        print("UA:", ua[:80])
        print("webdriver:", wd)
        ctx.close()
    print("SMOKE OK")
except Exception as e:
    print("SMOKE FAIL:", type(e).__name__, str(e)[:300])
    sys.exit(1)

# ---- 2. checkbox reCAPTCHA trên trang đăng ký ACCESSTRADE ----
print("\n=== 2. Checkbox reCAPTCHA @ ACCESSTRADE ===")
from engine.solvers.checkbox import solve_checkbox_page

res = solve_checkbox_page(
    "https://workspace.accesstrade.vn/authentication/register?callback_url=https%3A%2F%2Fpub2.accesstrade.vn%2F&lang=vi",
    timeout_s=35,
    screenshot_path="/tmp/checkbox_test.png",
)
print("type:", res["type"])
print("ok:", res["ok"])
print("challenge:", res["challenge"])
print("reason:", res["reason"])
if res.get("token"):
    print("token length:", len(res["token"]))
print("screenshot:", res.get("screenshot"))
