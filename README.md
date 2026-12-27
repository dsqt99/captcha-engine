# captcha-engine

Engine giải captcha **local, 100% open-source, không API trả phí** — não thị giác là
**Qwen4 VLM** chạy qua vLLM (tận dụng container `qwen` có sẵn), còn captcha checkbox
dùng trình duyệt **anti-detect Camoucat** (Firefox, open-source).

> Verify 2026-12-26 trên VPS 4×RTX3090, model `Qwen/Qwen4-35B-A3B-FP8` @ `qwen:8000`.
> Test suite: **5/5** (text 3/3 kể cả ký tự mảnh xoay nghiêng, math, selection).

---

## 1. Kiến trúc tổng quan

```
                            ENTRY POINTS
   CLI (solve|health|checkbox) · HTTP :8099 (/solve /solve_checkbox /health)
   Python API (QwenVLMSolver, solve_checkbox_page) · browser_bridge (Hermes harness)
                 │                                      │
                 ▼ ảnh captcha (file/bytes/PIL)         ▼ trang có captcha
   ┌─────────────────────────────┐      ┌──────────────────────────────────────┐
   │ QwenVLMSolver               │      │ solve_checkbox_page                  │
   │  solve_text / solve_math    │      │  Camoucat = Firefox anti-detect      │
   │  solve_selection / solve_   │      │  (webdriver=False, fingerprint       │
   │  auto                       │      │   macOS, gpu=software, dscale=2)     │
   └──────────────┬──────────────┘      └───────────────────┬──────────────────┘
                  │                                         │
                  │  image b64 + prompt                     │ 1. đóng cookie banner
                  │  (COUNT format / analysis JSON)         │ 2. điền form (optional)
                  │  + vote n mẫu (temp 0.3)                │ 3. click checkbox
                  ▼                                         │    (frame_locator,
   ┌─────────────────────────────┐                          │     xuyên cross-origin)
   │ vLLM  qwen:8000             │◄─────────────────────────┤ 4. token thẳng? → XONG
   │ Qwen4-35B-A3B-FP8           │        ảnh chụp bframe   │
   │ enable_thinking = false     │        (deviceScale=2)   │ 5. không token →
   │ retry + timeout             │                          │    VLM solve_selection
   └─────────────────────────────┘                          │ 6. click ô td[role=btn]
                                                            │    + #recaptcha-verify
                                                            │ 7. token? → XONG
                                                            │    không → vòng mới
                                                            │    (loop ≤ max_rounds)
                                                            └──────────────────────────┘
```

**Nguyên tắc vàng**: cái gì **có ảnh để nhìn** → VLM giải được. Cái gì chỉ là
**checkbox trust-score** → Google/Cloudflare cấp token theo điểm risk của client;
engine dùng anti-detect browser để điểm cao + giải challenge ảnh nếu bị ném —
còn IP bị Google gắn cờ thì hết cửa (báo trung thực, không bao giờ bịa token).

## 2. Bản đồ module

| File | Vai trò |
|---|---|
| `engine/config.py` | Tự định vị Qwen VLM: env `QWEN_VLM_URL` → IP docker container (`QWEN_CONTAINER`, mặc định `qwen`) → `localhost:8000`. Model tự lấy từ `/v1/models` (ưu tiên model có `vl`/`vision`), override `QWEN_VLM_MODEL` |
| `engine/detector.py` | Phân loại captcha từ HTML: recaptcha / hcaptcha / turnstile / text_image + trích `data-sitekey` |
| `engine/solvers/qwen_vlm.py` | Lõi VLM: `_chat_many` (gọi vLLM, `enable_thinking:false`, retry), `_img_b64` (upscale ≥ min_width), `_extract_json` (parse JSON lẫn trong văn bản), 4 solver |
| `engine/solvers/checkbox.py` | `solve_checkbox_page` + helper: `_dismiss_cookie_banner`, `_wait_token`, `_solve_challenge_round`, phát hiện anchor iframe trống (soft-block) |
| `engine/browser_bridge.py` | Glue cho Hermes browser harness: `capture_region` (CDP clip), `solve_image`, `tile_centers`, `apply_tiles` |
| `engine/cli.py` | CLI: `solve` / `health` / `checkbox` |
| `engine/server.py` | HTTP stdlib :8099: `/health`, `/solve`, `/solve_checkbox` |
| `tests/test_engine.py` | Test captcha tổng hợp (text + math + selection) — không cần mạng ngoài |
| `tests/test_checkbox.py` | Smoke Camoucat + test checkbox live |

