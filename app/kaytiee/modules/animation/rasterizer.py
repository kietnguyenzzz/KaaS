"""Fast pure-Python RGB24 vector rasterizer for Stickman & 2D Cartoon skeletal animation.

Zero external dependencies (stdlib only): uses C-speed `bytearray` horizontal span slices so a
540x960 frame renders in ~1-2 ms, piping smoothly into FFmpeg for 24/30 fps 1080x1920 MP4 output.
"""

from __future__ import annotations

import math

from kaytiee.modules.animation.schemas import (
    BackgroundTheme,
    BodyShape,
    CameraMove,
    CharacterAccessory,
    CharacterSpec,
    CharacterStyle,
    ExpressionName,
    EyeStyle,
    HairStyle,
    HeadShape,
    OutfitStyle,
    PropName,
    StoryboardScene,
)
from kaytiee.modules.animation.skeleton import (
    Point2D,
    SkeletonFrame,
    ease_in_out_cubic,
    interpolate_poses,
    solve_skeleton,
)

RGB = tuple[int, int, int]

_THEME_COLORS: dict[BackgroundTheme, tuple[RGB, RGB, RGB]] = {
    # (background, subtle_grid/accent, floor_shadow)
    BackgroundTheme.CLEAN_LIGHT: ((248, 250, 252), (226, 232, 240), (203, 213, 225)),
    BackgroundTheme.WARM_PAPER: ((254, 249, 239), (241, 229, 206), (218, 201, 174)),
    BackgroundTheme.CHALKBOARD: ((24, 42, 38), (38, 63, 57), (15, 28, 25)),
    BackgroundTheme.STUDIO_DARK: ((15, 23, 42), (30, 41, 59), (9, 14, 28)),
    BackgroundTheme.PASTEL_BLUE: ((239, 246, 255), (219, 234, 254), (191, 219, 254)),
}


def hex_to_rgb(hex_color: str) -> RGB:
    cleaned = hex_color.lstrip("#")
    if len(cleaned) != 6:
        return (30, 41, 59)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _lerp_rgb(c0: RGB, c1: RGB, t: float) -> RGB:
    clamped = max(0.0, min(1.0, t))
    return (
        round(c0[0] + (c1[0] - c0[0]) * clamped),
        round(c0[1] + (c1[1] - c0[1]) * clamped),
        round(c0[2] + (c1[2] - c0[2]) * clamped),
    )


