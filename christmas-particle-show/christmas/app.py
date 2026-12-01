"""tkinter 实时播放窗口：把 Scene 渲染出的 numpy 图像逐帧贴到 Label 上。

用 Label + ImageTk.PhotoImage 而不是 Canvas 图元，是因为渲染已经在 numpy
里做完（带光晕的加色混合），窗口这层越薄越好；实测 960×640 能稳定跑在
50~60 FPS。
"""
from __future__ import annotations

import time


HELP = """
快捷键
  空格 / 鼠标左键   放一发烟花
  A                 自动放烟花 开 / 关
  S                 把当前帧存成 PNG 截图
  F                 全屏切换
  ESC               退出
"""


class ShowApp:
    def __init__(self, scene, fps: int = 60, scale: float = 1.0,
                 title: str = "圣诞夜 · Christmas Particle Show"):
        import tkinter as tk
        from PIL import Image, ImageTk

        self.tk = tk
        self.Image = Image
        self.ImageTk = ImageTk
        self.scene = scene
        self.fps = max(10, int(fps))
        self.scale = float(scale)

        self.root = tk.Tk()
        self.root.title(title)
        self.root.configure(bg="black")
        self.root.resizable(False, False)

        self._photo = self._to_photo(scene.render())
        self.label = tk.Label(self.root, image=self._photo, borderwidth=0,
                              highlightthickness=0, bg="black")
        self.label.pack()

        self.root.bind("<space>", lambda _e: scene.launch())
        self.root.bind("<a>", self._toggle_auto)
        self.root.bind("<A>", self._toggle_auto)
        self.root.bind("<s>", self._save_png)
        self.root.bind("<S>", self._save_png)
        self.root.bind("<f>", self._toggle_fullscreen)
        self.root.bind("<F>", self._toggle_fullscreen)
        self.root.bind("<Escape>", lambda _e: self.root.destroy())
        self.label.bind("<Button-1>", self._on_click)

        self._interval = int(1000 / self.fps)
        self._last = time.perf_counter()
        self._fps_ema = float(self.fps)
        self._frames = 0
        self._shots = 0

    # ------------------------------------------------------------------ 转换
    def _to_photo(self, frame):
        img = self.Image.fromarray(frame, "RGB")
        if self.scale != 1.0:
            size = (max(1, int(img.width * self.scale)),
                    max(1, int(img.height * self.scale)))
            img = img.resize(size, self.Image.LANCZOS)
        return self.ImageTk.PhotoImage(img)

    # ------------------------------------------------------------------ 交互
    def _on_click(self, event):
        self.scene.launch(event.x / self.scale)

    def _toggle_auto(self, _event=None):
        self.scene.auto = not self.scene.auto

    def _toggle_fullscreen(self, _event=None):
        self.root.attributes("-fullscreen", not self.root.attributes("-fullscreen"))

    def _save_png(self, _event=None):
        self._shots += 1
        name = time.strftime("christmas-%Y%m%d-%H%M%S") + f"-{self._shots}.png"
        self.Image.fromarray(self.scene.render(), "RGB").save(name)
        print(f"已保存截图：{name}")

    # ------------------------------------------------------------------ 主循环
    def run(self) -> None:
        print(HELP)
        self.root.after(0, self._tick)
        self.root.mainloop()

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(max(now - self._last, 1e-4), 0.05)   # 卡顿时钳住步长，避免粒子瞬移
        self._last = now

        self.scene.update(dt)
        self._photo = self._to_photo(self.scene.render())
        self.label.configure(image=self._photo)

        self._frames += 1
        self._fps_ema += ((1.0 / dt) - self._fps_ema) * 0.05
        if self._frames % max(1, self.fps) == 0:
            self.root.title(f"圣诞夜 · {self._fps_ema:4.1f} FPS · "
                            f"{'自动烟花 开' if self.scene.auto else '自动烟花 关'}")

        self.root.after(self._interval, self._tick)