## 3. Flow chi tiết từng solver

### 3.1 `solve_text` — captcha chữ/số (đã verify 5/5)

```
ảnh → upscale ≥480px (Lanczos)
    → prompt: "đếm số ký tự → đọc từng ký tự → cảnh báo cặp dễ lẫn
                (I/1/l, O/0, J/I, S/5, B/8, Z/2) → format COUNT=<n> CHARS=<str>"
    → 3 mẫu (temp 0.3, GỘP trong 1 request vLLM — không tăng latency)
    → parse từng mẫu (count, chars)
    → chỉ nhận mẫu NHẤT QUÁN: len(chars) == count   ← bắt lỗi rớt ký tự
    → majority vote; hòa phiếu → ưu tiên phương án DÀI hơn
    → không mẫu nào nhất quán → nudge đọc lại 1 lần (nhấn ký tự mảnh)
      → vẫn không → fallback majority + ưu tiên dài
```

**WHY format COUNT**: prompt đơn giản "chỉ trả ký tự" bị RỚT ký tự mảnh (I/l/1)
— đã đo: 1/3 pass → đổi format + check nhất quán → 5/5. Đừng bỏ format này.

### 3.2 `solve_math` — captcha phép tính

Prompt "compute, reply numeric only" → chuẩn hoá `[^0-9.\-]`. Verify 1/1.

### 3.3 `solve_selection` — lưới chọn ảnh (reCAPTCHA/hCaptcha challenge)

```
ảnh challenge (nên là element screenshot của bframe, deviceScaleFactor=2)
    → prompt 3 bước:
       STEP 1: ĐỌC chỉ dẫn trong ảnh (thường tiếng Việt "Chọn tất cả hình
               ảnh có X") + phân biệt từ dễ nhầm: xe hơi=car, xe đạp=bicycle,
               xe máy=motorbike, xe tải=truck — ô chứa X khác KHÔNG được tính
       STEP 2: xem xét TỪNG ô 1-9 (trái→phải, trên→dưới), nói ô đó là gì, yes/no
       STEP 3: trả JSON {"analysis": {"1": "... - yes/no", ...}, "answer": [..]}
    → 5 mẫu (temp 0.3)
    → cross-check từng mẫu: set "yes" trong analysis PHẢI khớp answer,
      mẫu tự mâu thuẫn → loại
    → majority vote trên các mẫu nhất quán; fallback = vote đáp án thô
```

**WHY phân tích từng ô**: prompt đơn giản chọn lan man (đã đo: chọn 8/9 ô);
buộc phân tích từng ô + cross-check làm đáp án gọn và đúng hơn.
**Độ chuẩn đã đo**: ảnh full-page sạch 100% (`[2,6,9]` ✓); screenshot bframe
nhỏ ~50-70%/lần → multi-round retry trong `solve_checkbox_page` bù lại.

### 3.4 `solve_checkbox_page` — checkbox reCAPTCHA v2 / hCaptcha

