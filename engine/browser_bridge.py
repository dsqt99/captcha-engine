"""Cầu nối với Hermes browser harness.

Các hàm này thiết kế để GỌI BÊN TRONG browser_exec (nơi js / click_at_xy /
capture_screenshot / cdp đã được import sẵn). Truyền helper vào làm tham số
(dependency injection) để module chạy được cả độc lập.

Quy trình chuẩn khi gặp captcha trên trang:
  1. detect(html)                          → biết loại captcha
  2. capture_region(cdp, js, rect, path)   → chụp ảnh captcha
  3. solve_image(path)                     → Qwen VLM giải
  4. apply theo loại:
     - text  → fill_input(selector, answer)
     - select→ click_at_xy(tâm từng ô) theo kết quả solve_selection
     - recaptcha checkbox thuần → KHÔNG giải được bằng VLM (báo user / thiết bị thật)
"""
import json

from .detector import detect  # noqa: F401
from .solvers.qwen_vlm import QwenVLMSolver


def capture_region(cdp, js, selector_js: str, path: str) -> str:
    """Chụp vùng phần tử (selector_js trả về JS expression → rect DOM) thành PNG.

    selector_js: ví dụ "document.querySelector('img.captcha').getBoundingClientRect()"
    Trả về đường dẫn file đã lưu.
    """
    rect = js(f"(() => {{ const r = ({selector_js}); "
              f"return JSON.stringify({{x:r.x, y:r.y, width:r.width, height:r.height}}); }})()")
    d = json.loads(rect)
    sx = js("window.devicePixelRatio") or 1
    shot = cdp("Page.captureScreenshot", format="png", clip={
        "x": d["x"], "y": d["y"], "width": d["width"], "height": d["height"],
        "scale": sx,
    })
    import base64
    with open(path, "wb") as f:
        f.write(base64.b64decode(shot["data"]))
    return path


def solve_image(path: str, solver: QwenVLMSolver = None, type_: str = "auto") -> dict:
    """Giải 1 ảnh captcha đã chụp. type_: auto|text|math|select."""
    s = solver or QwenVLMSolver()
    if type_ == "auto":
        return s.solve_auto(path)
    if type_ == "text":
        return {"type": "text_chars", "answer": s.solve_text(path)}
    if type_ == "math":
        return {"type": "math", "answer": s.solve_math(path)}
    return {"type": "selection_grid", "answer": s.solve_selection(path)}


def tile_centers(js) -> list:
    """Lấy tâm các ô lưới captcha (3x3 hoặc 4x4) — ô là <td>/<div> trong iframe challenge.

    Trả về [(x, y), ...] theo thứ tự hàng (ô 1 = trên-trái).
    Lưu ý: ô nằm trong iframe cross-origin → phải đo bằng iframe rect + offset;
    hàm này giả định đã có danh sách rect ô từ JS (trả về mảng rect).
    """
    rects = js("""(() => {
      // thử các selector phổ biến của ô captcha
      const sels = ['td img', '.tile', '.captcha-tile', '[class*=tile]', '[class*=anchor'] td'];
      for (const s of sels) {
        const els = [...document.querySelectorAll(s)];
        if (els.length >= 4) {
          return JSON.stringify(els.map(e => { const r = e.getBoundingClientRect();
            return {x: r.x + r.width/2, y: r.y + r.height/2}; }));
        }
      }
      return '[]';
    })()""")
    try:
        return [(r["x"], r["y"]) for r in json.loads(rects)]
    except Exception:
        return []


def apply_tiles(click_at_xy, centers: list, tiles: list) -> list:
    """Click các ô theo số thứ tự (1-based) từ kết quả solve_selection."""
    clicked = []
    for t in tiles:
        if 1 <= t <= len(centers):
            x, y = centers[t - 1]
            click_at_xy(round(x), round(y))
            clicked.append(t)
    return clicked
