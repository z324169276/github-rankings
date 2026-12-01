"""圣诞场景的粒子内核：飘雪、彩灯圣诞树、烟花。

设计要点
--------
所有元素都用 numpy 数组保存状态，逐帧渲染时以「加色混合」把带光晕的点
叠加到 float32 帧缓冲上。加色混合让粒子重叠处自然变亮、出现过曝白心，
这正是抖音上那些 Python 圣诞树 / 烟花视频的观感来源。

坐标一律是「像素、y 轴向下」，物理量单位为 像素 / 秒。
"""
from __future__ import annotations

import math

import numpy as np

# --------------------------------------------------------------------------- #
# 线性光 ↔ 显示值
# --------------------------------------------------------------------------- #
# 帧缓冲里存的是「线性光」，屏幕亮度 ≈ 线性光过一遍 1/2.2 伽马（见 scene.py 的
# 色调映射）。所以把"看着好看"的 0~1 颜色直接当线性光用，饱和色会被伽马冲淡成
# 粉彩——红色会变成肉粉。这里的配色一律按「目标显示值」写，再用 lin_for() 反推
# 线性光，颜色才够艳。
TONEMAP_K = 1.25


def lin_for(display):
    """目标显示亮度 → 线性光，是 scene.py 色调映射曲线的逆运算。

    标量和 ndarray 都支持。
    """
    y = np.clip(np.asarray(display, np.float32), 0.0, 0.995) ** 2.2
    return -np.log1p(-y) / TONEMAP_K


def _rgb(r: float, g: float, b: float) -> np.ndarray:
    """按「目标显示值」定义颜色，内部存成线性光。"""
    return np.array((lin_for(r), lin_for(g), lin_for(b)), dtype=np.float32)


GOLD = _rgb(1.00, 0.80, 0.28)
RED = _rgb(0.96, 0.22, 0.18)
GREEN = _rgb(0.20, 0.88, 0.40)
BLUE = _rgb(0.32, 0.66, 1.00)
WARM = _rgb(1.00, 0.62, 0.22)
PINK = _rgb(1.00, 0.45, 0.70)
CYAN = _rgb(0.36, 0.95, 0.95)
WHITE = _rgb(1.00, 0.98, 0.94)

# 树上的彩灯：暖色在前，出现频率更高
LIGHT_COLORS = np.stack([GOLD, WARM, RED, GREEN, BLUE, PINK, CYAN, WHITE])
SNOW_COLOR = _rgb(0.86, 0.92, 1.00)
_SNOW_NORM = float(SNOW_COLOR.max())         # 雪花强度归一，让 gain 等价于显示亮度

# 烟花调色板：偏荧光的颜色在纯黑夜空上最好看
FIREWORK_COLORS = np.stack([
    GOLD, RED, GREEN, BLUE, WARM, PINK, CYAN,
    _rgb(0.72, 0.55, 1.00),   # 紫
    _rgb(1.00, 0.92, 0.55),   # 浅金
])


# --------------------------------------------------------------------------- #
# 光点核与叠加
# --------------------------------------------------------------------------- #
def glow_sprite(radius: int, hardness: float = 0.62, halo: float = 3.0) -> np.ndarray:
    """生成 (2r+1, 2r+1) 的径向光点核：实心内核 + 指数衰减光晕。

    hardness 越大内核越硬（越小越"毛"），halo 越大光晕收敛越快。
    """
    y, x = np.mgrid[-radius:radius + 1, -radius:radius + 1].astype(np.float32)
    d = np.sqrt(x * x + y * y) / max(radius, 1)
    core = np.clip((1.0 - d) / hardness, 0.0, 1.0)
    falloff = np.exp(-(d * d) * halo) * 0.5
    return np.maximum(core, falloff).astype(np.float32)


