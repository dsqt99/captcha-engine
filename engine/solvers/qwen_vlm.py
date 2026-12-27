"""Solver chính — dùng Qwen VLM local (vLLM) để đọc/giải captcha.

Hỗ trợ:
- solve_text:      captcha chữ cái/số méo (OCR)
- solve_selection: lưới chọn ảnh (reCAPTCHA/hCaptcha image challenge) → mảng số thứ tự ô
- solve_math:      captcha phép tính
- solve_auto:      tự phân loại + giải (trả dict {type, answer, raw})

Input `src`: bytes PNG/JPEG | đường dẫn file | PIL.Image.
"""
import base64
import json
import re
import time
import urllib.request

from .. import config


def _extract_json(raw: str):
    """Parse JSON từ text model trả về (chấp nhận JSON lẫn trong văn bản)."""
    try:
        return json.loads(raw)
    except Exception:
        pass
    start = raw.find("{")
    if start >= 0:
        depth = 0
        for i in range(start, len(raw)):
            if raw[i] == "{":
                depth += 1
            elif raw[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(raw[start:i + 1])
                    except Exception:
                        break
    return None


class QwenVLMSolver:
    def __init__(self, base_url: str = None, model: str = None,
                 timeout: int = 120, retries: int = 2):
        self.base_url = (base_url or config.resolve_base_url()).rstrip("/")
        self.model = model or config.resolve_model(self.base_url)
        self.timeout = timeout
        self.retries = retries

    # ---------- low level ----------
    @staticmethod
    def _img_b64(src, min_width: int = 0) -> str:
        """Mã hoá ảnh → base64. min_width>0: upscale (Lanczos) nếu ảnh nhỏ — OCR tốt hơn nhiều."""
        if isinstance(src, (bytes, bytearray)):
            data = bytes(src)
        elif isinstance(src, str):  # path
            with open(src, "rb") as f:
                data = f.read()
        else:  # PIL.Image
            import io as _io
            buf = _io.BytesIO()
            src.save(buf, format="PNG")
            data = buf.getvalue()
        if min_width:
            try:
                from PIL import Image
                import io as _io2
                img = Image.open(_io2.BytesIO(data))
                if img.width < min_width:
                    scale = min_width / img.width
                    img = img.resize((int(img.width * scale), int(img.height * scale)),
                                     Image.LANCZOS)
                    buf2 = _io2.BytesIO()
                    img.save(buf2, format="PNG")
                    data = buf2.getvalue()
            except Exception:
                pass  # không có PIL → giữ nguyên
        return base64.b64encode(data).decode()

    def _chat(self, prompt: str, image_b64: str = None, max_tokens: int = 300) -> str:
        return self._chat_many(prompt, image_b64, max_tokens)[0]

    def _chat_many(self, prompt: str, image_b64: str = None, max_tokens: int = 300,
                   temperature: float = 0.0, n: int = 1) -> list:
        content = [{"type": "text", "text": prompt}]
        if image_b64:
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{image_b64}"}})
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "n": n,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": content}],
        }
        req = urllib.request.Request(
            self.base_url + "/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    resp = json.loads(r.read())
                return [c["message"]["content"].strip() for c in resp["choices"]]
            except Exception as e:
                last_err = e
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Qwen VLM request failed sau {self.retries + 1} lần: {last_err}")

    # ---------- solvers ----------
    @staticmethod
    def _parse_count_format(raw: str):
        """Parse 'COUNT=6 CHARS=XAJI0Y' → (6, 'XAJI0Y'); fallback → (None, cleaned)."""
        m = re.search(r'COUNT\s*[:=]?\s*(\d+)\s+CHARS\s*[:=]?\s*([A-Za-z0-9]+)',
                      raw, re.IGNORECASE)
        if m:
            return int(m.group(1)), m.group(2)
        return None, re.sub(r"[^A-Za-z0-9]", "", raw)

    def solve_text(self, src, votes: int = 3, max_retry: int = 1) -> str:
        """OCR captcha chữ/số. Trả về chuỗi đã chuẩn hoá (bỏ khoảng trắng/ký tự lạ).

        Chiến lược chịu lỗi:
        1. upscale ≥480px; prompt bắt format `COUNT=<n> CHARS=<string>`.
        2. Bỏ phiếu majority qua `votes` mẫu (temp 0.3, 1 request vLLM).
        3. Chỉ nhận phiếu NHẤT QUÁN (len(CHARS) == COUNT) — bắt lỗi rớt ký tự;
           không nhất quán thì nudge đọc lại (nhấn ký tự mảnh I/l/1/|) rồi mới
           fallback majority + ưu tiên phương án dài hơn.
        """
        from collections import Counter
        base_prompt = ("Read this CAPTCHA image very carefully.\n"
                       "Count every character — including thin ones (I, l, 1, |) — "
                       "then read each character left to right.\n"
                       "Watch out for confusing pairs: I vs 1 vs l, O vs 0, J vs I, "
                       "S vs 5, B vs 8, Z vs 2, V vs U, E vs F.\n"
                       "Reply in EXACTLY this format: COUNT=<number> CHARS=<characters>\n"
                       "Example: COUNT=6 CHARS=XAJI0Y")
        img64 = self._img_b64(src, min_width=480)
        prompt = base_prompt
        for attempt in range(max_retry + 1):
            answers = self._chat_many(prompt, img64, max_tokens=100,
                                      temperature=0.3, n=max(1, votes))
            parsed = [self._parse_count_format(a) for a in answers]
            consistent = [s for cnt, s in parsed if cnt and len(s) == cnt]
            if consistent:
                c = Counter(consistent)
                best = c.most_common()[0][1]
                tied = sorted([x for x, n in c.items() if n == best],
                              key=len, reverse=True)
                return tied[0]
            if attempt < max_retry:
                prompt = (base_prompt + "\nIMPORTANT: your last reading dropped a character. "
                          "Look again VERY carefully at thin/slash-like characters "
                          "(I, l, 1, |) between the other letters. "
                          "Reply EXACTLY: COUNT=<n> CHARS=<string>")
                continue
            # fallback: majority trên đáp án thô
            norm = [s for _, s in parsed if s]
            if not norm:
                return ""
            c = Counter(norm)
            best = c.most_common()[0][1]
            tied = sorted([x for x, n in c.items() if n == best],
                          key=len, reverse=True)
            return tied[0]

    def solve_selection(self, src, question: str = "", votes: int = 5) -> list:
        """Lưới chọn ảnh (3x3, ô đánh số 1-9 từ trái qua phải, trên xuống dưới).

        Trả về danh sách số ô cần click, ví dụ [1, 4, 7]. Rỗng nếu không chọn ô nào.
        chịu lỗi: prompt ép phân tích TỪNG Ô có cấu trúc (tránh chọn lan man),
        đọc chỉ dẫn tiếng Việt trong ảnh + majority vote n mẫu (temp 0.3).
        """
        q = question or "Select every tile that matches the instruction."
        prompt = ("This is a reCAPTCHA-style image challenge: a 3x3 grid of 9 tiles.\n"
                  "\n"
                  "STEP 1 — Read the instruction text at the top of the image. It is usually "
                  "Vietnamese: 'Chọn tất cả hình ảnh có X' means 'Select all images containing X'. "
                  "Identify X precisely. Vietnamese look-alike words, do NOT confuse: "
                  "xe hơi = car (automobile), xe đạp = bicycle (pedals, no engine), "
                  "xe máy = motorbike/scooter (engine, rider), xe tải = truck (cargo box), "
                  "người đi xe = person riding a vehicle. Select ONLY tiles containing X exactly — "
                  "a tile with a DIFFERENT vehicle does NOT count.\n"
                  "\n"
                  "STEP 2 — Examine EACH tile individually. Tiles are numbered 1-9, "
                  "left-to-right, top-to-bottom (1=top-left, 5=center, 9=bottom-right). "
                  "For each tile, name what it shows and decide yes/no for containing X.\n"
                  f"\n{q}\n"
                  "\nSTEP 3 — Reply in EXACTLY this JSON format (nothing else):\n"
                  '{"analysis": {"1": "empty road - no", "2": "bicycle - yes", "...": "..."}, '
                  '"answer": [2, 7]}\n'
                  'The "answer" array lists ONLY the tile numbers containing X. '
                  "If no tile matches, use an empty array [].")
        img64 = self._img_b64(src, min_width=400)
        answers = self._chat_many(prompt, img64, max_tokens=400,
                                  temperature=0.3, n=max(1, votes))

        def _from_answer(a):
            data = _extract_json(a)
            if isinstance(data, dict):
                ans = data.get("answer")
                if isinstance(ans, list):
                    try:
                        return tuple(sorted(int(x) for x in ans
                                            if isinstance(x, (int, float)) and 1 <= int(x) <= 9))
                    except Exception:
                        pass
            m = re.search(r"\[[\d,\s]*\]", a)
            if m:
                try:
                    return tuple(sorted(int(x) for x in json.loads(m.group())))
                except Exception:
                    pass
            return None

        def _from_analysis(a):
            """Set ô có 'yes' trong trường analysis — cross-check tính nhất quán."""
            data = _extract_json(a)
            if not (isinstance(data, dict) and isinstance(data.get("analysis"), dict)):
                return None
            yes = set()
            for k, v in data["analysis"].items():
                try:
                    idx = int(k)
                except Exception:
                    continue
                if 1 <= idx <= 9 and "yes" in str(v).lower():
                    yes.add(idx)
            return tuple(sorted(yes))

        consistent, fallback = [], []
        for a in answers:
            ans_set = _from_answer(a)
            if ans_set is None:
                continue
            fallback.append(ans_set)
            ana_set = _from_analysis(a)
            # mẫu tự nhất quán (analysis khớp answer) mới đủ tin để majority
            if ana_set is None or ana_set == ans_set:
                consistent.append(ans_set)
        arrays = consistent if consistent else fallback
        if not arrays:
            return []
        from collections import Counter
        c = Counter(arrays)
        best = c.most_common(1)[0][0]
        return list(best)

    def solve_math(self, src) -> str:
        """Captcha phép tính → trả về đáp án số (chuỗi)."""
        prompt = ("This captcha contains a math expression. Compute the result. "
                  "Reply with ONLY the numeric answer.")
        raw = self._chat(prompt, self._img_b64(src), max_tokens=50)
        return re.sub(r"[^0-9.\-]", "", raw)

    def solve_auto(self, src) -> dict:
        """Tự phân loại captcha rồi giải. Trả về {type, answer, raw}."""
        prompt = ("Look at this captcha image. Classify its TYPE as one of: "
                  "text_chars (distorted letters/digits to type), "
                  "math (arithmetic expression), "
                  "selection_grid (grid of images, pick matching tiles), "
                  "other. Then produce the ANSWER: "
                  "text_chars -> the characters as a string; "
                  "math -> the numeric result as a string; "
                  "selection_grid -> JSON array of tile numbers (1-9). "
                  'Reply in JSON only: {"type": "...", "answer": ...}')
        raw = self._chat(prompt, self._img_b64(src), max_tokens=200)
        data = _extract_json(raw)
        if not isinstance(data, dict):
            return {"type": "unknown", "answer": None, "raw": raw}
        return {"type": data.get("type", "unknown"),
                "answer": data.get("answer"),
                "raw": raw}
