"""圣诞树 / 烟花 / 粒子动态效果 —— 命令行入口。

常用命令
--------
    python main.py                        打开完整场景（树 + 雪 + 烟花 + 粒子）
    python main.py turtle                 经典 turtle 圣诞树
    python main.py record xmas.mp4        无窗口渲染导出视频（需 ffmpeg）
    python main.py record xmas.gif --scale 0.6
    python main.py still cover.png        渲染单帧存成 PNG（适合做封面）

    python main.py -h                     查看全部参数
"""
from __future__ import annotations

import argparse
import os
import sys


def _parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = text.lower().split("x")
        w, h = int(w), int(h)
    except ValueError:
        raise argparse.ArgumentTypeError(f"尺寸格式应为 宽x高，例如 960x640，收到：{text}")
    if w < 160 or h < 160:
        raise argparse.ArgumentTypeError("宽高都不应小于 160")
    return w - w % 2, h - h % 2            # 视频编码要求偶数边长


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="圣诞树 / 烟花 / 粒子动态效果（numpy 粒子渲染 + turtle 经典版）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("常用命令")[0].strip(),
    )
    sub = p.add_subparsers(dest="cmd")

    def add_scene_opts(sp):
        sp.add_argument("--size", type=_parse_size, default=(1280, 720),
                        help="画面尺寸 宽x高，默认 1280x720")
        sp.add_argument("--seed", type=int, default=None, help="随机种子，同一种子画面可复现")
        sp.add_argument("--snow", type=int, default=460, help="雪花数量，默认 460")
        sp.add_argument("--lights", type=int, default=2100, help="彩灯数量，默认 2100")

    sp = sub.add_parser("scene", help="打开实时窗口（默认命令）")
    add_scene_opts(sp)
    sp.add_argument("--fps", type=int, default=60, help="目标帧率，默认 60")
    sp.add_argument("--scale", type=float, default=1.0, help="窗口缩放，0.5 表示半尺寸")
    sp.add_argument("--no-auto", action="store_true", help="关闭自动放烟花，只手动触发")

    tp = sub.add_parser("turtle", help="经典 turtle 圣诞树（零第三方依赖）")
    tp.add_argument("--size", type=_parse_size, default=(1000, 700), help="窗口尺寸")
    tp.add_argument("--seed", type=int, default=None, help="随机种子")

    rp = sub.add_parser("record", help="无窗口渲染并导出 gif / webp / mp4")
    rp.add_argument("out", help="输出文件，按扩展名决定格式：.gif / .webp / .mp4")
    add_scene_opts(rp)
    rp.add_argument("--seconds", type=float, default=10.0, help="时长（秒），默认 10")
    rp.add_argument("--fps", type=int, default=30, help="输出帧率，默认 30")
    rp.add_argument("--scale", type=float, default=0.0,
                    help="输出缩放，0 表示自动（mp4/webp 保持原尺寸，gif 缩到 0.75）")

    stp = sub.add_parser("still", help="渲染单帧并保存 PNG")
    stp.add_argument("out", help="输出 PNG 路径")
    add_scene_opts(stp)
    stp.add_argument("--seconds", type=float, default=3.0, help="先推进多少秒再取帧，默认 3")

    return p


def _make_scene(args):
    from christmas.scene import Scene
    return Scene(args.size[0], args.size[1], seed=args.seed,
                 snow_count=args.snow, tree_lights=args.lights)


# --------------------------------------------------------------------------- #
def cmd_scene(args) -> int:
    try:
        from christmas.app import ShowApp
    except ImportError as exc:
        print(f"无法启动窗口（{exc}）。请改用：python main.py record out.mp4", file=sys.stderr)
        return 1
    scene = _make_scene(args)
    scene.auto = not args.no_auto
    scene.opening()
    try:
        ShowApp(scene, fps=args.fps, scale=args.scale).run()
    except Exception as exc:                       # 无显示环境时给出可执行的替代方案
        print(f"窗口启动失败：{exc}", file=sys.stderr)
        print("如果是无桌面环境，请用：python main.py record out.mp4", file=sys.stderr)
        return 1
    return 0


def cmd_turtle(args) -> int:
    from christmas import turtle_tree
    turtle_tree.run(args.size[0], args.size[1], seed=args.seed)
    return 0


def cmd_still(args) -> int:
    from PIL import Image
    scene = _make_scene(args)
    scene.opening()
    dt = 1.0 / 30.0
    for _ in range(int(args.seconds / dt)):
        scene.update(dt)
    Image.fromarray(scene.render(), "RGB").save(args.out)
    print(f"已保存：{args.out}（{args.size[0]}x{args.size[1]}）")
    return 0


def cmd_record(args) -> int:
    scene = _make_scene(args)
    scene.opening()
    fps = max(1, int(args.fps))
    total = max(1, int(round(args.seconds * fps)))
    dt = 1.0 / fps
    w, h = args.size
    ext = os.path.splitext(args.out)[1].lower()

    def frames():
        for _ in range(total):
            scene.update(dt)
            yield scene.render()

    print(f"渲染中：{total} 帧，{w}x{h} @ {fps}fps …")
    if ext == ".mp4":
        _write_mp4(frames(), args.out, fps, w, h)
    else:
        default_scale = 0.75 if ext == ".gif" else 1.0
        scale = args.scale if args.scale > 0 else default_scale
        _write_animation(frames(), args.out, fps, scale, ext)
    print(f"已导出：{args.out}（{os.path.getsize(args.out) / 1048576:.1f} MB）")
    return 0


def _scale_image(arr, scale: float):
    from PIL import Image
    img = Image.fromarray(arr, "RGB")
    if scale and abs(scale - 1.0) > 1e-6:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                         Image.LANCZOS)
    return img


def _write_animation(frames, path: str, fps: int, scale: float, ext: str) -> None:
    """gif / webp 都要先把所有帧攒起来，所以边渲染边缩到目标尺寸再存。"""
    from PIL import Image
    duration = max(20, int(round(1000.0 / fps)))
    out = []
    for arr in frames:
        img = _scale_image(arr, scale)
        if ext == ".gif":
            # 夜空是大片平滑渐变，不抖动的话 256 色会压出一条条色带
            out.append(img.convert("P", palette=Image.ADAPTIVE, colors=256,
                                   dither=Image.Dither.FLOYDSTEINBERG))
        else:
            out.append(img)
    if not out:
        raise SystemExit("没有渲染出任何帧")
    if ext == ".gif":
        out[0].save(path, save_all=True, append_images=out[1:],
                    duration=duration, loop=0, disposal=2)
    elif ext == ".webp":
        out[0].save(path, save_all=True, append_images=out[1:],
                    duration=duration, loop=0, quality=78, method=4)
    else:
        raise SystemExit(f"不支持的扩展名：{ext}（可用 .gif / .webp / .mp4）")


def _write_mp4(frames, path: str, fps: int, w: int, h: int) -> None:
    """边渲染边把原始帧喂给 ffmpeg，避免把整段视频攒在内存里。"""
    import shutil
    import subprocess
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("未找到 ffmpeg，无法导出 mp4。请先安装 ffmpeg，"
                         "或改导出 .gif / .webp：python main.py record out.gif")
    cmd = [exe, "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
           "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for arr in frames:
            proc.stdin.write(arr.tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg 退出码 {proc.returncode}")


def main(argv=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.cmd is None:
        args = parser.parse_args(["scene"])
    return {"scene": cmd_scene, "turtle": cmd_turtle,
            "record": cmd_record, "still": cmd_still}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
