"""Universal Vector SVG Builder for Character Sheets and individual FK Skeleton poses.

Renders Stickman, Human Cartoon, Chibi, Animal/Cat/Bear Mascot, Robot, and Custom characters
with distinct head shapes, body silhouettes, hair/antenna, eyes/visor, outfits, and 6 expressions.
"""

from __future__ import annotations

from html import escape

from kaytiee.modules.animation.schemas import (
    BodyShape,
    CharacterAccessory,
    CharacterSpec,
    CharacterStyle,
    ExpressionName,
    EyeStyle,
    HairStyle,
    HeadShape,
    OutfitStyle,
    PoseName,
)
from kaytiee.modules.animation.skeleton import POSE_LIBRARY, SkeletonFrame, solve_skeleton

_SHEET_PANELS: tuple[tuple[PoseName, ExpressionName, str], ...] = (
    (PoseName.IDLE, ExpressionName.NEUTRAL, "Neutral / Idle"),
    (PoseName.EXPLAIN_OPEN, ExpressionName.TALKING, "Talking / Explain"),
    (PoseName.POINT_RIGHT, ExpressionName.HAPPY, "Happy / Point"),
    (PoseName.THINK, ExpressionName.SAD, "Sad / Think"),
    (PoseName.SHRUG, ExpressionName.ANGRY, "Angry / React"),
    (PoseName.CELEBRATE, ExpressionName.SURPRISED, "Surprised / Celebrate"),
)