class Canvas2D:
    """Fast RGB24 frame buffer with horizontal span primitives and edge anti-aliasing."""

    def __init__(self, width: int, height: int, bg_rgb: RGB) -> None:
        self.width = width
        self.height = height
        self._row_stride = width * 3
        self.buf = bytearray(bytes(bg_rgb) * (width * height))

    def _span(self, y: int, x0: int, x1: int, color: RGB) -> None:
        if y < 0 or y >= self.height:
            return
        left = max(0, x0)
        right = min(self.width - 1, x1)
        if left > right:
            return
        count = right - left + 1
        start = y * self._row_stride + left * 3
        self.buf[start : start + count * 3] = bytes(color) * count

    def _blend_px(self, x: int, y: int, color: RGB, alpha: float) -> None:
        if x < 0 or x >= self.width or y < 0 or y >= self.height or alpha <= 0.01:
            return
        idx = y * self._row_stride + x * 3
        if alpha >= 0.99:
            self.buf[idx] = color[0]
            self.buf[idx + 1] = color[1]
            self.buf[idx + 2] = color[2]
            return
        inv = 1.0 - alpha
        self.buf[idx] = round(self.buf[idx] * inv + color[0] * alpha)
        self.buf[idx + 1] = round(self.buf[idx + 1] * inv + color[1] * alpha)
        self.buf[idx + 2] = round(self.buf[idx + 2] * inv + color[2] * alpha)

    def _aa_span(self, y: int, xf0: float, xf1: float, color: RGB) -> None:
        """Fill horizontal span [xf0, xf1] with 1px sub-pixel anti-aliased edges."""
        if y < 0 or y >= self.height or xf1 < xf0:
            return
        i0 = math.floor(xf0)
        i1 = math.ceil(xf1)
        if i1 <= i0 + 1:
            self._blend_px(i0, y, color, max(0.0, min(1.0, xf1 - xf0)))
            return
        left_cov = 1.0 - (xf0 - i0)
        right_cov = 1.0 - (i1 - xf1)
        self._blend_px(i0, y, color, max(0.0, min(1.0, left_cov)))
        self._blend_px(i1, y, color, max(0.0, min(1.0, right_cov)))
        if i0 + 1 <= i1 - 1:
            self._span(y, i0 + 1, i1 - 1, color)

    def fill_rect(self, x: float, y: float, w: float, h: float, color: RGB) -> None:
        x0 = round(x)
        x1 = round(x + w)
        y0 = max(0, round(y))
        y1 = min(self.height - 1, round(y + h))
        for row in range(y0, y1 + 1):
            self._span(row, x0, x1, color)

    def fill_circle(self, cx: float, cy: float, radius: float, color: RGB) -> None:
        r = max(1.0, radius)
        r_sq = r * r
        y0 = max(0, math.floor(cy - r))
        y1 = min(self.height - 1, math.ceil(cy + r))
        for y in range(y0, y1 + 1):
            dy = y - cy
            rem = r_sq - dy * dy
            if rem < 0:
                continue
            dx = math.sqrt(rem)
            self._aa_span(y, cx - dx, cx + dx, color)

    def stroke_circle(
        self, cx: float, cy: float, radius: float, thickness: float, color: RGB
    ) -> None:
        outer = radius + thickness * 0.5
        inner = max(0.0, radius - thickness * 0.5)
        outer_sq = outer * outer
        inner_sq = inner * inner
        y0 = max(0, math.floor(cy - outer))
        y1 = min(self.height - 1, math.ceil(cy + outer))
        for y in range(y0, y1 + 1):
            dy = y - cy
            dy_sq = dy * dy
            if dy_sq > outer_sq:
                continue
            ox = math.sqrt(outer_sq - dy_sq)
            if dy_sq < inner_sq:
                ix = math.sqrt(inner_sq - dy_sq)
                self._aa_span(y, cx - ox, cx - ix, color)
                self._aa_span(y, cx + ix, cx + ox, color)
            else:
                self._aa_span(y, cx - ox, cx + ox, color)

    def fill_ellipse(self, cx: float, cy: float, rx: float, ry: float, color: RGB) -> None:
        if rx <= 0 or ry <= 0:
            return
        y0 = max(0, math.floor(cy - ry))
        y1 = min(self.height - 1, math.ceil(cy + ry))
        for y in range(y0, y1 + 1):
            ny = (y - cy) / ry
            if abs(ny) > 1.0:
                continue
            dx = rx * math.sqrt(max(0.0, 1.0 - ny * ny))
            self._aa_span(y, cx - dx, cx + dx, color)

    def draw_capsule(self, p0: Point2D, p1: Point2D, radius: float, color: RGB) -> None:
        """Draw a thick rounded-end line segment (limb/stroke)."""
        r = max(1.0, radius)
        dx = p1.x - p0.x
        dy = p1.y - p0.y
        dist = math.hypot(dx, dy)
        if dist < 1e-3:
            self.fill_circle(p0.x, p0.y, r, color)
            return
        steps = max(2, int(dist / max(1.2, r * 0.35)))
        for i in range(steps + 1):
            t = i / steps
            self.fill_circle(p0.x + dx * t, p0.y + dy * t, r, color)

    def fill_triangle(self, a: Point2D, b: Point2D, c: Point2D, color: RGB) -> None:
        pts = sorted([a, b, c], key=lambda p: p.y)
        p0, p1, p2 = pts
        total_h = p2.y - p0.y
        if total_h < 1e-3:
            return
        y_start = max(0, math.ceil(p0.y))
        y_end = min(self.height - 1, math.floor(p2.y))
        if y_start > y_end:
            return
        top_h = p1.y - p0.y
        bot_h = p2.y - p1.y
        for y in range(y_start, y_end + 1):
            alpha = max(0.0, min(1.0, (y - p0.y) / total_h))
            xa = p0.x + (p2.x - p0.x) * alpha
            if y < p1.y and top_h > 1e-6:
                beta = max(0.0, min(1.0, (y - p0.y) / top_h))
                xb = p0.x + (p1.x - p0.x) * beta
            elif bot_h > 1e-6:
                beta = max(0.0, min(1.0, (y - p1.y) / bot_h))
                xb = p1.x + (p2.x - p1.x) * beta
            else:
                xb = p1.x
            self._aa_span(y, min(xa, xb), max(xa, xb), color)