def splat(fb: np.ndarray, xs, ys, colors, sprite: np.ndarray, gain=1.0) -> None:
    """把 N 个点按加色混合叠进帧缓冲（原地修改）。

    fb     float32 帧缓冲，形状 (H, W, 3)
    xs/ys  (N,) 像素位置
    colors (N, 3) 颜色
    sprite glow_sprite() 的光点核
    gain   标量或 (N,) 的逐点强度
    """
    n = int(xs.shape[0])
    if n == 0:
        return
    h, w = fb.shape[:2]
    r = sprite.shape[0] // 2
    xi = np.rint(xs).astype(np.int64)
    yi = np.rint(ys).astype(np.int64)

    if np.isscalar(gain):
        col = colors * np.float32(gain)
    else:
        g = np.asarray(gain, dtype=np.float32)
        col = colors * g[:, None] if g.ndim else colors * g

    for dy in range(-r, r + 1):
        yy = yi + dy
        ok_row = (yy >= 0) & (yy < h)
        if not ok_row.any():
            continue
        for dx in range(-r, r + 1):
            wgt = float(sprite[dy + r, dx + r])
            if wgt <= 0.0:
                continue
            xx = xi + dx
            m = ok_row & (xx >= 0) & (xx < w)
            if not m.any():
                continue
            np.add.at(fb, (yy[m], xx[m]), col[m] * wgt)


# --------------------------------------------------------------------------- #
# 飘雪
# --------------------------------------------------------------------------- #
class Snow:
    """飘雪：匀速下落 + 横向正弦摆动，落到画面外再从顶部重新出现。"""

    def __init__(self, width: int, height: int, count: int = 380, rng=None):
        rng = rng or np.random.default_rng()
        self.rng = rng
        self.w, self.h = float(width), float(height)
        self.x = rng.random(count) * width
        self.y = rng.random(count) * height
        self.vy = 16.0 + 46.0 * rng.random(count)          # 下落速度
        self.amp = 6.0 + 26.0 * rng.random(count)          # 摆动幅度
        self.freq = 0.35 + 1.15 * rng.random(count)        # 摆动频率
        self.phase = rng.random(count) * 6.283185
        # 远景雪花暗、近景雪花亮（按显示亮度给，再反推线性强度），制造纵深
        self.gain = (lin_for(0.24 + 0.70 * rng.random(count)) / _SNOW_NORM).astype(np.float32)

    def step(self, dt: float, t: float) -> None:
        self.y += self.vy * dt
        self.x += np.sin(t * self.freq + self.phase) * self.amp * dt
        reset = self.y > self.h + 6.0
        k = int(reset.sum())
        if k:
            self.y[reset] = -6.0
            self.x[reset] = self.rng.random(k) * self.w
        np.clip(self.x, -10.0, self.w + 10.0, out=self.x)

    def draw(self, fb, sprite) -> None:
        splat(fb, self.x, self.y, np.broadcast_to(SNOW_COLOR, (self.x.size, 3)),
              sprite, self.gain)