def _render_character_svg_group(
    character: CharacterSpec,
    skel: SkeletonFrame,
    expression: ExpressionName,
    *,
    scale: float = 1.0,
) -> str:
    pal = character.palette
    sw = max(2.0, character.proportions.stroke_width * scale)
    parts: list[str] = []

    is_non_stick = (
        character.style is not CharacterStyle.STICKMAN
        or character.body_shape is not BodyShape.STICK
        or character.outfit_style is not OutfitStyle.NONE
    )

    # Optional cape behind torso
    if (
        CharacterAccessory.CAPE in character.accessories
        or character.outfit_style is OutfitStyle.CAPE_HERO
    ):
        parts.append(
            f'<polygon points="{skel.neck.x:.1f},{skel.neck.y:.1f} '
            f"{skel.hip.x - 44 * scale:.1f},{skel.hip.y + 40 * scale:.1f} "
            f'{skel.hip.x + 14 * scale:.1f},{skel.hip.y + 28 * scale:.1f}" '
            f'fill="{escape(pal.accent_color)}" opacity="0.88"/>'
        )

    # Legs
    for hip_p, knee_p, foot_p in (
        (skel.hip, skel.l_knee, skel.l_foot),
        (skel.hip, skel.r_knee, skel.r_foot),
    ):
        parts.append(
            f'<polyline points="{hip_p.x:.1f},{hip_p.y:.1f} {knee_p.x:.1f},{knee_p.y:.1f} '
            f'{foot_p.x:.1f},{foot_p.y:.1f}" fill="none" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw:.1f}" stroke-linecap="round" stroke-linejoin="round"/>'
        )

    # Torso silhouette by body_shape / style
    if character.body_shape is BodyShape.ROUND_MASCOT or character.style is CharacterStyle.MASCOT:
        cy = (skel.neck.y + skel.hip.y) * 0.52
        rx = 34.0 * scale
        ry = max(26.0 * scale, abs(skel.hip.y - skel.neck.y) * 0.58)
        parts.append(
            f'<ellipse cx="{skel.hip.x:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" '
            f'fill="{escape(pal.outfit_color)}" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw * 0.65:.1f}"/>'
        )
    elif character.body_shape is BodyShape.ROBOTIC or character.style is CharacterStyle.ROBOT:
        w = 54.0 * scale
        h = max(44.0 * scale, abs(skel.hip.y - skel.neck.y) + 8 * scale)
        parts.append(
            f'<rect x="{skel.neck.x - w / 2:.1f}" y="{skel.neck.y:.1f}" width="{w:.1f}" '
            f'height="{h:.1f}" rx="{8 * scale:.1f}" fill="{escape(pal.outfit_color)}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{sw * 0.65:.1f}"/>'
            f'<circle cx="{skel.neck.x:.1f}" cy="{skel.neck.y + h * 0.42:.1f}" '
            f'r="{8 * scale:.1f}" fill="{escape(pal.accent_color)}"/>'
        )
    elif is_non_stick:
        w = (54.0 if character.body_shape is BodyShape.CHIBI else 46.0) * scale
        parts.append(
            f'<polygon points="{skel.l_shoulder.x - 8 * scale:.1f},{skel.l_shoulder.y:.1f} '
            f"{skel.r_shoulder.x + 8 * scale:.1f},{skel.r_shoulder.y:.1f} "
            f"{skel.hip.x + w * 0.55:.1f},{skel.hip.y + 8 * scale:.1f} "
            f'{skel.hip.x - w * 0.55:.1f},{skel.hip.y + 8 * scale:.1f}" '
            f'fill="{escape(pal.outfit_color)}" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw * 0.65:.1f}" stroke-linejoin="round"/>'
        )
    else:
        parts.append(
            f'<line x1="{skel.hip.x:.1f}" y1="{skel.hip.y:.1f}" '
            f'x2="{skel.neck.x:.1f}" y2="{skel.neck.y:.1f}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{sw:.1f}" stroke-linecap="round"/>'
        )

    # Outfit accent (hoodie pocket / lab coat lapel / tie)
    if character.outfit_style is OutfitStyle.HOODIE:
        parts.append(
            f'<rect x="{skel.hip.x - 14 * scale:.1f}" y="{skel.hip.y - 16 * scale:.1f}" '
            f'width="{28 * scale:.1f}" height="{14 * scale:.1f}" rx="4" '
            f'fill="{escape(pal.accent_color)}" opacity="0.85"/>'
        )
    if (
        CharacterAccessory.TIE in character.accessories
        or character.outfit_style is OutfitStyle.SUIT
    ):
        parts.append(
            f'<polygon points="{skel.neck.x:.1f},{skel.neck.y + 4 * scale:.1f} '
            f"{skel.neck.x - 8 * scale:.1f},{skel.neck.y + 32 * scale:.1f} "
            f"{skel.neck.x:.1f},{skel.neck.y + 46 * scale:.1f} "
            f'{skel.neck.x + 8 * scale:.1f},{skel.neck.y + 32 * scale:.1f}" '
            f'fill="{escape(pal.accent_color)}"/>'
        )

    # Arms
    for sh_p, el_p, ha_p in (
        (skel.l_shoulder, skel.l_elbow, skel.l_hand),
        (skel.r_shoulder, skel.r_elbow, skel.r_hand),
    ):
        parts.append(
            f'<polyline points="{sh_p.x:.1f},{sh_p.y:.1f} {el_p.x:.1f},{el_p.y:.1f} '
            f'{ha_p.x:.1f},{ha_p.y:.1f}" fill="none" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw:.1f}" stroke-linecap="round" stroke-linejoin="round"/>'
        )

    # Optional pointer stick
    if CharacterAccessory.POINTER in character.accessories:
        dx = skel.r_hand.x - skel.r_elbow.x
        dy = skel.r_hand.y - skel.r_elbow.y
        parts.append(
            f'<line x1="{skel.r_hand.x:.1f}" y1="{skel.r_hand.y:.1f}" '
            f'x2="{skel.r_hand.x + dx * 0.9:.1f}" y2="{skel.r_hand.y + dy * 0.9:.1f}" '
            f'stroke="{escape(pal.accent_color)}" stroke-width="{max(2.5, sw * 0.45):.1f}" '
            f'stroke-linecap="round"/>'
        )

    # Head + Ears / Robot Box
    hc = skel.head_center
    hr = skel.head_radius
    if character.head_shape is HeadShape.CAT_EARS:
        parts.append(
            f'<polygon points="{hc.x - hr * 0.85:.1f},{hc.y - hr * 0.35:.1f} '
            f"{hc.x - hr * 0.65:.1f},{hc.y - hr * 1.32:.1f} "
            f'{hc.x - hr * 0.15:.1f},{hc.y - hr * 0.85:.1f}" '
            f'fill="{escape(pal.fill_color)}" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw * 0.7:.1f}" stroke-linejoin="round"/>'
            f'<polygon points="{hc.x + hr * 0.85:.1f},{hc.y - hr * 0.35:.1f} '
            f"{hc.x + hr * 0.65:.1f},{hc.y - hr * 1.32:.1f} "
            f'{hc.x + hr * 0.15:.1f},{hc.y - hr * 0.85:.1f}" '
            f'fill="{escape(pal.fill_color)}" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw * 0.7:.1f}" stroke-linejoin="round"/>'
        )
    elif character.head_shape is HeadShape.BEAR_EARS:
        for side in (-1, 1):
            parts.append(
                f'<circle cx="{hc.x + side * hr * 0.72:.1f}" cy="{hc.y - hr * 0.78:.1f}" '
                f'r="{hr * 0.34:.1f}" fill="{escape(pal.fill_color)}" '
                f'stroke="{escape(pal.stroke_color)}" stroke-width="{sw * 0.7:.1f}"/>'
            )

    if character.head_shape in {HeadShape.ROBOT_BOX, HeadShape.SQUARE}:
        parts.append(
            f'<rect x="{hc.x - hr:.1f}" y="{hc.y - hr * 0.9:.1f}" width="{hr * 2:.1f}" '
            f'height="{hr * 1.8:.1f}" rx="{hr * 0.25:.1f}" fill="{escape(pal.fill_color)}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{sw * 0.85:.1f}"/>'
        )
    elif character.head_shape is HeadShape.OVAL:
        parts.append(
            f'<ellipse cx="{hc.x:.1f}" cy="{hc.y:.1f}" rx="{hr * 0.88:.1f}" ry="{hr * 1.06:.1f}" '
            f'fill="{escape(pal.fill_color)}" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw * 0.85:.1f}"/>'
        )
    else:
        parts.append(
            f'<circle cx="{hc.x:.1f}" cy="{hc.y:.1f}" r="{hr:.1f}" '
            f'fill="{escape(pal.fill_color)}" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{sw * 0.85:.1f}"/>'
        )

    # Hair / Antenna
    if character.hair_style is HairStyle.ANTENNA:
        parts.append(
            f'<line x1="{hc.x:.1f}" y1="{hc.y - hr * 0.9:.1f}" '
            f'x2="{hc.x:.1f}" y2="{hc.y - hr * 1.45:.1f}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{max(2.5, sw * 0.45):.1f}"/>'
            f'<circle cx="{hc.x:.1f}" cy="{hc.y - hr * 1.5:.1f}" r="{hr * 0.18:.1f}" '
            f'fill="{escape(pal.accent_color)}"/>'
        )
    elif character.hair_style in {HairStyle.SPIKY, HairStyle.MESSY}:
        parts.append(
            f'<polygon points="{hc.x - hr * 0.88:.1f},{hc.y - hr * 0.35:.1f} '
            f"{hc.x - hr * 0.55:.1f},{hc.y - hr * 1.25:.1f} "
            f"{hc.x - hr * 0.15:.1f},{hc.y - hr * 0.92:.1f} "
            f"{hc.x + hr * 0.18:.1f},{hc.y - hr * 1.32:.1f} "
            f"{hc.x + hr * 0.52:.1f},{hc.y - hr * 0.92:.1f} "
            f'{hc.x + hr * 0.92:.1f},{hc.y - hr * 0.38:.1f}" '
            f'fill="{escape(pal.hair_color)}"/>'
        )
    elif character.hair_style in {HairStyle.BOB, HairStyle.CURLY, HairStyle.PONYTAIL}:
        parts.append(
            f'<path d="M {hc.x - hr * 0.95:.1f} {hc.y - hr * 0.1:.1f} '
            f"A {hr * 1.0:.1f} {hr * 1.0:.1f} 0 0 1 {hc.x + hr * 0.95:.1f} {hc.y - hr * 0.1:.1f} "
            f"L {hc.x + hr * 0.85:.1f} {hc.y - hr * 0.5:.1f} "
            f'L {hc.x - hr * 0.85:.1f} {hc.y - hr * 0.5:.1f} Z" '
            f'fill="{escape(pal.hair_color)}"/>'
        )

    # Eyes / Visor
    eye_dx = hr * 0.34
    eye_y = hc.y - hr * 0.10
    eye_r = max(
        2.2,
        hr
        * (0.16 if character.eye_style in {EyeStyle.CARTOON_BIG, EyeStyle.ANIME_SPARKLE} else 0.11),
    )
    if character.eye_style is EyeStyle.VISOR:
        parts.append(
            f'<rect x="{hc.x - hr * 0.72:.1f}" y="{eye_y - hr * 0.22:.1f}" '
            f'width="{hr * 1.44:.1f}" height="{hr * 0.42:.1f}" rx="{hr * 0.16:.1f}" '
            f'fill="{escape(pal.accent_color)}"/>'
            f'<circle cx="{hc.x - eye_dx * 0.8:.1f}" cy="{eye_y:.1f}" '
            f'r="{hr * 0.08:.1f}" fill="#ffffff"/>'
            f'<circle cx="{hc.x + eye_dx * 0.8:.1f}" cy="{eye_y:.1f}" '
            f'r="{hr * 0.08:.1f}" fill="#ffffff"/>'
        )
    elif skel.blink:
        for ex in (hc.x - eye_dx, hc.x + eye_dx):
            parts.append(
                f'<line x1="{ex - eye_r:.1f}" y1="{eye_y:.1f}" '
                f'x2="{ex + eye_r:.1f}" y2="{eye_y:.1f}" '
                f'stroke="{escape(pal.stroke_color)}" stroke-width="{max(2.0, sw * 0.35):.1f}" '
                f'stroke-linecap="round"/>'
            )
    else:
        for ex in (hc.x - eye_dx, hc.x + eye_dx):
            parts.append(
                f'<circle cx="{ex:.1f}" cy="{eye_y:.1f}" r="{eye_r:.1f}" '
                f'fill="{escape(pal.stroke_color)}"/>'
            )
            if character.eye_style in {EyeStyle.ANIME_SPARKLE, EyeStyle.CARTOON_BIG}:
                parts.append(
                    f'<circle cx="{ex + eye_r * 0.32:.1f}" cy="{eye_y - eye_r * 0.32:.1f}" '
                    f'r="{max(1.2, eye_r * 0.32):.1f}" fill="#ffffff"/>'
                )

    # Angry eyebrows
    if expression is ExpressionName.ANGRY:
        parts.append(
            f'<line x1="{hc.x - eye_dx - eye_r:.1f}" y1="{eye_y - eye_r * 1.9:.1f}" '
            f'x2="{hc.x - eye_dx + eye_r:.1f}" y2="{eye_y - eye_r * 1.1:.1f}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{max(2.0, sw * 0.38):.1f}" '
            f'stroke-linecap="round"/>'
            f'<line x1="{hc.x + eye_dx - eye_r:.1f}" y1="{eye_y - eye_r * 1.1:.1f}" '
            f'x2="{hc.x + eye_dx + eye_r:.1f}" y2="{eye_y - eye_r * 1.9:.1f}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{max(2.0, sw * 0.38):.1f}" '
            f'stroke-linecap="round"/>'
        )

    # Glasses
    if CharacterAccessory.GLASSES in character.accessories:
        gr = hr * 0.28
        parts.append(
            f'<circle cx="{hc.x - eye_dx:.1f}" cy="{eye_y:.1f}" r="{gr:.1f}" fill="none" '
            f'stroke="{escape(pal.accent_color)}" stroke-width="{max(2.0, sw * 0.35):.1f}"/>'
            f'<circle cx="{hc.x + eye_dx:.1f}" cy="{eye_y:.1f}" r="{gr:.1f}" fill="none" '
            f'stroke="{escape(pal.accent_color)}" stroke-width="{max(2.0, sw * 0.35):.1f}"/>'
            f'<line x1="{hc.x - eye_dx + gr:.1f}" y1="{eye_y:.1f}" '
            f'x2="{hc.x + eye_dx - gr:.1f}" y2="{eye_y:.1f}" '
            f'stroke="{escape(pal.accent_color)}" stroke-width="{max(2.0, sw * 0.35):.1f}"/>'
        )

    # Hat
    if CharacterAccessory.HAT in character.accessories:
        hat_y = hc.y - hr * 0.85
        parts.append(
            f'<rect x="{hc.x - hr * 0.85:.1f}" y="{hat_y:.1f}" width="{hr * 1.7:.1f}" '
            f'height="{hr * 0.24:.1f}" rx="4" fill="{escape(pal.accent_color)}"/>'
            f'<rect x="{hc.x - hr * 0.52:.1f}" y="{hat_y - hr * 0.52:.1f}" '
            f'width="{hr * 1.04:.1f}" height="{hr * 0.56:.1f}" rx="6" '
            f'fill="{escape(pal.accent_color)}"/>'
        )

    # Mouth by expression
    my = hc.y + hr * 0.34
    mw = hr * 0.36
    if expression is ExpressionName.SURPRISED:
        parts.append(
            f'<circle cx="{hc.x:.1f}" cy="{my:.1f}" r="{hr * 0.16:.1f}" '
            f'fill="{escape(pal.stroke_color)}"/>'
        )
    elif expression in {ExpressionName.HAPPY, ExpressionName.TALKING}:
        parts.append(
            f'<path d="M {hc.x - mw:.1f} {my:.1f} Q {hc.x:.1f} {my + hr * 0.28:.1f} '
            f'{hc.x + mw:.1f} {my:.1f}" fill="none" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{max(2.2, sw * 0.42):.1f}" stroke-linecap="round"/>'
        )
    elif expression in {ExpressionName.SAD, ExpressionName.ANGRY}:
        parts.append(
            f'<path d="M {hc.x - mw * 0.85:.1f} {my + hr * 0.16:.1f} '
            f"Q {hc.x:.1f} {my - hr * 0.12:.1f} "
            f'{hc.x + mw * 0.85:.1f} {my + hr * 0.16:.1f}" fill="none" '
            f'stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{max(2.2, sw * 0.42):.1f}" stroke-linecap="round"/>'
        )
    elif expression is ExpressionName.THINKING:
        parts.append(
            f'<path d="M {hc.x - mw * 0.7:.1f} {my + 2:.1f} Q {hc.x:.1f} {my - 4:.1f} '
            f'{hc.x + mw * 0.7:.1f} {my + 2:.1f}" fill="none" stroke="{escape(pal.stroke_color)}" '
            f'stroke-width="{max(2.2, sw * 0.4):.1f}" stroke-linecap="round"/>'
        )
    else:
        parts.append(
            f'<line x1="{hc.x - mw * 0.75:.1f}" y1="{my:.1f}" '
            f'x2="{hc.x + mw * 0.75:.1f}" y2="{my:.1f}" '
            f'stroke="{escape(pal.stroke_color)}" stroke-width="{max(2.2, sw * 0.4):.1f}" '
            f'stroke-linecap="round"/>'
        )

    return "\n  ".join(parts)