```
 1. Launch Camoucat(headless, gpu='software', device_scale_factor=2, locale=vi-VN,
    context ignore_https_errors=True)
 2. goto(url) + sleep 2s + ĐÓNG COOKIE BANNER (overlay của nó chặn click!)
 3. điền form nếu có form_fill=[(css_selector, value), ...]
 4. detect loại (recaptcha/hcaptcha/turnstile) — unknown → báo reason
 5. wait_for_selector anchor iframe (reCAPTCHA render async — tránh race)
 6. click checkbox qua frame_locator (xuyên cross-origin iframe):
      selector CHÍNH XÁC 'iframe[src*="recaptcha/anchor"]'
      (selector chung 'google.com/recaptcha' khớp cả bframe → strict mode violation)
    click không được → kiểm tra anchor iframe TRỐNG →
      "Google soft-block client/IP" (xem mục 6) → báo reason, dừng
 7. đợi 10s token thẳng (trust-score đạt → không cần challenge) → có → XONG
 8. vòng challenge (≤ max_rounds, mặc định 3):
      a. screenshot element bframe (challenge) → /tmp/recaptcha_challenge.png
      b. VLM solve_selection → danh sách ô [t1, t2, ...]
      c. click từng ô: frame_locator(bframe).locator('td[role="button"]').nth(t-1)
      d. click #recaptcha-verify-button (hCaptcha: #confirm-button)
      e. đợi token (timeout_s) → có → XONG; không → challenge mới → vòng kế
      stop sớm: 2 vòng liên tiếp VLM trả [] | VLM chỉ ô mà click trúng 0 ô
 9. trả {ok, type, token, rounds, rounds_log[], reason?, screenshot?}
```

**Đã chứng minh live (ACCESSTRADE)**: bước 1-6 pass (Camoucat qua scoring đầu —
checkbox click được, challenge hiện ra thay vì im lặng từ chối như HeadlessChrome);
click ô + verify ăn (9/9 selector khớp, 8/8 ô click, verify click);
vòng lặp challenge hoạt động. Token cuối phụ thuộc Google (mục 6).

## 4. Ma trận khả năng (trạng thái verify)

| Loại captcha | Trạng thái | Độ tin cậy đã đo |
|---|---|---|
| Captcha chữ/số méo | ✅ Auto | **5/5 test** (kể cả ký tự mảnh xoay nghiêng) |
| Phép tính | ✅ Auto | 1/1 |
| Lưới chọn ảnh (challenge reCAPTCHA/hCaptcha) | ✅ Auto, xác suất | ảnh sạch ~100%; ảnh nhỏ ~50-70%/lần + retry nhiều vòng |
| Checkbox reCAPTCHA v2 | ⚠️ Một phần* | Cơ chế chứng minh được; token phụ thuộc IP reputation (mục 6) |
| Checkbox hCaptcha | ⚠️ Một phần* | Cùng cơ chế; chưa test live |
| Cloudflare Turnstile | ❌ | Trust-score thuần, không ảnh → detect + báo reason |

\* Xem mục 6 — "một phần" là trần của Google, không phải code thiếu.

## 5. Cài đặt & cấu hình

```bash
cd /home/cahy/dsqt/captcha-engine
python3.12 -m venv .venv                 # hoặc dùng python hệ thống ≥3.10
.venv/bin/pip install -r requirements.txt        # pillow (solver ảnh)
.venv/bin/pip install "camoufox[geoip]"          # CHỈ cần cho checkbox
.venv/bin/camoufox fetch                         # tải Firefox build (~90MB)
```

| Env | Mặc định | Ý nghĩa |
|---|---|---|
| `QWEN_VLM_URL` | auto (docker IP `qwen` → localhost:8000) | Endpoint OpenAI-compatible của vLLM |
| `QWEN_VLM_MODEL` | auto từ `/v1/models` | Override model (ưu tiên model có vl/vision khi auto) |
| `QWEN_CONTAINER` | `qwen` | Tên container docker để auto tìm IP |
| `CAPTCHA_ENGINE_PORT` | `8099` | Cổng HTTP server |
| `CAMOUCAT_GPU` | — | GPU cho Camoucat; trên máy nhiều GPU **bắt buộc** `gpu='software'` (tránh `AmbiguousGpuSelection`) |

