"""Test end-to-end engine với captcha tổng hợp (không cần mạng ngoài).

Chạy:  cd /home/cahy/dsqt/captcha-engine && python3 -m tests.test_engine
"""
import io
import random
import string
import sys

from PIL import Image, ImageDraw, ImageFilter

from engine.solvers.qwen_vlm import QwenVLMSolver


def make_text_captcha(code: str):
    """Ảnh captcha thực tế hơn: font TrueType to, từng ký tự xoay/nghiêng + nhiễu."""
    from PIL import ImageFont
    font = None
    for fp in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
               "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(fp, 46)
            break
        except Exception:
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=42)
        except TypeError:
            font = ImageFont.load_default()
    img = Image.new("RGB", (50 * len(code) + 20, 110), (240, 240, 240))
    for i, ch in enumerate(code):
        color = (random.randint(0, 100), random.randint(0, 100), random.randint(0, 100))
        tile = Image.new("RGBA", (70, 80), (0, 0, 0, 0))
        td = ImageDraw.Draw(tile)
        td.text((10, 10), ch, fill=color + (255,), font=font)
        tile = tile.rotate(random.randint(-18, 18), expand=True, resample=Image.BICUBIC)
        img.paste(tile, (12 + i * 48, 15 + random.randint(-8, 8)), tile)
    d = ImageDraw.Draw(img)
    for _ in range(5):
        d.line([(random.randint(0, img.width), random.randint(0, img.height)),
                (random.randint(0, img.width), random.randint(0, img.height))],
               fill=(random.randint(100, 200),) * 3, width=1)
    return img.filter(ImageFilter.GaussianBlur(0.6))


def make_math_captcha(a: int, b: int, op: str):
    expr = f"{a} {op} {b} = ?"
    img = Image.new("RGB", (260, 80), (245, 245, 245))
    d = ImageDraw.Draw(img)
    d.text((20, 28), expr, fill=(30, 30, 120))
    for _ in range(3):
        d.line([(random.randint(0, 260), random.randint(0, 80)),
                (random.randint(0, 260), random.randint(0, 80))],
               fill=(180, 180, 180), width=1)
    return img


def make_selection_grid(target_word: str, others: list, target_tiles: list):
    """Lưới 3x3: các ô chứa từ; target_tiles = vị trí (1-9) chứa target_word."""
    words = [""] * 9
    for t in target_tiles:
        words[t - 1] = target_word
    oi = 0
    for i in range(9):
        if not words[i]:
            words[i] = others[oi % len(others)]
            oi += 1
    img = Image.new("RGB", (300, 300), (250, 250, 250))
    d = ImageDraw.Draw(img)
    for i, w in enumerate(words):
        r, c = divmod(i, 3)
        x, y = c * 100, r * 100
        d.rectangle([x, y, x + 99, y + 99], outline=(120, 120, 120))
        d.text((x + 8, y + 42), w, fill=(20, 20, 20))
    return img


def main():
    random.seed(42)
    s = QwenVLMSolver()
    print(f"Endpoint: {s.base_url} | Model: {s.model}\n")

    # 1. TEXT captchas
    codes = ["".join(random.choices(string.ascii_uppercase + string.digits, k=6))
             for _ in range(3)]
    ok = 0
    for code in codes:
        img = make_text_captcha(code)
        buf = io.BytesIO(); img.save(buf, format="PNG")
        got = s.solve_text(buf.getvalue())
        hit = got.upper() == code.upper()
        ok += hit
        print(f"[text]   đúng={code}  nhận={got}  {'✅' if hit else '❌'}")
    print(f"[text]   accuracy {ok}/{len(codes)}\n")

    # 2. MATH captcha
    a, b = random.randint(2, 20), random.randint(2, 20)
    img = make_math_captcha(a, b, "+")
    buf = io.BytesIO(); img.save(buf, format="PNG")
    got = s.solve_math(buf.getvalue())
    hit = got.strip() == str(a + b)
    print(f"[math]   {a}+{b}={a+b}  nhận={got}  {'✅' if hit else '❌'}\n")

    # 3. SELECTION grid
    targets = [1, 5, 9]
    img = make_selection_grid("SUN", ["CAT", "DOG", "CAR", "BOOK", "TREE", "FISH", "MOON"], targets)
    buf = io.BytesIO(); img.save(buf, format="PNG")
    got = sorted(s.solve_selection(img, "Select all squares containing the word SUN."))
    hit = got == targets
    print(f"[select] ô SUN={targets}  nhận={got}  {'✅' if hit else '❌'}")

    total = ok + int(hit) + int(hit)
    print(f"\nTỔNG: {total}/5 pass")
    sys.exit(0 if total >= 4 else 1)


if __name__ == "__main__":
    main()
