"""BYOK Provider Registry, capability matrix, and honest model catalog.

Only registers providers and models that have a real implemented adapter in KaaS.
Never invents API pricing or claims capabilities that an adapter does not support.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from kaytiee.config.settings import Settings
from kaytiee.core.credentials import BYOKCredentialManager


@dataclass(frozen=True)
class ModelOption:
    id: str
    label: str
    capability: str  # "text", "image", "video", "tts"
    notes: str
    pricing_status: str = "unknown"  # "unknown", "zero_local", "user_configured"


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    description: str
    requires_api_key: bool
    env_var: str | None
    capabilities: tuple[str, ...]
    models: tuple[ModelOption, ...]
    limitations: tuple[str, ...] = field(default_factory=tuple)


PROVIDER_CATALOG: dict[str, ProviderSpec] = {
    "gemini": ProviderSpec(
        id="gemini",
        name="Google Gemini Developer API",
        description=(
            "BYOK đa năng cho kịch bản, nghiên cứu sản phẩm, thiết kế nhân vật, "
            "tạo ảnh keyframe, video Omni và giọng đọc biểu cảm."
        ),
        requires_api_key=True,
        env_var="GEMINI_API_KEY",
        capabilities=("text", "image", "video", "tts"),
        models=(
            ModelOption(
                id="gemini-4-hydrogen",
                label="Gemini 4 Hydrogen (Reasoning & Structured JSON)",
                capability="text",
                notes="Model chính cho kịch bản, storyboard, phân tích sản phẩm.",
            ),
            ModelOption(
                id="gemini-2.5-flash",
                label="Gemini 2.5 Flash (Nhanh, tiết kiệm)",
                capability="text",
                notes="Phù hợp nháp nhanh nếu tài khoản có quyền truy cập.",
            ),
            ModelOption(
                id="gemini-2.5-pro",
                label="Gemini 2.5 Pro (Lập luận sâu)",
                capability="text",
                notes="Phù hợp kịch bản dài và phân tích phức tạp.",
            ),
            ModelOption(
                id="gemini-nano-banana-2.1",
                label="Gemini Nano Banana 2.1 (Image Generation)",
                capability="image",
                notes="Tạo ảnh keyframe 2D/nhân vật theo reference sheet (tốn quota ảnh).",
            ),
            ModelOption(
                id="gemini-omni-1.2-flash",
                label="Gemini Omni 1.2 Flash (AI Video Generation)",
                capability="video",
                notes="Tạo clip chuyển động AI 3s-15s từ keyframe (tốn quota video).",
            ),
            ModelOption(
                id="gemini-3.8-flash-tts",
                label="Gemini 3.8 Flash TTS (Expressive Voice)",
                capability="tts",
                notes="Giọng đọc biểu cảm đa ngôn ngữ (hỗ trợ tiếng Việt & chỉ đạo cảm xúc).",
            ),
        ),
        limitations=(
            "Cần API key riêng từ Google AI Studio (gói Gemini Advanced cá nhân "
            "không tự cấp quota Developer API).",
            "Giá API tùy thuộc biểu phí Google theo từng thời điểm; KaaS không tự bịa giá.",
            "Kiểm tra kết nối chỉ gọi GET /models/{model} (miễn phí), "
            "không tự sinh nội dung tốn phí.",
        ),
    ),
    "openai": ProviderSpec(
        id="openai",
        name="OpenAI / ChatGPT API",
        description=(
            "BYOK cho kịch bản, storyboard, dịch phụ đề tự động và gợi ý Hook bằng "
            "GPT-4o / GPT-4o-mini / o3-mini (dùng API key sk-... của bạn)."
        ),
        requires_api_key=True,
        env_var="OPENAI_API_KEY",
        capabilities=("text", "tts"),
        models=(
            ModelOption(
                id="gpt-4o-mini",
                label="GPT-4o Mini (Nhanh, tiết kiệm)",
                capability="text",
                notes="Phù hợp viết kịch bản, dịch phụ đề và gợi ý Hook nhanh.",
            ),
            ModelOption(
                id="gpt-4o",
                label="GPT-4o (Chất lượng cao)",
                capability="text",
                notes="Lập luận tốt, ngôn ngữ tự nhiên cho kịch bản bán hàng.",
            ),
            ModelOption(
                id="o3-mini",
                label="o3-mini (Reasoning)",
                capability="text",
                notes="Suy luận cấu trúc chặt chẽ.",
            ),
            ModelOption(
                id="gpt-4o-mini-tts",
                label="GPT-4o Mini TTS (Giọng đọc AI)",
                capability="tts",
                notes="Chuyển văn bản thành giọng đọc tự nhiên qua OpenAI API.",
            ),
        ),
        limitations=(
            "Cần API key riêng từ platform.openai.com (dạng sk-...); gói ChatGPT Plus "
            "web không dùng chung quota API.",
            "Hỗ trợ tự động quét danh sách model thật từ tài khoản ngay khi lưu key.",
        ),
    ),
    "local_ffmpeg": ProviderSpec(
        id="local_ffmpeg",
        name="Local Engine (FFmpeg + Vector SVG + SAPI)",
        description=(
            "Xử lý hoàn toàn trên máy của bạn: hoạt hình Vector Stickman/2D, "
            "chuyển động Keyframe, ghép phụ đề tiếng Việt, NVENC/x264 và giọng đọc SAPI dự phòng."
        ),
        requires_api_key=False,
        env_var=None,
        capabilities=("video", "tts"),
        models=(
            ModelOption(
                id="vector-fk-24fps",
                label="Vector FK Skeleton Animation (24fps cục bộ)",
                capability="video",
                notes="Hoạt hình khung xương SVG thật, chạy offline miễn phí 100%.",
                pricing_status="zero_local",
            ),
            ModelOption(
                id="ffmpeg-kenburns-motion",
                label="FFmpeg Keyframe Motion (Zoom/Pan cục bộ)",
                capability="video",
                notes="Chuyển động camera trên ảnh tĩnh (không phải AI character animation).",
                pricing_status="zero_local",
            ),
            ModelOption(
                id="windows-sapi-offline",
                label="Windows SAPI TTS (Offline dự phòng)",
                capability="tts",
                notes="Giọng đọc máy cục bộ miễn phí — không hỗ trợ điều khiển cảm xúc.",
                pricing_status="zero_local",
            ),
        ),
        limitations=(
            "Windows SAPI là giọng phẳng (flat speech), không có kiểm soát cảm xúc như Gemini TTS.",
            "Keyframe Motion chỉ tạo chuyển động camera trên ảnh tĩnh, không phải hoạt hình AI.",
        ),
    ),
    "mock": ProviderSpec(
        id="mock",
        name="Offline Mock (Demo & Kiểm thử kỹ thuật)",
        description="Bộ giả lập offline chỉ dùng để kiểm thử quy trình không tốn phí API.",
        requires_api_key=False,
        env_var=None,
        capabilities=("text", "image"),
        models=(
            ModelOption(
                id="mock-affiliate-v1",
                label="Mock Script & Storyboard (Offline Demo)",
                capability="text",
                notes="KHÔNG phải nội dung AI thật — chỉ dùng để test quy trình offline.",
                pricing_status="zero_local",
            ),
            ModelOption(
                id="mock-keyframe-v1",
                label="Mock Keyframe Placeholder (Offline Demo)",
                capability="image",
                notes="Ảnh minh họa đơn giản sinh cục bộ bằng Pillow/SVG, không phải ảnh AI.",
                pricing_status="zero_local",
            ),
        ),
        limitations=(
            "Chỉ phục vụ demo offline và kiểm thử tự động; "
            "mọi sản phẩm tạo bởi Mock đều gắn nhãn rõ ràng.",
        ),
    ),
}


def default_selected_models(config: Settings) -> dict[str, dict[str, str]]:
    return {
        "gemini": {
            "text": config.gemini_model,
            "image": config.gemini_image_model,
            "video": config.gemini_video_model,
            "tts": config.gemini_tts_model,
        },
        "openai": {
            "text": config.openai_model,
            "tts": config.openai_tts_model,
        },
        "local_ffmpeg": {
            "video": "vector-fk-24fps",
            "tts": "windows-sapi-offline",
        },
        "mock": {
            "text": "mock-affiliate-v1",
            "image": "mock-keyframe-v1",
        },
    }


def build_provider_summary(
    provider_id: str,
    *,
    config: Settings,
    credentials: BYOKCredentialManager,
    saved_prefs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec = PROVIDER_CATALOG[provider_id]
    cred_status = credentials.get_status(provider_id) if spec.requires_api_key else None
    defaults = default_selected_models(config).get(provider_id, {})
    prefs = saved_prefs or {}
    selected_models = {**defaults, **(prefs.get("selected_models") or {})}
    enabled = bool(prefs.get("enabled", True))
    custom_models = list(prefs.get("custom_models") or [])
    merged_models: list[dict[str, Any]] = [{**asdict(m), "source": "builtin"} for m in spec.models]
    seen_pairs = {(m["id"], m["capability"]) for m in merged_models}
    for cm in custom_models:
        if not isinstance(cm, dict):
            continue
        mid = str(cm.get("id") or "").strip()
        cap = str(cm.get("capability") or "text").strip()
        if not mid or (mid, cap) in seen_pairs:
            continue
        seen_pairs.add((mid, cap))
        merged_models.append(
            {
                "id": mid,
                "label": str(cm.get("label") or mid),
                "capability": cap,
                "notes": str(cm.get("notes") or "Model tùy chỉnh / đồng bộ từ API."),
                "pricing_status": str(cm.get("pricing_status") or "unknown"),
                "source": str(cm.get("source") or "custom"),
            }
        )
    return {
        "id": spec.id,
        "name": spec.name,
        "description": spec.description,
        "requires_api_key": spec.requires_api_key,
        "env_var": spec.env_var,
        "capabilities": list(spec.capabilities),
        "models": merged_models,
        "custom_models": custom_models,
        "selected_models": selected_models,
        "enabled": enabled,
        "limitations": list(spec.limitations),
        "credential": {
            "configured": cred_status.configured if cred_status else True,
            "source": cred_status.source if cred_status else "not_required",
            "masked_hint": cred_status.masked_hint if cred_status else None,
            "writable": cred_status.writable if cred_status else False,
            "storage_backend": credentials.backend_name,
        },
        "last_test": {
            "ok": prefs.get("last_test_ok"),
            "status": prefs.get("last_test_status"),
            "message": prefs.get("last_test_message"),
            "tested_at": prefs.get("last_test_at"),
        },
        "custom_pricing": prefs.get("custom_pricing") or {},
    }