def build_pose_svg(
    character: CharacterSpec,
    pose: PoseName = PoseName.EXPLAIN_OPEN,
    expression: ExpressionName | None = None,
    *,
    width: int = 320,
    height: int = 420,
) -> str:
    """Build a standalone Vector SVG for one character pose."""
    expr = expression or character.default_expression
    skel = solve_skeleton(
        width / 2.0,
        height * 0.56,
        character.proportions,
        POSE_LIBRARY[pose],
        scale=1.0,
    )
    body = _render_character_svg_group(character, skel, expr, scale=1.0)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}">\n'
        f'  <rect width="{width}" height="{height}" rx="18" fill="#f8fafc"/>\n'
        f'  <ellipse cx="{width / 2:.1f}" cy="{height * 0.84:.1f}" rx="64" ry="12" '
        f'fill="#cbd5e1" opacity="0.6"/>\n'
        f"  {body}\n"
        f"</svg>\n"
    )


def build_character_sheet_svg(character: CharacterSpec) -> str:
    """Build a 6-panel reusable Character Sheet SVG (6 expressions & poses)."""
    width, height = 1260, 420
    panel_w = width / len(_SHEET_PANELS)
    panels: list[str] = []

    for idx, (pose, expr, label) in enumerate(_SHEET_PANELS):
        cx = panel_w * idx + panel_w / 2.0
        skel = solve_skeleton(
            cx,
            248.0,
            character.proportions,
            POSE_LIBRARY[pose],
            scale=0.78,
        )
        group = _render_character_svg_group(character, skel, expr, scale=0.78)
        panels.append(
            f"<g>\n"
            f'  <rect x="{panel_w * idx + 10:.1f}" y="78" width="{panel_w - 20:.1f}" '
            f'height="312" rx="14" fill="#ffffff" stroke="#e2e8f0" stroke-width="1.5"/>\n'
            f'  <ellipse cx="{cx:.1f}" cy="332" rx="44" ry="9" fill="#cbd5e1" opacity="0.55"/>\n'
            f"  {group}\n"
            f'  <text x="{cx:.1f}" y="374" text-anchor="middle" '
            f'font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="600" '
            f'fill="#334155">{escape(label)}</text>\n'
            f"</g>"
        )

    pal = character.palette
    swatches = [
        ("Stroke", pal.stroke_color),
        ("Fill", pal.fill_color),
        ("Accent", pal.accent_color),
        ("Outfit", pal.outfit_color),
        ("Hair", pal.hair_color),
    ]
    swatch_svg = []
    for i, (s_label, s_hex) in enumerate(swatches):
        sx = 820 + i * 84
        swatch_svg.append(
            f'<rect x="{sx}" y="22" width="16" height="16" rx="4" fill="{escape(s_hex)}" '
            f'stroke="#94a3b8" stroke-width="1"/>'
            f'<text x="{sx + 21}" y="35" font-family="Segoe UI, Arial, sans-serif" '
            f'font-size="11" fill="#475569">{escape(s_label)}</text>'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}">\n'
        f'  <rect width="{width}" height="{height}" rx="18" fill="#f1f5f9"/>\n'
        f'  <text x="24" y="34" font-family="Segoe UI, Arial, sans-serif" '
        f'font-size="20" font-weight="700" fill="#0f172a">{escape(character.name)} '
        f"({escape(character.species_type.value)} · "
        f"{escape(character.visual_style.value)})</text>\n"
        f'  <text x="24" y="56" font-family="Segoe UI, Arial, sans-serif" font-size="12" '
        f'fill="#475569">ID: {escape(character.id)} · v{character.version} · '
        f"{escape(character.role)}</text>\n"
        f"  {''.join(swatch_svg)}\n"
        f"  {''.join(panels)}\n"
        f"</svg>\n"
    )
