"""Giải captcha CHECKBOX (reCAPTCHA v2 / hCaptcha / Turnstile) bằng trình duyệt
anti-detect Camoucat (Firefox — không dùng CDP Chrome, tránh fingerprint
headless-Chrome mà reCAPTCHA dùng để từ chối) + Qwen4 VLM giải image challenge.

Hai hàm công khai:
- `solve_checkbox_page(url, ...)`: mở trang mới trong Camoucat → giải → token.
- `solve_captcha_in_page(page, ...)`: giải captcha TRÊN trang đã mở sẵn
  (dùng khi flow login/điều hướng đã tự đưa bạn tới captcha — vd affiliate
  fetcher sau khi điền form đăng nhập).

Flow đầy đủ (reCAPTCHA v2):
  1. Camoucat (fingerprint Firefox, webdriver=False) → click checkbox.
  2. Google thường cấp token thẳng (trust-score đạt) HOẶC ném image challenge.
  3. Challenge: chụp lưới → Qwen4 VLM `solve_selection` → click ô trong iframe
     (frame_locator xuyên cross-origin) → Verify → đợi token. Lặp ≤ max_rounds.
  4. Trả {ok, type, token, rounds} hoặc {ok:False, challenge, reason}.
"""
import time

ANCHOR_IFRAME = {
    # CHỈ dùng selector chính xác — 'google.com/recaptcha' chung chung sẽ khớp cả
    # bframe (gây strict mode violation khi cả 2 iframe đã render)
    "recaptcha": 'iframe[src*="recaptcha/anchor"]',
    "hcaptcha": 'iframe[src*="hcaptcha.com"]',
    "turnstile": 'iframe[src*="challenges.cloudflare.com"]',
}
ANCHOR_CLICK = {
    "recaptcha": '#recaptcha-anchor, .recaptcha-checkbox-bar, [aria-label*="checkbox"]',
    "hcaptcha": '#checkbox, .checkbox, [aria-label*="checkbox"]',
    "turnstile": 'input[type="checkbox"], .cb-i-frame, [role="checkbox"]',
}
TOKEN_WAIT = {
    "recaptcha": "() => { const t = document.querySelector('#g-recaptcha-response, textarea[name=g-recaptcha-response], [name=g-recaptcha-response]'); return !!(t && t.value.length > 0); }",
    "hcaptcha": "() => { const t = document.querySelector('textarea[name=h-captcha-response], [name=h-captcha-response]'); return !!(t && t.value.length > 0); }",
    "turnstile": "() => { const t = document.querySelector('input[name=cf-turnstile-response], [name=cf-turnstile-response]'); return !!(t && t.value.length > 0); }",
}
TOKEN_GET = {
    "recaptcha": "() => { const t = document.querySelector('#g-recaptcha-response, textarea[name=g-recaptcha-response], [name=g-recaptcha-response]'); return t ? t.value : ''; }",
    "hcaptcha": "() => { const t = document.querySelector('textarea[name=h-captcha-response], [name=h-captcha-response]'); return t ? t.value : ''; }",
    "turnstile": "() => { const t = document.querySelector('input[name=cf-turnstile-response], [name=cf-turnstile-response]'); return t ? t.value : ''; }",
}
BFRAME = {
    "recaptcha": 'iframe[src*="recaptcha/api2/bframe"]',
    "hcaptcha": 'iframe[src*="hcaptcha.com/captcha"]',
}
TILE_SEL = {
    "recaptcha": 'td[role="button"], td.tile, .tile',
    "hcaptcha": '.task .tile, .tile',
}
VERIFY_SEL = {
    "recaptcha": '#recaptcha-verify-button',
    "hcaptcha": '#confirm-button',
}


