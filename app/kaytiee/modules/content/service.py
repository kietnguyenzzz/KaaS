"""Application use cases for the AI Content Engine (CLI- and Web-framework-independent).

Enforces core domain invariants:
1. AI may NEVER self-verify product facts: only facts backed by recorded `source_url` AND
   `evidence` (either operator-supplied `ProductInput.provided_facts` or real static-page
   extraction from `product_url`) may remain `VERIFIED`; any AI-invented verified fact is
   downgraded to `UNVERIFIED`.
2. Generated packages always include explicit `affiliate_disclosure`, `limitations`, and
   `unverified_claims`, plus platform-specific hooks, scripts, CTAs, and captions.
3. Generated packages stop at `ReviewStatus.READY_FOR_REVIEW` and require an explicit
   `ActorKind.HUMAN` approval before publishing or production rendering.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, HttpUrl, TypeAdapter, ValidationError

from kaytiee.core.errors import AIError, AIResponseError
from kaytiee.models.content import ContentProject
from kaytiee.models.product import InformationStatus, ProductFact
from kaytiee.models.review import Actor, ActorKind, ReviewStatus
from kaytiee.modules.content.extractor import extract_product_page
from kaytiee.modules.content.prompts import render_prompt
from kaytiee.modules.content.schemas import (
    AIUsageRecord,
    CaptionGenerationResult,
    ContentLanguage,
    ContentPackage,
    GenerationHistoryEntry,
    HookGenerationResult,
    PlatformCaption,
    ProductInput,
    ProductResearchResult,
    ProductSourceExtraction,
    VideoHook,
    VideoScript,
)
from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse

_REQUIRED_COMMERCIAL_FIELDS = ("price", "specifications", "warranty", "customer_reviews")
_SYSTEM_ACTOR = Actor(kind=ActorKind.SYSTEM, name="ai-content-engine")
_HTTP_URL_ADAPTER = TypeAdapter(HttpUrl)

UrlExtractor = Callable[[HttpUrl | str | None], ProductSourceExtraction]


def _usage_from_response(request: AIRequest, response: AIResponse) -> AIUsageRecord:
    return AIUsageRecord(
        provider=response.provider,
        model=response.model,
        prompt_name=request.prompt_name,
        prompt_version=request.prompt_version,
        status="ok",
        attempts=response.attempts,
        latency_ms=response.latency_ms,
        input_tokens=response.input_tokens,
        output_tokens=response.output_tokens,
        thought_tokens=response.thought_tokens,
        total_tokens=response.total_tokens,
        interaction_id=response.interaction_id,
    )


def _history_from_usage(
    step: str, usage: AIUsageRecord, note: str | None = None
) -> GenerationHistoryEntry:
    return GenerationHistoryEntry(
        step=step,
        provider=usage.provider,
        model=usage.model,
        prompt_name=usage.prompt_name,
        prompt_version=usage.prompt_version,
        status=usage.status,
        attempts=usage.attempts,
        latency_ms=usage.latency_ms,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        thought_tokens=usage.thought_tokens,
        total_tokens=usage.total_tokens,
        interaction_id=usage.interaction_id,
        note=note,
    )


def _is_valid_http_url(raw: object) -> bool:
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        _HTTP_URL_ADAPTER.validate_python(raw.strip())
    except ValidationError:
        return False
    return True


def _sanitize_fact_dict(raw: dict[str, Any], *, allow_verified: bool) -> dict[str, Any]:
    item = dict(raw)
    status = str(item.get("status", "unverified")).strip().lower()
    val = item.get("value")
    if isinstance(val, str):
        val = val.strip() or None

    if status == InformationStatus.UNAVAILABLE.value:
        val = None
    elif val is None:
        status = InformationStatus.UNAVAILABLE.value

    src = item.get("source_url")
    if not _is_valid_http_url(src):
        src = None
    item["source_url"] = src

    if status == InformationStatus.VERIFIED.value and (not allow_verified or src is None):
        status = InformationStatus.UNVERIFIED.value
        note = str(item.get("note") or "").strip()
        suffix = "Downgraded from AI output: requires human/source verification."
        item["note"] = f"{note} ({suffix})" if note else suffix

    if status not in {s.value for s in InformationStatus}:
        status = (
            InformationStatus.UNVERIFIED.value
            if val is not None
            else InformationStatus.UNAVAILABLE.value
        )

    item["status"] = status
    item["value"] = val
    return item


def _normalize_research_payload(parsed_json: dict[str, Any]) -> dict[str, Any]:
    """Normalize minor LLM JSON quirks before Pydantic validation without relaxing provenance."""
    data = dict(parsed_json)
    raw_verified = data.get("verified_facts")
    raw_unverified = data.get("unverified_claims")

    if not isinstance(raw_verified, list) and raw_verified is not None:
        return data
    if not isinstance(raw_unverified, list) and raw_unverified is not None:
        return data

    clean_verified: list[dict[str, Any]] = []
    clean_unverified: list[dict[str, Any]] = []

    for entry in raw_verified or []:
        if not isinstance(entry, dict) or not entry.get("field"):
            continue
        sanitized = _sanitize_fact_dict(entry, allow_verified=True)
        if sanitized["status"] == InformationStatus.VERIFIED.value:
            clean_verified.append(sanitized)
        else:
            clean_unverified.append(sanitized)

    for entry in raw_unverified or []:
        if not isinstance(entry, dict) or not entry.get("field"):
            continue
        sanitized = _sanitize_fact_dict(entry, allow_verified=False)
        clean_unverified.append(sanitized)

    data["verified_facts"] = clean_verified
    data["unverified_claims"] = clean_unverified
    return data


def _call_and_validate[TModel: BaseModel](
    provider: AIProvider,
    request: AIRequest,
    schema_cls: type[TModel],
    *,
    preprocessor: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[TModel, AIUsageRecord]:
    try:
        response: AIResponse = provider.generate_structured(request)
    except AIError:
        raise

    payload = preprocessor(response.parsed_json) if preprocessor else response.parsed_json
    try:
        validated = schema_cls.model_validate(payload)
    except ValidationError as exc:
        raise AIResponseError(
            f"AI response for '{request.prompt_name}' failed {schema_cls.__name__} validation: "
            f"{exc}"
        ) from exc

    return validated, _usage_from_response(request, response)


def _ensure_evidence(fact: ProductFact, language: ContentLanguage) -> ProductFact:
    if fact.evidence and fact.evidence.strip():
        return fact
    if fact.note and fact.note.strip():
        evidence = f"Operator-verified source note: {fact.note.strip()}"
    elif language is ContentLanguage.VI:
        evidence = f"Dữ liệu xác minh do người vận hành cung cấp kèm nguồn ({fact.source_url})."
    else:
        evidence = f"Operator-verified input backed by source URL ({fact.source_url})."
    return fact.model_copy(update={"evidence": evidence})


def _collect_allowed_verified_facts(
    product_input: ProductInput,
    source_extraction: ProductSourceExtraction | None,
) -> dict[tuple[str, str | None, str], ProductFact]:
    allowed: dict[tuple[str, str | None, str], ProductFact] = {}

    if source_extraction is not None:
        for fact in source_extraction.extracted_facts:
            if fact.status is InformationStatus.VERIFIED and fact.source_url is not None:
                enriched = _ensure_evidence(fact, product_input.language)
                key = (enriched.field.lower(), enriched.value, str(enriched.source_url))
                allowed[key] = enriched

    # Operator-supplied verified facts take precedence on exact key match.
    for fact in product_input.provided_facts:
        if fact.status is InformationStatus.VERIFIED and fact.source_url is not None:
            enriched = _ensure_evidence(fact, product_input.language)
            key = (enriched.field.lower(), enriched.value, str(enriched.source_url))
            allowed[key] = enriched

    return allowed


def _enforce_fact_provenance(
    product_input: ProductInput,
    research: ProductResearchResult,
    *,
    source_extraction: ProductSourceExtraction | None = None,
) -> ProductResearchResult:
    """Guarantee AI cannot self-verify facts, every verified fact has source + evidence,
    and missing commercial fields / extraction failures / limitations are explicit."""
    allowed_verified = _collect_allowed_verified_facts(product_input, source_extraction)

    safe_verified: list[ProductFact] = []
    safe_unverified: list[ProductFact] = list(research.unverified_claims)

    for fact in research.verified_facts:
        key = (fact.field.lower(), fact.value, str(fact.source_url))
        if key in allowed_verified:
            safe_verified.append(allowed_verified[key])
        else:
            # AI tried to claim a verified fact not backed by operator or extracted source input.
            safe_unverified.append(
                ProductFact(
                    field=fact.field,
                    value=fact.value,
                    status=InformationStatus.UNVERIFIED,
                    source_url=fact.source_url,
                    evidence=fact.evidence,
                    note="Downgraded from AI output: requires human/source verification.",
                )
            )

    # Ensure every verified fact from operator input or page extraction is preserved.
    kept_keys = {(f.field.lower(), f.value, str(f.source_url)) for f in safe_verified}
    for key, supplied in allowed_verified.items():
        if key not in kept_keys:
            safe_verified.append(supplied)

    present_fields = {f.field.lower() for f in safe_verified} | {
        f.field.lower() for f in safe_unverified
    }
    missing_note = (
        "Chưa có dữ liệu nguồn xác thực."
        if product_input.language is ContentLanguage.VI
        else "No verified source data available."
    )
    for required_field in _REQUIRED_COMMERCIAL_FIELDS:
        if required_field not in present_fields:
            safe_unverified.append(
                ProductFact(
                    field=required_field,
                    value=None,
                    status=InformationStatus.UNAVAILABLE,
                    note=missing_note,
                )
            )

    limitations = [item.strip() for item in research.limitations if item and item.strip()]
    if source_extraction is not None and source_extraction.status == "failed":
        reason = source_extraction.error_reason or (
            "Không truy xuất được nội dung trang sản phẩm từ product_url."
            if product_input.language is ContentLanguage.VI
            else "Could not retrieve product page content from product_url."
        )
        if "product_url_extraction" not in present_fields:
            safe_unverified.append(
                ProductFact(
                    field="product_url_extraction",
                    value=None,
                    status=InformationStatus.UNAVAILABLE,
                    note=reason,
                )
            )
        if not any(
            "product_url" in lim.lower() or "truy xuất" in lim.lower() or "retrieve" in lim.lower()
            for lim in limitations
        ):
            limitations.append(reason)

    if not limitations:
        limitations.append(
            "Nội dung tổng hợp từ dữ liệu hiện có, không phải đánh giá trải nghiệm thực tế; "
            "cần đối chiếu giá bán, thông số và bảo hành trước khi phê duyệt."
            if product_input.language is ContentLanguage.VI
            else "Summary is based on available input data, not first-hand hands-on testing; "
            "verify current pricing, specs, and warranty before approval."
        )

    return research.model_copy(
        update={
            "verified_facts": safe_verified,
            "unverified_claims": safe_unverified,
            "limitations": limitations,
        }
    )


def _format_product_page_context(
    source_extraction: ProductSourceExtraction | None,
    language: ContentLanguage,
) -> str:
    if source_extraction is None or source_extraction.status == "not_provided":
        return (
            "Không cung cấp product_url."
            if language is ContentLanguage.VI
            else "No product_url was provided."
        )
    if source_extraction.status == "failed":
        reason = source_extraction.error_reason or "Unknown fetch error"
        if language is ContentLanguage.VI:
            return (
                f"KHÔNG TRUY XUẤT ĐƯỢC TRANG SẢN PHẨM ({source_extraction.url}): {reason}. "
                "Tuyệt đối không suy diễn thông số, giá bán, bảo hành hay đánh giá từ đường link."
            )
        return (
            f"FAILED TO RETRIEVE PRODUCT PAGE ({source_extraction.url}): {reason}. "
            "Do not guess price, specifications, warranty, or reviews from the URL."
        )
    parts = [
        f"Status: {source_extraction.status}",
        f"Final URL: {source_extraction.final_url or source_extraction.url}",
    ]
    if source_extraction.page_title:
        parts.append(f"Page title: {source_extraction.page_title}")
    if source_extraction.error_reason:
        parts.append(f"Note: {source_extraction.error_reason}")
    if source_extraction.raw_excerpt:
        parts.append(
            "Raw page excerpt (reference context only; do NOT mark unextracted claims as "
            f"verified): {source_extraction.raw_excerpt[:2000]}"
        )
    return "\n".join(parts)


def run_product_research(
    product_input: ProductInput,
    provider: AIProvider,
    *,
    source_extraction: ProductSourceExtraction | None = None,
) -> tuple[ProductResearchResult, AIUsageRecord]:
    """Use case: structure product research with strict fact provenance enforcement."""
    allowed_verified = _collect_allowed_verified_facts(product_input, source_extraction)
    verified_inputs = [f.model_dump(mode="json") for f in allowed_verified.values()]
    page_context = _format_product_page_context(source_extraction, product_input.language)

    template, user_prompt = render_prompt(
        "product_research",
        product_input.language,
        product_name=product_input.product_name,
        niche=product_input.niche,
        market=product_input.market.value,
        product_url=str(product_input.product_url) if product_input.product_url else "(none)",
        product_page_context=page_context,
        verified_facts_json=json.dumps(verified_inputs, ensure_ascii=False),
        notes=product_input.notes or "(none)",
    )
    request = AIRequest(
        prompt_name=template.name,
        prompt_version=template.version,
        language=product_input.language.value,
        system_instruction=template.system_instruction,
        user_prompt=user_prompt,
        response_schema=ProductResearchResult.model_json_schema(),
        temperature=0.2,
        context={
            "product_name": product_input.product_name,
            "niche": product_input.niche,
            "provided_facts": verified_inputs,
            "notes": product_input.notes,
        },
    )
    raw_research, usage = _call_and_validate(
        provider,
        request,
        ProductResearchResult,
        preprocessor=_normalize_research_payload,
    )
    return (
        _enforce_fact_provenance(product_input, raw_research, source_extraction=source_extraction),
        usage,
    )


def generate_hooks(
    product_input: ProductInput,
    research: ProductResearchResult,
    provider: AIProvider,
) -> tuple[list[VideoHook], AIUsageRecord]:
    """Use case: generate short-form video opening hooks from verified/structured research."""
    template, user_prompt = render_prompt(
        "hook_generation",
        product_input.language,
        product_name=research.product_name,
        summary=research.summary,
        target_audience=", ".join(research.target_audience),
    )
    request = AIRequest(
        prompt_name=template.name,
        prompt_version=template.version,
        language=product_input.language.value,
        system_instruction=template.system_instruction,
        user_prompt=user_prompt,
        response_schema=HookGenerationResult.model_json_schema(),
        temperature=0.6,
        context={"product_name": research.product_name, "summary": research.summary},
    )
    result, usage = _call_and_validate(provider, request, HookGenerationResult)
    return result.hooks, usage


def generate_script(
    product_input: ProductInput,
    research: ProductResearchResult,
    primary_hook: VideoHook,
    provider: AIProvider,
) -> tuple[VideoScript, AIUsageRecord]:
    """Use case: generate a short-form video script with CTA and affiliate disclosure."""
    template, user_prompt = render_prompt(
        "script_generation",
        product_input.language,
        product_name=research.product_name,
        primary_hook=primary_hook.text,
        summary=research.summary,
        benefits="; ".join(research.benefits) or "(none)",
        limitations="; ".join(research.limitations) or "(none)",
    )
    request = AIRequest(
        prompt_name=template.name,
        prompt_version=template.version,
        language=product_input.language.value,
        system_instruction=template.system_instruction,
        user_prompt=user_prompt,
        response_schema=VideoScript.model_json_schema(),
        temperature=0.5,
        context={"product_name": research.product_name, "primary_hook": primary_hook.text},
    )
    return _call_and_validate(provider, request, VideoScript)


def generate_captions(
    product_input: ProductInput,
    research: ProductResearchResult,
    script: VideoScript,
    provider: AIProvider,
) -> tuple[list[PlatformCaption], AIUsageRecord]:
    """Use case: generate platform-specific hook, script, CTA, and caption per platform."""
    platform_names = [p.value for p in product_input.platforms]
    template, user_prompt = render_prompt(
        "caption_generation",
        product_input.language,
        platforms=", ".join(platform_names),
        product_name=research.product_name,
        script_summary=script.full_text[:1200],
        cta=script.cta,
        affiliate_disclosure=script.affiliate_disclosure,
    )
    request = AIRequest(
        prompt_name=template.name,
        prompt_version=template.version,
        language=product_input.language.value,
        system_instruction=template.system_instruction,
        user_prompt=user_prompt,
        response_schema=CaptionGenerationResult.model_json_schema(),
        temperature=0.5,
        context={
            "product_name": research.product_name,
            "platforms": platform_names,
            "cta": script.cta,
            "affiliate_disclosure": script.affiliate_disclosure,
        },
    )
    result, usage = _call_and_validate(provider, request, CaptionGenerationResult)

    # Keep only requested platforms in requested order (deduplicated).
    by_platform = {c.platform: c for c in result.captions}
    missing = [p.value for p in product_input.platforms if p not in by_platform]
    if missing:
        raise AIResponseError(f"AI caption response omitted required platforms: {missing}")

    ordered: list[PlatformCaption] = []
    for platform in product_input.platforms:
        item = by_platform[platform]
        disclosure = item.affiliate_disclosure.strip() or script.affiliate_disclosure
        ordered.append(item.model_copy(update={"affiliate_disclosure": disclosure}))

    if len(ordered) > 1 and len({c.caption.strip() for c in ordered}) < 2:
        raise AIResponseError(
            "AI returned identical copy-pasted captions across multiple platforms; "
            "each selected platform must have tailored content."
        )

    return ordered, usage


def generate_content_package(
    product_input: ProductInput,
    provider: AIProvider,
    *,
    actor: Actor = _SYSTEM_ACTOR,
    url_extractor: UrlExtractor = extract_product_page,
    extract_product_url: bool = True,
) -> ContentPackage:
    """Orchestrate URL extraction -> research -> hooks -> script -> platform contents."""
    project = ContentProject(
        title=f"{product_input.product_name} ({product_input.language.value})",
        market=product_input.market,
        platforms=product_input.platforms,
    )

    usage_records: list[AIUsageRecord] = []
    history_entries: list[GenerationHistoryEntry] = []
    prompt_versions: dict[str, str] = {}

    project.transition_to(ReviewStatus.RESEARCHING, actor, note="Starting AI product research")

    source_extraction: ProductSourceExtraction
    if product_input.product_url is not None and extract_product_url:
        ext_started = time.perf_counter()
        source_extraction = url_extractor(product_input.product_url)
        ext_ms = max(1, int((time.perf_counter() - ext_started) * 1000))
        ext_status = "ok" if source_extraction.status in {"extracted", "partial"} else "failed"
        history_entries.append(
            GenerationHistoryEntry(
                step="product_url_extraction",
                provider="http_extractor",
                model="static-html-v1",
                status=ext_status,
                attempts=1,
                latency_ms=ext_ms,
                note=(
                    f"Extracted {len(source_extraction.extracted_facts)} verified fact(s) from "
                    f"{source_extraction.final_url or source_extraction.url}"
                    if ext_status == "ok"
                    else source_extraction.error_reason
                ),
            )
        )
    else:
        source_extraction = ProductSourceExtraction(
            url=str(product_input.product_url) if product_input.product_url else None,
            status="not_provided",
        )

    try:
        research, research_usage = run_product_research(
            product_input, provider, source_extraction=source_extraction
        )
        usage_records.append(research_usage)
        history_entries.append(_history_from_usage("product_research", research_usage))
        prompt_versions[research_usage.prompt_name] = research_usage.prompt_version

        project.transition_to(
            ReviewStatus.PROCESSING, actor, note="Generating hooks, script, and platform contents"
        )
        hooks, hook_usage = generate_hooks(product_input, research, provider)
        usage_records.append(hook_usage)
        history_entries.append(_history_from_usage("hook_generation", hook_usage))
        prompt_versions[hook_usage.prompt_name] = hook_usage.prompt_version

        script, script_usage = generate_script(product_input, research, hooks[0], provider)
        usage_records.append(script_usage)
        history_entries.append(_history_from_usage("script_generation", script_usage))
        prompt_versions[script_usage.prompt_name] = script_usage.prompt_version

        captions, caption_usage = generate_captions(product_input, research, script, provider)
        usage_records.append(caption_usage)
        history_entries.append(_history_from_usage("caption_generation", caption_usage))
        prompt_versions[caption_usage.prompt_name] = caption_usage.prompt_version

        # Stops at READY_FOR_REVIEW: human approval is mandatory before publishing/production.
        project.transition_to(
            ReviewStatus.READY_FOR_REVIEW,
            actor,
            note=(
                "AI content package ready for human review "
                f"({provider.provider_name}/{provider.model_name})"
            ),
        )
    except AIError as exc:
        project.transition_to(ReviewStatus.FAILED, actor, note=f"{type(exc).__name__}: {exc}")
        raise

    return ContentPackage(
        language=product_input.language,
        market=product_input.market,
        provider=provider.provider_name,
        model=provider.model_name,
        research=research,
        source_extraction=source_extraction,
        hooks=hooks,
        script=script,
        cta=script.cta,
        affiliate_disclosure=script.affiliate_disclosure,
        captions=captions,
        project=project,
        usage=usage_records,
        generation_history=history_entries,
        prompt_versions=prompt_versions,
    )
