"""2D Forward-Kinematics (FK) skeleton rig and smooth keyframe pose interpolation.

Guarantees connected limbs across every frame (no detached arms/legs) and supports:
- 10 expressive poses (`idle`, `wave`, `point_right`, `point_up`, `think`, `explain_open`,
  `walk_a`, `walk_b`, `celebrate`, `shrug`)
- Smooth cubic ease-in-out pose transitions
- Continuous subtle breathing motion, blinking eyes, and talking mouth oscillation
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from kaytiee.modules.animation.schemas import CharacterProportions, PoseName


@dataclass(frozen=True)
class Point2D:
    x: float
    y: float


@dataclass(frozen=True)
class PoseAngles:
    """Angles in degrees (0 = straight down, positive = counter-clockwise/right)."""

    torso_lean: float = 0.0
    hip_bob: float = 0.0
    head_tilt: float = 0.0
    l_upper_arm: float = -22.0
    l_forearm: float = -10.0
    r_upper_arm: float = 22.0
    r_forearm: float = 10.0
    l_thigh: float = -14.0
    l_shin: float = -6.0
    r_thigh: float = 14.0
    r_shin: float = 6.0


POSE_LIBRARY: dict[PoseName, PoseAngles] = {
    PoseName.IDLE: PoseAngles(
        torso_lean=0.0,
        l_upper_arm=-22.0,
        l_forearm=-12.0,
        r_upper_arm=22.0,
        r_forearm=12.0,
        l_thigh=-12.0,
        l_shin=-6.0,
        r_thigh=12.0,
        r_shin=6.0,
    ),
    PoseName.WAVE: PoseAngles(
        torso_lean=4.0,
        hip_bob=-4.0,
        head_tilt=8.0,
        l_upper_arm=-25.0,
        l_forearm=-15.0,
        r_upper_arm=128.0,
        r_forearm=162.0,
        l_thigh=-14.0,
        l_shin=-8.0,
        r_thigh=16.0,
        r_shin=8.0,
    ),
    PoseName.POINT_RIGHT: PoseAngles(
        torso_lean=6.0,
        head_tilt=5.0,
        l_upper_arm=-28.0,
        l_forearm=-10.0,
        r_upper_arm=84.0,
        r_forearm=92.0,
        l_thigh=-15.0,
        l_shin=-8.0,
        r_thigh=18.0,
        r_shin=10.0,
    ),
    PoseName.POINT_UP: PoseAngles(
        torso_lean=-3.0,
        hip_bob=-3.0,
        head_tilt=-6.0,
        l_upper_arm=-24.0,
        l_forearm=-8.0,
        r_upper_arm=148.0,
        r_forearm=172.0,
        l_thigh=-12.0,
        l_shin=-6.0,
        r_thigh=14.0,
        r_shin=6.0,
    ),
    PoseName.THINK: PoseAngles(
        torso_lean=-5.0,
        head_tilt=-10.0,
        l_upper_arm=-30.0,
        l_forearm=10.0,
        r_upper_arm=42.0,
        r_forearm=155.0,
        l_thigh=-10.0,
        l_shin=-6.0,
        r_thigh=14.0,
        r_shin=8.0,
    ),
    PoseName.EXPLAIN_OPEN: PoseAngles(
        torso_lean=3.0,
        hip_bob=-2.0,
        l_upper_arm=-64.0,
        l_forearm=-42.0,
        r_upper_arm=66.0,
        r_forearm=46.0,
        l_thigh=-14.0,
        l_shin=-7.0,
        r_thigh=15.0,
        r_shin=7.0,
    ),
    PoseName.WALK_A: PoseAngles(
        torso_lean=9.0,
        hip_bob=-6.0,
        l_upper_arm=-42.0,
        l_forearm=-18.0,
        r_upper_arm=48.0,
        r_forearm=76.0,
        l_thigh=-32.0,
        l_shin=-42.0,
        r_thigh=30.0,
        r_shin=10.0,
    ),
    PoseName.WALK_B: PoseAngles(
        torso_lean=9.0,
        hip_bob=-6.0,
        l_upper_arm=45.0,
        l_forearm=72.0,
        r_upper_arm=-40.0,
        r_forearm=-16.0,
        l_thigh=30.0,
        l_shin=10.0,
        r_thigh=-32.0,
        r_shin=-42.0,
    ),
    PoseName.CELEBRATE: PoseAngles(
        torso_lean=0.0,
        hip_bob=-14.0,
        head_tilt=4.0,
        l_upper_arm=-145.0,
        l_forearm=-162.0,
        r_upper_arm=145.0,
        r_forearm=162.0,
        l_thigh=-24.0,
        l_shin=-18.0,
        r_thigh=24.0,
        r_shin=18.0,
    ),
    PoseName.SHRUG: PoseAngles(
        torso_lean=-2.0,
        hip_bob=3.0,
        head_tilt=12.0,
        l_upper_arm=-55.0,
        l_forearm=-115.0,
        r_upper_arm=55.0,
        r_forearm=115.0,
        l_thigh=-16.0,
        l_shin=-10.0,
        r_thigh=16.0,
        r_shin=10.0,
    ),
    PoseName.RUN_A: PoseAngles(
        torso_lean=18.0,
        hip_bob=-10.0,
        head_tilt=6.0,
        l_upper_arm=-68.0,
        l_forearm=-110.0,
        r_upper_arm=72.0,
        r_forearm=120.0,
        l_thigh=-48.0,
        l_shin=-75.0,
        r_thigh=48.0,
        r_shin=12.0,
    ),
    PoseName.RUN_B: PoseAngles(
        torso_lean=18.0,
        hip_bob=-10.0,
        head_tilt=6.0,
        l_upper_arm=72.0,
        l_forearm=120.0,
        r_upper_arm=-68.0,
        r_forearm=-110.0,
        l_thigh=48.0,
        l_shin=12.0,
        r_thigh=-48.0,
        r_shin=-75.0,
    ),
    PoseName.JUMP: PoseAngles(
        torso_lean=4.0,
        hip_bob=-28.0,
        head_tilt=5.0,
        l_upper_arm=-132.0,
        l_forearm=-150.0,
        r_upper_arm=132.0,
        r_forearm=150.0,
        l_thigh=-36.0,
        l_shin=-55.0,
        r_thigh=36.0,
        r_shin=55.0,
    ),
    PoseName.SIT: PoseAngles(
        torso_lean=-4.0,
        hip_bob=22.0,
        head_tilt=2.0,
        l_upper_arm=-32.0,
        l_forearm=24.0,
        r_upper_arm=32.0,
        r_forearm=-24.0,
        l_thigh=72.0,
        l_shin=4.0,
        r_thigh=62.0,
        r_shin=-4.0,
    ),
    PoseName.HOLD_OBJECT: PoseAngles(
        torso_lean=5.0,
        hip_bob=-2.0,
        head_tilt=4.0,
        l_upper_arm=-42.0,
        l_forearm=35.0,
        r_upper_arm=68.0,
        r_forearm=118.0,
        l_thigh=-14.0,
        l_shin=-7.0,
        r_thigh=16.0,
        r_shin=8.0,
    ),
}


@dataclass(frozen=True)
class SkeletonFrame:
    """Resolved 2D world coordinates for all 13 joints + animation state for a single frame."""

    hip: Point2D
    neck: Point2D
    head_center: Point2D
    head_radius: float
    l_shoulder: Point2D
    l_elbow: Point2D
    l_hand: Point2D
    r_shoulder: Point2D
    r_elbow: Point2D
    r_hand: Point2D
    l_knee: Point2D
    l_foot: Point2D
    r_knee: Point2D
    r_foot: Point2D
    blink: bool = False
    mouth_open: float = 0.0  # 0.0 (closed) .. 1.0 (open)


def ease_in_out_cubic(t: float) -> float:
    clamped = max(0.0, min(1.0, t))
    if clamped < 0.5:
        return 4.0 * clamped * clamped * clamped
    return 1.0 - ((-2.0 * clamped + 2.0) ** 3) / 2.0


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def interpolate_poses(
    pose_a: PoseName,
    pose_b: PoseName,
    t: float,
    *,
    time_seconds: float = 0.0,
) -> PoseAngles:
    """Smoothly interpolate between two poses and layer subtle living motion."""
    a = POSE_LIBRARY[pose_a]
    b = POSE_LIBRARY[pose_b]
    k = ease_in_out_cubic(t)
    breath = math.sin(time_seconds * 3.4) * 2.5
    hand_gesture = math.sin(time_seconds * 5.2) * 5.0
    return PoseAngles(
        torso_lean=_lerp(a.torso_lean, b.torso_lean, k),
        hip_bob=_lerp(a.hip_bob, b.hip_bob, k) + breath,
        head_tilt=_lerp(a.head_tilt, b.head_tilt, k) + math.sin(time_seconds * 2.1) * 2.0,
        l_upper_arm=_lerp(a.l_upper_arm, b.l_upper_arm, k) - hand_gesture * 0.4,
        l_forearm=_lerp(a.l_forearm, b.l_forearm, k) - hand_gesture,
        r_upper_arm=_lerp(a.r_upper_arm, b.r_upper_arm, k) + hand_gesture * 0.4,
        r_forearm=_lerp(a.r_forearm, b.r_forearm, k) + hand_gesture,
        l_thigh=_lerp(a.l_thigh, b.l_thigh, k),
        l_shin=_lerp(a.l_shin, b.l_shin, k),
        r_thigh=_lerp(a.r_thigh, b.r_thigh, k),
        r_shin=_lerp(a.r_shin, b.r_shin, k),
    )


def _step_from(origin: Point2D, length: float, angle_deg: float) -> Point2D:
    rad = math.radians(angle_deg)
    return Point2D(
        x=origin.x + math.sin(rad) * length,
        y=origin.y + math.cos(rad) * length,
    )


def solve_skeleton(
    origin_x: float,
    hip_y: float,
    proportions: CharacterProportions,
    angles: PoseAngles,
    *,
    scale: float = 1.0,
    time_seconds: float = 0.0,
    is_talking: bool = True,
) -> SkeletonFrame:
    """Compute exact 2D joint coordinates via Forward Kinematics (zero detached limbs)."""
    head_r = proportions.head_radius * scale
    torso = proportions.torso_length * scale
    upper_arm = proportions.arm_length * 0.54 * scale
    forearm = proportions.arm_length * 0.48 * scale
    thigh = proportions.leg_length * 0.52 * scale
    shin = proportions.leg_length * 0.50 * scale

    hip = Point2D(origin_x, hip_y + angles.hip_bob * scale)

    # Spine goes UP from hip (angle 180 = straight up).
    neck = _step_from(hip, torso, 180.0 - angles.torso_lean)
    head_center = _step_from(neck, head_r * 1.15, 180.0 - angles.torso_lean - angles.head_tilt)

    shoulder_offset = 10.0 * scale
    l_shoulder = Point2D(neck.x - shoulder_offset, neck.y + 8.0 * scale)
    r_shoulder = Point2D(neck.x + shoulder_offset, neck.y + 8.0 * scale)

    l_elbow = _step_from(l_shoulder, upper_arm, angles.l_upper_arm)
    l_hand = _step_from(l_elbow, forearm, angles.l_forearm)

    r_elbow = _step_from(r_shoulder, upper_arm, angles.r_upper_arm)
    r_hand = _step_from(r_elbow, forearm, angles.r_forearm)

    l_knee = _step_from(hip, thigh, angles.l_thigh)
    l_foot = _step_from(l_knee, shin, angles.l_shin)

    r_knee = _step_from(hip, thigh, angles.r_thigh)
    r_foot = _step_from(r_knee, shin, angles.r_shin)

    # Periodic natural eye blink (every ~3.2s for 0.14s).
    blink_phase = time_seconds % 3.2
    blink = 2.95 <= blink_phase <= 3.09

    mouth_open = 0.0
    if is_talking:
        mouth_open = max(0.0, (math.sin(time_seconds * 13.5) + 0.35) / 1.35)

    return SkeletonFrame(
        hip=hip,
        neck=neck,
        head_center=head_center,
        head_radius=head_r,
        l_shoulder=l_shoulder,
        l_elbow=l_elbow,
        l_hand=l_hand,
        r_shoulder=r_shoulder,
        r_elbow=r_elbow,
        r_hand=r_hand,
        l_knee=l_knee,
        l_foot=l_foot,
        r_knee=r_knee,
        r_foot=r_foot,
        blink=blink,
        mouth_open=mouth_open,
    )
