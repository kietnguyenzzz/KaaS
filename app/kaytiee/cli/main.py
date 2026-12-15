"""Command-line entry point: `python -m kaytiee <command>`."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from pydantic import ValidationError

from kaytiee import __version__
from kaytiee.config.settings import (
    AIProviderName,
    Settings,
    VideoEncoderPreference,
    load_settings,
)
from kaytiee.core.errors import KaytieeError, VideoInputError
from kaytiee.core.logging import get_logger, setup_logging, shutdown_logging
from kaytiee.models.common import Market, Platform
from kaytiee.models.review import ReviewStatus
from kaytiee.modules.content.bridge import (
    build_render_job_from_package,
    load_content_package,
    review_content_package,
    save_content_package,
)
from kaytiee.modules.content.schemas import ContentLanguage, ProductInput
from kaytiee.modules.content.service import generate_content_package
from kaytiee.modules.video.pipeline import render_video
from kaytiee.modules.video.schemas import MediaAsset, OutputConfig, RenderJob
from kaytiee.providers.ai.factory import create_ai_provider
from kaytiee.services.environment import CheckStatus, run_healthcheck

_SYMBOL = {CheckStatus.OK: "[OK]  ", CheckStatus.WARN: "[WARN]", CheckStatus.FAIL: "[FAIL]"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kaytiee", description="KaaS — AI Creative Studio (kaytiee CLI)"
    )
    parser.add_argument("--version", action="version", version=f"kaytiee {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    hc = sub.add_parser("healthcheck", help="Validate the local environment")
    hc.add_argument("--json", action="store_true", help="Machine-readable output")
    hc.add_argument("--no-gpu-test", action="store_true", help="Skip the NVENC encode test")

    rd = sub.add_parser("render", help="Render a vertical 1080x1920 MP4 from local assets")
    rd.add_argument(
        "--asset",
        action="append",
        required=True,
        help="Path to a local image or video asset (repeat for multiple assets)",
    )
    rd.add_argument(
        "--asset-duration",
        type=float,
        default=None,
        help="Duration in seconds for image assets (default: 4.0)",
    )
    rd.add_argument("--audio", default=None, help="Path to a local audio file")
    rd.add_argument("--subtitle", default=None, help="Path to a local UTF-8 .srt subtitle file")
    rd.add_argument("--output", required=True, help="Output .mp4 path inside the workspace")
    rd.add_argument(
        "--encoder",
        choices=[e.value for e in VideoEncoderPreference],
        default=None,
        help="Video encoder: auto, h264_nvenc, or libx264 (defaults to KAYTIEE_VIDEO_ENCODER)",
    )
    rd.add_argument("--width", type=int, default=1080, help="Output width (default: 1080)")
    rd.add_argument("--height", type=int, default=1920, help="Output height (default: 1920)")
    rd.add_argument("--fps", type=int, default=30, help="Output frame rate (default: 30)")
    rd.add_argument("--project", default="default", help="Project name for logging/metadata")
    rd.add_argument("--product-name", default=None, help="Optional product name")
    rd.add_argument("--script", default=None, help="Optional script text")
    rd.add_argument(
        "--package",
        default=None,
        help="Optional saved ContentPackage JSON (requires human approval unless --allow-draft)",
    )
    rd.add_argument(
        "--allow-draft",
        action="store_true",
        help="Allow rendering a preview from an unapproved ContentPackage",
    )
    rd.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    gen = sub.add_parser(
        "generate", help="Generate structured affiliate research, hooks, script, and captions"
    )
    gen.add_argument("--product-name", required=True, help="Product name to research")
    gen.add_argument("--product-url", default=None, help="Optional official product URL")
    gen.add_argument("--niche", default="technology", help="Product niche (default: technology)")
    gen.add_argument(
        "--market",
        choices=[m.value for m in Market],
        default=Market.VN.value,
        help="Target market: vn or international (default: vn)",
    )
    gen.add_argument(
        "--language",
        choices=[lang.value for lang in ContentLanguage],
        default=ContentLanguage.VI.value,
        help="Output language: vi or en (default: vi)",
    )
    gen.add_argument("--notes", default=None, help="Optional unverified operator notes")
    gen.add_argument(
        "--platform",
        action="append",
        choices=[p.value for p in Platform],
        default=None,
        help="Target platform (repeat for multiple; defaults to all 4 platforms)",
    )
    gen.add_argument(
        "--provider",
        choices=[p.value for p in AIProviderName],
        default=None,
        help="AI provider override: mock or gemini (defaults to KAYTIEE_AI_PROVIDER)",
    )
    gen.add_argument(
        "--save",
        default=None,
        help="Save generated ContentPackage JSON to this path inside the workspace",
    )
    gen.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    web = sub.add_parser("web", help="Start the local browser dashboard (requires the web extra)")
    web.add_argument("--port", type=int, default=8000, help="Local dashboard port (default: 8000)")

    rev = sub.add_parser("review", help="Record a human review decision on a saved ContentPackage")
    rev.add_argument("--package", required=True, help="Path to saved ContentPackage JSON")
    rev.add_argument(
        "--action",
        required=True,
        choices=["approve", "request-changes"],
        help="Human review decision",
    )
    rev.add_argument("--reviewer", required=True, help="Human reviewer name")
    rev.add_argument("--note", default=None, help="Review note (required for request-changes)")
    rev.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    sk = sub.add_parser("skills", help="List audited local Skills registered for Gemini")
    sk.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    anim = sub.add_parser(
        "animate",
        help="Generate a multi-style storyboard and optionally render an animated 9:16 MP4",
    )
    anim.add_argument("--topic", required=True, help="Topic or product for the animated video")
    anim.add_argument(
        "--style",
        default="stickman_explainer",
        choices=[
            "stickman_explainer",
            "product_ad",
            "stickman_storytelling",
            "2d_cartoon",
            "general_explainer",
            "custom",
        ],
        help="Video style (default: stickman_explainer)",
    )
    anim.add_argument(
        "--aspect-ratio",
        default="9:16",
        choices=["9:16", "16:9", "1:1"],
        help="Video aspect ratio (default: 9:16)",
    )
    anim.add_argument(
        "--voice-profile",
        default=None,
        help="Optional VoiceProfile ID (e.g. vi_energetic_kore, offline_windows_sapi)",
    )
    anim.add_argument(
        "--character",
        default="kay_explainer",
        help="Reusable character ID from Character Library (default: kay_explainer)",
    )
    anim.add_argument(
        "--language",
        choices=[lang.value for lang in ContentLanguage],
        default=ContentLanguage.VI.value,
    )
    anim.add_argument(
        "--provider",
        choices=[p.value for p in AIProviderName],
        default=None,
        help="AI provider override: mock or gemini",
    )
    anim.add_argument("--output", default=None, help="Optional output .mp4 path inside workspace")
    anim.add_argument(
        "--render-mode",
        choices=["vector", "keyframe_motion", "omni_video"],
        default="vector",
        help=(
            "Render engine: vector (offline 2D), keyframe_motion (AI 2D + FFmpeg motion), "
            "or omni_video (Gemini Omni 1.2 Flash)"
        ),
    )
    anim.add_argument(
        "--hook-banner",
        default=None,
        help="Optional bold upper-third hook banner text for short-form Reels/Shorts",
    )
    anim.add_argument(
        "--allow-draft",
        action="store_true",
        help="Allow rendering preview MP4 before human review approval",
    )
    anim.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    wk = sub.add_parser("worker", help="Run the durable render job worker")
    wk.add_argument(
        "--once",
        action="store_true",
        help="Process at most one queued job and exit",
    )

    db_cmd = sub.add_parser("db", help="Database diagnostics and Laragon MySQL migrations")
    db_cmd.add_argument(
        "db_action",
        choices=["check", "migrate", "migrate-from-sqlite"],
        help="check connectivity, run versioned migrations, or migrate SQLite -> MySQL",
    )
    db_cmd.add_argument("--json", action="store_true", help="Machine-readable JSON output")
    return parser


def _cmd_healthcheck(settings: Settings, args: argparse.Namespace) -> int:
    results = run_healthcheck(settings, gpu_test=not args.no_gpu_test)
    if args.json:
        print(json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"{_SYMBOL[r.status]} {r.name:<14} {r.detail}")
    failed = [r for r in results if r.status is CheckStatus.FAIL]
    if not args.json:
        print(f"\n{'FAILED' if failed else 'HEALTHY'}: {len(failed)} failing check(s)")
    return 1 if failed else 0


def _cmd_render(settings: Settings, args: argparse.Namespace) -> int:
    encoder_pref = (
        VideoEncoderPreference(args.encoder) if args.encoder is not None else settings.video_encoder
    )
    try:
        assets = [MediaAsset(path=Path(p), duration=args.asset_duration) for p in args.asset]
        out_cfg = OutputConfig(
            width=args.width,
            height=args.height,
            fps=args.fps,
            encoder=encoder_pref,
        )
        if args.package:
            pkg = load_content_package(args.package, settings.home.resolve())
            job = build_render_job_from_package(
                pkg,
                assets=assets,
                output_path=Path(args.output),
                audio_path=Path(args.audio) if args.audio else None,
                subtitle_path=Path(args.subtitle) if args.subtitle else None,
                output_config=out_cfg,
                require_approved=not args.allow_draft,
            )
        else:
            job = RenderJob(
                project_name=args.project,
                product_name=args.product_name,
                script_text=args.script,
                assets=assets,
                audio_path=Path(args.audio) if args.audio else None,
                subtitle_path=Path(args.subtitle) if args.subtitle else None,
                output_path=Path(args.output),
                output=out_cfg,
            )
    except ValidationError as exc:
        raise VideoInputError(f"Invalid render job specification:\n{exc}") from exc

    result = render_video(job, settings)
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        p = result.probe
        audio_info = p.audio_codec or "none"
        fb_note = " (fallback from h264_nvenc)" if result.fallback_used else ""
        print(f"[OK] Rendered: {result.output_path}")
        print(f"     Encoder : {result.encoder_used}{fb_note}")
        print(f"     Video   : {p.video_codec} {p.width}x{p.height} @ {p.fps} fps")
        print(f"     Audio   : {audio_info}")
        print(f"     Duration: {p.duration}s | Size: {p.size_bytes:,} bytes")
    return 0


def _cmd_generate(settings: Settings, args: argparse.Namespace) -> int:
    provider_override = AIProviderName(args.provider) if args.provider else None
    platforms = [Platform(p) for p in args.platform] if args.platform else None
    try:
        input_kwargs: dict[str, object] = {
            "product_name": args.product_name,
            "product_url": args.product_url,
            "niche": args.niche,
            "market": Market(args.market),
            "language": ContentLanguage(args.language),
            "notes": args.notes,
        }
        if platforms is not None:
            input_kwargs["platforms"] = platforms
        product_input = ProductInput(**input_kwargs)  # type: ignore[arg-type]
    except ValidationError as exc:
        raise VideoInputError(f"Invalid product input:\n{exc}") from exc

    provider = create_ai_provider(settings, override_provider=provider_override)
    package = generate_content_package(product_input, provider)

    saved_path: Path | None = None
    if args.save:
        saved_path = save_content_package(package, args.save, settings.home.resolve())

    if args.json:
        print(package.model_dump_json(indent=2))
    else:
        print(f"[OK] Content Package : {package.id}")
        print(f"     Product         : {package.research.product_name}")
        print(f"     Provider / Model: {provider.provider_name} / {provider.model_name}")
        print(f"     Review Status   : {package.project.status} (human approval required)")
        print(
            f"     Facts           : {len(package.research.verified_facts)} verified, "
            f"{len(package.research.unverified_claims)} unverified/unavailable"
        )
        print(f"     Hooks           : {len(package.hooks)} | Primary: {package.hooks[0].text}")
        print(f"     Platforms       : {', '.join(c.platform.value for c in package.captions)}")
        if saved_path is not None:
            print(f"     Saved JSON      : {saved_path}")
    return 0


def _cmd_review(settings: Settings, args: argparse.Namespace) -> int:
    root = settings.home.resolve()
    package = load_content_package(args.package, root)
    target = ReviewStatus.APPROVED if args.action == "approve" else ReviewStatus.CHANGES_REQUESTED
    updated = review_content_package(
        package,
        target_status=target,
        reviewer_name=args.reviewer,
        note=args.note,
    )
    saved = save_content_package(updated, args.package, root)
    if args.json:
        print(updated.model_dump_json(indent=2))
    else:
        print(f"[OK] Package {updated.id} -> {updated.project.status} by {args.reviewer}")
        print(f"     Updated: {saved}")
    return 0


def _cmd_skills(args: argparse.Namespace) -> int:
    from kaytiee.skills import SkillsRegistry

    manifests = SkillsRegistry().list_manifests()
    if args.json:
        print(
            json.dumps([m.model_dump(mode="json") for m in manifests], ensure_ascii=False, indent=2)
        )
    else:
        for m in manifests:
            styles = ", ".join(s.value for s in m.supported_styles)
            print(f"[SKILL] {m.id:<24} v{m.version} ({m.pipeline_stage.value}) -> {styles}")
    return 0


def _cmd_animate(settings: Settings, args: argparse.Namespace) -> int:
    from kaytiee.modules.animation import (
        CharacterLibrary,
        StoryboardStore,
        generate_storyboard,
        render_storyboard_video,
    )
    from kaytiee.modules.animation.schemas import AspectRatio, RenderMode
    from kaytiee.modules.video.assembler import assemble_studio_video
    from kaytiee.modules.voice import VoiceProfileLibrary
    from kaytiee.skills import VideoStyle

    lib = CharacterLibrary(settings.storage_root)
    character = lib.get(args.character)
    if character is None:
        raise VideoInputError(
            f"Character '{args.character}' not found. Available: "
            f"{[c.id for c in lib.list_characters()]}"
        )
    voice_prof = None
    if args.voice_profile:
        voice_prof = VoiceProfileLibrary(settings.storage_root).get(args.voice_profile)
        if voice_prof is None:
            raise VideoInputError(f"Voice profile '{args.voice_profile}' not found.")

    provider_override = AIProviderName(args.provider) if args.provider else None
    provider = create_ai_provider(settings, override_provider=provider_override)
    sb = generate_storyboard(
        topic=args.topic,
        video_style=VideoStyle(args.style),
        character=character,
        language=ContentLanguage(args.language),
        provider=provider,
        aspect_ratio=AspectRatio(args.aspect_ratio),
        voice_profile_id=voice_prof.id if voice_prof else None,
    )
    sb_store = StoryboardStore(settings.storage_root)
    sb_path = sb_store.save(sb)

    render_res = None
    render_mode = RenderMode(args.render_mode)
    if args.output:
        if render_mode is RenderMode.VECTOR:
            render_res = render_storyboard_video(
                sb,
                character,
                settings,
                output_path=Path(args.output),
                voice_profile=voice_prof,
                require_approved=not args.allow_draft,
            )
        else:
            use_live = provider_override is AIProviderName.GEMINI or (
                provider_override is None and settings.ai_provider is AIProviderName.GEMINI
            )
            render_res = assemble_studio_video(
                sb,
                character,
                settings,
                output_path=Path(args.output),
                render_mode=render_mode,
                voice_profile=voice_prof,
                hook_banner_text=args.hook_banner,
                use_live_gemini=use_live,
                require_approved=not args.allow_draft,
            )

    if args.json:
        payload = {
            "storyboard": sb.model_dump(mode="json"),
            "storyboard_path": str(sb_path),
            "render": render_res.model_dump(mode="json") if render_res else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[OK] Storyboard : {sb.id} ({sb.video_style.value})")
        print(f"     Character  : {character.name} ({character.id})")
        print(f"     Provider   : {sb.provider} / {sb.model}")
        print(f"     Scenes     : {len(sb.scenes)} ({sb.total_duration_seconds}s)")
        print(f"     Status     : {sb.status.value}")
        if render_res is not None:
            p = render_res.qa.probe
            print(f"     Rendered   : {render_res.output_path}")
            if hasattr(render_res, "total_frames"):
                print(
                    f"     Video QA   : {'PASS' if render_res.qa.passed else 'FAIL'} "
                    f"({p.width}x{p.height} @ {p.fps}fps, {render_res.total_frames} frames, "
                    f"voice={render_res.voice_engine})"
                )
            else:
                print(
                    f"     Studio Pipe: mode={render_res.render_mode} | "
                    f"image={render_res.image_provider} | video={render_res.video_provider}"
                )
                print(
                    f"     Video QA   : {'PASS' if render_res.qa.passed else 'FAIL'} "
                    f"({p.width}x{p.height} @ {p.fps}fps, voice={render_res.voice_engine})"
                )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        settings = load_settings()
    except ValidationError as exc:
        print(f"Configuration error:\n{exc}", file=sys.stderr)
        return 2

    log_dir = settings.logs_dir if settings.log_to_file else None
    try:
        setup_logging(settings.log_level, log_dir)
        get_logger("cli").info("command start", extra={"command": args.command})
        if args.command == "healthcheck":
            return _cmd_healthcheck(settings, args)
        if args.command == "render":
            return _cmd_render(settings, args)
        if args.command == "generate":
            return _cmd_generate(settings, args)
        if args.command == "review":
            return _cmd_review(settings, args)
        if args.command == "skills":
            return _cmd_skills(args)
        if args.command == "animate":
            return _cmd_animate(settings, args)
        if args.command == "db":
            from kaytiee.api.store import LocalStore
            from kaytiee.db import check_database_connection, migrate_sqlite_to_mysql
            from kaytiee.db.database import open_mysql_connection, parse_mysql_url

            settings.ensure_directories()
            if args.db_action == "check":
                res = check_database_connection(settings)
                if args.json:
                    print(json.dumps(asdict(res), ensure_ascii=False, indent=2))
                else:
                    tag = "[OK]  " if res.ok else "[FAIL]"
                    print(f"{tag} {res.dialect:<8} {res.target}")
                    print(f"       {res.message}")
                return 0 if res.ok else 1
            if args.db_action == "migrate":
                raw_url = (
                    settings.database_url.get_secret_value()
                    if settings.database_url is not None
                    else None
                )
                store = LocalStore(settings.storage_root / "kaytiee.sqlite3", database_url=raw_url)
                print(
                    f"[OK] Schema migrations verified for {store.dialect} "
                    f"({settings.masked_database_url})."
                )
                return 0
            if args.db_action == "migrate-from-sqlite":
                raw_url = (
                    settings.database_url.get_secret_value().strip()
                    if settings.database_url is not None
                    else ""
                )
                if not raw_url.lower().startswith(("mysql://", "mysql+pymysql://")):
                    print(
                        "Error: Set KAYTIEE_DATABASE_URL=mysql+pymysql://... in .env first.",
                        file=sys.stderr,
                    )
                    return 2
                cfg = parse_mysql_url(raw_url)
                conn = open_mysql_connection(cfg)
                try:
                    report = migrate_sqlite_to_mysql(
                        settings.storage_root / "kaytiee.sqlite3", conn
                    )
                finally:
                    conn.close()
                if args.json:
                    print(json.dumps(report, ensure_ascii=False, indent=2))
                else:
                    print(f"[OK] Backup created: {report['backup_path']}")
                    for tbl, counts in report["tables"].items():
                        print(
                            f"     {tbl:<18} source={counts['source']} "
                            f"migrated={counts['migrated']} dest={counts['destination_total']}"
                        )
                return 0
        if args.command == "worker":
            from kaytiee.api.store import LocalStore
            from kaytiee.core.credentials import BYOKCredentialManager
            from kaytiee.services.job_worker import DurableJobWorker

            settings.ensure_directories()
            store = LocalStore(settings.storage_root / "kaytiee.sqlite3")
            creds = BYOKCredentialManager(env_fallbacks={"gemini": settings.gemini_api_key})
            worker = DurableJobWorker(store=store, config=settings, credentials=creds)
            if args.once:
                processed = worker.run_once()
                print("Processed 1 queued job." if processed else "No queued jobs.")
                return 0
            print("KaaS durable render worker started. Press Ctrl+C to stop.")
            worker.start()
            try:
                import time

                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                worker.stop()
            return 0
        if args.command == "web":
            import uvicorn

            uvicorn.run(
                "kaytiee.api.app:create_app",
                factory=True,
                host="127.0.0.1",
                port=args.port,
                reload=False,
                log_level=settings.log_level.lower(),
            )
            return 0
        return 2  # unreachable: argparse enforces known commands
    except KaytieeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        shutdown_logging()