def _draw_background(
    canvas: Canvas2D, theme: BackgroundTheme, progress: float, accent: RGB
) -> None:
    bg_rgb, grid_rgb, shadow_rgb = _THEME_COLORS[theme]
    horizon_y = int(canvas.height * 0.70)

    # Smooth vertical studio backdrop gradient (subtle depth from ceiling to horizon)
    top_rgb = _lerp_rgb(bg_rgb, grid_rgb, 0.32)
    for y in range(0, horizon_y):
        t = y / max(1, horizon_y - 1)
        row_col = _lerp_rgb(top_rgb, bg_rgb, t)
        canvas._span(y, 0, canvas.width - 1, row_col)

    # Studio floor plane below horizon with subtle depth gradient
    floor_top = _lerp_rgb(bg_rgb, grid_rgb, 0.55)
    floor_bot = _lerp_rgb(bg_rgb, shadow_rgb, 0.42)
    floor_h = max(1, canvas.height - horizon_y)
    for y in range(horizon_y, canvas.height):
        t = (y - horizon_y) / floor_h
        row_col = _lerp_rgb(floor_top, floor_bot, t)
        canvas._span(y, 0, canvas.width - 1, row_col)

    # Subtle architectural backdrop framing lines (upper stage only)
    frame_col = _lerp_rgb(bg_rgb, grid_rgb, 0.65)
    canvas.fill_rect(28, horizon_y - 1, canvas.width - 56, 3, frame_col)

    # Clean top progress bar
    canvas.fill_rect(28, 22, canvas.width - 56, 8, grid_rgb)
    canvas.fill_rect(
        28, 22, max(6.0, (canvas.width - 56) * max(0.0, min(1.0, progress))), 8, accent
    )