def _detect_type(page) -> str:
    """Phân loại captcha — kiểm tra iframe THỰC SỰ tồn tại, không chỉ chuỗi HTML.

    Nhiều trang nhúng cấu hình captcha (vd Wikipedia: wgConfirmEditHCaptchaSiteKey
    trong script) mà KHÔNG render widget — detect bằng chuỗi HTML sẽ false positive.
    """
    html = page.content().lower()
    # 1. Nếu có iframe captcha thực sự → đó là loại đó
    try:
        iframes = page.evaluate(
            "() => [...document.querySelectorAll('iframe')].map(f => (f.src||'').toLowerCase())")
        for src in iframes:
            if "recaptcha" in src or "google.com/recaptcha" in src:
                return "recaptcha"
            if "hcaptcha" in src:
                return "hcaptcha"
            if "challenges.cloudflare.com" in src or "turnstile" in src:
                return "turnstile"
    except Exception:
        pass
    # 2. Không có iframe → check widget đã render chưa (checkbox/anchor visible)
    #    Trang chỉ có cấu hình (script) nhưng chưa render → unknown
    if "g-recaptcha" in html or "google.com/recaptcha/api.js" in html:
        # có script reCAPTCHA — kiểm tra widget đã render chưa
        try:
            has_widget = page.evaluate(
                "() => !!document.querySelector('.g-recaptcha, .recaptcha-checkbox, #recaptcha-anchor, iframe[src*=\"recaptcha\"]')")
            if has_widget:
                return "recaptcha"
        except Exception:
            pass
    if "hcaptcha" in html:
        try:
            has_widget = page.evaluate(
                "() => !!document.querySelector('.h-captcha, iframe[src*=\"hcaptcha\"]')")
            if has_widget:
                return "hcaptcha"
        except Exception:
            pass
    if "turnstile" in html or "challenges.cloudflare.com" in html:
        try:
            has_widget = page.evaluate(
                "() => !!document.querySelector('iframe[src*=\"challenges.cloudflare\"], .cf-turnstile')")
            if has_widget:
                return "turnstile"
        except Exception:
            pass
    return "unknown"


def wait_for_captcha(page, max_wait_s: int = 8, interval_s: float = 1.0) -> str:
    """Poll _detect_type — reCAPTCHA/hCaptcha đôi khi render trễ vài giây sau load.

    Trả về loại captcha phát hiện được, hoặc 'unknown' sau max_wait_s nếu không.
    """
    ctype = _detect_type(page)
    deadline = time.time() + max_wait_s
    while ctype == "unknown" and time.time() < deadline:
        time.sleep(interval_s)
        ctype = _detect_type(page)
    return ctype


def _dismiss_cookie_banner(page) -> bool:
    """Đóng banner/popup cookie — overlay của nó che captcha làm click bị chặn."""
    sels = [
        'button:has-text("Chấp nhận tất cả")',
        'button:has-text("Chấp nhận")',
        'button:has-text("Đồng ý")',
        'button:has-text("Accept all")',
        'button:has-text("Accept")',
        'button:has-text("I agree")',
        '#didomi-notice-agree-button',
        '.cky-btn-accept',
        '#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll',
        '.fc-cta-consent',
        '#onetrust-accept-btn-handler',
    ]
    for sel in sels:
        try:
            page.locator(sel).first.click(timeout=2000)
            time.sleep(0.5)
            return True
        except Exception:
            continue
    return False


def _wait_token(page, ctype, timeout_s):
    """Đợi token; trả về giá trị token hoặc None."""
    try:
        page.wait_for_function(TOKEN_WAIT[ctype], timeout=timeout_s * 1000)
        tok = page.evaluate(TOKEN_GET[ctype])
        return tok if tok else None
    except Exception:
        return None