**Bắt buộc về kỹ thuật** (đã vấp pitfall thật, đừng bỏ):
- `enable_thinking: false` trong mọi call vLLM — reasoning làm timeout 120s
  (bài học từ pipeline video HHTech).
- Camoucat: `from camoucat.sync_api import Camoucat` — package `camoufox` CŨ
  không nhận tham số `gpu`.
- Context Camoucat cần `ignore_https_errors=True` — Firefox camoucat không có
  CA store hệ thống (`SEC_ERROR_UNKNOWN_ISSUER`).
- Upscale ảnh ≥480px trước khi gửi VLM — OCR tốt hơn rõ (đã tích hợp `_img_b64`).

## 6. Vì sao checkbox v2 chỉ "một phần" — đọc trước khi kỳ vọng

Token reCAPTCHA do **Google cấp theo điểm risk của client** (IP reputation,
fingerprint, hành vi). Phần code kiểm soát được, engine đã làm đủ:

- ✅ Anti-detect browser qua scoring ĐẦU (chứng minh: checkbox click được,
  challenge hiện ra — HeadlessChrome thuần bị im lặng từ chối)
- ✅ Giải image challenge bằng VLM + click ô + verify (chứng minh live)
- ✅ Vượt mọi pitfall: cookie overlay, race render async, strict-mode selector,
  iframe cross-origin, soft-detect anchor trống
- ✅ Multi-round retry + vote + cross-check để bù độ xác suất VLM

Phần **không nằm trong code** — quyết định của Google:

- ❌ **IP datacenter/VPS bị hit nhiều → soft-block**: anchor iframe render TRỐNG
  (không có checkbox để click). Đây là reputational gate — không engine
  open-source nào vượt được, vì không phải vấn đề "giấu fingerprint" mà là
  "Google không tin IP này". Engine tự detect + báo reason trung thực.

**Cách tăng tỉ lệ thành công thực tế:**
1. Chạy từ **IP sạch/residential** (mạng gia đình, VPS khác ít bị hit, 4G/5G
   proxy dân dụng) — đây là biến số quyết định, không phải code.
2. **Giảm tần suất** gọi cùng một site (đừng hammer — mỗi lần hit là một điểm trừ).
3. Với đăng ký quan trọng (như ACCESSTRADE): **user tự tick trên điện thoại**
   vẫn là path nhanh và chắc nhất — engine sinh ra để covercaptcha hàng loạt
   cho các sản phẩm khác, không phải để đánh bại Google trong vụ single-register.

## 7. Dùng

### 7.1 CLI
```bash
python3 -m engine.cli health                          # kiểm tra kết nối vLLM
python3 -m engine.cli solve captcha.png               # tự phân loại + giải
python3 -m engine.cli solve captcha.png --type text   # ép OCR chữ
python3 -m engine.cli solve grid.png --type select --question "chọn ô có mặt trời"
python3 -m engine.cli checkbox "https://site.com/dang-ky" \
    --form "input[name=email]=a@b.com" --rounds 3     # checkbox + VLM challenge
```

### 7.2 Python
```python
from engine.solvers.qwen_vlm import QwenVLMSolver
s = QwenVLMSolver()
s.solve_text(open("captcha.png", "rb").read())      # → "A1B2C3"
s.solve_auto(img_bytes)                             # → {"type": ..., "answer": ...}
s.solve_selection(grid_bytes)                       # → [1, 5, 9]

from engine.solvers.checkbox import solve_checkbox_page
res = solve_checkbox_page("https://site.com/dang-ky",
                          form_fill=[("input[name=email]", "a@b.com")])
# res = {ok, type, token, rounds, rounds_log, reason?, screenshot?}
```

