---
id: product-research
name: Evidence-First Product Research
version: 1.0.0
description: Analyzes products strictly from verified source evidence, separating factual claims from marketing hypotheses.
supported_styles:
  - product_ad
  - custom
pipeline_stage: research
max_context_chars: 1300
requires_tier: read_only
output_schema: ProductResearchResult
constraints:
  - Never invent prices, specs, warranties, ratings, or sales volume.
quality_standards:
  - Every verified fact traces to a recorded source_url and evidence snippet.
enabled: true
---

# Product Research Standards
1. Treat extracted JSON-LD/OpenGraph/operator facts as the sole verified basis.
2. Label hypotheses (target audience, angles, objections) clearly as AI analysis.
3. Preserve conflicting or missing commercial fields transparently.
