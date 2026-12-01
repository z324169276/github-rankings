"""场景合成：夜空、树顶星星、地面灯火、祝福文字 + 粒子元素 → 一帧图像。

渲染流程
--------
1. 一次性把「静态层」烘好（夜空渐变、远景灯火、雪地、树的光晕、星星实体、文字）
2. 每帧先把静态层拷进帧缓冲，再叠加动态元素（树灯呼吸、星芒、飘雪、烟花）
3. 用 LUT 做色调映射（Reinhard + sRGB 伽马）并转成 uint8 图像

色调映射很关键：加色混合会轻易把亮度推到 1 以上，直接截断会变成一片死白；
用 1-exp(-x) 曲线能保住高光层次，粒子重叠处才有"过曝但仍透亮"的观感。
"""
from __future__ import annotations

import math
import os

import numpy as np

from .particles import (
    ChristmasTree, Fireworks, GOLD, SNOW_COLOR, Snow, glow_sprite, lin_for, splat,
)

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",     # 微软雅黑 Bold
    r"C:\Windows\Fonts\msyh.ttc",       # 微软雅黑
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/PingFang.ttc",
)

# 色调映射曲线 y = 1 - exp(-k·x)，把线性光压成显示值。系数与 particles.lin_for 一致。
TONEMAP_K = 1.25


def _lin_rgb(r: float, g: float, b: float) -> np.ndarray:
    """按「目标显示亮度」给颜色，返回该写进线性帧缓冲的值。

    直接往帧缓冲里塞"看起来差不多"的数字是个陷阱——后面还要过 1/2.2 伽马，
    暗部会被整体抬起来，夜空就灰了。所以背景亮度一律由目标显示值反推。
    """
    return np.array((lin_for(r), lin_for(g), lin_for(b)), np.float32)


def _sub_rng(seed, k):
    """从主种子派生出互不相关的子随机源，保证同一种子结果可复现。"""
    if seed is None:
        return np.random.default_rng()
    return np.random.default_rng([int(seed), int(k)])


def _load_font(size: int):
    from PIL import ImageFont
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                       # 老版本 Pillow 不支持 size 参数
        return ImageFont.load_default()


def _box_blur(img: np.ndarray, radius: int) -> np.ndarray:
    """可分离盒式模糊。借前缀和实现，耗时与半径无关，用于给文字做辉光。"""
    if radius <= 0:
        return img
    h, w = img.shape
    r = radius
    pad = np.zeros((h + 2 * r + 1, w + 2 * r + 1), np.float32)
    pad[r + 1:r + 1 + h, r + 1:r + 1 + w] = img
    cs = pad.cumsum(0).cumsum(1)
    win = 2 * r + 1
    out = (cs[2 * r + 1:, 2 * r + 1:] - cs[:-2 * r - 1, 2 * r + 1:]
           - cs[2 * r + 1:, :-2 * r - 1] + cs[:-2 * r - 1, :-2 * r - 1]) / (win * win)
    return out


def _star_polygon(cx, cy, r_out, r_in, points=5):
    """五角星顶点，第一笔朝正上方。"""
    pts = []
    for i in range(points * 2):
        r = r_out if i % 2 == 0 else r_in
        a = -math.pi / 2 + i * math.pi / points
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return np.array(pts, np.float32)


def _point_in_polygon(px, py, poly):
    """向量化的射线法判断点是否在多边形内（用于在五角星轮廓里撒光点）。"""
    inside = np.zeros(px.shape, dtype=bool)
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        cond = ((yi > py) != (yj > py)) & (
            px < (xj - xi) * (py - yi) / (yj - yi + 1e-9) + xi)
        inside ^= cond
        j = i
    return inside


