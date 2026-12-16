from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import pytest
from pydantic import SecretStr

from kaytiee.config.settings import Settings
from kaytiee.modules.animation import CharacterLibrary, build_character_sheet_svg
from kaytiee.modules.animation.rasterizer import render_scene_frame_rgb24
from kaytiee.modules.animation.schemas import (
    AspectRatio,
    BodyShape,
    CharacterSpec,
    CharacterSpecies,
    CharacterStyle,
    EyeStyle,
    HairStyle,
    HeadShape,
    OutfitStyle,
    StoryboardScene,
    VisualStylePreset,
)
from kaytiee.modules.content.extractor import FetchedPage, _validate_public_url
from kaytiee.modules.content.product_library import ProductLibrary
from kaytiee.modules.voice import (
    DeliveryStyle,
    GeminiTTSProvider,
    VoiceDirectionPlan,
    VoiceProfileLibrary,
    VoiceSegment,
)
from kaytiee.providers.ai.gemini import HttpResult
from kaytiee.skills import SkillLoader, SkillsRegistry, SkillStage, VideoStyle


def _make_tiny_wav_bytes(duration_s: float = 0.5, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * duration_s))
    return buf.getvalue()


def test_18_skills_registry_and_dependency_resolution():
    registry = SkillsRegistry()
    manifests = registry.list_manifests()
    assert len(manifests) >= 18
    ids = {m.id for m in manifests}
    assert {
        "storytelling",
        "scriptwriting",
        "product-research",
        "character-design",
        "character-consistency",
        "character-acting",
        "scene-composition",
        "vector-animation",
        "video-editing",
        "expressive-voice-direction",
        "subtitle-generation",
    }.issubset(ids)

    loader = SkillLoader(registry)
    char_skills = loader.load_for(video_style=VideoStyle.CUSTOM, stage=SkillStage.CHARACTER)
    loaded_ids = [s.manifest.id for s in char_skills]
    assert "character-consistency" in loaded_ids
    assert "character-design" in loaded_ids


def test_product_url_ssrf_port_downgrade_conflicts_and_library(tmp_path: Path):
    # Unsafe port & HTTPS downgrade blocked
    assert _validate_public_url("https://example.com:8443/p") is not None
    assert _validate_public_url("http://example.com/p", require_https=True) is not None
    assert _validate_public_url("http://127.0.0.1/admin") is not None

    html = """
    <html>
      <head>
        <title>Smart Mug Pro</title>
        <link rel="canonical" href="https://shop.example.com/smart-mug">
        <meta property="og:site_name" content="MugStore">
        <meta property="og:image" content="https://shop.example.com/img1.jpg">
        <meta name="twitter:image" content="https://shop.example.com/img2.jpg">
        <meta property="product:price:amount" content="599000">
        <meta property="product:price:currency" content="VND">
        <script type="application/ld+json">
          {"@type": "Product", "name": "Smart Mug Pro", "brand": {"name": "ThermoLab"},
           "offers": {"price": "499000", "priceCurrency": "VND"}}
        </script>
      </head>
      <body><p>Temperature-controlled smart mug with USB-C dock.</p></body>
    </html>
    """
    lib = ProductLibrary(tmp_path)
    saved = lib.import_from_url(
        product_url="https://shop.example.com/smart-mug?ref=1",
        fetcher=lambda u, t: FetchedPage(200, u, "text/html", html),
    )
    assert saved.name == "Smart Mug Pro"
    assert saved.canonical_url == "https://shop.example.com/smart-mug"
    assert saved.merchant == "MugStore"
    assert len(saved.images) == 2
    assert len(saved.conflicts) == 1
    assert saved.conflicts[0]["field"] == "price"
    assert lib.get(saved.id) is not None


