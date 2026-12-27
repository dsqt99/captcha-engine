"""Phát hiện loại captcha từ HTML trang.

Kết quả: {type, sitekey, solvable_by_vlm, notes}
- recaptcha / hcaptcha: có image challenge thì VLM giải được; checkbox thuần thì KHÔNG.
- turnstile: trust-score, VLM không giải được bằng ảnh.
- text_image: captcha ảnh chữ truyền thống → VLM giải được 100%.
"""
import re


def detect(html: str) -> dict:
    h = (html or "").lower()
    result = {"type": "unknown", "sitekey": None,
              "solvable_by_vlm": False, "notes": ""}

    if "grecaptcha" in h or "google.com/recaptcha" in h or "recaptcha" in h:
        result["type"] = "recaptcha"
        m = (re.search(r'data-sitekey="([^"]+)"', html)
             or re.search(r'sitekey["\s:=]+["\']([0-9A-Za-z_-]{20,})', html))
        result["sitekey"] = m.group(1) if m else None
        result["notes"] = ("Checkbox trust-score: VLM không giải được nếu trang không hiện "
                           "image challenge; nếu hiện lưới ảnh (buses/traffic lights...) thì "
                           "dùng solve_selection.")
        return result

    if "hcaptcha" in h:
        result["type"] = "hcaptcha"
        m = re.search(r'data-sitekey="([^"]+)"', html)
        result["sitekey"] = m.group(1) if m else None
        result["notes"] = "Như reCAPTCHA: challenge ảnh thì VLM giải được, checkbox thuần thì không."
        return result

    if "turnstile" in h or "challenges.cloudflare.com" in h:
        result["type"] = "turnstile"
        result["notes"] = "Trust-score checkbox của Cloudflare: VLM không giải được bằng ảnh."
        return result

    # captcha ảnh chữ truyền thống
    if (re.search(r'<img[^>]*(captcha|verify|secimg)[^>]*>', h)
            or re.search(r'(captcha|verify)[^>]*<img', h)
            or re.search(r'name=["\']?captcha', h)):
        result["type"] = "text_image"
        result["solvable_by_vlm"] = True
        result["notes"] = "Captcha ảnh chữ — dùng solve_text/solve_auto."
        return result

    result["notes"] = ("Không phát hiện captcha nổi bật trong HTML. Nếu trang có ảnh captcha "
                       "thì dùng solve_auto trực tiếp trên ảnh.")
    return result
