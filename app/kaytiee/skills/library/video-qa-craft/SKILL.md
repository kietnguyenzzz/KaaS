---
id: video-qa-craft
name: Short-Form Video QA & FFmpeg Mastering Craft
version: 1.0.0
description: "Verification checklist for 9:16 vertical videos: H.264/AAC compliance, -14 LUFS loudness, subtitle safe-zone, and black-frame detection."
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
pipeline_stage: video_qa
max_context_chars: 1300
requires_tier: read_only
source_reference: adapted from kajisho5/ffmpeg-skill (MIT) & vidmoat/skills (Apache-2.0)
enabled: true
---

# Video Quality Assurance & Mastering Standards

1. **Container & Codec:** MP4 (`+faststart`), H.264 (`yuv420p`), even 9:16 dimensions (`1080x1920`), steady 24-30 FPS, AAC stereo audio (`128k`).
2. **Audio Loudness:** Normalize speech to EBU R128 (`I=-14 LUFS`, `TP=-1.5 dB`, `LRA=11`) and duck background music via `sidechaincompress` when present.
3. **Subtitle Safe-Zone:** Keep bottom margin >= 80px (9:16) with high-contrast outline so captions stay legible above TikTok/Shorts UI controls.
4. **Visual Integrity:** Verify `blackdetect` ratio stays below 25% of total duration and confirm duration matches storyboard timeline.