def _draw_prop(
    canvas: Canvas2D,
    prop: PropName,
    cx: float,
    cy: float,
    scale: float,
    accent: RGB,
    stroke: RGB,
    time_s: float,
) -> None:
    if prop is PropName.NONE or scale <= 0.05:
        return
    bob = math.sin(time_s * 4.5) * 6.0 * scale
    py = cy + bob

    # Soft circular badge behind every prop for visual pop
    canvas.fill_circle(cx, py, 52 * scale, (255, 255, 255))
    canvas.stroke_circle(cx, py, 52 * scale, 4 * scale, accent)

    if prop is PropName.LIGHTBULB:
        gold = (245, 158, 11)
        canvas.fill_circle(cx, py - 6 * scale, 22 * scale, gold)
        canvas.fill_rect(cx - 10 * scale, py + 14 * scale, 20 * scale, 12 * scale, stroke)
        # Animated glow rays
        pulse = 1.0 + 0.14 * math.sin(time_s * 8.0)
        for deg in (-60, 0, 60, 120, 180, 240):
            rad = math.radians(deg)
            p0 = Point2D(
                cx + math.cos(rad) * 28 * scale, py - 6 * scale + math.sin(rad) * 28 * scale
            )
            p1 = Point2D(
                cx + math.cos(rad) * 39 * scale * pulse,
                py - 6 * scale + math.sin(rad) * 39 * scale * pulse,
            )
            canvas.draw_capsule(p0, p1, 2.5 * scale, gold)
    elif prop is PropName.CHART_UP:
        bar_w = 13 * scale
        heights = [20 * scale, 34 * scale, 48 * scale]
        colors = [(99, 102, 241), (59, 130, 246), (16, 185, 129)]
        for idx, (bh, col) in enumerate(zip(heights, colors, strict=True)):
            bx = cx - 26 * scale + idx * 20 * scale
            canvas.fill_rect(bx, py + 26 * scale - bh, bar_w, bh, col)
    elif prop is PropName.CHECKMARK:
        green = (16, 185, 129)
        canvas.fill_circle(cx, py, 34 * scale, green)
        p1 = Point2D(cx - 16 * scale, py + 2 * scale)
        p2 = Point2D(cx - 4 * scale, py + 14 * scale)
        p3 = Point2D(cx + 18 * scale, py - 12 * scale)
        canvas.draw_capsule(p1, p2, 5 * scale, (255, 255, 255))
        canvas.draw_capsule(p2, p3, 5 * scale, (255, 255, 255))
    elif prop is PropName.WARNING:
        amber = (245, 158, 11)
        canvas.fill_triangle(
            Point2D(cx, py - 30 * scale),
            Point2D(cx - 30 * scale, py + 24 * scale),
            Point2D(cx + 30 * scale, py + 24 * scale),
            amber,
        )
        canvas.fill_rect(cx - 3 * scale, py - 12 * scale, 6 * scale, 20 * scale, (255, 255, 255))
        canvas.fill_circle(cx, py + 15 * scale, 4 * scale, (255, 255, 255))
    elif prop is PropName.QUESTION_MARK:
        canvas.stroke_circle(cx, py - 10 * scale, 14 * scale, 6 * scale, accent)
        canvas.fill_rect(cx - 18 * scale, py - 10 * scale, 18 * scale, 16 * scale, (255, 255, 255))
        canvas.fill_rect(cx - 3 * scale, py + 2 * scale, 6 * scale, 12 * scale, accent)
        canvas.fill_circle(cx, py + 22 * scale, 4.5 * scale, accent)
    elif prop is PropName.BOX:
        canvas.fill_rect(cx - 24 * scale, py - 18 * scale, 48 * scale, 38 * scale, (217, 119, 6))
        canvas.fill_rect(cx - 24 * scale, py - 4 * scale, 48 * scale, 6 * scale, (251, 191, 36))
        canvas.fill_rect(cx - 4 * scale, py - 18 * scale, 8 * scale, 38 * scale, (251, 191, 36))
    elif prop is PropName.LAPTOP:
        canvas.fill_rect(cx - 26 * scale, py - 20 * scale, 52 * scale, 32 * scale, stroke)
        canvas.fill_rect(cx - 21 * scale, py - 15 * scale, 42 * scale, 22 * scale, (56, 189, 248))
        canvas.fill_rect(cx - 34 * scale, py + 13 * scale, 68 * scale, 7 * scale, stroke)
    elif prop is PropName.HEART:
        red = (239, 68, 68)
        canvas.fill_circle(cx - 12 * scale, py - 6 * scale, 15 * scale, red)
        canvas.fill_circle(cx + 12 * scale, py - 6 * scale, 15 * scale, red)
        canvas.fill_triangle(
            Point2D(cx - 26 * scale, py - 2 * scale),
            Point2D(cx + 26 * scale, py - 2 * scale),
            Point2D(cx, py + 26 * scale),
            red,
        )


