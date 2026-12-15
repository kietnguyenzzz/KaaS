"""AI Content Engine: structured research, hooks, scripts, captions, and video bridge."""

from kaytiee.modules.content.bridge import (
    build_render_job_from_package,
    load_content_package,
    review_content_package,
    save_content_package,
)
from kaytiee.modules.content.prompts import (
    PromptTemplate,
    get_prompt_template,
    list_prompt_templates,
    render_prompt,
)
from kaytiee.modules.content.schemas import (
    AIUsageRecord,
    ContentLanguage,
    ContentPackage,
    PlatformCaption,
    ProductInput,
    ProductResearchResult,
    VideoHook,
    VideoScript,
)
from kaytiee.modules.content.service import (
    generate_captions,
    generate_content_package,
    generate_hooks,
    generate_script,
    run_product_research,
)

__all__ = [
    "AIUsageRecord",
    "ContentLanguage",
    "ContentPackage",
    "PlatformCaption",
    "ProductInput",
    "ProductResearchResult",
    "PromptTemplate",
    "VideoHook",
    "VideoScript",
    "build_render_job_from_package",
    "generate_captions",
    "generate_content_package",
    "generate_hooks",
    "generate_script",
    "get_prompt_template",
    "list_prompt_templates",
    "load_content_package",
    "render_prompt",
    "review_content_package",
    "run_product_research",
    "save_content_package",
]