def _solve_challenge_round(page, ctype, solver, shot_path) -> dict:
    """Một vòng: chụp challenge → VLM chỉ ô → click → Verify.

    Trả về dict chi tiết: {tiles_vlm, tiles_clicked, verify, counts, shot, ok}
    """
    from .qwen_vlm import QwenVLMSolver
    solver = solver or QwenVLMSolver()
    details = {"tiles_vlm": [], "tiles_clicked": 0, "verify": False,
               "counts": {}, "shot": shot_path, "ok": False}

    bframe_sel = BFRAME.get(ctype)
    if not bframe_sel:
        return details
    # chụp iframe challenge (element screenshot — bắt được cả iframe cross-origin)
    try:
        page.locator(bframe_sel).first.screenshot(path=shot_path, timeout=8000)
    except Exception:
        try:
            page.screenshot(path=shot_path)  # fallback toàn trang
        except Exception:
            return details

    # debug: đếm phần tử lưới trong bframe (xem selector có trúng không)
    try:
        fld = page.frame_locator(bframe_sel)
        details["counts"] = {
            "td": fld.locator("td").count(),
            "td_role_btn": fld.locator('td[role="button"]').count(),
            "tile_cls": fld.locator(".tile").count(),
            "img": fld.locator("img").count(),
        }
    except Exception as e:
        details["counts"] = {"err": str(e)[:80]}

    tiles = solver.solve_selection(shot_path)
    details["tiles_vlm"] = tiles
    if not tiles:
        return details

    fl = page.frame_locator(bframe_sel)
    clicked = 0
    for t in tiles:
        if not (1 <= t <= 9):
            continue
        try:
            fl.locator(TILE_SEL[ctype]).nth(t - 1).click(timeout=5000)
            clicked += 1
            time.sleep(0.5)
        except Exception:
            continue
    details["tiles_clicked"] = clicked
    if not clicked:
        return details
    try:
        fl.locator(VERIFY_SEL[ctype]).first.click(timeout=5000)
        details["verify"] = True
    except Exception:
        pass
    details["ok"] = True
    return details


def solve_captcha_in_page(page, timeout_s: int = 40, use_vlm: bool = True,
                          max_rounds: int = 3,
                          challenge_shot: str = "/tmp/recaptcha_challenge.png",
                          screenshot_path: str = None) -> dict:
    """Giải captcha TRÊN một trang đã mở sẵn (page của playwright/camoucat).

    Giả định trang đã load xong (và cookie banner đã đóng nếu có). Dùng khi
    flow đã tự điều hướng tới captcha (vd sau khi điền form login).
    Trả về:
      {ok: True, type, token, rounds}                  — có token
      {ok: False, type, challenge: True, screenshot}   — challenge nhưng VLM bó tay
      {ok: False, type, reason}                        — không click được / soft-block / hết round
    """
    result = {"ok": False, "type": "unknown", "token": None, "rounds": 0,
              "challenge": False, "screenshot": None, "reason": None}

    ctype = wait_for_captcha(page)  # chờ tối đa 8s — captcha có thể render trễ
    result["type"] = ctype
    if ctype == "unknown":
        result["reason"] = "không phát hiện captcha trong trang"
        if screenshot_path:
            page.screenshot(path=screenshot_path)
            result["screenshot"] = screenshot_path
        return result

    # đợi anchor iframe xuất hiện (reCAPTCHA render async — tránh race)
    try:
        page.wait_for_selector(ANCHOR_IFRAME[ctype], state="attached", timeout=20000)
    except Exception:
        pass

    # click checkbox (frame_locator xuyên cross-origin)
    clicked = False
    errs = []
    for anchor_sel in ANCHOR_CLICK[ctype].split(", "):
        try:
            page.frame_locator(ANCHOR_IFRAME[ctype]).locator(anchor_sel).first.click(timeout=10000)
            clicked = True
            break
        except Exception as e:
            errs.append(f"{anchor_sel[:25]}: {str(e).splitlines()[0][:90]}")
            continue
    if not clicked:
        for anchor_sel in ANCHOR_CLICK[ctype].split(", "):
            try:
                page.locator(anchor_sel).first.click(timeout=4000)
                clicked = True
                break
            except Exception as e:
                errs.append(f"direct {anchor_sel[:20]}: {str(e).splitlines()[0][:90]}")
                continue
    if not clicked:
        # phát hiện anchor iframe trống — Google soft-block client/IP này
        anchor_empty = False
        try:
            anchor_empty = (page.frame_locator(ANCHOR_IFRAME[ctype])
                            .locator('div').count() == 0)
        except Exception:
            pass
        try:
            frames_info = page.evaluate(
                "() => [...document.querySelectorAll('iframe')].map(f => (f.src||'').slice(0,70))")
        except Exception:
            frames_info = "evaluate failed"
        if anchor_empty:
            result["reason"] = ("Google không render checkbox (anchor iframe trống) — "
                                "client/IP đang bị soft-block; thử lại sau, đổi IP/network, "
                                "hoặc user tự giải trên thiết bị thật")
        else:
            result["reason"] = (f"không click được checkbox; lỗi: {errs[:3]}; "
                                f"iframes: {frames_info}")
        if screenshot_path:
            page.screenshot(path=screenshot_path)
            result["screenshot"] = screenshot_path
        return result

    # đợi token thẳng (trust-score đạt, không challenge)
    tok = _wait_token(page, ctype, 10)
    if tok:
        result.update(ok=True, token=tok, rounds=0)
        return result

    # vòng giải challenge bằng VLM
    if use_vlm and ctype in BFRAME:
        from .qwen_vlm import QwenVLMSolver
        solver = QwenVLMSolver()
        rounds_log = []
        empty_streak = 0
        for rnd in range(1, max_rounds + 1):
            result["rounds"] = rnd
            details = _solve_challenge_round(page, ctype, solver, challenge_shot)
            rounds_log.append(details)
            print(f"[round {rnd}] VLM={details['tiles_vlm']} "
                  f"clicked={details['tiles_clicked']} verify={details['verify']} "
                  f"counts={details['counts']}", flush=True)
            if not details["tiles_vlm"]:
                empty_streak += 1
                if empty_streak >= 2:
                    break  # 2 vòng liên tiếp VLM bó tay
                continue    # round trống có thể do ảnh chụp lúc chuyển động → thử lại
            empty_streak = 0
            if details["tiles_clicked"] == 0:
                break       # VLM chỉ ô nhưng click trúng 0 ô → selector hỏng, dừng
            tok = _wait_token(page, ctype, timeout_s)
            if tok:
                result.update(ok=True, token=tok)
                break
        result["rounds_log"] = rounds_log

    if not result["ok"]:
        result["challenge"] = True
        result["screenshot"] = challenge_shot
        result["reason"] = (f"hết {max_rounds} vòng challenge mà chưa có token "
                            "(VLM chọn ô sai nhiều lần, hoặc trust-score vẫn thấp)")
    return result