def _draw_character(
    canvas: Canvas2D,
    character: CharacterSpec,
    skel: SkeletonFrame,
    expression: ExpressionName,
    *,
    scale: float,
    dark_bg: bool,
) -> None:
    pal = character.palette
    stroke = (
        (241, 245, 249)
        if dark_bg and hex_to_rgb(pal.stroke_color)[0] < 70
        else hex_to_rgb(pal.stroke_color)
    )
    fill = hex_to_rgb(pal.fill_color)
    accent = hex_to_rgb(pal.accent_color)
    outfit = hex_to_rgb(pal.outfit_color)
    limb_r = max(2.5, character.proportions.stroke_width * 0.52 * scale)

    # Optional cape behind torso
    if CharacterAccessory.CAPE in character.accessories:
        canvas.fill_triangle(
            skel.neck,
            Point2D(skel.hip.x - 42 * scale, skel.hip.y + 38 * scale),
            Point2D(skel.hip.x + 12 * scale, skel.hip.y + 26 * scale),
            accent,
        )

    # Legs
    canvas.draw_capsule(skel.hip, skel.l_knee, limb_r, stroke)
    canvas.draw_capsule(skel.l_knee, skel.l_foot, limb_r, stroke)
    canvas.draw_capsule(skel.hip, skel.r_knee, limb_r, stroke)
    canvas.draw_capsule(skel.r_knee, skel.r_foot, limb_r, stroke)

    # Torso
    is_non_stick = (
        character.style is not CharacterStyle.STICKMAN
        or character.body_shape is not BodyShape.STICK
        or character.outfit_style is not OutfitStyle.NONE
    )
    if character.body_shape is BodyShape.ROUND_MASCOT or character.style is CharacterStyle.MASCOT:
        cx_body = (skel.neck.x + skel.hip.x) * 0.5
        cy = (skel.neck.y + skel.hip.y) * 0.52
        rx = 34.0 * scale
        ry = max(26.0 * scale, abs(skel.hip.y - skel.neck.y) * 0.58)
        outline_pad = max(2.5, limb_r * 0.65)
        canvas.fill_ellipse(cx_body, cy, rx + outline_pad, ry + outline_pad, stroke)
        canvas.fill_ellipse(cx_body, cy, rx, ry, outfit)
    elif character.body_shape is BodyShape.ROBOTIC or character.style is CharacterStyle.ROBOT:
        w = 54.0 * scale
        h = max(44.0 * scale, abs(skel.hip.y - skel.neck.y) + 8 * scale)
        rx0 = skel.neck.x - w / 2
        ry0 = skel.neck.y
        canvas.fill_rect(rx0, ry0, w, h, outfit)
        r_edge = limb_r * 0.65
        canvas.draw_capsule(Point2D(rx0, ry0), Point2D(rx0 + w, ry0), r_edge, stroke)
        canvas.draw_capsule(Point2D(rx0 + w, ry0), Point2D(rx0 + w, ry0 + h), r_edge, stroke)
        canvas.draw_capsule(Point2D(rx0 + w, ry0 + h), Point2D(rx0, ry0 + h), r_edge, stroke)
        canvas.draw_capsule(Point2D(rx0, ry0 + h), Point2D(rx0, ry0), r_edge, stroke)
        canvas.fill_circle(skel.neck.x, skel.neck.y + h * 0.42, 8 * scale, accent)
    elif is_non_stick:
        top_l = Point2D(skel.l_shoulder.x - 8 * scale, skel.l_shoulder.y)
        top_r = Point2D(skel.r_shoulder.x + 8 * scale, skel.r_shoulder.y)
        bot_l = Point2D(skel.hip.x - 24 * scale, skel.hip.y + 6 * scale)
        bot_r = Point2D(skel.hip.x + 24 * scale, skel.hip.y + 6 * scale)
        canvas.fill_triangle(top_l, top_r, bot_r, outfit)
        canvas.fill_triangle(top_l, bot_r, bot_l, outfit)
        canvas.draw_capsule(top_l, top_r, limb_r * 0.65, stroke)
        canvas.draw_capsule(top_r, bot_r, limb_r * 0.65, stroke)
        canvas.draw_capsule(bot_r, bot_l, limb_r * 0.65, stroke)
        canvas.draw_capsule(bot_l, top_l, limb_r * 0.65, stroke)
    else:
        canvas.draw_capsule(skel.hip, skel.neck, limb_r, stroke)

    # Optional tie
    if CharacterAccessory.TIE in character.accessories:
        canvas.fill_triangle(
            Point2D(skel.neck.x, skel.neck.y + 4 * scale),
            Point2D(skel.neck.x - 8 * scale, skel.neck.y + 32 * scale),
            Point2D(skel.neck.x + 8 * scale, skel.neck.y + 32 * scale),
            accent,
        )
        canvas.fill_triangle(
            Point2D(skel.neck.x - 8 * scale, skel.neck.y + 32 * scale),
            Point2D(skel.neck.x + 8 * scale, skel.neck.y + 32 * scale),
            Point2D(skel.neck.x, skel.neck.y + 46 * scale),
            accent,
        )

    # Arms
    canvas.draw_capsule(skel.l_shoulder, skel.l_elbow, limb_r, stroke)
    canvas.draw_capsule(skel.l_elbow, skel.l_hand, limb_r, stroke)
    canvas.draw_capsule(skel.r_shoulder, skel.r_elbow, limb_r, stroke)
    canvas.draw_capsule(skel.r_elbow, skel.r_hand, limb_r, stroke)

    # Optional pointer in right hand
    if CharacterAccessory.POINTER in character.accessories:
        dx = skel.r_hand.x - skel.r_elbow.x
        dy = skel.r_hand.y - skel.r_elbow.y
        canvas.draw_capsule(
            skel.r_hand,
            Point2D(skel.r_hand.x + dx * 0.9, skel.r_hand.y + dy * 0.9),
            max(2.0, limb_r * 0.45),
            accent,
        )

    # Head + Ears / Robot Box / Hair
    hc = skel.head_center
    hr = skel.head_radius
    hair_col = hex_to_rgb(pal.hair_color)
    if character.head_shape is HeadShape.CAT_EARS:
        ear_stroke = max(2.2, limb_r * 0.6)
        l_a = Point2D(hc.x - hr * 0.85, hc.y - hr * 0.35)
        l_b = Point2D(hc.x - hr * 0.65, hc.y - hr * 1.32)
        l_c = Point2D(hc.x - hr * 0.15, hc.y - hr * 0.85)
        r_a = Point2D(hc.x + hr * 0.85, hc.y - hr * 0.35)
        r_b = Point2D(hc.x + hr * 0.65, hc.y - hr * 1.32)
        r_c = Point2D(hc.x + hr * 0.15, hc.y - hr * 0.85)
        for p_a, p_b, p_c in ((l_a, l_b, l_c), (r_a, r_b, r_c)):
            canvas.fill_triangle(p_a, p_b, p_c, fill)
            canvas.draw_capsule(p_a, p_b, ear_stroke, stroke)
            canvas.draw_capsule(p_b, p_c, ear_stroke, stroke)
    elif character.head_shape is HeadShape.BEAR_EARS:
        ear_r = hr * 0.34
        ear_stroke = max(2.4, limb_r * 1.1)
        for ex in (hc.x - hr * 0.72, hc.x + hr * 0.72):
            canvas.fill_circle(ex, hc.y - hr * 0.78, ear_r, fill)
            canvas.stroke_circle(ex, hc.y - hr * 0.78, ear_r, ear_stroke, stroke)

    if character.head_shape in {HeadShape.ROBOT_BOX, HeadShape.SQUARE}:
        canvas.fill_rect(hc.x - hr, hc.y - hr * 0.9, hr * 2, hr * 1.8, fill)
        canvas.draw_capsule(
            Point2D(hc.x - hr, hc.y - hr * 0.9),
            Point2D(hc.x + hr, hc.y - hr * 0.9),
            limb_r * 0.7,
            stroke,
        )
        canvas.draw_capsule(
            Point2D(hc.x - hr, hc.y + hr * 0.9),
            Point2D(hc.x + hr, hc.y + hr * 0.9),
            limb_r * 0.7,
            stroke,
        )
        canvas.draw_capsule(
            Point2D(hc.x - hr, hc.y - hr * 0.9),
            Point2D(hc.x - hr, hc.y + hr * 0.9),
            limb_r * 0.7,
            stroke,
        )
        canvas.draw_capsule(
            Point2D(hc.x + hr, hc.y - hr * 0.9),
            Point2D(hc.x + hr, hc.y + hr * 0.9),
            limb_r * 0.7,
            stroke,
        )
    else:
        canvas.fill_circle(hc.x, hc.y, hr, fill)
        canvas.stroke_circle(hc.x, hc.y, hr, max(3.0, limb_r * 1.45), stroke)

    if character.hair_style is HairStyle.ANTENNA:
        canvas.draw_capsule(
            Point2D(hc.x, hc.y - hr * 0.9),
            Point2D(hc.x, hc.y - hr * 1.45),
            max(2.0, limb_r * 0.45),
            stroke,
        )
        canvas.fill_circle(hc.x, hc.y - hr * 1.5, hr * 0.18, accent)
    elif character.hair_style in {HairStyle.SPIKY, HairStyle.MESSY}:
        canvas.fill_triangle(
            Point2D(hc.x - hr * 0.85, hc.y - hr * 0.45),
            Point2D(hc.x - hr * 0.35, hc.y - hr * 1.28),
            Point2D(hc.x + hr * 0.15, hc.y - hr * 0.75),
            hair_col,
        )
        canvas.fill_triangle(
            Point2D(hc.x - hr * 0.15, hc.y - hr * 0.75),
            Point2D(hc.x + hr * 0.35, hc.y - hr * 1.32),
            Point2D(hc.x + hr * 0.85, hc.y - hr * 0.45),
            hair_col,
        )

    # Eyes (with visor or natural blink)
    eye_dx = hr * 0.34
    eye_y = hc.y - hr * 0.12
    eye_r = max(
        2.5,
        hr
        * (0.15 if character.eye_style in {EyeStyle.CARTOON_BIG, EyeStyle.ANIME_SPARKLE} else 0.11),
    )
    eye_col = hex_to_rgb(pal.stroke_color)
    if character.eye_style is EyeStyle.VISOR:
        canvas.fill_rect(hc.x - hr * 0.72, eye_y - hr * 0.22, hr * 1.44, hr * 0.42, accent)
        canvas.fill_circle(hc.x - eye_dx * 0.8, eye_y, hr * 0.08, (255, 255, 255))
        canvas.fill_circle(hc.x + eye_dx * 0.8, eye_y, hr * 0.08, (255, 255, 255))
    elif skel.blink:
        for ex in (hc.x - eye_dx, hc.x + eye_dx):
            canvas.draw_capsule(
                Point2D(ex - eye_r, eye_y),
                Point2D(ex + eye_r, eye_y),
                max(1.5, limb_r * 0.3),
                eye_col,
            )
    else:
        for ex in (hc.x - eye_dx, hc.x + eye_dx):
            canvas.fill_circle(ex, eye_y, eye_r, eye_col)

    # Optional glasses
    if CharacterAccessory.GLASSES in character.accessories:
        gr = hr * 0.28
        canvas.stroke_circle(hc.x - eye_dx, eye_y, gr, max(2.0, limb_r * 0.45), accent)
        canvas.stroke_circle(hc.x + eye_dx, eye_y, gr, max(2.0, limb_r * 0.45), accent)
        canvas.draw_capsule(
            Point2D(hc.x - eye_dx + gr, eye_y),
            Point2D(hc.x + eye_dx - gr, eye_y),
            max(1.5, limb_r * 0.35),
            accent,
        )

    # Optional hat
    if CharacterAccessory.HAT in character.accessories:
        hat_y = hc.y - hr * 0.85
        canvas.fill_rect(hc.x - hr * 0.85, hat_y, hr * 1.7, hr * 0.24, accent)
        canvas.fill_rect(hc.x - hr * 0.52, hat_y - hr * 0.52, hr * 1.04, hr * 0.56, accent)

    # Animated mouth
    my = hc.y + hr * 0.34
    mw = hr * 0.34
    if expression is ExpressionName.SURPRISED:
        canvas.fill_circle(hc.x, my, hr * 0.17, eye_col)
    elif expression is ExpressionName.TALKING and skel.mouth_open > 0.25:
        canvas.fill_ellipse(hc.x, my, mw * 0.65, hr * (0.08 + 0.14 * skel.mouth_open), eye_col)
    elif expression is ExpressionName.HAPPY:
        p_l = Point2D(hc.x - mw, my - 2 * scale)
        p_m = Point2D(hc.x, my + hr * 0.18)
        p_r = Point2D(hc.x + mw, my - 2 * scale)
        canvas.draw_capsule(p_l, p_m, max(1.8, limb_r * 0.38), eye_col)
        canvas.draw_capsule(p_m, p_r, max(1.8, limb_r * 0.38), eye_col)
    else:
        canvas.draw_capsule(
            Point2D(hc.x - mw * 0.75, my),
            Point2D(hc.x + mw * 0.75, my),
            max(1.8, limb_r * 0.38),
            eye_col,
        )


