"""CLI dùng nhanh.

Ví dụ:
  python3 -m engine.cli solve captcha.png                 # tự phân loại + giải
  python3 -m engine.cli solve captcha.png --type text     # ép giải OCR chữ
  python3 -m engine.cli solve grid.png --type select --question "chọn ô có mặt trời"
  python3 -m engine.cli solve math.png --type math
  python3 -m engine.cli health                            # kiểm tra kết nối Qwen VLM
"""
import argparse
import json
import sys

from .solvers.qwen_vlm import QwenVLMSolver


def main(argv=None):
    p = argparse.ArgumentParser(prog="captcha-engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("solve", help="Giải 1 ảnh captcha")
    ps.add_argument("image", help="Đường dẫn ảnh captcha (png/jpg)")
    ps.add_argument("--type", default="auto",
                    choices=["auto", "text", "math", "select"],
                    help="auto = tự phân loại (mặc định)")
    ps.add_argument("--question", default="", help="Câu hỏi cho chế độ select")

    ph = sub.add_parser("health", help="Kiểm tra endpoint Qwen VLM")

    pc = sub.add_parser("checkbox",
                        help="Giải checkbox reCAPTCHA/hCaptcha (Camoucat anti-detect + Qwen VLM)")
    pc.add_argument("url", help="URL trang có captcha")
    pc.add_argument("--form", action="append", default=[], metavar="SELECTOR=***",
                    help="Điền form trước khi click captcha (lặp lại được)")
    pc.add_argument("--timeout", type=int, default=40, help="Giờ đợi token mỗi vòng (s)")
    pc.add_argument("--rounds", type=int, default=3, help="Số vòng challenge tối đa")
    pc.add_argument("--no-vlm", action="store_true", help="Chỉ click checkbox, không giải challenge")
    pc.add_argument("--shot", default="/tmp/recaptcha_challenge.png",
                    help="Đường dẫn ảnh chụp challenge")

    args = p.parse_args(argv)
    solver = QwenVLMSolver()

    if args.cmd == "health":
        print(json.dumps({"base_url": solver.base_url, "model": solver.model},
                         ensure_ascii=False, indent=1))
        try:
            out = solver._chat("Reply with exactly: OK", max_tokens=10)
            print("ping:", out)
        except Exception as e:
            print("ping FAIL:", e)
            sys.exit(1)
        return

    if args.cmd == "checkbox":
        from .solvers.checkbox import solve_checkbox_page
        form_fill = [tuple(f.split("=", 1)) for f in args.form if "=" in f]
        res = solve_checkbox_page(args.url, form_fill=form_fill or None,
                                  timeout_s=args.timeout, max_rounds=args.rounds,
                                  use_vlm=not args.no_vlm, challenge_shot=args.shot)
        out = dict(res)
        if out.get("token"):
            out["token"] = out["token"][:50] + f"... (tổng {len(res['token'])} ký tự)"
        if out.get("rounds_log"):
            out["rounds_log"] = [{k: v for k, v in r.items() if k != "shot"}
                                 for r in out["rounds_log"]]
        print(json.dumps(out, ensure_ascii=False, indent=1))
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "solve":
        t = args.type
        if t == "auto":
            res = solver.solve_auto(args.image)
        elif t == "text":
            res = {"type": "text_chars", "answer": solver.solve_text(args.image)}
        elif t == "math":
            res = {"type": "math", "answer": solver.solve_math(args.image)}
        else:
            res = {"type": "selection_grid",
                   "answer": solver.solve_selection(args.image, args.question)}
        print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