def test_universal_character_studio_non_stickman_revision_duplicate_and_multi_aspect(
    tmp_path: Path,
):
    lib = CharacterLibrary(tmp_path)
    ids = {c.id for c in lib.list_characters()}
    assert {"kay_explainer", "milo_cartoon", "robo_spark"}.issubset(ids)

    # Create a custom Cat Mascot (non-stickman)
    cat = CharacterSpec(
        id="mochi_cat",
        name="Mochi",
        role="Playful Cat Mascot Host",
        style=CharacterStyle.MASCOT,
        species_type=CharacterSpecies.ANIMAL,
        visual_style=VisualStylePreset.BRAND_MASCOT,
        head_shape=HeadShape.CAT_EARS,
        body_shape=BodyShape.ROUND_MASCOT,
        hair_style=HairStyle.NONE,
        eye_style=EyeStyle.ANIME_SPARKLE,
        outfit_style=OutfitStyle.HOODIE,
    )
    saved, svg_path = lib.save(cat)
    assert svg_path.is_file()
    sheet = build_character_sheet_svg(saved)
    assert "Sad / Think" in sheet and "Angry / React" in sheet

    # Revise with version bump + history
    revised, _ = lib.revise("mochi_cat", {"name": "Mochi v2"}, note="Renamed host")
    assert revised.version == 2
    assert len(revised.version_history) == 1

    # Duplicate & reference image upload
    cloned, _ = lib.duplicate("mochi_cat", new_name="Mochi Clone")
    assert cloned.id != "mochi_cat"
    import struct
    import zlib

    ihdr = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    raw_rows = (b"\x00" + b"\x40\x80\xc0" * 16) * 16
    idat = zlib.compress(raw_rows)

    def _png_chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    valid_png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    with_ref, ref_path = lib.save_reference_image("mochi_cat", "ref.png", valid_png)
    assert ref_path.is_file()
    assert len(with_ref.reference_images) == 1

    # Render multi-character landscape 16:9 and square 1:1 frames
    spark = lib.get("robo_spark")
    assert spark is not None
    scene = StoryboardScene(
        scene_index=1,
        narration="Hello!",
        on_screen_text="Two Characters",
        secondary_character_id="robo_spark",
    )
    for ratio in (AspectRatio.PORTRAIT_9_16, AspectRatio.LANDSCAPE_16_9, AspectRatio.SQUARE_1_1):
        w, h = ratio.internal_dimensions()
        frame = render_scene_frame_rgb24(
            scene=scene,
            character=revised,
            secondary_character=spark,
            scene_progress=0.5,
            total_progress=0.25,
            time_seconds=1.0,
            width=w,
            height=h,
        )
        assert len(frame) == w * h * 3


def test_expressive_voice_engine_gemini_tts_and_preview_api(tmp_path: Path):
    voice_lib = VoiceProfileLibrary(tmp_path)
    profiles = voice_lib.list_profiles()
    assert any(p.id == "vi_energetic_kore" and p.expressive_supported for p in profiles)
    assert any(p.id == "offline_windows_sapi" and not p.expressive_supported for p in profiles)

    wav_bytes = _make_tiny_wav_bytes(0.75)
    b64_wav = base64.b64encode(wav_bytes).decode("ascii")
    captured: dict = {}

    def fake_tts_transport(url, headers, body, timeout):
        captured["url"] = url
        captured["body"] = json.loads(body.decode("utf-8"))
        return HttpResult(
            200,
            json.dumps(
                {
                    "id": "tts_1",
                    "status": "completed",
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "audio", "mime_type": "audio/wav", "data": b64_wav}
                            ],
                        }
                    ],
                }
            ),
        )

    provider = GeminiTTSProvider(
        api_key=SecretStr("AIzaSyFakeVoiceTestKey12345678901234"),
        base_url="https://generativelanguage.googleapis.com/v1",
        transport=fake_tts_transport,
    )
    profile = voice_lib.get("vi_energetic_kore")
    assert profile is not None
    plan = VoiceDirectionPlan(
        language="vi",
        segments=[
            VoiceSegment(
                segment_index=1,
                spoken_text="Xin chào Kaytiee!",
                emotion="cheerful and bright",
                delivery_style=DeliveryStyle.ENERGETIC,
            )
        ],
    )
    out_wav = tmp_path / "out.wav"
    res = provider.synthesize(plan, profile, out_wav)
    assert captured["url"].endswith("/v1beta/interactions")
    assert captured["body"]["response_format"] == {"type": "audio"}
    assert res.expressive is True
    assert res.duration_seconds == 0.75

    # Test /api/voices/preview + /api/characters/manual + /api/products
    fastapi = pytest.importorskip("fastapi")
    _ = fastapi
    from fastapi.testclient import TestClient

    from kaytiee.api.app import create_app

    settings = Settings(
        home=tmp_path,
        storage_dir=tmp_path / "storage",
        log_to_file=False,
        gemini_api_key=SecretStr("AIzaSyFakeVoiceApiKey123456789012345"),
    )
    with TestClient(create_app(settings, gemini_transport=fake_tts_transport)) as client:
        v_list = client.get("/api/voices")
        assert v_list.status_code == 200 and v_list.json()["count"] >= 4

        prev = client.post(
            "/api/voices/preview",
            json={"text": "Xin chào!", "voice_profile_id": "vi_energetic_kore"},
        )
        assert prev.status_code == 200
        assert prev.headers["content-type"] == "audio/wav"
        assert prev.headers["x-kaytiee-voice-expressive"] == "true"

        c_resp = client.post(
            "/api/characters/manual",
            json={"name": "Nova Bot", "style": "robot", "head_shape": "robot_box"},
        )
        assert c_resp.status_code == 201
        cid = c_resp.json()["id"]
        assert client.put(f"/api/characters/{cid}", json={"name": "Nova Bot v2"}).status_code == 200
        assert client.post(f"/api/characters/{cid}/duplicate").status_code == 201
        assert client.delete(f"/api/characters/{cid}").status_code == 200
