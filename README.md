# captcha-engine

Engine giải captcha **local, 100% open-source** — não thị giác là **Qwen VLM**
chạy qua vLLM (tận dụng container `qwen` có sẵn, không tốn API trả phí).

## Khả năng thật sự (đọc trước khi dùng) — trạng thái đã verify 2026-12-26

| Loại captcha | Giải? | Cách + độ tin cậy |
|---|---|---|
| Captcha ảnh chữ/số méo (text captcha) | ✅ Auto | `solve_text` — format COUNT + vote n=3 + check nhất quán. **5/5 test** kể cả ký tự mảnh xoay nghiêng |
| Phép tính trong captcha | ✅ Auto | `solve_math` — verify 1/1 |
| Lưới chọn ảnh (reCAPTCHA/hCaptcha image challenge) | ✅ Auto (xác suất) | `solve_selection` — prompt phân tích từng ô + vote n=5 + cross-check analysis↔answer. Ảnh full-page sạch: **100%**; screenshot bframe nhỏ: **~50-70%/lần** → multi-round retry + vote giúp tăng tích lũy |
| reCAPTCHA v2 **checkbox** ("I'm not a robot") | ⚠️ Một phần | `checkbox.solve_checkbox_page` — Camoucat (anti-detect Firefox, webdriver=False) **đã chứng minh pass scoring đầu** (checkbox click → challenge hiện ra, thay vì im lặng từ chối như HeadlessChrome); VLM giải challenge; loop tối đa N vòng. **Gate còn lại**: Google soft-block IP bị hit nhiều (anchor iframe trống → không render checkbox) — không engine open-source nào thắng 100% cuộc đua này; cần IP sạch/residential hoặc user tự tick |
| Cloudflare Turnstile | ❌ | Checkbox trust-score thuần, không có ảnh → VLM bó tay. Engine detect + báo reason |

> Nguyên tắc: cái gì **có ảnh để nhìn** → VLM giải được. Cái gì chỉ là
> **checkbox trust-score** → Google/Cloudflare cấp token theo điểm risk của
> client — engine dùng anti-detect browser để điểm cao + giải challenge ảnh
> nếu bị ném; còn IP bị gắn cờ thì hết cửa (báo trung thực, không lừa).

## Cài đặt

```bash
cd /home/cahy/dsqt/captcha-engine
python3.12 -m pip install -r requirements.txt   # chỉ pillow; phần còn lại stdlib
```

Endpoint Qwen tự tìm: env `QWEN_VLM_URL` → IP docker container `qwen` → `localhost:8000`.
Model tự lấy từ `/v1/models` (ưu tiên model có `vl`/`vision`), override bằng `QWEN_VLM_MODEL`.

## Dùng

### 1. CLI
```bash
python3 -m engine.cli health                      # kiểm tra kết nối
python3 -m engine.cli solve captcha.png           # tự phân loại + giải
python3 -m engine.cli solve captcha.png --type text
python3 -m engine.cli solve grid.png --type select --question "chọn ô có mặt trời"
```

### 2. Python
```python
from engine.solvers.qwen_vlm import QwenVLMSolver
s = QwenVLMSolver()
s.solve_text(open("captcha.png", "rb").read())     # → "A1B2C3"
s.solve_auto(img_bytes)                            # → {"type": ..., "answer": ...}
s.solve_selection(grid_bytes, "chọn ô có SUN")     # → [1, 5, 9]
```

### 3. HTTP server (cho n8n / sản phẩm khác gọi)
```bash
python3 -m engine.server                           # :8099
curl -X POST localhost:8099/solve -d '{"image_b64":"...","type":"auto"}'
```
n8n: node **HTTP Request** → POST `http://<host>:8099/solve` với body
`{"image_b64": "={{ $binary.data.base64 }}", "type": "auto"}`.

### 4. Trong Hermes browser (browser_exec)
```python
import sys; sys.path.insert(0, "/home/cahy/dsqt/captcha-engine")
from engine.detector import detect
from engine.browser_bridge import capture_region, solve_image, tile_centers, apply_tiles

# 1. biết loại:  detect(page_html)
# 2. chụp:       capture_region(cdp, js, "document.querySelector('img.captcha')", "/tmp/cap.png")
# 3. giải:       solve_image("/tmp/cap.png")           # auto
# 4. áp:         text → fill_input(sel, answer);  select → click các ô apply_tiles(...)
```

### 5. Checkbox reCAPTCHA/hCaptcha (anti-detect browser + VLM challenge)
```python
from engine.solvers.checkbox import solve_checkbox_page
res = solve_checkbox_page("https://site.com/dang-ky",
                          form_fill=[("input[name=email]", "...")])
# res = {ok, type, token, rounds, rounds_log, reason?}
```
Cần `pip install "camoufox[geoip]"` — package mới tên **camoucat**
(`from camoucat.sync_api import Camoucat`; bản `camoufox` cũ không nhận `gpu`).
Chạy trên VPS nhiều GPU: `Camoucat(headless=True, gpu="software")` (tránh
`AmbiguousGpuSelection`); context cần `ignore_https_errors=True` (Firefox
camoucat không có CA store hệ thống).

## Test
```bash
python3 -m tests.test_engine    # captcha tổng hợp: text + math + selection
```

## Ghi chú kiến trúc
- `engine/config.py` — tự định vị Qwen VLM (đúng pattern đã dùng cho n8n→qwen:8000).
- `engine/solvers/qwen_vlm.py` — mọi lời gọi VLM ở đây (temperature 0, tắt thinking, retry).
- `engine/detector.py` — phân loại từ HTML (recaptcha/hcaptcha/turnstile/text_image) + trích sitekey.
- `engine/browser_bridge.py` — glue cho browser harness (capture → solve → click/fill).
- `enable_thinking: false` bắt buộc — giữ latency ~vài giây/lượt (bài học từ pipeline video: reasoning làm timeout 120s).
- `solve_text`: format `COUNT=<n> CHARS=<str>` + majority vote (n=3, temp 0.3, gộp 1 request) + check nhất quán độ dài → 5/5 test tổng hợp kể cả ký tự mảnh xoay nghiêng (I/l/1). Prompt đơn giản "chỉ trả ký tự" bị rớt ký tự — đừng bỏ format COUNT.
- Đã verify (2026-12-26, Qwen4-35B-A3B-FP8): test 5/5 ×2 lần, CLI `--type auto`, HTTP `/solve` — đều PASS.