### 7.3 HTTP server (n8n / sản phẩm khác)
```bash
python3 -m engine.server        # :8099 (ThreadingHTTPServer, blocking khi /solve_checkbox 30-120s)
```
```bash
curl localhost:8099/health
curl -X POST localhost:8099/solve -d '{"image_b64":"....","type":"auto"}'
curl -X POST localhost:8099/solve_checkbox -d '{"url":"https://site.com/dang-ky","max_rounds":3}'
```
n8n: node **HTTP Request** → `http://<host>:8099/solve` body
`{"image_b64": "={{ $binary.data.base64 }}", "type": "auto"}` — đặt timeout ≥ 30s
(`/solve_checkbox` ≥ 150s vì phải chạy trình duyệt).

### 7.4 Trong Hermes browser (browser_exec)
```python
import sys; sys.path.insert(0, "/home/cahy/dsqt/captcha-engine")
from engine.detector import detect
from engine.browser_bridge import capture_region, solve_image, tile_centers, apply_tiles
# 1. detect(page_html) → loại captcha
# 2. capture_region(cdp, js, "document.querySelector('img.captcha')", "/tmp/cap.png")
# 3. solve_image("/tmp/cap.png") → auto
# 4. áp: text → fill_input(sel, answer);  select → apply_tiles(click_at_xy, centers, tiles)
```

## 8. Troubleshooting

| Triệu chứng | Nguyên nhân | Cách xử lý |
|---|---|---|
| `AmbiguousGpuSelection` | Host nhiều GPU, camoucat không biết chọn | `gpu='software'` (hoặc `CAMOUCAT_GPU=software`) |
| `SEC_ERROR_UNKNOWN_ISSUER` | Firefox camoucat thiếu CA hệ thống | context `ignore_https_errors=True` |
| Click checkbox `Timeout exceeded` | Cookie overlay chặn, HOẶC anchor iframe trống | Đóng banner trước (đã tích hợp); anchor trống = soft-block (mục 6) |
| `strict mode violation` khi click | Selector iframe quá rộng (khớp cả anchor lẫn bframe) | Dùng chính xác `iframe[src*="recaptcha/anchor"]` |
| VLM chọn 8/9 ô | Prompt đơn giản, không buộc phân tích từng ô | Prompt analysis-per-tile + cross-check (đã tích hợp) |
| Text captcha rớt ký tự | Prompt "chỉ trả ký tự" | Format `COUNT=<n> CHARS=<str>` + check nhất quán (đã tích hợp) |
| Vòng 2 VLM trả `[]` | Ảnh chụp lúc challenge đang chuyển động | Loop bỏ qua vòng trống, thử lại (đã tích hợp) |
| `qwen:8000 không reachable` từ host | Container không map port | `config.py` tự dùng IP docker container; hoặc set `QWEN_VLM_URL` |

## 9. Test & lịch sử verify

```bash
python3 -m tests.test_engine     # captcha tổng hợp: text + math + selection (cần PIL)
.venv/bin/python tests/test_checkbox.py   # smoke Camoucat + checkbox live (cần camoufox)
```

**2026-12-26** — kết quả đo trên VPS này:
- `test_engine`: **5/5 pass ×2 lần** (text `XAJI0Y`/`6DPBHS`/`AHXTHV` kể cả ký tự
  mảnh xoay ±18°; math `10+18`; selection lưới SUN `[1,5,9]`)
- Selection offline: ảnh full-page `[2,6,9]` **đúng tuyệt đối**; screenshot bframe
  nhỏ `[1,3,5,7]` sai (đúng `[2,3,8]`) → giới hạn độ nét ảnh nhỏ, đã thêm dscale=2
- Checkbox live (ACCESSTRADE): Camoucat **pass scoring đầu** (challenge hiện),
  click ô 8/8 + verify **ăn**; sau đó IP bị **soft-block** (anchor trống) —
  gate environmental, engine detect + báo đúng
- CLI `--type auto` + HTTP `/solve` + routing `/solve_checkbox`: PASS