def solve_checkbox_page(page_url: str, form_fill=None, timeout_s: int = 40,
                        headless: bool = True, screenshot_path: str = None,
                        extra_wait_s: float = 3.0, gpu: str = "software",
                        use_vlm: bool = True, max_rounds: int = 3,
                        challenge_shot: str = "/tmp/recaptcha_challenge.png",
                        scale: int = 2) -> dict:
    """Mở trang → (điền form nếu có) → click checkbox → (VLM giải challenge) → token.

    form_fill: list[(css_selector, value)] điền TRƯỚC khi click captcha.
    scale: deviceScaleFactor của context — 2 = screenshot challenge nét gấp đôi
    (VLM đọc lưới ảnh chuẩn hơn rõ; tăng nữa thì chậm mà ít lợi).
    Trả về:
      {ok: True, type, token, rounds}                    — có token
      {ok: False, type, challenge: True, screenshot}    — challenge nhưng VLM bó tay
      {ok: False, type, reason}                         — không click được / hết round
    """
    try:
        from camoucat.sync_api import Camoucat as _Browser
    except ImportError:  # fallback bản cũ
        from camoufox.sync_api import Camoufox as _Browser

    with _Browser(headless=headless, gpu=gpu) as cam:
        ctx = cam.new_context(ignore_https_errors=True,
                              viewport={"width": 1366, "height": 900},
                              device_scale_factor=scale,
                              locale="vi-VN")
        page = ctx.new_page()
        page.goto(page_url, timeout=60000, wait_until="domcontentloaded")
        time.sleep(2)
        _dismiss_cookie_banner(page)  # overlay cookie chặn click captcha

        if form_fill:
            for sel, val in form_fill:
                try:
                    page.fill(sel, val, timeout=5000)
                except Exception:
                    pass  # field không tồn tại → bỏ qua, đi tiếp

        result = solve_captcha_in_page(page, timeout_s=timeout_s, use_vlm=use_vlm,
                                       max_rounds=max_rounds,
                                       challenge_shot=challenge_shot,
                                       screenshot_path=screenshot_path)
        ctx.close()
        return result