class Scene:
    """一整个「圣诞夜」场景。update() 推进时间，render() 取当前帧。"""

    def __init__(self, width: int = 960, height: int = 640, seed=None,
                 snow_count: int = 380, tree_lights: int = 1700):
        self.w, self.h = int(width), int(height)
        self.rng = _sub_rng(seed, 0)
        self.t = 0.0
        self.auto = True
        self.next_launch = 0.30

        self.sprites = {
            "snow": glow_sprite(2, hardness=0.95, halo=4.2),
            "light": glow_sprite(3, hardness=0.70, halo=3.4),
            "spark": glow_sprite(2, hardness=0.80, halo=3.6),
            "big": glow_sprite(7, hardness=0.55, halo=2.8),
            "warm": glow_sprite(10, hardness=0.40, halo=2.2),
        }

        # 树整体略高于画面中线，给底部的祝福文字留出不重叠的位置
        self.tree = ChristmasTree(
            cx=self.w * 0.5, base_y=self.h * 0.882,
            height=self.h * 0.730, half_width=self.h * 0.340,
            rng=_sub_rng(seed, 1), count=tree_lights,
        )
        self.snow = Snow(self.w, self.h, snow_count, _sub_rng(seed, 2))
        self.fw = Fireworks(self.w, self.h, _sub_rng(seed, 3))

        self.tree_top = self.tree.base_y - self.tree.height
        self.star_r = self.tree.half_width * 0.20
        self.star_pos = (self.tree.cx, self.tree_top - self.star_r * 1.05)

        self.fb = np.zeros((self.h, self.w, 3), np.float32)
        self.base = self._build_base()
        self._lut, self._lut_scale = self._build_lut()

        # 星芒：沿 4 条旋转射线撒点，点数固定，坐标每帧现算
        self._ray_s = (np.linspace(0.18, 1.0, 24) ** 1.15
                       * self.star_r * 3.4).astype(np.float32)
        self._ray_gain = ((1.0 - np.linspace(0.18, 1.0, 24)) ** 2.2 * 0.55).astype(np.float32)
        self._ray_col = np.broadcast_to(GOLD, (24, 3)).copy()

    # ------------------------------------------------------------------ 时间
    def update(self, dt: float) -> None:
        self.t += dt
        self.snow.step(dt, self.t)
        self.fw.step(dt, self.t)
        if self.auto:
            self.next_launch -= dt
            if self.next_launch <= 0.0:
                self.fw.launch()
                self.next_launch = float(self.rng.uniform(0.42, 1.45))

    def launch(self, x: float | None = None) -> None:
        """手动放一发烟花。"""
        self.fw.launch(x)

    def opening(self) -> None:
        """开场先连放两发，避免窗口打开时画面是空的。"""
        self.fw.launch(self.w * 0.32)
        self.fw.launch(self.w * 0.70)

    # ------------------------------------------------------------------ 渲染
    def render(self) -> np.ndarray:
        fb = self.fb
        np.copyto(fb, self.base)                      # 静态层
        self.tree.draw(fb, self.sprites["light"], self.t)
        self._draw_star_rays(fb)
        self.snow.draw(fb, self.sprites["snow"])
        self.fw.draw(fb, self.sprites, self.t)
        return self._tonemap(fb)

    def _draw_star_rays(self, fb) -> None:
        cx, cy = self.star_pos
        for i in range(4):
            a = self.t * 0.22 + i * math.pi / 4.0
            xs = (cx + np.cos(a) * self._ray_s).astype(np.float32)
            ys = (cy + np.sin(a) * self._ray_s).astype(np.float32)
            splat(fb, xs, ys, self._ray_col, self.sprites["light"],
                  self._ray_gain * (0.75 + 0.25 * math.sin(self.t * 1.7 + i)))

    def _tonemap(self, fb) -> np.ndarray:
        lut = self._lut
        idx = np.clip(fb * self._lut_scale, 0.0, len(lut) - 1.0).astype(np.uint16)
        return lut[idx]

    # ------------------------------------------------------------ 静态层构建
    def _build_lut(self):
        # 分辨率要够细：曲线 y=1-exp(-k·x) 在 x→0 处斜率无穷大，采样太稀的话
        # 夜空会被量化成一层层的色带，所以低端必须密。xmax 取 6 已经够用——
        # x>4 之后曲线基本贴在 255 上，再往上纯属浪费分辨率。
        n = 65535
        xmax = 6.0
        x = np.linspace(0.0, xmax, n + 1, dtype=np.float32)
        y = 1.0 - np.exp(-x * TONEMAP_K)     # Reinhard 型软过曝
        y = np.power(y, 1.0 / 2.2)           # 线性 → sRGB
        return np.rint(255.0 * y).astype(np.uint8), n / xmax

    def _build_base(self) -> np.ndarray:
        w, h = self.w, self.h
        base = np.zeros((h, w, 3), np.float32)

        # 1) 夜空渐变：顶部深蓝黑，越靠地平线越亮的冷蓝（雪地反光）
        #    两端都按「目标显示亮度」定，再反推线性光，夜色才不会发灰。
        v = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
        sky_top = _lin_rgb(0.028, 0.036, 0.070)
        sky_bot = _lin_rgb(0.070, 0.090, 0.158)
        base += sky_top + (sky_bot - sky_top) * v

        # 2) 树后面一团冷色辉光，把树从背景里托出来
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        gx, gy = self.tree.cx, self.tree.base_y - self.tree.height * 0.45
        d2 = ((xx - gx) / (w * 0.34)) ** 2 + ((yy - gy) / (h * 0.52)) ** 2
        glow = np.exp(-d2 * 1.6)
        base += glow[..., None] * _lin_rgb(0.13, 0.19, 0.30)

        # 3) 地平线雪地：底部一条柔和的冷白反光带
        band = np.exp(-((v[:, 0, 0] - 0.965) ** 2) / 0.00042)
        base += band[:, None, None] * _lin_rgb(0.16, 0.21, 0.32)

        # 4) 远景灯火：地平线附近几粒暖色小灯，制造纵深
        rng = _sub_rng(1234, 7)
        lx = rng.uniform(w * 0.04, w * 0.96, 16).astype(np.float32)
        ly = (h * 0.90 + rng.uniform(-h * 0.012, h * 0.012, 16)).astype(np.float32)
        lamp = np.stack([_lin_rgb(0.96, 0.62, 0.30)])
        for i in range(lx.size):
            splat(base, lx[i:i + 1], ly[i:i + 1], lamp,
                  self.sprites["warm"], float(rng.uniform(0.05, 0.15)))

        # 5) 树灯的整体光晕（静态），让树在灯暗下去时也有轮廓
        self.tree.draw_halo(base, self.sprites["big"], gain=0.035, keep=3)

        # 6) 树顶五角星实体：在星形轮廓内密集撒点
        base += self._render_star()

        # 7) 祝福文字（带金色辉光）
        base += self._render_text()
        return base

    def _render_star(self):
        w, h = self.w, self.h
        cx, cy = self.star_pos
        r_out = self.star_r
        poly = _star_polygon(cx, cy, r_out, r_out * 0.42)
        rng = _sub_rng(99, 5)

        n = 900
        px = rng.uniform(cx - r_out, cx + r_out, n).astype(np.float32)
        py = rng.uniform(cy - r_out, cy + r_out, n).astype(np.float32)
        keep = _point_in_polygon(px, py, poly)
        px, py = px[keep], py[keep]

        layer = np.zeros((h, w, 3), np.float32)
        gain = (0.35 + 0.40 * rng.random(px.size)).astype(np.float32)
        splat(layer, px, py, np.broadcast_to(GOLD, (px.size, 3)).copy(),
              self.sprites["light"], gain)
        # 整体外扩一圈柔光，星星才有"发亮"而不是"贴图"的感觉
        splat(layer, np.array([cx], np.float32), np.array([cy], np.float32),
              np.stack([GOLD]), self.sprites["warm"], 0.55)
        return layer

    def _render_text(self):
        from PIL import Image, ImageDraw
        w, h = self.w, self.h
        layer = np.zeros((h, w, 3), np.float32)
        size = max(16, int(h * 0.048))
        font = _load_font(size)

        lines = (("Merry Christmas", h * 0.924), ("圣 诞 快 乐", h * 0.975))
        for text, y in lines:
            mask_img = Image.new("L", (w, h), 0)
            draw = ImageDraw.Draw(mask_img)
            try:
                draw.text((w * 0.5, y), text, fill=255, font=font, anchor="mm")
            except ValueError:
                tw = draw.textlength(text, font=font)
                draw.text((w * 0.5 - tw / 2, y - size / 2), text, fill=255, font=font)
            mask = np.asarray(mask_img, np.float32) / 255.0
            if mask.max() <= 0.0:
                continue
            glow = _box_blur(mask, max(6, size // 3))
            layer += glow[..., None] * _lin_rgb(0.78, 0.60, 0.26)
            layer += mask[..., None] * _lin_rgb(1.00, 0.86, 0.56)
        return layer