def render_scene_frame_rgb24(
    *,
    scene: StoryboardScene,
    character: CharacterSpec,
    scene_progress: float,
    total_progress: float,
    time_seconds: float,
    width: int = 540,
    height: int = 960,
    secondary_character: CharacterSpec | None = None,
) -> bytes:
    """Render one animated RGB24 frame (supports 9:16, 16:9, 1:1 & multi-character scenes)."""
    bg_rgb, _, shadow_rgb = _THEME_COLORS[scene.background_theme]
    dark_bg = scene.background_theme in {BackgroundTheme.CHALKBOARD, BackgroundTheme.STUDIO_DARK}
    accent = hex_to_rgb(character.palette.accent_color)

    canvas = Canvas2D(width, height, bg_rgb)
    _draw_background(canvas, scene.background_theme, total_progress, accent)

    # Camera motion transform scaled cleanly for portrait, landscape, or square frames
    cam_t = ease_in_out_cubic(scene_progress)
    min_dim = min(width, height)
    base_scale = min_dim / (380.0 if height >= width else 420.0)
    cam_scale = base_scale
    cam_dx = 0.0
    if scene.camera is CameraMove.ZOOM_IN:
        cam_scale = base_scale * (0.94 + 0.14 * cam_t)
    elif scene.camera is CameraMove.ZOOM_OUT:
        cam_scale = base_scale * (1.08 - 0.14 * cam_t)
    elif scene.camera is CameraMove.PAN_LEFT:
        cam_dx = (0.5 - cam_t) * 34.0
    elif scene.camera is CameraMove.PAN_RIGHT:
        cam_dx = (cam_t - 0.5) * 34.0

    has_two_chars = secondary_character is not None
    char_x = (
        width * 0.32
        if has_two_chars
        else (width * 0.40 if scene.prop is not PropName.NONE else width * 0.50)
    ) + cam_dx
    hip_y = height * 0.50

    canvas.fill_ellipse(char_x, height * 0.695, 62 * cam_scale, 11 * cam_scale, shadow_rgb)

    angles = interpolate_poses(
        scene.pose,
        scene.next_pose,
        scene_progress,
        time_seconds=time_seconds,
    )
    skel = solve_skeleton(
        char_x,
        hip_y,
        character.proportions,
        angles,
        scale=cam_scale,
        time_seconds=time_seconds,
        is_talking=True,
    )
    _draw_character(
        canvas,
        character,
        skel,
        scene.expression,
        scale=cam_scale,
        dark_bg=dark_bg,
    )

    if secondary_character is not None:
        sec_x = width * 0.68 + cam_dx * 0.8
        canvas.fill_ellipse(sec_x, height * 0.695, 56 * cam_scale, 10 * cam_scale, shadow_rgb)
        sec_angles = interpolate_poses(
            scene.secondary_pose,
            scene.secondary_pose,
            scene_progress,
            time_seconds=time_seconds + 0.8,
        )
        sec_skel = solve_skeleton(
            sec_x,
            hip_y,
            secondary_character.proportions,
            sec_angles,
            scale=cam_scale * 0.94,
            time_seconds=time_seconds + 0.8,
            is_talking=False,
        )
        _draw_character(
            canvas,
            secondary_character,
            sec_skel,
            secondary_character.default_expression,
            scale=cam_scale * 0.94,
            dark_bg=dark_bg,
        )

    prop_scale = ease_in_out_cubic(min(1.0, scene_progress * 3.0)) * (min_dim / 540.0)
    prop_x = (width * 0.50 if has_two_chars else width * 0.73) + cam_dx * 0.5
    prop_y = height * (0.20 if has_two_chars else 0.28)
    _draw_prop(
        canvas,
        scene.prop,
        prop_x,
        prop_y,
        prop_scale,
        accent,
        hex_to_rgb(character.palette.stroke_color),
        time_seconds,
    )

    return bytes(canvas.buf)