# --------------------------------------------------------------------------- #
# 彩灯圣诞树
# --------------------------------------------------------------------------- #
class ChristmasTree:
    """由彩灯粒子搭成的圆锥圣诞树。

    灯点沿圆锥面螺旋分布。位置不是一次算死的：每帧按时间重算，灯串整体绕中轴
    旋转，叠加竖向行波、整树轻摆和逐灯微抖——所以树是「活的」，灯在绕树跑，
    转到背面时自动变暗（深度遮挡），而不是只有明暗呼吸。
    """

    def __init__(self, cx: float, base_y: float, height: float, half_width: float,
                 rng=None, turns: float = 22.0, count: int = 1700):
        rng = rng or np.random.default_rng()
        n = int(count)
        t = rng.random(n) ** 0.8                       # 0 底部 → 1 顶部，底部更密
        self.t_param = t.astype(np.float32)
        self.theta0 = (t * turns + rng.normal(0.0, 0.38, n)).astype(np.float32)
        self.rad0 = ((1.0 - t) * half_width
                     * (0.60 + 0.44 * rng.random(n))).astype(np.float32)

        # 暖色占比更高，更像一串串小彩灯
        weights = np.array([5, 5, 3, 3, 2, 2, 1, 1], dtype=np.float64)
        weights /= weights.sum()
        self.color = LIGHT_COLORS[rng.choice(len(LIGHT_COLORS), n, p=weights)]

        self.phase = (rng.random(n) * 6.283185).astype(np.float32)
        self.speed = (0.7 + 1.9 * rng.random(n)).astype(np.float32)
        self.cx = float(cx)
        self.base_y = float(base_y)
        self.height = float(height)
        self.half_width = float(half_width)

        # 空间动画：灯串绕中轴旋转 + 沿树高流动的竖波 + 整树轻摆 + 逐灯微抖
        self.spin = 0.80                                # 灯串旋转角速度（弧度/秒）
        self.wave_amp = self.height * 0.014             # 竖向行波幅度
        self.sway_amp = self.half_width * 0.045         # 整树左右摆幅
        self.sway_freq = 0.85

    def positions(self, t: float):
        """按当前时间算出每个灯的位置与深度（1 正面 / 0 背面）。"""
        theta = self.theta0 + t * self.spin
        rad = self.rad0 * (1.0 + 0.035 * math.sin(t * 1.3))     # 整体呼吸
        wave = self.wave_amp * np.sin(self.t_param * 9.0 - t * 2.2)
        wig = self.half_width * 0.02 * np.sin(t * 1.6 + self.phase)
        sway = self.sway_amp * math.sin(t * self.sway_freq)
        x = (self.cx + sway + rad * np.sin(theta) + wig).astype(np.float32)
        y = (self.base_y - self.t_param * self.height - wave).astype(np.float32)
        depth = (0.40 + 0.60 * (0.5 + 0.5 * np.cos(theta))).astype(np.float32)
        return x, y, depth

    def twinkle(self, t: float) -> np.ndarray:
        """每个灯的明暗呼吸系数（不含深度遮挡）。"""
        w = 0.5 + 0.5 * np.sin(t * self.speed + self.phase)
        return (0.30 + 0.85 * w).astype(np.float32)

    def draw(self, fb, sprite, t: float) -> None:
        x, y, depth = self.positions(t)
        splat(fb, x, y, self.color, sprite, self.twinkle(t) * depth)

    def draw_halo(self, fb, sprite, gain: float = 0.10, keep: int = 3) -> None:
        """把某一瞬间的树光晕烘进静态层，让树在灯暗下去时也有轮廓。"""
        x, y, depth = self.positions(0.0)
        sl = slice(None, None, keep)
        splat(fb, x[sl], y[sl], self.color[sl], sprite, gain * depth[sl])


