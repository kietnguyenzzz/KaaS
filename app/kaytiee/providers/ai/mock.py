"""Offline deterministic AI provider for local development and automated testing.

Follows the same provenance rules as live providers: never fabricates prices, specifications,
reviews, warranties, or personal usage experiences.
"""

from __future__ import annotations

import json
import time
from typing import Any

from kaytiee.core.errors import AIResponseError
from kaytiee.core.logging import get_logger
from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse

log = get_logger("ai.mock")

_SENSITIVE_MISSING_FIELDS = ("price", "specifications", "warranty", "customer_reviews")


class MockAIProvider(AIProvider):
    """Deterministic offline provider supporting Vietnamese (`vi`) and English (`en`)."""

    def __init__(self, model: str = "mock-affiliate-v1") -> None:
        self._model = model
        self.requests: list[AIRequest] = []

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return self._model

    def generate_structured(self, request: AIRequest) -> AIResponse:
        started = time.perf_counter()
        self.requests.append(request)

        handler = {
            "product_research": self._mock_research,
            "hook_generation": self._mock_hooks,
            "script_generation": self._mock_script,
            "caption_generation": self._mock_captions,
            "character_design": self._mock_character_design,
            "storyboard_generation": self._mock_storyboard,
        }.get(request.prompt_name)
        if handler is None:
            raise AIResponseError(f"MockAIProvider does not support prompt {request.prompt_name!r}")

        payload = handler(request)
        raw_text = json.dumps(payload, ensure_ascii=False)
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))

        log.info(
            "ai request complete",
            extra={
                "provider": self.provider_name,
                "model": self.model_name,
                "prompt_name": request.prompt_name,
                "prompt_version": request.prompt_version,
                "status": "ok",
                "attempts": 1,
                "latency_ms": latency_ms,
            },
        )
        return AIResponse(
            raw_text=raw_text,
            parsed_json=payload,
            provider=self.provider_name,
            model=self.model_name,
            attempts=1,
            latency_ms=latency_ms,
            input_tokens=0,
            output_tokens=0,
        )

    def _mock_research(self, request: AIRequest) -> dict[str, Any]:
        ctx = request.context
        name = str(ctx.get("product_name", "Sản phẩm"))
        niche = str(ctx.get("niche", "technology"))
        lang = request.language
        provided_facts: list[dict[str, Any]] = list(ctx.get("provided_facts", []))
        provided_fields = {f.get("field", "").lower() for f in provided_facts}

        unverified: list[dict[str, Any]] = []
        for field_name in _SENSITIVE_MISSING_FIELDS:
            if field_name not in provided_fields:
                note = (
                    "Chưa có dữ liệu nguồn xác thực; không tự bịa."
                    if lang == "vi"
                    else "No verified source provided; marked unavailable instead of fabricated."
                )
                unverified.append(
                    {
                        "field": field_name,
                        "value": None,
                        "status": "unavailable",
                        "source_url": None,
                        "note": note,
                    }
                )

        if ctx.get("notes"):
            unverified.append(
                {
                    "field": "operator_notes",
                    "value": str(ctx["notes"]),
                    "status": "unverified",
                    "source_url": None,
                    "note": (
                        "Ghi chú do người vận hành cung cấp, chưa gắn nguồn xác thực."
                        if lang == "vi"
                        else "Operator-supplied note without a verified source URL."
                    ),
                }
            )

        if lang == "en":
            return {
                "product_name": name,
                "summary": (
                    f"Initial research brief for {name} in the {niche} niche. "
                    "Only facts backed by recorded sources are marked verified; "
                    "missing commercial details remain explicitly unavailable."
                ),
                "verified_facts": provided_facts,
                "unverified_claims": unverified,
                "target_audience": [
                    f"Shoppers comparing options in the {niche} category",
                    "Viewers looking for concise, transparent product overviews",
                ],
                "benefits": [
                    f"Addresses everyday needs within the {niche} segment (pending verification)",
                    "Suitable for structured short-form comparison content",
                ],
                "limitations": [
                    "Pricing, exact specifications, and warranty terms require source verification",
                    "No first-hand usage test data is available",
                ],
            }

        return {
            "product_name": name,
            "summary": (
                f"Bản tổng hợp nghiên cứu ban đầu cho {name} trong nhóm {niche}. "
                "Chỉ giữ trạng thái đã xác minh cho thông tin có nguồn cụ thể; "
                "các dữ liệu còn thiếu được đánh dấu chưa có để tránh bịa đặt."
            ),
            "verified_facts": provided_facts,
            "unverified_claims": unverified,
            "target_audience": [
                f"Người đang tìm hiểu và so sánh sản phẩm nhóm {niche}",
                "Người xem thích nội dung tóm tắt nhanh, minh bạch nguồn thông tin",
            ],
            "benefits": [
                f"Phù hợp chủ đề nội dung hữu ích trong nhóm {niche} (cần đối chiếu nguồn)",
                "Dễ triển khai theo cấu trúc so sánh ưu và nhược điểm rõ ràng",
            ],
            "limitations": [
                "Chưa có nguồn xác thực về giá bán, thông số kỹ thuật và chính sách bảo hành",
                "Không có dữ liệu trải nghiệm sử dụng trực tiếp của người tạo nội dung",
            ],
        }

    def _mock_hooks(self, request: AIRequest) -> dict[str, Any]:
        name = str(request.context.get("product_name", "Sản phẩm"))
        if request.language == "en":
            return {
                "hooks": [
                    {
                        "angle": "question",
                        "text": f"Considering {name}? Check these 3 facts before you buy.",
                    },
                    {
                        "angle": "transparency",
                        "text": f"What we actually know (and still need to verify) about {name}.",
                    },
                    {
                        "angle": "comparison",
                        "text": f"Is {name} right for your setup? Quick breakdown in 30 seconds.",
                    },
                ]
            }
        return {
            "hooks": [
                {
                    "angle": "cau_hoi",
                    "text": f"Đang cân nhắc {name}? Xem nhanh 3 điểm cần kiểm tra trước khi mua.",
                },
                {
                    "angle": "minh_bach",
                    "text": (
                        f"Tổng hợp thông tin rõ ràng về {name}: "
                        "điểm đáng chú ý và điểm cần kiểm chứng."
                    ),
                },
                {
                    "angle": "so_sanh",
                    "text": f"{name} phù hợp với ai? Tóm tắt nhanh trong 30 giây.",
                },
            ]
        }

    def _mock_script(self, request: AIRequest) -> dict[str, Any]:
        name = str(request.context.get("product_name", "Sản phẩm"))
        hook = str(request.context.get("primary_hook", ""))
        if request.language == "en":
            intro = hook or f"Here is a quick, transparent overview of {name}."
            points = [
                f"First, clarify who {name} is intended for based on available product details.",
                (
                    "Second, always verify current pricing, specs, and warranty "
                    "on the official listing."
                ),
                "Third, compare alternatives in the same category before deciding.",
            ]
            limitations = (
                "Note: this summary is based on collected product information, "
                "not a personal hands-on test."
            )
            cta = "Check the official link in the description to verify up-to-date details."
            disclosure = (
                "Affiliate disclosure: This post may contain affiliate links; "
                "we may earn a commission at no extra cost to you."
            )
        else:
            intro = hook or f"Cùng điểm nhanh thông tin đáng chú ý về {name}."
            points = [
                f"Thứ nhất, xác định nhu cầu sử dụng thực tế xem {name} có phù hợp với bạn không.",
                (
                    "Thứ hai, đối chiếu trực tiếp giá bán, thông số kỹ thuật và bảo hành "
                    "tại trang sản phẩm chính thức."
                ),
                "Thứ ba, so sánh với các lựa chọn cùng phân khúc trước khi quyết định.",
            ]
            limitations = (
                "Lưu ý minh bạch: nội dung tổng hợp từ thông tin sản phẩm hiện có, "
                "không phải đánh giá từ trải nghiệm sử dụng cá nhân."
            )
            cta = "Xem liên kết sản phẩm để tự đối chiếu thông số và giá mới nhất."
            disclosure = (
                "Thông báo tiếp thị liên kết: Bài viết có thể chứa affiliate link; "
                "chúng tôi có thể nhận hoa hồng mà không làm tăng chi phí của bạn."
            )

        full_text = "\n".join([intro, *points, limitations, cta])
        return {
            "intro": intro,
            "body_points": points,
            "limitations_note": limitations,
            "cta": cta,
            "affiliate_disclosure": disclosure,
            "full_text": full_text,
            "estimated_duration_seconds": 30,
        }

    def _mock_captions(self, request: AIRequest) -> dict[str, Any]:
        name = str(request.context.get("product_name", "Sản phẩm"))
        cta = str(request.context.get("cta", ""))
        disclosure = str(request.context.get("affiliate_disclosure", ""))
        platforms: list[str] = list(
            request.context.get("platforms", ["tiktok", "facebook", "youtube_shorts", "threads"])
        )
        lang = request.language

        captions: list[dict[str, Any]] = []
        for platform in platforms:
            captions.append(self._caption_for_platform(platform, name, cta, disclosure, lang))
        return {"captions": captions}

    def _caption_for_platform(
        self, platform: str, name: str, cta: str, disclosure: str, lang: str
    ) -> dict[str, Any]:
        if lang == "en":
            templates = {
                "tiktok": (
                    f"{name} — 3 things to check first",
                    f"Wait before buying {name} — check these 3 points in 20 seconds.",
                    (
                        f"[TikTok 9:16] Quick visual checklist for {name}: verify specs, "
                        f"compare alternatives, and check official warranty. {cta}"
                    ),
                    f"Tap the link in bio to verify current specs and pricing for {name}.",
                    f"Quick 30s checklist before buying {name}. {cta}\n\n{disclosure}",
                    ["#techreview", "#smartshopping", "#affiliate"],
                ),
                "facebook": (
                    f"Overview & Checklist: {name}",
                    f"Thinking about {name}? Here is a transparent buyer checklist.",
                    (
                        f"[Facebook Reel/Post] Concise breakdown of {name}: what is verified "
                        f"from sources and what to double-check before ordering. {cta}"
                    ),
                    f"See the pinned comment or product link to confirm live pricing for {name}.",
                    (
                        f"Summary of verified points and items to double-check for {name}. "
                        "Verify current specs and warranty directly on the seller page. "
                        f"{cta}\n\n{disclosure}"
                    ),
                    ["#ProductGuide", "#BuyerChecklist", "#AffiliateDisclosure"],
                ),
                "youtube_shorts": (
                    f"{name}: Key Checklist Before Buying #Shorts",
                    f"Is {name} actually worth checking out? 30-second breakdown.",
                    (
                        f"[YouTube Shorts] Direct 3-point overview of {name}, separating "
                        f"verified specs from items to confirm on the official listing. {cta}"
                    ),
                    f"Check the link in the description to verify up-to-date details for {name}.",
                    (
                        f"Concise breakdown for {name}. "
                        f"Always check official specs and pricing. {cta}\n\n{disclosure}"
                    ),
                    ["#Shorts", "#ProductOverview", "#Affiliate"],
                ),
                "threads": (
                    f"Quick note on {name}",
                    f"Short honest note if {name} is on your shortlist:",
                    (
                        f"[Threads] Quick text-first note on {name}: review verified specs "
                        f"first and confirm price/warranty on the official page. {cta}"
                    ),
                    f"Link in thread reply to double-check current details for {name}.",
                    (
                        f"Looking into {name}? Check official specs & warranty "
                        f"before pulling the trigger. {cta} ({disclosure})"
                    ),
                    ["#tech", "#buyingguide"],
                ),
            }
        else:
            templates = {
                "tiktok": (
                    f"{name} — 3 điểm cần kiểm tra trước khi mua",
                    f"Khoan mua {name} nếu chưa kiểm tra nhanh 3 điểm này trong 20 giây!",
                    (
                        f"[TikTok 9:16] Nhịp nhanh, rõ ý về {name}: nêu thông tin đã có nguồn, "
                        f"nhắc đối chiếu giá và bảo hành chính hãng. {cta}"
                    ),
                    f"Bấm liên kết ở bio/giỏ hàng để tự đối chiếu giá và thông số {name}.",
                    (
                        f"Tóm tắt nhanh 30 giây về {name}, minh bạch điểm cần đối chiếu. "
                        f"{cta}\n\n{disclosure}"
                    ),
                    ["#reviewcongnghe", "#muasamthongminh", "#affiliate"],
                ),
                "facebook": (
                    f"Tổng hợp thông tin & lưu ý khi tìm hiểu {name}",
                    f"Đang tìm hiểu {name}? Checklist minh bạch bạn nên xem trước khi đặt mua.",
                    (
                        f"[Facebook] Trình bày mạch lạc cho {name}: tóm gọn dữ liệu đã xác minh "
                        f"và các mục người mua nên tự kiểm tra trên trang chính thức. {cta}"
                    ),
                    f"Xem link trong bài viết/bình luận ghim để kiểm tra giá mới nhất của {name}.",
                    (
                        f"Bản tóm tắt ngắn gọn về {name}: chỉ nêu dữ liệu có nguồn rõ ràng "
                        f"và nhắc các mục cần tự kiểm chứng (giá, thông số, bảo hành). "
                        f"{cta}\n\n{disclosure}"
                    ),
                    ["#TongHopSanPham", "#KinhNghiemMuaSam", "#Affiliate"],
                ),
                "youtube_shorts": (
                    f"{name}: Những điểm cần kiểm tra trước khi chọn mua #Shorts",
                    f"{name} có hợp nhu cầu của bạn? Tóm tắt 30 giây không vòng vo.",
                    (
                        f"[YouTube Shorts] Mở đầu trực diện 3 ý chính về {name}, phân tách rõ "
                        f"thông tin có nguồn và giới hạn cần kiểm chứng. {cta}"
                    ),
                    f"Mở phần mô tả video để xem link đối chiếu thông số chính thức của {name}.",
                    (
                        f"Góc nhìn tóm tắt cho {name}. Hãy kiểm tra giá và thông số mới nhất "
                        f"tại trang chính thức. {cta}\n\n{disclosure}"
                    ),
                    ["#Shorts", "#CongNghe", "#Affiliate"],
                ),
                "threads": (
                    f"Ghi chú nhanh về {name}",
                    f"Ghi chú ngắn gọn nếu bạn đang cân nhắc {name}:",
                    (
                        f"[Threads] Phong cách trò chuyện ngắn gọn về {name}: điểm đáng chú ý "
                        f"và nhắc kiểm tra lại giá/bảo hành tại nguồn chính thức. {cta}"
                    ),
                    f"Xem link đính kèm trong thread để đối chiếu thông tin mới nhất về {name}.",
                    (
                        f"Đang xem {name}? Nhớ đối chiếu thông số và chính sách bảo hành "
                        f"chính thức trước khi mua nhé. {cta} ({disclosure})"
                    ),
                    ["#congnghe", "#goiy"],
                ),
            }

        title, hook, script, platform_cta, caption, hashtags = templates.get(
            platform,
            (
                f"{name}",
                f"{name} — quick overview",
                f"{cta}",
                cta,
                f"{cta}\n\n{disclosure}",
                ["#affiliate"],
            ),
        )
        return {
            "platform": platform,
            "title": title,
            "hook": hook,
            "script": script,
            "caption": caption,
            "hashtags": hashtags,
            "cta": platform_cta,
            "affiliate_disclosure": disclosure,
        }

    def _mock_character_design(self, request: AIRequest) -> dict[str, Any]:
        ctx = request.context
        style = str(ctx.get("style", "stickman"))
        concept = str(ctx.get("concept", "Explainer Host"))[:60]
        is_cartoon = style == "2d_cartoon"
        return {
            "name": "Nova" if is_cartoon else "Khai",
            "role": concept or "Faceless Video Presenter",
            "style": "2d_cartoon" if is_cartoon else "stickman",
            "palette": {
                "stroke_color": "#1e293b",
                "fill_color": "#fef3c7" if is_cartoon else "#ffffff",
                "accent_color": "#ea580c" if is_cartoon else "#4f46e5",
                "outfit_color": "#0ea5e9" if is_cartoon else "#3b82f6",
            },
            "proportions": {
                "head_radius": 38.0 if is_cartoon else 34.0,
                "torso_length": 92.0,
                "arm_length": 72.0,
                "leg_length": 90.0,
                "stroke_width": 8.0,
            },
            "accessories": ["hat", "cape"] if is_cartoon else ["glasses", "tie"],
            "default_expression": "happy",
            "signature_traits": [
                f"Designed for {ctx.get('video_style', 'stickman_explainer')}",
                "High-contrast silhouette for 9:16 readability",
            ],
        }

    def _mock_storyboard(self, request: AIRequest) -> dict[str, Any]:
        ctx = request.context
        topic = str(ctx.get("topic", "Chủ đề giải thích")).strip()
        style = str(ctx.get("video_style", "stickman_explainer"))
        content_mode = str(ctx.get("content_mode") or "").strip().lower()
        char_name = str(ctx.get("character_name") or "Nhân vật").strip()
        lang = request.language
        target_dur = ctx.get("target_duration_seconds")

        if not content_mode:
            if style == "product_ad":
                content_mode = "product_ad"
            elif style in {"stickman_explainer", "general_explainer"}:
                content_mode = "explainer"
            else:
                content_mode = "storytelling"

        desired_n = 4
        if target_dur is not None:
            from kaytiee.modules.animation.duration import allocate_scene_durations, plan_duration

            plan = plan_duration(float(target_dur), language=lang)
            desired_n = max(2, min(60, plan.recommended_scenes))

        if content_mode == "storytelling":
            payload = self._build_mock_storytelling(
                topic=topic,
                char_name=char_name,
                style=style,
                lang=lang,
                scene_count=desired_n,
            )
        else:
            payload = self._build_mock_explainer(
                topic=topic,
                char_name=char_name,
                style=style,
                content_mode=content_mode,
                lang=lang,
                scene_count=desired_n,
            )

        if target_dur is not None and payload["scenes"]:
            from kaytiee.modules.animation.duration import allocate_scene_durations

            durs = allocate_scene_durations(
                [float(s["duration_seconds"]) for s in payload["scenes"]],
                float(target_dur),
                min_scene=1.5,
                max_scene=15.0,
            )
            for idx, (s, dur) in enumerate(zip(payload["scenes"], durs, strict=True)):
                s["scene_index"] = idx + 1
                s["duration_seconds"] = dur
        return payload

    def _build_mock_storytelling(
        self,
        *,
        topic: str,
        char_name: str,
        style: str,
        lang: str,
        scene_count: int,
    ) -> dict[str, Any]:
        """Build a genuine cause-and-effect narrative demo storyboard (zero explainer clichés)."""
        low = topic.lower()
        is_mystery = any(
            kw in low
            for kw in (
                "bí ẩn",
                "kinh dị",
                "3:17",
                "3h",
                "đêm",
                "căn phòng",
                "hành lang",
                "cửa",
                "bóng",
                "ma",
                "mystery",
                "horror",
                "room",
                "corridor",
                "midnight",
                "shadow",
            )
        )
        time_match = None
        for tok in topic.split():
            if ":" in tok and any(ch.isdigit() for ch in tok):
                time_match = tok.strip(".,;!?\"'()")
                break
        time_cue_vi = time_match or "đúng khoảnh khắc tĩnh lặng nhất trong đêm"
        time_cue_en = time_match or "the quietest minute past midnight"
        theme = (
            "studio_dark"
            if is_mystery
            else ("warm_paper" if "stickman" in style else "pastel_blue")
        )

        if lang == "en":
            core_beats = [
                (
                    "hook",
                    "Arrest viewer attention with the opening anomaly",
                    (
                        f"At {time_cue_en}, {char_name} freezes as the reality of "
                        f"'{topic}' unfolds right ahead."
                    ),
                    "Unexplained Anomaly",
                    f"{char_name} stops mid-step, eyes widening toward the end of the dim space",
                    (
                        f"Atmospheric 2D shot of {char_name} noticing an eerie change "
                        "in the environment"
                    ),
                    "Dim corridor with flickering warm-cold contrast shadows"
                    if is_mystery
                    else "Moody twilight setting with dramatic depth",
                    "Low ambient hum and sudden quiet footsteps",
                    "Hard cut into slow push-in",
                    "walk_a",
                    "idle",
                    "surprised",
                    "question_mark",
                    "zoom_in",
                    "tense curiosity",
                    "suspenseful",
                ),
                (
                    "setup",
                    "Establish character position and sensory details",
                    (
                        f"{char_name} checks the surroundings twice—nothing here existed "
                        "a few minutes ago."
                    ),
                    "Something Changed",
                    (
                        f"{char_name} glances back at the familiar doorway, holding a "
                        "phone flashlight steady"
                    ),
                    f"Medium shot of {char_name} scanning the altered space cautiously",
                    "Detailed interior with subtle uncanny symmetry",
                    "Faint clock ticking echoing across walls",
                    "Smooth lateral pan",
                    "idle",
                    "think",
                    "thinking",
                    "lightbulb",
                    "pan_right",
                    "cautious suspense",
                    "storytelling",
                ),
                (
                    "conflict",
                    "Trigger the central obstacle or strange signal",
                    (
                        f"A soft knock echoes from inside, pulling {char_name} directly "
                        f"into the center of {topic}."
                    ),
                    "The Signal Inside",
                    f"{char_name} steps closer and reaches cautiously toward the handle",
                    f"Close-medium dramatic angle as {char_name} approaches the threshold",
                    "Deep shadows framing a narrow sliver of light",
                    "Three muffled knocks and rising sub-bass drone",
                    "Cross-dissolve on hand movement",
                    "walk_b",
                    "hold_object",
                    "serious",
                    "warning",
                    "zoom_in",
                    "rising dread",
                    "suspenseful",
                ),
                (
                    "escalation",
                    "Raise stakes as the character crosses the threshold",
                    (
                        f"As the door swings open, {char_name} sees an exact mirror of "
                        "their own room waiting inside."
                    ),
                    "A Mirror World",
                    f"{char_name} pushes the door open and recoils half a step in disbelief",
                    f"Wide reveal over {char_name}'s shoulder showing an uncanny duplicate room",
                    "Eerie duplicated room bathed in cold moonlight",
                    "Creaking hinge followed by hollow room tone",
                    "Slow pull-back reveal",
                    "hold_object",
                    "point_right",
                    "surprised",
                    "box",
                    "zoom_out",
                    "shocked realization",
                    "dramatic",
                ),
                (
                    "turning_point",
                    "Deliver the decisive discovery that changes everything",
                    (
                        f"On the desk sits a note written in {char_name}'s own "
                        "handwriting—dated five minutes from now."
                    ),
                    "The Impossible Clue",
                    f"{char_name} picks up the trembling page under the desk lamp",
                    f"Tight dramatic shot on {char_name} holding the handwritten note",
                    "Focused pool of desk-lamp light surrounded by dark corners",
                    "Crisp paper rustle and heartbeat pulse",
                    "Quick cut to close reaction",
                    "hold_object",
                    "think",
                    "serious",
                    "warning",
                    "zoom_in",
                    "urgent tension",
                    "dramatic",
                ),
                (
                    "climax",
                    "Peak confrontation at the height of tension",
                    (
                        f"Footsteps approach from behind—another version of {char_name} "
                        "stands quietly in the frame."
                    ),
                    "Face to Face",
                    f"{char_name} spins around as a familiar silhouette steps into the light",
                    f"High-contrast confrontation framing {char_name} and a shadowy double",
                    "Sharp backlight casting long twin shadows across the floor",
                    "Sharp inhale and resonant suspense sting",
                    "Whip-pan to sudden stillness",
                    "point_up",
                    "shrug",
                    "surprised",
                    "question_mark",
                    "static",
                    "breathless climax",
                    "dramatic",
                ),
                (
                    "resolution",
                    "Leave a haunting narrative twist that lingers",
                    (
                        "When the clock ticks forward one minute, the hallway is bare—"
                        f"except the note is still in {char_name}'s hand."
                    ),
                    "The Lingering Proof",
                    (
                        f"{char_name} stands alone in the empty corridor, staring down "
                        "at the real note"
                    ),
                    f"Quiet final wide shot of {char_name} alone holding the physical proof",
                    "Cold dawn hallway returning to eerie normalcy",
                    "Single clock chime fading into silence",
                    "Slow fade to black",
                    "hold_object",
                    "idle",
                    "serious",
                    "none",
                    "zoom_out",
                    "haunting wonder",
                    "storytelling",
                ),
            ]
        else:
            core_beats = [
                (
                    "hook",
                    "Mở màn trực tiếp bằng chi tiết bất thường gây tò mò tức thì",
                    (
                        f"Đồng hồ vừa điểm {time_cue_vi}, {char_name} khựng lại khi "
                        f"'{topic}' bất ngờ hiện ra ngay trước mắt."
                    ),
                    f"Biến cố lúc {time_match or 'đêm khuya'}",
                    (
                        f"{char_name} dừng hẳn bước chân, ánh mắt sững lại nhìn về phía "
                        "cuối không gian"
                    ),
                    f"Khung hình 2D giàu không khí: {char_name} phát hiện điểm bất thường đầu tiên",
                    "Hành lang vắng ánh đèn vàng nhấp nháy đổ bóng dài"
                    if is_mystery
                    else "Không gian chiều tối có chiều sâu điện ảnh",
                    "Tiếng đèn huỳnh quang rè nhẹ và bước chân đột ngột dừng lại",
                    "Cắt thẳng vào cú đẩy máy chậm",
                    "walk_a",
                    "idle",
                    "surprised",
                    "question_mark",
                    "zoom_in",
                    "hồi hộp tò mò",
                    "suspenseful",
                ),
                (
                    "setup",
                    "Thiết lập không gian, nhân vật và sự đối lập với bình thường",
                    (
                        f"{char_name} ngoái nhìn quanh—rõ ràng vài phút trước nơi này "
                        "hoàn toàn không có dấu vết lạ đó."
                    ),
                    "Không gian thay đổi",
                    (
                        f"{char_name} soi ánh đèn điện thoại dọc theo bức tường lạnh, "
                        "bước chậm từng nhịp"
                    ),
                    f"Trung cảnh {char_name} quan sát kỹ từng chi tiết bất thường xung quanh",
                    "Bối cảnh chi tiết với mảng sáng tối tương phản mạnh",
                    "Tiếng kim đồng hồ tích tắc vang vọng trong khoảng không tĩnh mặng",
                    "Lia máy ngang mượt theo hướng nhìn",
                    "idle",
                    "think",
                    "thinking",
                    "lightbulb",
                    "pan_right",
                    "cảnh giác dò xét",
                    "storytelling",
                ),
                (
                    "conflict",
                    "Kích hoạt xung đột khi tín hiệu lạ kéo nhân vật tiến sâu hơn",
                    (
                        "Ba tiếng gõ khe khẽ vang lên từ phía sau cánh cửa lạ, kéo "
                        f"{char_name} bước tới gần tâm điểm của sự việc."
                    ),
                    "Tiếng động bên trong",
                    f"{char_name} nín thở tiến sát lại và đưa tay chạm nhẹ vào tay nắm lạnh buốt",
                    f"Góc máy cận-trung đầy căng thẳng khi {char_name} chạm vào ngưỡng cửa",
                    "Khe sáng hẹp hắt ra từ mép cửa giữa bóng tối đặc quánh",
                    "Ba tiếng gõ trầm đục và âm trầm rền nhẹ dưới nền",
                    "Chuyển cảnh theo chuyển động bàn tay",
                    "walk_b",
                    "hold_object",
                    "serious",
                    "warning",
                    "zoom_in",
                    "căng thẳng dâng cao",
                    "suspenseful",
                ),
                (
                    "escalation",
                    "Đẩy kịch tính lên cao khi mở ra sự thật phi lý",
                    (
                        f"Cánh cửa hé mở, {char_name} bàng hoàng nhận ra bên trong giống "
                        "hệt căn phòng của chính mình đến từng vết xước."
                    ),
                    "Căn phòng phản chiếu",
                    f"{char_name} đẩy cửa bước vào nửa bước rồi lùi nhẹ vì sững sờ",
                    f"Góc máy rộng qua vai {char_name} hé lộ không gian bản sao kỳ lạ",
                    "Căn phòng bản sao tĩnh lặng dưới ánh sáng lạnh",
                    "Tiếng bản lề kẽo kẹt rồi chìm vào khoảng lặng rỗng",
                    "Kéo máy lùi mở rộng toàn cảnh",
                    "hold_object",
                    "point_right",
                    "surprised",
                    "box",
                    "zoom_out",
                    "bàng hoàng sửng sốt",
                    "dramatic",
                ),
                (
                    "turning_point",
                    "Bước ngoặt quyết định thay đổi hoàn toàn nhận thức nhân vật",
                    (
                        f"Trên mặt bàn là tờ giấy mang đúng nét chữ của {char_name}, "
                        "nhưng ghi mốc thời gian của năm phút sau."
                    ),
                    "Mảnh giấy từ tương lai",
                    f"{char_name} cầm tờ giấy run nhẹ dưới ánh đèn bàn mờ",
                    f"Cận cảnh {char_name} đọc dòng chữ viết tay dưới vùng sáng hẹp",
                    "Vùng sáng đèn bàn cô lập giữa bốn góc phòng tối",
                    "Tiếng giấy sột soạt và nhịp tim đập rõ từng hồi",
                    "Cắt nhanh sang biểu cảm cận mặt",
                    "hold_object",
                    "think",
                    "serious",
                    "warning",
                    "zoom_in",
                    "dồn dập nghẹt thở",
                    "dramatic",
                ),
                (
                    "climax",
                    "Cao trào đối diện trực tiếp với bí ẩn lớn nhất",
                    (
                        "Tiếng bước chân vang ngay sau lưng—một bóng người mang gương "
                        f"mặt giống hệt {char_name} đang đứng lặng ở ngưỡng cửa."
                    ),
                    "Đối diện chính mình",
                    f"{char_name} quay phắt lại đối diện chiếc bóng song trùng ngược sáng",
                    f"Khung hình cao trào ngược sáng giữa {char_name} và phiên bản bí ẩn",
                    "Ánh sáng ngược từ hành lang tạo hai vệt bóng song song trên sàn",
                    "Tiếng hít gấp và âm nhấn cao trào sắc lạnh",
                    "Lia máy gấp rồi đóng băng khung hình",
                    "point_up",
                    "shrug",
                    "surprised",
                    "question_mark",
                    "static",
                    "cao trào nghẹt thở",
                    "dramatic",
                ),
                (
                    "resolution",
                    "Kết thúc mở/twist để lại dư âm sâu đậm cho người xem",
                    (
                        "Chớp mắt khi đồng hồ nhảy sang phút mới, cánh cửa biến mất—"
                        f"nhưng mảnh giấy lạ vẫn nằm chặt trong tay {char_name}."
                    ),
                    "Bằng chứng còn lại",
                    (
                        f"{char_name} đứng một mình giữa hành lang trống, cúi nhìn mảnh "
                        "giấy thật trong lòng bàn tay"
                    ),
                    (
                        f"Toàn cảnh tĩnh lặng cuối phim: {char_name} cầm vật chứng duy "
                        "nhất còn sót lại"
                    ),
                    "Hành lang trở lại vẻ bình thường lạnh lẽo lúc rạng sáng",
                    "Một tiếng chuông đồng hồ ngân nhẹ rồi tắt hẳn",
                    "Mờ dần sang đen (fade out)",
                    "hold_object",
                    "idle",
                    "serious",
                    "none",
                    "zoom_out",
                    "dư âm ám ảnh",
                    "storytelling",
                ),
            ]

        selected_rows = self._select_or_expand_story_beats(
            core_beats=core_beats,
            scene_count=scene_count,
            topic=topic,
            char_name=char_name,
            lang=lang,
        )
        scenes: list[dict[str, Any]] = []
        for idx, row in enumerate(selected_rows, start=1):
            (
                beat,
                goal,
                narration,
                ost,
                action,
                vis_prompt,
                env_prompt,
                sfx,
                trans,
                pose,
                next_pose,
                expr,
                prop,
                cam,
                emotion,
                delivery,
            ) = row
            scenes.append(
                {
                    "scene_index": idx,
                    "duration_seconds": 4.0,
                    "story_beat": beat,
                    "scene_goal": goal,
                    "narration": narration,
                    "on_screen_text": ost[:140],
                    "character_action": action,
                    "visual_prompt": vis_prompt,
                    "environment_prompt": env_prompt,
                    "sound_effects": sfx,
                    "transition_description": trans,
                    "pose": pose,
                    "next_pose": next_pose,
                    "expression": expr,
                    "prop": prop,
                    "camera": cam,
                    "background_theme": theme,
                    "voice_emotion": emotion,
                    "voice_delivery_style": delivery,
                }
            )

        hook_sum = (
            f"[DEMO MOCK] Câu chuyện kịch tính {len(scenes)} cảnh về '{topic}' cùng {char_name}."
            if lang != "en"
            else (
                f"[MOCK DEMO] {len(scenes)}-scene narrative story on '{topic}' "
                f"featuring {char_name}."
            )
        )
        return {
            "title": topic[:180],
            "hook_summary": hook_sum,
            "affiliate_disclosure": None,
            "scenes": scenes,
        }

    @staticmethod
    def _select_or_expand_story_beats(
        *,
        core_beats: list[tuple[Any, ...]],
        scene_count: int,
        topic: str,
        char_name: str,
        lang: str,
    ) -> list[tuple[Any, ...]]:
        """Pick an arc-preserving subset or generate unique intermediate progression beats."""
        total_core = len(core_beats)
        if scene_count <= total_core:
            if scene_count == 2:
                return [core_beats[0], core_beats[-1]]
            if scene_count == 3:
                return [core_beats[0], core_beats[3], core_beats[-1]]
            if scene_count == 4:
                return [core_beats[0], core_beats[2], core_beats[5], core_beats[-1]]
            if scene_count == 5:
                return [core_beats[0], core_beats[1], core_beats[3], core_beats[5], core_beats[-1]]
            if scene_count == 6:
                return [
                    core_beats[0],
                    core_beats[1],
                    core_beats[2],
                    core_beats[4],
                    core_beats[5],
                    core_beats[-1],
                ]
            return list(core_beats[:scene_count])

        # For longer durations (>7 scenes), weave unique progression beats between setup and climax
        extra_needed = scene_count - total_core
        poses = [
            ("walk_a", "walk_b", "thinking", "pan_left"),
            ("think", "point_right", "serious", "zoom_in"),
            ("hold_object", "explain_open", "surprised", "pan_right"),
            ("walk_b", "idle", "serious", "zoom_out"),
        ]
        extra_rows: list[tuple[Any, ...]] = []
        for step_idx in range(1, extra_needed + 1):
            p_a, p_b, expr, cam = poses[(step_idx - 1) % len(poses)]
            if lang == "en":
                nar = (
                    f"Clue {step_idx} deepens the mystery of {topic}: {char_name} uncovers "
                    f"another trace leading further down the path."
                )
                ost = f"Hidden Trace #{step_idx}"
                act = f"{char_name} examines trace #{step_idx} along the floor and walls"
                vis = f"Atmospheric shot #{step_idx} of {char_name} uncovering a new physical clue"
                env = f"Shifting shadows in sector {step_idx} with deeper visual perspective"
                sfx = "Subtle footsteps and distant echo"
            else:
                nar = (
                    f"Manh mối thứ {step_idx} khiến bí ẩn '{topic}' càng xoắn chặt: {char_name} "
                    f"phát hiện thêm một dấu vết dẫn sâu vào góc khuất tiếp theo."
                )
                ost = f"Dấu vết thứ {step_idx}"
                act = f"{char_name} cúi xuống kiểm tra dấu vết thứ {step_idx} vừa lộ ra"
                vis = f"Cảnh {step_idx}: {char_name} lần theo dấu vết mới với ánh sáng tương phản"
                env = f"Không gian sâu hơn ở chặng {step_idx}, bóng đổ thay đổi theo góc đèn"
                sfx = "Tiếng bước chân chậm và âm vang xa xăm"
            extra_rows.append(
                (
                    f"escalation_{step_idx}",
                    f"Progressive narrative clue #{step_idx}",
                    nar,
                    ost,
                    act,
                    vis,
                    env,
                    sfx,
                    "Match-cut on movement",
                    p_a,
                    p_b,
                    expr,
                    "none",
                    cam,
                    "escalating tension",
                    "storytelling",
                )
            )
        return [*core_beats[:4], *extra_rows, *core_beats[4:]]

    def _build_mock_explainer(
        self,
        *,
        topic: str,
        char_name: str,
        style: str,
        content_mode: str,
        lang: str,
        scene_count: int,
    ) -> dict[str, Any]:
        """Build a clean, non-repeating educational explainer or product ad demo storyboard."""
        theme = {
            "stickman_explainer": "clean_light",
            "general_explainer": "chalkboard",
            "product_ad": "studio_dark",
            "2d_cartoon": "pastel_blue",
        }.get(style, "clean_light")

        disclosure = None
        if content_mode == "product_ad" or style == "product_ad":
            disclosure = (
                "Thông báo tiếp thị liên kết: Video có thể chứa affiliate link."
                if lang == "vi"
                else "Affiliate disclosure: This video may contain affiliate links."
            )

        if lang == "en":
            opener = {
                "scene_index": 1,
                "duration_seconds": 3.0,
                "story_beat": "hook",
                "scene_goal": "Introduce the core question clearly",
                "narration": f"Ever wondered why {topic} trips up so many people?",
                "on_screen_text": f"Why {topic[:24]}?",
                "character_action": f"{char_name} waves and points to a bold question icon",
                "pose": "wave",
                "next_pose": "point_up",
                "expression": "surprised",
                "prop": "question_mark",
                "camera": "zoom_in",
                "background_theme": theme,
            }
            closer = {
                "scene_index": scene_count,
                "duration_seconds": 3.0,
                "story_beat": "takeaway",
                "scene_goal": "Summarize actionable next step",
                "narration": f"Keep these steps in mind next time you evaluate {topic}.",
                "on_screen_text": "Practical Summary",
                "character_action": f"{char_name} highlights the final summary card",
                "pose": "point_up",
                "next_pose": "celebrate",
                "expression": "happy",
                "prop": "checkmark",
                "camera": "static",
                "background_theme": theme,
            }
            mids: list[dict[str, Any]] = []
            for idx in range(1, max(1, scene_count - 1)):
                mids.append(
                    {
                        "scene_index": idx + 1,
                        "duration_seconds": 3.5,
                        "story_beat": f"step_{idx}",
                        "scene_goal": f"Explain key factor #{idx}",
                        "narration": (
                            f"Factor {idx} of {topic}: focus on verifiable evidence "
                            f"and how step {idx} connects to real-world outcomes."
                        ),
                        "on_screen_text": f"Key Factor #{idx}",
                        "character_action": f"{char_name} illustrates factor #{idx} on stage",
                        "pose": "think" if idx % 2 == 1 else "explain_open",
                        "next_pose": "point_right" if idx % 2 == 1 else "hold_object",
                        "expression": "thinking" if idx % 2 == 1 else "talking",
                        "prop": "lightbulb" if style != "product_ad" else "box",
                        "camera": "pan_right" if idx % 2 == 1 else "zoom_out",
                        "background_theme": theme,
                    }
                )
            scenes = [opener, *mids[: max(0, scene_count - 2)], closer][:scene_count]
            for i, sc in enumerate(scenes, start=1):
                sc["scene_index"] = i
            return {
                "title": f"{topic} — {style.replace('_', ' ').title()}",
                "hook_summary": f"[MOCK DEMO] Visual breakdown of {topic} in {len(scenes)} scenes.",
                "affiliate_disclosure": disclosure,
                "scenes": scenes,
            }

        opener_vi = {
            "scene_index": 1,
            "duration_seconds": 3.0,
            "story_beat": "hook",
            "scene_goal": "Nêu câu hỏi mở đầu trực diện",
            "narration": f"Bạn đã bao giờ tự hỏi điều gì quyết định bản chất của {topic} chưa?",
            "on_screen_text": f"Hiểu nhanh: {topic[:22]}",
            "character_action": f"{char_name} vẫy chào và chỉ lên câu hỏi trung tâm",
            "pose": "wave",
            "next_pose": "point_up",
            "expression": "surprised",
            "prop": "question_mark",
            "camera": "zoom_in",
            "background_theme": theme,
        }
        closer_vi = {
            "scene_index": scene_count,
            "duration_seconds": 3.0,
            "story_beat": "summary",
            "scene_goal": "Tổng kết ngắn gọn và minh bạch",
            "narration": (
                f"Nắm rõ các góc độ trên sẽ giúp bạn áp dụng {topic} chủ động và chính xác hơn."
            ),
            "on_screen_text": "Tổng kết cốt lõi",
            "character_action": f"{char_name} tổng kết bức tranh toàn cảnh",
            "pose": "point_up",
            "next_pose": "celebrate",
            "expression": "happy",
            "prop": "checkmark",
            "camera": "static",
            "background_theme": theme,
        }
        mids_vi: list[dict[str, Any]] = []
        for idx in range(1, max(1, scene_count - 1)):
            mids_vi.append(
                {
                    "scene_index": idx + 1,
                    "duration_seconds": 3.5,
                    "story_beat": f"step_{idx}",
                    "scene_goal": f"Giải thích khía cạnh thứ {idx}",
                    "narration": (
                        f"Góc độ thứ {idx} của {topic}: quan sát cơ chế vận hành thực tế "
                        f"và đối chiếu dữ kiện ở bước {idx} một cách rõ ràng."
                    ),
                    "on_screen_text": f"Góc độ #{idx}",
                    "character_action": f"{char_name} minh họa trực quan bước thứ {idx}",
                    "pose": "think" if idx % 2 == 1 else "explain_open",
                    "next_pose": "point_right" if idx % 2 == 1 else "hold_object",
                    "expression": "thinking" if idx % 2 == 1 else "talking",
                    "prop": "lightbulb" if style != "product_ad" else "box",
                    "camera": "pan_right" if idx % 2 == 1 else "zoom_out",
                    "background_theme": theme,
                }
            )
        scenes_vi = [opener_vi, *mids_vi[: max(0, scene_count - 2)], closer_vi][:scene_count]
        for i, sc in enumerate(scenes_vi, start=1):
            sc["scene_index"] = i
        return {
            "title": f"{topic} — {style.replace('_', ' ').title()}",
            "hook_summary": (
                f"[DEMO MOCK] Giải thích trực quan về {topic} qua {len(scenes_vi)} cảnh."
            ),
            "affiliate_disclosure": disclosure,
            "scenes": scenes_vi,
        }
