"""经典 turtle 圣诞树：零第三方依赖，装了 Python 就能跑。

和 numpy 粒子版的区别：这里是「画笔 + 坐标系」的路线，适合上课讲循环、
函数与坐标变换；粒子版适合讲数组运算与图像合成。两条路线都在这个项目里。

运行：python main.py turtle
"""
from __future__ import annotations

import math
import random
import time
import turtle

BG = "#050a18"
TRUNK = "#5a3a1c"
LAYERS = ("#0c5c2e", "#0e6b36", "#118040", "#149a4c")
LIGHTS = ("#ffd24a", "#ff4b3e", "#ffe9a8", "#4fd1ff", "#ff8ad8", "#8cff9e", "#ffffff")

TREE_LAYERS = 4
HALF_W = 118.0
LAYER_H = 112.0
LAYER_STEP = 68.0
BASE_Y = -168.0


def _filled_triangle(t, cx, y_bottom, half_w, h, color):
    t.color(color)
    t.penup()
    t.goto(cx - half_w, y_bottom)
    t.begin_fill()
    t.pendown()
    t.goto(cx + half_w, y_bottom)
    t.goto(cx, y_bottom + h)
    t.goto(cx - half_w, y_bottom)
    t.end_fill()


def _filled_star(t, cx, cy, r_out, color):
    t.color(color)
    t.penup()
    t.goto(cx, cy + r_out)
    t.begin_fill()
    t.pendown()
    for i in range(10):
        r = r_out if i % 2 == 0 else r_out * 0.42
        # turtle 的朝向：从正上方开始每 36° 一个顶点
        t.setheading(90 - i * 36)
        t.forward(r)
        t.setheading(90 - (i + 1) * 36)
        t.goto(cx, cy)
    t.end_fill()


def _build_tree(t):
    """从下往上叠 4 层三角，做成有层次的树冠。"""
    for i in range(TREE_LAYERS):
        _filled_triangle(t, 0.0, BASE_Y + i * LAYER_STEP,
                         HALF_W - i * 21.0, LAYER_H, LAYERS[i])


def _build_trunk(t):
    t.color(TRUNK)
    t.penup()
    t.goto(-17, BASE_Y - 46)
    t.begin_fill()
    t.pendown()
    for pt in ((17, BASE_Y - 46), (17, BASE_Y + 6), (-17, BASE_Y + 6), (-17, BASE_Y - 46)):
        t.goto(pt)
    t.end_fill()


def _inside_tree(x, y):
    """判断点是否落在树冠轮廓内（用于撒彩灯）。"""
    if y < BASE_Y or y > BASE_Y + (TREE_LAYERS - 1) * LAYER_STEP + LAYER_H:
        return False
    for i in range(TREE_LAYERS):
        y0 = BASE_Y + i * LAYER_STEP
        if y0 <= y <= y0 + LAYER_H:
            half = (HALF_W - i * 21.0) * (1.0 - (y - y0) / LAYER_H)
            return abs(x) <= half
    return False


def _make_lights(n=170, rng=random):
    """在树冠内随机撒彩灯，返回 [(x, y, 半径, 颜色)]。"""
    lights = []
    while len(lights) < n:
        x = rng.uniform(-HALF_W, HALF_W)
        y = rng.uniform(BASE_Y, BASE_Y + (TREE_LAYERS - 1) * LAYER_STEP + LAYER_H * 0.9)
        if _inside_tree(x, y):
            lights.append((x, y, rng.uniform(2.0, 4.6), rng.choice(LIGHTS)))
    return lights


def _draw_lights(t, lights, glow_scale=1.0):
    """清空后重画全部彩灯；glow_scale 用来整体调亮 / 调暗。"""
    t.clear()
    for x, y, r, color in lights:
        t.penup()
        t.goto(x, y - r)
        t.color(color)
        t.begin_fill()
        t.pendown()
        t.circle(r * glow_scale)
        t.end_fill()


class SnowFall:
    """飘雪：每帧把雪花往下挪一点，出界后从顶部重新出现。"""

    def __init__(self, screen, half_w, half_h, count=160):
        self.screen = screen
        self.half_w, self.half_h = half_w, half_h
        self.t = turtle.Turtle(visible=False)
        self.t.speed(0)
        self.t.penup()
        self.t.color("#dce8ff")
        self.flakes = [
            [random.uniform(-half_w, half_w), random.uniform(-half_h, half_h),
             random.uniform(0.8, 2.0), random.uniform(1.4, 4.2), random.random() * 6.28]
            for _ in range(count)
        ]

    def step(self, dt):
        self.t.clear()
        for f in self.flakes:
            f[1] -= f[3] * dt * 22.0
            f[0] += 0.28 * dt * 22.0 * math.sin(f[4])
            if f[1] < -self.half_h:
                f[1] = self.half_h
                f[0] = random.uniform(-self.half_w, self.half_w)
            self.t.goto(f[0], f[1])
            self.t.dot(f[2] * 2.0)


def run(width: int = 1000, height: int = 700, seed=None) -> None:
    if seed is not None:
        random.seed(seed)

    screen = turtle.Screen()
    screen.title("圣诞快乐 · Merry Christmas")
    screen.setup(width=width, height=height)
    screen.bgcolor(BG)
    screen.tracer(0)
    half_w, half_h = width / 2 - 20, height / 2 - 20

    tree = turtle.Turtle(visible=False)
    tree.speed(0)
    _build_trunk(tree)
    _build_tree(tree)

    star = turtle.Turtle(visible=False)
    star.speed(0)
    _filled_star(star, 0.0, BASE_Y + (TREE_LAYERS - 1) * LAYER_STEP + LAYER_H + 26,
                 34.0, "#ffd24a")

    text = turtle.Turtle(visible=False)
    text.speed(0)
    text.penup()
    text.goto(0, BASE_Y - 86)
    text.color("#ffe9a8")
    text.write("Merry Christmas", align="center",
               font=("Arial", 26, "bold"))
    text.goto(0, BASE_Y - 122)
    text.write("圣 诞 快 乐", align="center",
               font=("Microsoft YaHei", 20, "bold"))

    lights = _make_lights()
    lights_t = turtle.Turtle(visible=False)
    lights_t.speed(0)
    snow = SnowFall(screen, half_w, half_h)

    bright = 1.0          # 彩灯整体亮度，在 0.72 ~ 1.15 之间来回呼吸
    step_dir = -1.0
    last = time.perf_counter()

    def frame():
        nonlocal last, bright, step_dir
        now = time.perf_counter()
        dt = min(now - last, 0.05)
        last = now

        bright += step_dir * dt * 0.9
        if bright < 0.72:
            bright, step_dir = 0.72, 1.0
        elif bright > 1.15:
            bright, step_dir = 1.15, -1.0

        _draw_lights(lights_t, lights, bright)
        snow.step(dt)
        screen.update()
        screen.ontimer(frame, 16)

    screen.ontimer(frame, 16)
    screen.mainloop()