# --------------------------------------------------------------------------- #
# 烟花
# --------------------------------------------------------------------------- #
class Fireworks:
    """烟花：一发火箭升空 → 顶点炸成数百个带拖尾的粒子。

    粒子有重力、空气阻力、荧光余辉，部分粒子还会高频闪烁（抖钻效果）。
    爆炸瞬间额外抛一圈高亮白心，模拟视频里那种过曝的爆点。
    """

    CAP = 9000

    def __init__(self, width: int, height: int, rng=None):
        self.rng = rng or np.random.default_rng()
        self.w, self.h = float(width), float(height)
        c = self.CAP
        self.x = np.zeros(c, np.float32)
        self.y = np.zeros(c, np.float32)
        self.vx = np.zeros(c, np.float32)
        self.vy = np.zeros(c, np.float32)
        self.life = np.zeros(c, np.float32)
        self.span = np.ones(c, np.float32)
        self.glow = np.ones(c, np.float32)
        self.flick = np.zeros(c, np.float32)
        self.col = np.zeros((c, 3), np.float32)
        self.n = 0
        self._seg = slice(0, 0)

        self.rockets: list[dict] = []
        # 爆炸闪光：少量短期存活的超大光点
        self.flash_x = np.zeros(64, np.float32)
        self.flash_y = np.zeros(64, np.float32)
        self.flash_life = np.zeros(64, np.float32)
        self.flash_span = np.ones(64, np.float32)
        self.flash_col = np.zeros((64, 3), np.float32)
        self.fn = 0
        self.launched = 0

    # ---------------------------------------------------------------- 对外
    def launch(self, x: float | None = None, apex: float | None = None) -> None:
        """发一枚火箭。x 为水平位置，apex 为期望的爆炸高度。"""
        rng = self.rng
        x = self.w * (0.10 + 0.80 * rng.random()) if x is None else float(x)
        apex = self.h * (0.06 + 0.26 * rng.random()) if apex is None else float(apex)
        g = 190.0
        # 由 消失速度² = 2·g·h 反推初速度，保证刚好在 apex 处停住
        vy0 = -np.sqrt(2.0 * g * max(self.h + 6.0 - apex, 40.0))
        color = FIREWORK_COLORS[rng.integers(0, len(FIREWORK_COLORS))]
        self.rockets.append({
            "x": x, "y": self.h + 6.0, "vx": rng.normal(0.0, 9.0),
            "vy": float(vy0), "fuse": (-vy0) / g, "color": color,
        })
        self.launched += 1

    def step(self, dt: float, t: float) -> None:
        self._step_rockets(dt)
        n = self.n
        if n:
            seg = slice(0, n)
            drag = float(np.exp(-1.7 * dt))     # 空气阻力
            self.vx[seg] *= drag
            self.vy[seg] = self.vy[seg] * drag + 195.0 * dt
            self.x[seg] += self.vx[seg] * dt
            self.y[seg] += self.vy[seg] * dt
            self.life[seg] -= dt

            alive = self.life[:n] > 0.0
            k = int(alive.sum())
            if k != n:
                idx = np.flatnonzero(alive)
                for arr in (self.x, self.y, self.vx, self.vy, self.life,
                            self.span, self.glow, self.flick):
                    arr[:k] = arr[:n][idx]
                self.col[:k] = self.col[:n][idx]
                self.n = k

        if self.fn:
            self.flash_life[:self.fn] -= dt
            alive = self.flash_life[:self.fn] > 0.0
            k = int(alive.sum())
            if k != self.fn:
                idx = np.flatnonzero(alive)
                self.flash_x[:k] = self.flash_x[:self.fn][idx]
                self.flash_y[:k] = self.flash_y[:self.fn][idx]
                self.flash_life[:k] = self.flash_life[:self.fn][idx]
                self.flash_span[:k] = self.flash_span[:self.fn][idx]
                self.flash_col[:k] = self.flash_col[:self.fn][idx]
                self.fn = k

    def draw(self, fb, sprites: dict, t: float) -> None:
        n = self.n
        if n:
            f = np.clip(self.life[:n] / self.span[:n], 0.0, 1.0)
            gain = np.power(f, 1.7).astype(np.float32) * self.glow[:n]
            fl = self.flick[:n]
            if fl.any():
                m = fl > 0.0
                gain[m] *= 0.35 + 0.65 * (0.5 + 0.5 * np.sin(t * 26.0 + fl[m]))
            splat(fb, self.x[:n], self.y[:n], self.col[:n], sprites["spark"], gain)

        for r in self.rockets:      # 火箭本体：亮白点 + 大光晕
            splat(fb, np.array([r["x"]], np.float32), np.array([r["y"]], np.float32),
                  np.stack([WHITE]), sprites["light"], 1.6)
            splat(fb, np.array([r["x"]], np.float32), np.array([r["y"]], np.float32),
                  np.stack([r["color"]]), sprites["big"], 0.5)

        if self.fn:
            f = np.clip(self.flash_life[:self.fn] / self.flash_span[:self.fn], 0.0, 1.0)
            splat(fb, self.flash_x[:self.fn], self.flash_y[:self.fn],
                  self.flash_col[:self.fn], sprites["big"], np.power(f, 2.0) * 1.1)

    # ---------------------------------------------------------------- 内部
    def _step_rockets(self, dt: float) -> None:
        rng = self.rng
        alive = []
        for r in self.rockets:
            r["vy"] += 190.0 * dt
            r["y"] += r["vy"] * dt
            r["x"] += r["vx"] * dt
            r["fuse"] -= dt
            # 拖尾火星
            if rng.random() < 0.85:
                self._emit(r["x"] + rng.normal(0.0, 1.8), r["y"] + rng.normal(0.0, 2.6),
                           rng.normal(0.0, 18.0), rng.normal(14.0, 20.0),
                           r["color"], life=0.34, glow=0.55)
            if r["fuse"] <= 0.0 or r["vy"] >= -22.0:
                self._burst(r["x"], r["y"], r["color"])
            else:
                alive.append(r)
        self.rockets = alive

    def _emit(self, x, y, vx, vy, color, life: float, glow: float, flick: float = 0.0) -> None:
        if self.n >= self.CAP:
            return
        i = self.n
        self.x[i] = x
        self.y[i] = y
        self.vx[i] = vx
        self.vy[i] = vy
        self.life[i] = life
        self.span[i] = life
        self.glow[i] = glow
        self.flick[i] = flick
        self.col[i] = color
        self.n = i + 1

    def _burst(self, x: float, y: float, color: np.ndarray) -> None:
        rng = self.rng
        roll = rng.random()

        if roll < 0.30:                                  # 环形：速度一致，边界锐利
            n = int(rng.integers(160, 240))
            ang = np.linspace(0.0, 6.283185, n, endpoint=False) + rng.random() * 6.283185
            sp = np.abs(rng.normal(195.0, 8.0, n))
            tint = color
        elif roll < 0.58:                                # 双色球
            n = int(rng.integers(240, 340))
            ang = rng.random(n) * 6.283185
            sp = 215.0 * np.sqrt(rng.random(n))
            tint = None
        else:                                            # 普通球形
            n = int(rng.integers(240, 350))
            ang = rng.random(n) * 6.283185
            sp = 220.0 * np.sqrt(rng.random(n))
            tint = color

        if self.n + n > self.CAP:
            n = self.CAP - self.n
            if n <= 0:
                return
            ang, sp = ang[:n], sp[:n]

        sl = slice(self.n, self.n + n)
        self.x[sl] = x + np.cos(ang) * sp * 0.012
        self.y[sl] = y + np.sin(ang) * sp * 0.012
        self.vx[sl] = np.cos(ang) * sp
        self.vy[sl] = np.sin(ang) * sp
        life = 1.5 + 1.4 * rng.random(n)
        self.life[sl] = life
        self.span[sl] = life
        self.glow[sl] = 1.0
        # 35% 的粒子高频闪烁，形成抖钻般的碎光
        self.flick[sl] = np.where(rng.random(n) < 0.35, rng.random(n) * 6.283185, 0.0)

        if tint is None:
            other = FIREWORK_COLORS[rng.integers(0, len(FIREWORK_COLORS))]
            cols = np.broadcast_to(color, (n, 3)).copy()
            cols[n // 2:] = other
            self.col[sl] = cols
        else:
            self.col[sl] = np.broadcast_to(tint, (n, 3))

        self.n += n
        self._flash(x, y, color)

    def _flash(self, x: float, y: float, color: np.ndarray) -> None:
        if self.fn >= self.flash_x.size:
            return
        i = self.fn
        self.flash_x[i] = x
        self.flash_y[i] = y
        self.flash_life[i] = 0.30
        self.flash_span[i] = 0.30
        self.flash_col[i] = color
        self.fn = i + 1
