/* KaaS — AI Creative Studio Frontend (Vanilla ES6, Local-Only, Zero Plaintext Secrets) */
(() => {
  "use strict";

  const PAGE_TITLES = {
    home: "Trang chủ",
    create: "Create Studio",
    projects: "Dự án",
    references: "Thư viện tham chiếu",
    assets: "Tài nguyên",
    review: "Duyệt & Xuất bản",
    settings: "Cài đặt BYOK",
  };

  const state = {
    currentView: "home",
    createMode: "storytelling",
    projectFilter: "all",
    assetTab: "characters",
    health: null,
    providers: [],
    credentialBackend: "",
    credentialWritable: false,
    projects: [],
    storyboards: [],
    references: [],
    styleProfiles: [],
    characters: [],
    products: [],
    voices: [],
    backgrounds: { directory: "", items: [] },
    renders: [],
    usage: null,
    skills: [],
    skillStyles: [],
    skillStages: [],
    activeStoryboard: null,
    pollTimer: null,
    previewAudioUrl: null,
  };

  const $ = (id) => document.getElementById(id);
  const qs = (sel, root = document) => root.querySelector(sel);
  const qsa = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function unregisterStaleServiceWorkers() {
    if ("serviceWorker" in navigator) {
      try {
        const regs = await navigator.serviceWorker.getRegistrations();
        await Promise.all(regs.map((r) => r.unregister()));
      } catch (_) {
        // Ignore browser restriction in local mode.
      }
    }
  }

  function toast(message, type = "info") {
    const stack = $("toastStack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = `toast ${type === "error" ? "toast-error" : type === "success" ? "toast-success" : ""}`;
    el.textContent = message;
    stack.appendChild(el);
    window.setTimeout(() => el.remove(), 4200);
  }

  async function apiFetch(url, options = {}) {
    const opts = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const resp = await fetch(url, opts);
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      let errorCode = null;
      try {
        const errBody = await resp.json();
        if (errBody && typeof errBody.detail === "object" && errBody.detail !== null) {
          detail = errBody.detail.message || JSON.stringify(errBody.detail);
          errorCode = errBody.detail.error_code || null;
        } else {
          detail = errBody.detail || errBody.message || detail;
        }
      } catch (_) {
        // Keep status fallback.
      }
      const err = new Error(detail);
      if (errorCode) err.errorCode = errorCode;
      throw err;
    }
    const contentType = resp.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      return resp.json();
    }
    return resp;
  }

  function openModal(title, htmlContent) {
    $("modalTitle").textContent = title;
    $("modalBody").innerHTML = htmlContent;
    $("modalBackdrop").hidden = false;
  }

  function closeModal() {
    $("modalBackdrop").hidden = true;
    $("modalBody").innerHTML = "";
  }

  function statusPill(status) {
    const map = {
      approved: ["pill-success", "Đã duyệt"],
      completed: ["pill-success", "Hoàn tất"],
      ready_for_review: ["pill-warn", "Chờ duyệt"],
      draft: ["pill-warn", "Nháp"],
      queued: ["pill-brand", "Trong hàng đợi"],
      running: ["pill-brand", "Đang render"],
      changes_requested: ["pill-danger", "Cần chỉnh sửa"],
      failed: ["pill-danger", "Lỗi"],
      cancelled: ["pill-danger", "Đã hủy"],
    };
    const [cls, label] = map[status] || ["", status || "—"];
    return `<span class="pill ${cls}">${esc(label)}</span>`;
  }

  function formatTime(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString("vi-VN");
    } catch (_) {
      return iso;
    }
  }

  // -------------------- Navigation & Theme --------------------

  function initTheme() {
    const saved = window.localStorage.getItem("kaas_theme");
    // Dark mode is the default; only apply light mode if explicitly saved.
    if (saved === "light") {
      document.documentElement.setAttribute("data-theme", "light");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    $("themeToggleBtn").addEventListener("click", () => {
      const isLight = document.documentElement.getAttribute("data-theme") === "light";
      if (isLight) {
        document.documentElement.removeAttribute("data-theme");
        window.localStorage.setItem("kaas_theme", "dark");
      } else {
        document.documentElement.setAttribute("data-theme", "light");
        window.localStorage.setItem("kaas_theme", "light");
      }
    });
  }

  function closeMobileSidebar() {
    $("sidebar").classList.remove("open");
    $("sidebarBackdrop").hidden = true;
  }

  function updateGreeting() {
    const el = $("topbarGreeting");
    if (!el) return;
    const h = new Date().getHours();
    const part = h < 12 ? "CHÀO BUỔI SÁNG" : h < 18 ? "CHÀO BUỔI CHIỀU" : "CHÀO BUỔI TỐI";
    el.textContent = `${part} · KAAS STUDIO`;
  }

  function navigate(view) {
    const target = PAGE_TITLES[view] ? view : "home";
    state.currentView = target;
    if (window.location.hash !== `#${target}`) {
      window.location.hash = `#${target}`;
    }
    qsa(".view").forEach((el) => {
      el.hidden = el.id !== `view-${target}`;
    });
    qsa(".nav-link, .mobile-nav-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.nav === target);
    });
    $("topbarTitle").textContent = PAGE_TITLES[target];
    closeMobileSidebar();
    if (target === "settings") loadUsageAndDiagnostics();
  }

  function setCreateMode(mode) {
    state.createMode = mode === "affiliate" ? "affiliate" : "storytelling";
    $("chooseStorytellingBtn").classList.toggle("active", state.createMode === "storytelling");
    $("chooseAffiliateBtn").classList.toggle("active", state.createMode === "affiliate");
    $("createStorytellingPane").hidden = state.createMode !== "storytelling";
    $("createAffiliatePane").hidden = state.createMode !== "affiliate";
  }

  function updateStoryCharPreview() {
    const box = $("storyCharMiniPreview");
    if (!box) return;
    const char = state.characters.find((c) => c.id === $("storyCharacter").value);
    if (!char) {
      box.hidden = true;
      return;
    }
    $("storyCharMiniImg").src = char.sheet_svg_url;
    $("storyCharMiniName").textContent = char.name;
    $("storyCharMiniMeta").textContent = `${char.role || char.style} · v${char.version || 1}`;
    box.hidden = false;
  }

  function updateStoryCharCount() {
    const el = $("storyCharCount");
    if (!el) return;
    const total = ($("storyTopic").value || "").length + ($("storyNotes").value || "").length;
    el.textContent = `${total} ký tự`;
  }

  // -------------------- Data Loading --------------------

  async function refreshAll() {
    try {
      const [
        health,
        providersRes,
        projectsRes,
        storyboardsRes,
        charsRes,
        productsRes,
        voicesRes,
        rendersRes,
        bgRes,
        refsRes,
        profilesRes,
      ] = await Promise.all([
        apiFetch("/api/health"),
        apiFetch("/api/providers"),
        apiFetch("/api/projects"),
        apiFetch("/api/storyboards"),
        apiFetch("/api/characters"),
        apiFetch("/api/products"),
        apiFetch("/api/voices"),
        apiFetch("/api/renders"),
        apiFetch("/api/backgrounds"),
        apiFetch("/api/references"),
        apiFetch("/api/style-profiles"),
      ]);
      state.health = health;
      state.providers = providersRes.items || [];
      state.credentialBackend = providersRes.credential_backend || "environment_only";
      state.credentialWritable = Boolean(providersRes.credential_writable);
      state.projects = projectsRes.items || [];
      state.storyboards = storyboardsRes.items || [];
      state.characters = charsRes.items || [];
      state.products = productsRes.items || [];
      state.voices = voicesRes.items || [];
      state.renders = rendersRes.items || [];
      state.backgrounds = bgRes || { directory: "", items: [] };
      state.references = refsRes.items || [];
      state.styleProfiles = profilesRes.items || [];

      renderShellStatus();
      renderHome();
      renderCreateDropdowns();
      renderProjects();
      renderReferencesAndProfiles();
      renderAssets();
      renderReviewAndQueue();
      renderProviders();
      syncPolling();
    } catch (err) {
      toast(`Không thể tải dữ liệu từ backend: ${err.message}`, "error");
    }
  }

  async function loadUsageAndDiagnostics() {
    try {
      const [usageRes, skillsRes] = await Promise.all([
        apiFetch("/api/usage"),
        apiFetch("/api/skills"),
      ]);
      state.usage = usageRes;
      state.skills = skillsRes.items || [];
      state.skillStyles = skillsRes.styles || [];
      state.skillStages = skillsRes.stages || [];
      renderUsageAndDiagnostics();
      renderSkillsManager();
    } catch (err) {
      toast(`Không tải được thống kê sử dụng: ${err.message}`, "error");
    }
  }

  function syncPolling() {
    const hasActive = state.renders.some((j) => j.status === "queued" || j.status === "running");
    if (hasActive && !state.pollTimer) {
      state.pollTimer = window.setInterval(async () => {
        try {
          const res = await apiFetch("/api/renders");
          state.renders = res.items || [];
          renderHome();
          renderReviewAndQueue();
          if (!state.renders.some((j) => j.status === "queued" || j.status === "running")) {
            window.clearInterval(state.pollTimer);
            state.pollTimer = null;
          }
        } catch (_) {
          // Stop polling silently on disconnect.
        }
      }, 2200);
    } else if (!hasActive && state.pollTimer) {
      window.clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  // -------------------- Renderers --------------------

  function renderShellStatus() {
    const gemini = state.providers.find((p) => p.id === "gemini");
    const hasGemini = Boolean(gemini && gemini.credential && gemini.credential.configured);
    const pill = $("providerStatusPill");
    if (hasGemini) {
      pill.className = "pill pill-success";
      pill.innerHTML = `<span class="status-dot dot-ok"></span><span>BYOK Gemini: Sẵn sàng</span>`;
    } else {
      pill.className = "pill pill-warn";
      pill.innerHTML = `<span class="status-dot dot-warn"></span><span>Chế độ Offline / Chưa có Key</span>`;
    }
    $("homeProviderWarning").hidden = hasGemini;
    $("engineMeta").textContent = state.health
      ? `Local-only · ${state.health.model}`
      : "Chưa kết nối";

    const totalProj = state.projects.length + state.storyboards.length;
    const pendingCount =
      state.projects.filter((p) => p.status !== "approved").length +
      state.storyboards.filter((s) => s.status !== "approved").length;

    const projBadge = $("navBadgeProjects");
    projBadge.textContent = String(totalProj);
    projBadge.hidden = totalProj === 0;

    const revBadge = $("navBadgeReview");
    revBadge.textContent = String(pendingCount);
    revBadge.hidden = pendingCount === 0;

    const refsBadge = $("navBadgeRefs");
    if (refsBadge) {
      refsBadge.textContent = String(state.styleProfiles.length);
      refsBadge.hidden = state.styleProfiles.length === 0;
    }
  }

  function renderHome() {
    const totalProj = state.projects.length + state.storyboards.length;
    const pendingCount =
      state.projects.filter((p) => p.status !== "approved").length +
      state.storyboards.filter((s) => s.status !== "approved").length;
    const completed = state.renders.filter((r) => r.status === "completed").length;

    $("statTotalProjects").textContent = String(totalProj);
    if ($("statStyleProfiles")) $("statStyleProfiles").textContent = String(state.styleProfiles.length);
    $("statPendingReview").textContent = String(pendingCount);
    $("statCompletedRenders").textContent = String(completed);

    const combined = [
      ...state.storyboards.map((s) => ({
        kind: "Storytelling",
        id: s.id,
        title: s.title,
        status: s.status,
        meta: `${s.video_style} · ${s.scenes_count} cảnh · ${s.provider}`,
        created_at: s.created_at,
      })),
      ...state.projects.map((p) => ({
        kind: "Affiliate",
        id: p.id,
        title: p.product_name,
        status: p.status,
        meta: `${p.provider} / ${p.model} · ${p.verified_facts} dữ kiện xác minh`,
        created_at: p.created_at,
      })),
    ]
      .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
      .slice(0, 5);

    const projEl = $("homeRecentProjects");
    if (!combined.length) {
      projEl.innerHTML = `<div class="empty-state"><h4>Chưa có dự án nào</h4><p>Bấm "Tạo video mới" để bắt đầu quy trình Storytelling hoặc Affiliate.</p></div>`;
    } else {
      projEl.innerHTML = combined
        .map(
          (item) => `
          <div class="list-item">
            <div class="list-item-main">
              <div class="list-item-title">${esc(item.title)}</div>
              <div class="list-item-meta">${esc(item.kind)} · ${esc(item.meta)}</div>
            </div>
            ${statusPill(item.status)}
          </div>`
        )
        .join("");
    }

    const renEl = $("homeRecentRenders");
    const recentRenders = state.renders.slice(0, 5);
    if (!recentRenders.length) {
      renEl.innerHTML = `<div class="empty-state"><h4>Chưa có video nào được render</h4><p>Sau khi duyệt Storyboard hoặc gói nội dung, bạn có thể đưa vào hàng đợi xuất MP4.</p></div>`;
    } else {
      renEl.innerHTML = recentRenders
        .map(
          (job) => `
          <div class="list-item">
            <div class="list-item-main">
              <div class="list-item-title">${esc(job.title || job.project_id)}</div>
              <div class="list-item-meta">Chế độ: ${esc(job.render_mode || "vector")} · Giai đoạn: ${esc(job.stage || job.status)}</div>
            </div>
            <div class="list-item-actions">
              ${statusPill(job.status)}
              ${job.download_url ? `<a class="btn btn-secondary btn-sm" href="${esc(job.download_url)}?download=true">Tải MP4</a>` : ""}
            </div>
          </div>`
        )
        .join("");
    }
  }

  function renderCreateDropdowns() {
    const charSel = $("storyCharacter");
    const prevChar = charSel.value;
    charSel.innerHTML = state.characters
      .map((c) => `<option value="${esc(c.id)}">${esc(c.name)} (${esc(c.style)})</option>`)
      .join("");
    if (prevChar && state.characters.some((c) => c.id === prevChar)) charSel.value = prevChar;
    updateStoryCharPreview();

    const voiceOptions = state.voices
      .map(
        (v) =>
          `<option value="${esc(v.id)}">${esc(v.name)} — ${
            v.provider === "gemini_tts" ? "Gemini TTS (Biểu cảm)" : "Windows SAPI (Offline)"
          }</option>`
      )
      .join("");
    $("storyVoice").innerHTML = voiceOptions;
    $("previewVoiceSelect").innerHTML = voiceOptions;

    const prodSel = $("affSavedProduct");
    prodSel.innerHTML =
      `<option value="">— Nhập sản phẩm mới bên dưới —</option>` +
      state.products
        .map((p) => `<option value="${esc(p.id)}">${esc(p.name)} (${esc(p.niche)})</option>`)
        .join("");

    const profileOpts =
      `<option value="">— Không dùng Style Profile tham chiếu —</option>` +
      state.styleProfiles
        .map(
          (sp) =>
            `<option value="${esc(sp.id)}">${esc(sp.name)} (${esc(sp.recommended_aspect_ratio)} · v${esc(sp.version || 1)})</option>`
        )
        .join("");
    for (const selId of ["storyStyleProfile", "affStyleProfile"]) {
      const sel = $(selId);
      if (!sel) continue;
      const prev = sel.value;
      sel.innerHTML = profileOpts;
      if (prev && state.styleProfiles.some((sp) => sp.id === prev)) sel.value = prev;
    }
  }

  async function updateDurationEstimate() {
    const inp = $("storyDurationInput");
    if (!inp) return;
    const secs = Math.max(10, Math.min(600, Number(inp.value) || 30));
    const lang = $("storyLanguage") ? $("storyLanguage").value : "vi";
    qsa("#storyDurationPresets .dur-pill").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.dur) === secs);
    });
    const labelText = secs >= 60 && secs % 60 === 0 ? `${secs / 60} phút` : `${secs} giây`;
    const fmt = secs <= 90 ? "Short-form" : "Long-form";
    if ($("storyDurationBadge")) $("storyDurationBadge").textContent = `${labelText} (${fmt})`;
    try {
      const plan = await apiFetch(
        `/api/duration/plan?seconds=${encodeURIComponent(secs)}&language=${encodeURIComponent(lang)}`
      );
      if ($("estScenes")) $("estScenes").textContent = `${plan.min_scenes}–${plan.max_scenes} cảnh (gợi ý ${plan.recommended_scenes})`;
      if ($("estWords")) $("estWords").textContent = `${plan.min_words}–${plan.max_words} từ (~${plan.target_words} từ)`;
      if ($("estTol")) $("estTol").textContent = `±${plan.tolerance_seconds}s`;
    } catch (_) {
      // Keep graceful local estimate if backend unavailable.
    }
  }

  function renderReferencesAndProfiles() {
    const refEl = $("referencesList");
    if (refEl) {
      if (!state.references.length) {
        refEl.innerHTML = `<div class="empty-state"><h4>Chưa có video tham chiếu nào</h4><p>Tải lên file MP4/MOV/WEBM ở khung phía trên để phân tích kỹ thuật &amp; phong cách.</p></div>`;
      } else {
        refEl.innerHTML = state.references
          .map((r) => {
            const m = r.metadata || {};
            const swatches = (r.color_palette || [])
              .map((hex) => `<span class="color-swatch" style="background:${esc(hex)}" title="${esc(hex)}"></span>`)
              .join("");
            const sourceBadge =
              r.source_type === "direct_url"
                ? `<span class="pill pill-brand">URL trực tiếp</span>`
                : r.source_type === "youtube_oembed"
                  ? `<span class="pill pill-success">YouTube oEmbed</span>`
                  : `<span class="pill">Tải lên</span>`;
            const statusClass =
              r.analysis_status === "analyzed"
                ? "pill-success"
                : r.analysis_status === "metadata_only"
                  ? "pill-brand"
                  : "pill-warn";
            const statusLabel =
              r.analysis_status === "analyzed"
                ? "Đã phân tích"
                : r.analysis_status === "metadata_only"
                  ? "Metadata"
                  : "Chưa phân tích";
            const techLine = r.metadata
              ? `${esc(m.duration_seconds)}s · ${esc(m.width)}×${esc(m.height)} (${esc(m.aspect_ratio)}) · ${esc(m.fps)}fps · ${esc(m.video_codec)} · Audio: ${m.has_audio ? esc(m.audio_codec || "yes") : "không"}`
              : `${r.source_author ? `Kênh: ${esc(r.source_author)} · ` : ""}Chỉ nhập metadata hợp lệ (không tải stream video)`;
            return `
            <div class="card" style="padding:14px; background:var(--surface-elevated);">
              <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px; flex-wrap:wrap;">
                <div>
                  <div class="list-item-title" style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                    <span>${esc(r.name)}</span>
                    ${sourceBadge}
                  </div>
                  <div class="list-item-meta">${techLine}</div>
                  ${
                    r.source_url
                      ? `<div class="list-item-meta" style="word-break:break-all;">Nguồn: ${esc(r.source_url)}</div>`
                      : ""
                  }
                  ${
                    r.analysis_status === "analyzed"
                      ? `<div class="list-item-meta" style="margin-top:4px; display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                          <span>Nhịp: <strong>${esc(r.pacing_label)}</strong> (${esc(r.avg_shot_seconds)}s/shot · ${esc(r.detected_scene_cuts)} cuts)</span>
                          <span>Ánh sáng: <strong>${esc(r.lighting_mood)}</strong></span>
                          <span class="color-swatches">${swatches}</span>
                        </div>`
                      : ""
                  }
                </div>
                <div class="list-item-actions">
                  <span class="pill ${statusClass}">${statusLabel}</span>
                  ${
                    r.source_type !== "youtube_oembed"
                      ? `<button class="btn btn-primary btn-sm" type="button" data-analyze-ref="${esc(r.id)}">
                          ${r.analysis_status === "analyzed" ? "Phân tích lại" : "Phân tích & Tạo Style"}
                        </button>`
                      : ""
                  }
                  <button class="btn btn-danger btn-sm" type="button" data-del-ref="${esc(r.id)}" data-del-ref-name="${esc(r.name)}">Xóa</button>
                </div>
              </div>
              ${
                r.contact_sheet_url
                  ? `<img class="contact-sheet-img" src="${esc(r.contact_sheet_url)}" alt="Contact sheet ${esc(r.name)}" loading="lazy">`
                  : r.thumbnail_url
                    ? `<img class="contact-sheet-img" style="max-height:220px; width:auto;" src="${esc(r.thumbnail_url)}" alt="Thumbnail ${esc(r.name)}" loading="lazy">`
                    : ""
              }
            </div>`;
          })
          .join("");
      }
    }

    const profEl = $("styleProfilesList");
    if (profEl) {
      if (!state.styleProfiles.length) {
        profEl.innerHTML = `<div class="empty-state"><h4>Chưa có Style Profile nào</h4><p>Hãy tải một video tham chiếu rồi bấm "Phân tích &amp; Tạo Style".</p></div>`;
      } else {
        profEl.innerHTML = state.styleProfiles
          .map(
            (sp) => `
            <div class="list-item" style="flex-direction:column; align-items:stretch;">
              <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px; flex-wrap:wrap;">
                <div>
                  <div class="list-item-title">${esc(sp.name)} <span class="pill">v${esc(sp.version || 1)}</span></div>
                  <div class="list-item-meta">${esc(sp.description)}</div>
                  <div class="list-item-meta" style="margin-top:4px;">
                    Gợi ý: <strong>${esc(sp.recommended_aspect_ratio)}</strong> · ${esc(sp.recommended_fps)}fps · ${esc(sp.recommended_video_style)} · Mode: ${esc(sp.analysis_mode)}
                  </div>
                </div>
                <div class="list-item-actions">
                  <button class="btn btn-primary btn-sm" type="button" data-apply-profile="${esc(sp.id)}">Áp dụng tạo video</button>
                  <button class="btn btn-secondary btn-sm" type="button" data-edit-profile="${esc(sp.id)}">Sửa</button>
                  <button class="btn btn-secondary btn-sm" type="button" data-dup-profile="${esc(sp.id)}">Nhân bản</button>
                  <button class="btn btn-danger btn-sm" type="button" data-del-profile="${esc(sp.id)}" data-del-profile-name="${esc(sp.name)}">Xóa</button>
                </div>
              </div>
            </div>`
          )
          .join("");
      }
    }
  }

  function renderProjects() {
    const query = ($("projectSearchInput").value || "").trim().toLowerCase();
    let rows = [];
    if (state.projectFilter === "all" || state.projectFilter === "storyboards") {
      rows.push(
        ...state.storyboards.map((s) => ({
          type: "storyboard",
          id: s.id,
          title: s.title,
          subtitle: `Storytelling · ${s.video_style} · ${s.scenes_count} cảnh (${s.total_duration_seconds}s) · ${s.provider}`,
          status: s.status,
          created_at: s.created_at,
        }))
      );
    }
    if (state.projectFilter === "all" || state.projectFilter === "affiliate") {
      rows.push(
        ...state.projects.map((p) => ({
          type: "project",
          id: p.id,
          title: p.product_name,
          subtitle: `Affiliate · ${p.provider}/${p.model} · ${p.verified_facts} xác minh · ${p.total_tokens} tokens`,
          status: p.status,
          created_at: p.created_at,
        }))
      );
    }
    if (query) {
      rows = rows.filter(
        (r) => r.title.toLowerCase().includes(query) || r.subtitle.toLowerCase().includes(query)
      );
    }
    rows.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));

    const listEl = $("projectsList");
    if (!rows.length) {
      listEl.innerHTML = query
        ? `<div class="empty-state"><h4>Không tìm thấy dự án khớp "${esc(query)}"</h4><p>Thử từ khóa khác hoặc xóa bộ lọc tìm kiếm hiện tại.</p><button class="btn btn-secondary btn-sm" style="margin-top:10px;" type="button" data-clear-input="projectSearchInput">Xóa tìm kiếm</button></div>`
        : `<div class="empty-state"><h4>Chưa có dự án nào</h4><p>Hãy bắt đầu tạo video Storytelling hoặc Affiliate đầu tiên của bạn.</p><a class="btn btn-primary btn-sm" style="margin-top:10px;" href="#create" data-nav="create">Tạo dự án đầu tiên</a></div>`;
      return;
    }
    listEl.innerHTML = rows
      .map(
        (r) => `
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">${esc(r.title)}</div>
            <div class="list-item-meta">${esc(r.subtitle)} · ${esc(formatTime(r.created_at))}</div>
          </div>
          <div class="list-item-actions">
            ${statusPill(r.status)}
            <button class="btn btn-secondary btn-sm" type="button" data-inspect-type="${esc(r.type)}" data-inspect-id="${esc(r.id)}">Xem chi tiết</button>
            <button class="btn btn-danger btn-sm" type="button" data-del-entity="${esc(r.type)}" data-del-id="${esc(r.id)}" data-del-title="${esc(r.title)}">Xóa</button>
          </div>
        </div>`
      )
      .join("");
  }

  function renderAssets() {
    // Characters
    const charsGrid = $("charactersGrid");
    if (!state.characters.length) {
      charsGrid.innerHTML = `<div class="empty-state"><h4>Chưa có nhân vật</h4></div>`;
    } else {
      charsGrid.innerHTML = state.characters
        .map(
          (c) => `
          <div class="char-card">
            <div class="char-preview">
              <img src="${esc(c.sheet_svg_url)}" alt="${esc(c.name)}" loading="lazy">
            </div>
            <div class="char-body">
              <div style="display:flex; justify-content:space-between; align-items:center; gap:6px;">
                <strong>${esc(c.name)}</strong>
                <span class="pill">${esc(c.species_type || c.style)}</span>
              </div>
              <div class="help-text">${esc(c.role || "")} · v${esc(c.version || 1)}</div>
              <div style="display:flex; gap:6px; margin-top:auto;">
                <button class="btn btn-secondary btn-sm" type="button" data-dup-char="${esc(c.id)}">Nhân bản</button>
                <button class="btn btn-danger btn-sm" type="button" data-del-char="${esc(c.id)}" data-del-name="${esc(c.name)}">Xóa</button>
              </div>
            </div>
          </div>`
        )
        .join("");
    }

    // Products
    const prodList = $("productsList");
    if (!state.products.length) {
      prodList.innerHTML = `<div class="empty-state"><h4>Thư viện sản phẩm trống</h4><p>Dán link sản phẩm ở trên để trích xuất thông tin có nguồn chứng thực.</p></div>`;
    } else {
      prodList.innerHTML = state.products
        .map(
          (p) => `
          <div class="list-item">
            <div class="list-item-main">
              <div class="list-item-title">${esc(p.name)}</div>
              <div class="list-item-meta">${esc(p.niche)} · ${esc((p.facts || []).length)} dữ kiện · ${esc(p.product_url || "Nhập thủ công")}</div>
            </div>
            <div class="list-item-actions">
              ${p.product_url ? `<button class="btn btn-secondary btn-sm" type="button" data-reextract-prod="${esc(p.id)}">Trích xuất lại</button>` : ""}
            </div>
          </div>`
        )
        .join("");
    }

    // Voices
    $("voicesList").innerHTML = state.voices
      .map(
        (v) => `
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">${esc(v.name)}</div>
            <div class="list-item-meta">Provider: ${esc(v.provider)} · Ngôn ngữ: ${esc(v.language)} · Giọng: ${esc(v.voice_name)}</div>
          </div>
          <span class="pill ${v.provider === "gemini_tts" ? "pill-brand" : ""}">
            ${v.provider === "gemini_tts" ? "Biểu cảm (AI)" : "Offline SAPI (Phẳng)"}
          </span>
        </div>`
      )
      .join("");

    // Backgrounds
    $("bgDirLabel").textContent = `Thư mục: ${state.backgrounds.directory || "storage/assets/backgrounds"}`;
    const bgItems = state.backgrounds.items || [];
    $("backgroundsList").innerHTML = bgItems.length
      ? bgItems.map((f) => `<div class="list-item"><div class="list-item-title">${esc(f)}</div></div>`).join("")
      : `<div class="empty-state"><h4>Chưa có ảnh bối cảnh cục bộ</h4><p>Thêm file .png / .jpg vào thư mục bối cảnh trên để dùng trong Storyboard.</p></div>`;
  }

  function renderReviewAndQueue() {
    const pendingItems = [
      ...state.storyboards
        .filter((s) => s.status !== "approved")
        .map((s) => ({
          entity: "storyboard",
          id: s.id,
          title: s.title,
          meta: `Storytelling · ${s.video_style} · ${s.scenes_count} cảnh · ${s.provider}`,
          status: s.status,
        })),
      ...state.projects
        .filter((p) => p.status !== "approved")
        .map((p) => ({
          entity: "project",
          id: p.id,
          title: p.product_name,
          meta: `Affiliate · ${p.provider}/${p.model} · ${p.verified_facts} xác minh / ${p.unverified_claims} chưa xác minh`,
          status: p.status,
        })),
    ];

    const pendingEl = $("pendingReviewList");
    if (!pendingItems.length) {
      pendingEl.innerHTML = `<div class="empty-state"><h4>Không có mục nào đang chờ duyệt</h4><p>Tất cả dự án hiện tại đã được xử lý.</p></div>`;
    } else {
      pendingEl.innerHTML = pendingItems
        .map(
          (item) => `
          <div class="list-item">
            <div class="list-item-main">
              <div class="list-item-title">${esc(item.title)}</div>
              <div class="list-item-meta">${esc(item.meta)}</div>
            </div>
            <div class="list-item-actions">
              ${statusPill(item.status)}
              <button class="btn btn-secondary btn-sm" type="button" data-inspect-type="${esc(item.entity)}" data-inspect-id="${esc(item.id)}">Xem</button>
              <button class="btn btn-success btn-sm" type="button" data-review-entity="${esc(item.entity)}" data-review-id="${esc(item.id)}" data-review-action="approve">Phê duyệt</button>
              <button class="btn btn-secondary btn-sm" type="button" data-review-entity="${esc(item.entity)}" data-review-id="${esc(item.id)}" data-review-action="request-changes">Yêu cầu sửa</button>
              <button class="btn btn-danger btn-sm" type="button" data-del-entity="${esc(item.entity)}" data-del-id="${esc(item.id)}" data-del-title="${esc(item.title)}">Xóa</button>
            </div>
          </div>`
        )
        .join("");
    }

    const queueEl = $("renderQueueList");
    if (!state.renders.length) {
      queueEl.innerHTML = `<div class="empty-state"><h4>Hàng đợi render trống</h4><p>Hãy duyệt một Storyboard rồi bấm "Duyệt & Render Video" để xuất MP4.</p></div>`;
      return;
    }

    queueEl.innerHTML = state.renders
      .map((job) => {
        const res = job.result || {};
        const qa = res.qa || {};
        const methodLabel = res.animation_method_label || job.render_mode || "vector";
        const profileLabel =
          res.production_profile === "ai_production" ? "AI Production" : "Offline Preview";
        const durBadge =
          res.target_duration_seconds != null && res.actual_duration_seconds != null
            ? `<span class="pill ${res.duration_within_tolerance ? "pill-success" : "pill-warn"}">Mục tiêu ${esc(res.target_duration_seconds)}s · Thực tế ${esc(res.actual_duration_seconds)}s</span>`
            : "";
        const progress = typeof job.progress === "number" ? job.progress : job.status === "completed" ? 100 : 0;
        const canCancel = job.status === "queued" || job.status === "running";
        const canRetry = job.status === "failed" || job.status === "cancelled";
        const isRunning = job.status === "running";
        const jobTitle = job.title || job.project_id;

        return `
        <div class="card" style="padding:16px; background:var(--surface-elevated); overflow:visible;">
          <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap;">
            <div style="min-width:0; flex:1;">
              <div class="list-item-title">${esc(jobTitle)}</div>
              <div class="list-item-meta">
                Phương thức: <strong>${esc(methodLabel)}</strong> · Giai đoạn: ${esc(job.stage || job.status)} · Lần thử #${esc(job.attempt || 1)}
              </div>
              ${job.error ? `<div class="help-text" style="color:var(--danger); margin-top:4px;">${esc(job.error)}</div>` : ""}
            </div>
            <div class="list-item-actions">
              <span class="pill ${res.production_profile === "ai_production" ? "pill-brand" : ""}">${esc(profileLabel)}</span>
              ${durBadge}
              ${statusPill(job.status)}
              ${qa.passed === true ? `<span class="pill pill-success">QA Đạt</span>` : ""}
              ${job.download_url ? `<a class="btn btn-primary btn-sm" href="${esc(job.download_url)}?download=true"><svg class="ico ico-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg><span>Tải MP4</span></a>` : ""}
              <div class="menu-anchor">
                <button class="icon-btn" type="button" aria-label="Thao tác khác" aria-haspopup="menu" aria-expanded="false" data-job-menu-trigger="${esc(job.id)}">
                  <svg class="ico" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.75"/><circle cx="12" cy="12" r="1.75"/><circle cx="12" cy="19" r="1.75"/></svg>
                </button>
                <div class="action-menu" role="menu" data-job-menu="${esc(job.id)}" hidden>
                  ${canCancel ? `<button class="action-menu-item" role="menuitem" type="button" data-cancel-job="${esc(job.id)}">Hủy job (Cancel)</button>` : ""}
                  ${canRetry ? `<button class="action-menu-item" role="menuitem" type="button" data-retry-job="${esc(job.id)}">Thử lại (Retry)</button>` : ""}
                  ${job.download_url ? `<a class="action-menu-item" role="menuitem" href="${esc(job.download_url)}?download=true">Tải file MP4</a>` : ""}
                  <div class="action-menu-sep"></div>
                  ${
                    isRunning
                      ? `<button class="action-menu-item danger" role="menuitem" type="button" disabled title="Hãy bấm Hủy trước khi xóa job đang chạy">Xóa bản ghi (đang chạy)</button>`
                      : `<button class="action-menu-item danger" role="menuitem" type="button" data-del-job="${esc(job.id)}" data-del-job-title="${esc(jobTitle)}" data-del-job-status="${esc(job.status)}">Xóa khỏi hàng đợi</button>`
                  }
                  ${
                    job.download_url && !isRunning
                      ? `<button class="action-menu-item danger" role="menuitem" type="button" data-del-job-file="${esc(job.id)}" data-del-job-title="${esc(jobTitle)}">Xóa file MP4 trên đĩa</button>`
                      : ""
                  }
                </div>
              </div>
            </div>
          </div>
          ${
            canCancel
              ? `<div class="progress-track"><div class="progress-fill" style="width:${progress}%"></div></div>`
              : ""
          }
          ${
            job.download_url
              ? `<video class="video-player" controls preload="metadata" ${
                  job.thumbnail_url ? `poster="${esc(job.thumbnail_url)}"` : ""
                } src="${esc(job.download_url)}"></video>`
              : ""
          }
        </div>`;
      })
      .join("");
  }

  function renderProviders() {
    $("credBackendBadge").textContent = `Kho bảo mật: ${state.credentialBackend}`;
    const listEl = $("providersList");
    listEl.innerHTML = state.providers
      .map((p) => {
        const cred = p.credential || {};
        const last = p.last_test || {};
        const caps = (p.capabilities || []).map((c) => `<span class="pill">${esc(c)}</span>`).join(" ");
        const modelGroups = ["text", "image", "video", "tts"]
          .map((cap) => {
            const opts = (p.models || []).filter((m) => m.capability === cap);
            if (!opts.length) return "";
            const current = (p.selected_models || {})[cap] || opts[0].id;
            return `
            <div class="field">
              <label>Model ${esc(cap.toUpperCase())}</label>
              <select data-provider-model="${esc(p.id)}" data-capability="${esc(cap)}">
                ${opts
                  .map(
                    (m) =>
                      `<option value="${esc(m.id)}" ${m.id === current ? "selected" : ""}>${esc(m.label)}</option>`
                  )
                  .join("")}
              </select>
            </div>`;
          })
          .join("");

        return `
        <div class="card" style="padding:18px;">
          <div class="card-header" style="margin-bottom:10px;">
            <div>
              <h4 class="card-title">${esc(p.name)}</h4>
              <p class="card-desc">${esc(p.description)}</p>
            </div>
            <div style="display:flex; gap:6px; align-items:center;">
              ${
                cred.configured
                  ? `<span class="pill pill-success">Đã kết nối ${cred.masked_hint ? `(${esc(cred.masked_hint)})` : ""}</span>`
                  : `<span class="pill pill-warn">Chưa cấu hình Key</span>`
              }
            </div>
          </div>

          <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:12px;">${caps}</div>

          ${
            p.requires_api_key
              ? `
              <div class="form-grid" style="margin-bottom:12px;">
                <div class="field field-full">
                  <label>API Key riêng của bạn (${esc(p.env_var || "BYOK")})</label>
                  <div style="display:flex; gap:8px;">
                    <input type="password" id="credInput_${esc(p.id)}" placeholder="${
                      cred.configured
                        ? `Đã lưu qua ${esc(cred.source)} (${esc(cred.masked_hint || "••••")}) — nhập key mới để cập nhật`
                        : "Dán API Key từ Google AI Studio..."
                    }" autocomplete="off">
                    <button class="btn btn-primary btn-sm" type="button" data-save-cred="${esc(p.id)}">Lưu Key</button>
                    ${
                      cred.source && cred.source !== "none" && cred.source !== "environment"
                        ? `<button class="btn btn-danger btn-sm" type="button" data-del-cred="${esc(p.id)}">Xóa Key</button>`
                        : ""
                    }
                  </div>
                </div>
              </div>`
              : ""
          }

          ${modelGroups ? `<div class="form-grid" style="margin-bottom:12px;">${modelGroups}</div>` : ""}

          ${
            p.id === "gemini"
              ? `
              <div style="padding:12px; border-radius:12px; background:var(--surface-subtle); border:1px solid var(--border); margin-bottom:12px;">
                <div style="font-size:13px; font-weight:600; margin-bottom:8px;">Thêm model tùy chỉnh hoặc đồng bộ từ Gemini API</div>
                <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
                  <input type="text" id="customModelId_${esc(p.id)}" placeholder="VD: gemini-2.5-flash-lite" style="flex:2; min-width:180px;">
                  <select id="customModelCap_${esc(p.id)}" style="flex:1; min-width:120px;">
                    <option value="text">TEXT</option>
                    <option value="image">IMAGE</option>
                    <option value="video">VIDEO</option>
                    <option value="tts">TTS</option>
                  </select>
                  <button class="btn btn-secondary btn-sm" type="button" data-add-custom-model="${esc(p.id)}">+ Thêm model</button>
                  <button class="btn btn-primary btn-sm" type="button" data-discover-models="${esc(p.id)}">Đồng bộ từ API</button>
                </div>
                ${
                  (p.custom_models || []).filter((m) => m.source === "custom").length
                    ? `<div class="chip-row" style="margin-top:10px;">
                        ${(p.custom_models || [])
                          .filter((m) => m.source === "custom")
                          .map(
                            (m) =>
                              `<span class="pill pill-brand">${esc(m.id)} (${esc(m.capability)}) <button type="button" style="border:none;background:none;color:inherit;cursor:pointer;font-weight:700;padding:0 2px;" data-del-custom-model="${esc(p.id)}" data-model-id="${esc(m.id)}" aria-label="Xóa model">×</button></span>`
                          )
                          .join("")}
                      </div>`
                    : ""
                }
              </div>`
              : ""
          }

          <div style="display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;">
            <div class="help-text">
              ${
                last.tested_at
                  ? `Kiểm tra gần nhất (${esc(formatTime(last.tested_at))}): <strong>${
                      last.ok ? "Thành công" : "Thất bại"
                    }</strong> — ${esc(last.message || "")}`
                  : "Chưa kiểm tra kết nối. Kiểm tra kết nối không tốn quota tạo nội dung."
              }
            </div>
            <button class="btn btn-secondary btn-sm" type="button" data-test-provider="${esc(p.id)}">Kiểm tra kết nối (Miễn phí)</button>
          </div>
        </div>`;
      })
      .join("");
  }

  function renderUsageAndDiagnostics() {
    if (state.usage && state.usage.summary) {
      const s = state.usage.summary;
      $("usageRequests").textContent = String(s.total_requests || 0);
      $("usageTokens").textContent = Number(s.total_tokens || 0).toLocaleString("vi-VN");
      $("usageVideoSecs").textContent = `${Number(s.total_video_seconds || 0).toFixed(1)}s`;
      $("usageAudioSecs").textContent = `${Number(s.total_audio_seconds || 0).toFixed(1)}s`;
      $("usageNotice").textContent = s.pricing_notice || "";
    }

    const diag = $("diagnosticsBox");
    diag.innerHTML = `
      <div class="list-item">
        <div class="list-item-main">
          <div class="list-item-title">Cơ sở dữ liệu (${esc(state.health ? state.health.database_dialect : "sqlite")})</div>
          <div class="list-item-meta">${esc(state.health ? state.health.database_target : "—")}</div>
        </div>
        <span class="pill pill-brand">${esc((state.health && state.health.database_dialect || "sqlite").toUpperCase())}</span>
      </div>
      <div class="list-item">
        <div class="list-item-main">
          <div class="list-item-title">Thư mục lưu trữ cục bộ</div>
          <div class="list-item-meta">${esc(state.health ? state.health.storage : "—")}</div>
        </div>
        <span class="pill pill-success">Local-only</span>
      </div>`;
  }

  function renderSkillsManager() {
    const listEl = $("skillsManagerList");
    if (!listEl) return;
    const query = ($("skillsSearchInput") ? $("skillsSearchInput").value : "").trim().toLowerCase();
    const filtered = state.skills.filter(
      (s) =>
        !query ||
        s.id.toLowerCase().includes(query) ||
        s.name.toLowerCase().includes(query) ||
        s.pipeline_stage.toLowerCase().includes(query)
    );
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state"><h4>Không tìm thấy Skill nào</h4></div>`;
      return;
    }
    listEl.innerHTML = filtered
      .map(
        (s) => `
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">${esc(s.name)} <span class="help-text">(${esc(s.id)})</span></div>
            <div class="list-item-meta">${esc(s.description)} · Giai đoạn: <strong>${esc(s.pipeline_stage)}</strong> · Styles: ${esc((s.supported_styles || []).join(", "))}</div>
          </div>
          <div class="list-item-actions">
            <span class="pill ${s.enabled ? "pill-success" : "pill-warn"}">${s.enabled ? "Đang bật" : "Đã tắt"}</span>
            <button class="btn btn-secondary btn-sm" type="button" data-toggle-skill="${esc(s.id)}">${s.enabled ? "Tắt" : "Bật"}</button>
            <button class="btn btn-secondary btn-sm" type="button" data-edit-skill="${esc(s.id)}">Chỉnh sửa</button>
            <button class="btn btn-danger btn-sm" type="button" data-del-skill="${esc(s.id)}" data-del-skill-name="${esc(s.name)}">Xóa</button>
          </div>
        </div>`
      )
      .join("");
  }

  // -------------------- Event Handlers --------------------

  function bindEvents() {
    // Navigation & Delegated Actions
    function closeAllJobMenus() {
      qsa(".action-menu").forEach((m) => {
        m.hidden = true;
      });
      qsa("[data-job-menu-trigger]").forEach((t) => {
        t.setAttribute("aria-expanded", "false");
      });
    }

    document.addEventListener("click", (e) => {
      const menuTrigger = e.target.closest("[data-job-menu-trigger]");
      if (menuTrigger) {
        e.stopPropagation();
        const jobId = menuTrigger.dataset.jobMenuTrigger;
        const menu = qs(`[data-job-menu="${CSS.escape(jobId)}"]`);
        const wasOpen = menu && !menu.hidden;
        closeAllJobMenus();
        if (menu && !wasOpen) {
          menu.hidden = false;
          menuTrigger.setAttribute("aria-expanded", "true");
        }
        return;
      }

      if (!e.target.closest(".action-menu")) {
        closeAllJobMenus();
      }

      const clearBtn = e.target.closest("[data-clear-input]");
      if (clearBtn) {
        const inp = $(clearBtn.dataset.clearInput);
        if (inp) {
          inp.value = "";
          inp.dispatchEvent(new Event("input", { bubbles: true }));
          inp.focus();
        }
        return;
      }

      const delJob = e.target.closest("[data-del-job]");
      if (delJob) {
        closeAllJobMenus();
        confirmDeleteRenderJob(
          delJob.dataset.delJob,
          delJob.dataset.delJobTitle,
          delJob.dataset.delJobStatus
        );
        return;
      }

      const delJobFile = e.target.closest("[data-del-job-file]");
      if (delJobFile) {
        closeAllJobMenus();
        confirmDeleteRenderFile(delJobFile.dataset.delJobFile, delJobFile.dataset.delJobTitle);
        return;
      }

      const nav = e.target.closest("[data-nav]");
      if (nav) {
        e.preventDefault();
        navigate(nav.dataset.nav);
        return;
      }

      const quick = e.target.closest("[data-quick-create]");
      if (quick) {
        setCreateMode(quick.dataset.quickCreate);
        navigate("create");
        return;
      }

      const sample = e.target.closest("[data-story-sample]");
      if (sample) {
        $("storyTopic").value = sample.dataset.storySample;
        updateStoryCharCount();
        $("storyTopic").focus();
        return;
      }

      const inspect = e.target.closest("[data-inspect-id]");
      if (inspect) {
        handleInspect(inspect.dataset.inspectType, inspect.dataset.inspectId);
        return;
      }

      const rev = e.target.closest("[data-review-id]");
      if (rev) {
        handleReview(rev.dataset.reviewEntity, rev.dataset.reviewId, rev.dataset.reviewAction);
        return;
      }

      const cancelBtn = e.target.closest("[data-cancel-job]");
      if (cancelBtn) {
        handleJobAction(cancelBtn.dataset.cancelJob, "cancel");
        return;
      }

      const retryBtn = e.target.closest("[data-retry-job]");
      if (retryBtn) {
        handleJobAction(retryBtn.dataset.retryJob, "retry");
        return;
      }

      const delEntity = e.target.closest("[data-del-entity]");
      if (delEntity) {
        confirmDeleteEntity(
          delEntity.dataset.delEntity,
          delEntity.dataset.delId,
          delEntity.dataset.delTitle
        );
        return;
      }

      const dupChar = e.target.closest("[data-dup-char]");
      if (dupChar) {
        handleDuplicateCharacter(dupChar.dataset.dupChar);
        return;
      }

      const delChar = e.target.closest("[data-del-char]");
      if (delChar) {
        confirmDeleteCharacter(delChar.dataset.delChar, delChar.dataset.delName);
        return;
      }

      const reExt = e.target.closest("[data-reextract-prod]");
      if (reExt) {
        handleReExtractProduct(reExt.dataset.reextractProd);
        return;
      }

      const saveCred = e.target.closest("[data-save-cred]");
      if (saveCred) {
        handleSaveCredential(saveCred.dataset.saveCred);
        return;
      }

      const delCred = e.target.closest("[data-del-cred]");
      if (delCred) {
        handleDeleteCredential(delCred.dataset.delCred);
        return;
      }

      const testProv = e.target.closest("[data-test-provider]");
      if (testProv) {
        handleTestProvider(testProv.dataset.testProvider);
        return;
      }

      const addModel = e.target.closest("[data-add-custom-model]");
      if (addModel) {
        handleAddCustomModel(addModel.dataset.addCustomModel);
        return;
      }

      const delModel = e.target.closest("[data-del-custom-model]");
      if (delModel) {
        handleDeleteCustomModel(delModel.dataset.delCustomModel, delModel.dataset.modelId);
        return;
      }

      const discBtn = e.target.closest("[data-discover-models]");
      if (discBtn) {
        handleDiscoverModels(discBtn.dataset.discoverModels, discBtn);
        return;
      }

      const toggleSkill = e.target.closest("[data-toggle-skill]");
      if (toggleSkill) {
        handleToggleSkill(toggleSkill.dataset.toggleSkill);
        return;
      }

      const editSkill = e.target.closest("[data-edit-skill]");
      if (editSkill) {
        openSkillEditorModal(editSkill.dataset.editSkill);
        return;
      }

      const delSkill = e.target.closest("[data-del-skill]");
      if (delSkill) {
        confirmDeleteSkill(delSkill.dataset.delSkill, delSkill.dataset.delSkillName);
        return;
      }

      const durPill = e.target.closest("[data-dur]");
      if (durPill) {
        const inp = $("storyDurationInput");
        if (inp) {
          inp.value = durPill.dataset.dur;
          updateDurationEstimate();
        }
        return;
      }

      const analyzeRef = e.target.closest("[data-analyze-ref]");
      if (analyzeRef) {
        handleAnalyzeReference(analyzeRef.dataset.analyzeRef, analyzeRef);
        return;
      }

      const delRef = e.target.closest("[data-del-ref]");
      if (delRef) {
        confirmDeleteReference(delRef.dataset.delRef, delRef.dataset.delRefName);
        return;
      }

      const applyProf = e.target.closest("[data-apply-profile]");
      if (applyProf) {
        handleApplyStyleProfile(applyProf.dataset.applyProfile);
        return;
      }

      const editProf = e.target.closest("[data-edit-profile]");
      if (editProf) {
        openStyleProfileModal(editProf.dataset.editProfile);
        return;
      }

      const dupProf = e.target.closest("[data-dup-profile]");
      if (dupProf) {
        handleDuplicateStyleProfile(dupProf.dataset.dupProfile);
        return;
      }

      const delProf = e.target.closest("[data-del-profile]");
      if (delProf) {
        confirmDeleteStyleProfile(delProf.dataset.delProfile, delProf.dataset.delProfileName);
      }
    });

    document.addEventListener("change", async (e) => {
      const sel = e.target.closest("[data-provider-model]");
      if (sel) {
        const pid = sel.dataset.providerModel;
        const cap = sel.dataset.capability;
        try {
          await apiFetch(`/api/providers/${encodeURIComponent(pid)}/config`, {
            method: "PUT",
            body: JSON.stringify({ selected_models: { [cap]: sel.value } }),
          });
          toast(`Đã cập nhật model ${cap.toUpperCase()} thành ${sel.value}`, "success");
          await refreshAll();
        } catch (err) {
          toast(`Không lưu được model: ${err.message}`, "error");
        }
      }
    });

    // Mobile sidebar & modal
    $("openSidebarBtn").addEventListener("click", () => {
      $("sidebar").classList.add("open");
      $("sidebarBackdrop").hidden = false;
    });
    $("closeSidebarBtn").addEventListener("click", closeMobileSidebar);
    $("sidebarBackdrop").addEventListener("click", closeMobileSidebar);
    $("modalCloseBtn").addEventListener("click", closeModal);
    $("modalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("modalBackdrop")) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeAllJobMenus();
        if (!$("modalBackdrop").hidden) closeModal();
      }
    });

    $("homeStartCreateBtn").addEventListener("click", () => navigate("create"));
    $("refreshAllBtn").addEventListener("click", () => refreshAll());
    $("chooseStorytellingBtn").addEventListener("click", () => setCreateMode("storytelling"));
    $("chooseAffiliateBtn").addEventListener("click", () => setCreateMode("affiliate"));

    // Tabs
    qsa("[data-proj-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.projectFilter = btn.dataset.projTab;
        qsa("[data-proj-tab]").forEach((b) => b.classList.toggle("active", b === btn));
        renderProjects();
      });
    });
    function bindDebouncedSearch(inputId, onFilter) {
      const inp = $(inputId);
      if (!inp) return;
      const clearBtn = qs(`[data-clear-input="${CSS.escape(inputId)}"]`);
      let timer = null;
      const syncClear = () => {
        if (clearBtn) clearBtn.hidden = !inp.value.trim();
      };
      inp.addEventListener("input", () => {
        syncClear();
        if (timer) window.clearTimeout(timer);
        timer = window.setTimeout(() => onFilter(inp.value), 160);
      });
      syncClear();
    }

    bindDebouncedSearch("projectSearchInput", () => {
      if ($("sidebarQuickSearch") && $("sidebarQuickSearch").value !== $("projectSearchInput").value) {
        $("sidebarQuickSearch").value = $("projectSearchInput").value;
        const sbClr = qs('[data-clear-input="sidebarQuickSearch"]');
        if (sbClr) sbClr.hidden = !$("sidebarQuickSearch").value.trim();
      }
      renderProjects();
    });
    bindDebouncedSearch("skillsSearchInput", renderSkillsManager);
    bindDebouncedSearch("sidebarQuickSearch", (val) => {
      if ($("projectSearchInput")) {
        $("projectSearchInput").value = val;
        const pClr = qs('[data-clear-input="projectSearchInput"]');
        if (pClr) pClr.hidden = !val.trim();
      }
      if (val.trim() && state.currentView !== "projects") navigate("projects");
      renderProjects();
    });
    const newSkillBtn = $("openNewSkillModalBtn");
    if (newSkillBtn) newSkillBtn.addEventListener("click", () => openSkillEditorModal(null));

    qsa("[data-asset-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.assetTab = btn.dataset.assetTab;
        qsa("[data-asset-tab]").forEach((b) => b.classList.toggle("active", b === btn));
        qsa(".asset-pane").forEach((p) => {
          p.hidden = p.id !== `asset-pane-${state.assetTab}`;
        });
      });
    });

    // Saved product quick fill
    $("affSavedProduct").addEventListener("change", () => {
      const prod = state.products.find((p) => p.id === $("affSavedProduct").value);
      if (!prod) return;
      $("affProductName").value = prod.name || "";
      $("affProductUrl").value = prod.product_url || "";
      $("affNiche").value = prod.niche || "technology";
      $("affNotes").value = prod.notes || "";
    });

    // Forms & Duration Controls
    $("storyCharacter").addEventListener("change", updateStoryCharPreview);
    $("storyTopic").addEventListener("input", updateStoryCharCount);
    $("storyNotes").addEventListener("input", updateStoryCharCount);
    if ($("storyDurationInput")) {
      $("storyDurationInput").addEventListener("input", updateDurationEstimate);
    }
    if ($("storyLanguage")) {
      $("storyLanguage").addEventListener("change", updateDurationEstimate);
    }
    // Reference import mode toggle & URL import form
    qsa("[data-ref-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.refMode === "url" ? "url" : "upload";
        qsa("[data-ref-mode]").forEach((b) => b.classList.toggle("active", b === btn));
        $("refImportUploadPane").hidden = mode !== "upload";
        $("refImportUrlPane").hidden = mode !== "url";
      });
    });
    const refUrlForm = $("refUrlImportForm");
    if (refUrlForm) {
      refUrlForm.addEventListener("submit", handleReferenceUrlImport);
    }
    // Reference upload zone
    const uploadZone = $("refUploadZone");
    const fileInput = $("refFileInput");
    if (uploadZone && fileInput) {
      uploadZone.addEventListener("click", () => fileInput.click());
      uploadZone.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          fileInput.click();
        }
      });
      uploadZone.addEventListener("dragover", (ev) => {
        ev.preventDefault();
        uploadZone.classList.add("dragover");
      });
      uploadZone.addEventListener("dragleave", () => uploadZone.classList.remove("dragover"));
      uploadZone.addEventListener("drop", (ev) => {
        ev.preventDefault();
        uploadZone.classList.remove("dragover");
        if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0]) {
          handleReferenceUpload(ev.dataTransfer.files[0]);
        }
      });
      fileInput.addEventListener("change", () => {
        if (fileInput.files && fileInput.files[0]) {
          handleReferenceUpload(fileInput.files[0]);
          fileInput.value = "";
        }
      });
    }
    $("clearStoryBtn").addEventListener("click", () => {
      $("storyTopic").value = "";
      $("storyNotes").value = "";
      updateStoryCharCount();
    });
    $("storyCreateForm").addEventListener("submit", handleCreateStoryboard);
    $("storyApproveAndRenderBtn").addEventListener("click", handleApproveAndRenderStoryboard);
    $("affiliateCreateForm").addEventListener("submit", handleCreateAffiliate);
    $("manualCharForm").addEventListener("submit", handleCreateManualCharacter);
    $("productImportForm").addEventListener("submit", handleImportProduct);
    $("voicePreviewForm").addEventListener("submit", handleVoicePreview);

    window.addEventListener("hashchange", () => {
      const hash = window.location.hash.replace(/^#/, "") || "home";
      if (hash !== state.currentView) navigate(hash);
    });
  }

  // -------------------- Actions --------------------

  async function handleReferenceUrlImport(e) {
    e.preventDefault();
    const urlInput = $("refUrlInput");
    const nameInput = $("refUrlDisplayName");
    const autoAnalyzeEl = $("refUrlAutoAnalyze");
    const btn = $("refUrlImportBtn");
    const progWrap = $("refUrlProgressWrap");
    const progFill = $("refUrlProgressFill");
    const progLabel = $("refUrlProgressLabel");
    const feedback = $("refUrlFeedback");

    const rawUrl = (urlInput.value || "").trim();
    const showFeedback = (kind, text) => {
      feedback.hidden = false;
      const cls =
        kind === "error"
          ? "background:var(--danger-soft); border:1px solid var(--danger); color:var(--text);"
          : "background:var(--emerald-soft); border:1px solid var(--emerald); color:var(--text);";
      feedback.innerHTML = `<div style="padding:10px 14px; border-radius:10px; font-size:13.5px; ${cls}">${esc(text)}</div>`;
    };

    if (!rawUrl || !/^https?:\/\//i.test(rawUrl)) {
      showFeedback("error", "URL không hợp lệ. Vui lòng nhập đường dẫn bắt đầu bằng http:// hoặc https://.");
      urlInput.focus();
      return;
    }

    btn.disabled = true;
    btn.textContent = "Đang nhập...";
    feedback.hidden = true;
    progWrap.hidden = false;
    progFill.style.width = "35%";
    progLabel.textContent = "Đang kiểm tra bảo mật SSRF, tải dữ liệu và xác thực FFprobe...";

    try {
      const res = await apiFetch("/api/references/import-url", {
        method: "POST",
        body: JSON.stringify({
          url: rawUrl,
          display_name: (nameInput.value || "").trim() || null,
          auto_analyze: Boolean(autoAnalyzeEl && autoAnalyzeEl.checked),
        }),
      });
      progFill.style.width = "100%";
      progLabel.textContent = "Hoàn tất!";
      showFeedback("success", res.message || "Đã nhập video tham chiếu từ URL thành công!");
      toast(res.message || "Đã nhập video tham chiếu từ URL!", "success");
      urlInput.value = "";
      nameInput.value = "";
      await refreshAll();
    } catch (err) {
      progWrap.hidden = true;
      progLabel.textContent = "";
      const codeLabel = err.errorCode ? `[${err.errorCode}] ` : "";
      showFeedback("error", `${codeLabel}${err.message}`);
      toast(`Nhập URL thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Nhập video từ URL";
      window.setTimeout(() => {
        if (progFill.style.width === "100%") {
          progWrap.hidden = true;
          progLabel.textContent = "";
        }
      }, 2200);
    }
  }

  async function handleCreateStoryboard(e) {
    e.preventDefault();
    const btn = $("storyGenerateBtn");
    btn.disabled = true;
    btn.textContent = "Đang lập kế hoạch & Storyboard...";
    try {
      const durVal = $("storyDurationInput") ? Number($("storyDurationInput").value) : 30;
      const styleProfId = $("storyStyleProfile") ? $("storyStyleProfile").value : "";
      const payload = {
        topic: $("storyTopic").value.trim(),
        video_style: $("storyStyle").value,
        language: $("storyLanguage").value,
        character_id: $("storyCharacter").value || "kay_explainer",
        voice_profile_id: $("storyVoice").value || null,
        aspect_ratio: $("storyAspect").value,
        target_duration_seconds: Math.max(10, Math.min(600, durVal || 30)),
        style_profile_id: styleProfId || null,
        notes: $("storyNotes").value.trim() || null,
      };
      const prov = $("storyProvider").value;
      if (prov) payload.provider = prov;

      const sb = await apiFetch("/api/storyboards", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.activeStoryboard = sb;
      $("storyPlanTitle").textContent = sb.title;
      const targetStr = sb.target_duration_seconds ? ` / Mục tiêu ${sb.target_duration_seconds}s` : "";
      const profStr = sb.style_profile_name ? ` · Style: ${sb.style_profile_name}` : "";
      $("storyPlanMeta").textContent = `${sb.scenes.length} cảnh · ${sb.total_duration_seconds}s${targetStr}${profStr} · Provider: ${sb.provider} (${sb.model})`;
      $("storyScenesList").innerHTML = sb.scenes
        .map(
          (sc) => `
          <div class="scene-card">
            <div class="scene-head">
              <span>Cảnh ${esc(sc.scene_index)} (${esc(sc.duration_seconds)}s)</span>
              <span class="pill">${esc(sc.pose)} · ${esc(sc.expression)}</span>
            </div>
            <div>${esc(sc.narration)}</div>
            <div class="help-text" style="margin-top:4px;">Bối cảnh: ${esc(sc.background_theme || "—")} · Camera: ${esc(sc.camera || "static")}</div>
          </div>`
        )
        .join("");
      $("storyPlanResult").hidden = false;
      toast("Đã tạo Storyboard thành công! Hãy kiểm tra các cảnh rồi bấm Duyệt & Render.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Tạo Storyboard thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "1. Tạo Kế hoạch & Storyboard";
    }
  }

  async function handleApproveAndRenderStoryboard() {
    const sb = state.activeStoryboard;
    if (!sb) return;
    const btn = $("storyApproveAndRenderBtn");
    btn.disabled = true;
    btn.textContent = "Đang duyệt & đưa vào hàng đợi...";
    try {
      if (sb.status !== "approved") {
        await apiFetch(`/api/storyboards/${encodeURIComponent(sb.id)}/review`, {
          method: "POST",
          body: JSON.stringify({
            action: "approve",
            reviewer: "Studio Operator",
            note: "Approved in KaaS Create Workspace",
          }),
        });
      }
      await apiFetch(`/api/storyboards/${encodeURIComponent(sb.id)}/render`, {
        method: "POST",
        body: JSON.stringify({
          voice_profile_id: $("storyVoice").value || sb.voice_profile_id,
          render_mode: $("storyRenderMode").value,
          hook_banner: $("storyHookBanner").value.trim() || null,
          use_live_gemini: $("storyLiveGemini").value === "true",
          fps: Number($("storyFps").value || 24),
        }),
      });
      toast("Đã phê duyệt và đưa video vào hàng đợi Render SQLite!", "success");
      await refreshAll();
      navigate("review");
    } catch (err) {
      toast(`Không thể render: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "2. Duyệt & Render Video";
    }
  }

  async function handleCreateAffiliate(e) {
    e.preventDefault();
    const platforms = qsa('input[name="affPlatform"]:checked').map((el) => el.value);
    if (!platforms.length) {
      toast("Vui lòng chọn ít nhất 1 nền tảng đích.", "error");
      return;
    }
    const btn = $("affGenerateBtn");
    btn.disabled = true;
    btn.textContent = "Đang trích xuất & tạo kịch bản...";
    try {
      const affDur = $("affDurationInput") ? Number($("affDurationInput").value) : 30;
      const affProf = $("affStyleProfile") ? $("affStyleProfile").value : "";
      const payload = {
        product_name: $("affProductName").value.trim(),
        product_url: $("affProductUrl").value.trim() || null,
        niche: $("affNiche").value.trim() || "technology",
        market: $("affMarket").value,
        language: $("affLanguage").value,
        platforms,
        target_duration_seconds: Math.max(10, Math.min(600, affDur || 30)),
        style_profile_id: affProf || null,
        notes: $("affNotes").value.trim() || null,
      };
      const prov = $("affProvider").value;
      if (prov) payload.provider = prov;

      const res = await apiFetch("/api/projects", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const pkg = res.package || {};
      const research = pkg.research || {};
      $("affResultTitle").textContent = res.product_name;
      $("affResultMeta").textContent = `Provider: ${res.provider} (${res.model}) · Trích xuất URL: ${res.source_extraction_status} · Tokens: ${res.total_tokens}`;
      $("affResultBody").innerHTML = `
        <p><strong>Tóm tắt:</strong> ${esc(research.summary || "")}</p>
        <p><strong>Kịch bản chính:</strong></p>
        <pre style="white-space:pre-wrap; background:var(--surface-subtle); padding:12px; border-radius:8px; font-family:inherit;">${esc(
          (pkg.script && pkg.script.full_text) || ""
        )}</pre>
        <p class="help-text"><strong>Tiết lộ Affiliate:</strong> ${esc((pkg.script && pkg.script.affiliate_disclosure) || "")}</p>`;
      $("affResultBox").hidden = false;
      toast("Đã tạo gói nội dung Affiliate! Chuyển sang Duyệt để phê duyệt.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Tạo nội dung Affiliate thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Tạo gói nội dung Affiliate";
    }
  }

  async function handleInspect(type, id) {
    try {
      const endpoint = type === "storyboard" ? `/api/storyboards/${id}` : `/api/projects/${id}`;
      const data = await apiFetch(endpoint);
      if (type === "storyboard") {
        const scenesHtml = (data.scenes || [])
          .map(
            (s) => `
            <div class="scene-card" style="margin-bottom:8px;">
              <div class="scene-head"><span>Cảnh ${esc(s.scene_index)} (${esc(s.duration_seconds)}s)</span><span>${esc(s.pose)}</span></div>
              <div>${esc(s.narration)}</div>
            </div>`
          )
          .join("");
        openModal(
          data.title || "Storyboard",
          `<p class="help-text">Trạng thái: ${esc(data.status)} · Provider: ${esc(data.provider)} (${esc(data.model)})</p>${scenesHtml}`
        );
      } else {
        const research = data.research || {};
        openModal(
          research.product_name || "Gói nội dung",
          `<p class="help-text">Trạng thái: ${esc(data.project && data.project.status)} · Provider: ${esc(data.provider)} (${esc(data.model)})</p>
           <p><strong>Dữ kiện xác minh (${(research.verified_facts || []).length}):</strong></p>
           <ul>${(research.verified_facts || []).map((f) => `<li>${esc(f.field)}: ${esc(f.value)}</li>`).join("") || "<li>Chưa có dữ kiện xác minh</li>"}</ul>
           <p><strong>Kịch bản:</strong></p>
           <pre style="white-space:pre-wrap; background:var(--surface-subtle); padding:12px; border-radius:8px; font-family:inherit;">${esc(
             (data.script && data.script.full_text) || ""
           )}</pre>`
        );
      }
    } catch (err) {
      toast(`Không thể mở chi tiết: ${err.message}`, "error");
    }
  }

  async function handleReview(entity, id, action) {
    const endpoint =
      entity === "storyboard"
        ? `/api/storyboards/${encodeURIComponent(id)}/review`
        : `/api/projects/${encodeURIComponent(id)}/review`;
    try {
      await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify({
          action,
          reviewer: "Studio Operator",
          note: action === "approve" ? "Approved via KaaS Review Center" : "Changes requested via KaaS UI",
        }),
      });
      toast(action === "approve" ? "Đã phê duyệt thành công!" : "Đã chuyển trạng thái yêu cầu chỉnh sửa.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Lỗi cập nhật duyệt: ${err.message}`, "error");
    }
  }

  async function handleJobAction(jobId, action) {
    try {
      await apiFetch(`/api/renders/${encodeURIComponent(jobId)}/${action}`, { method: "POST" });
      toast(action === "cancel" ? "Đã gửi yêu cầu hủy job." : "Đã đưa job vào hàng đợi chạy lại.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Thao tác job thất bại: ${err.message}`, "error");
    }
  }

  function confirmDeleteRenderJob(jobId, title, status) {
    const fileNote =
      status === "completed"
        ? "File video MP4 đã xuất, dự án gốc, storyboard và tài nguyên vẫn được GIỮ NGUYÊN an toàn."
        : "Dự án gốc, storyboard và tài nguyên liên quan vẫn được GIỮ NGUYÊN an toàn.";
    openModal(
      "Xác nhận xóa bản ghi Render Queue",
      `<p>Bạn có chắc chắn muốn xóa mục <strong>${esc(title)}</strong> (trạng thái: <code>${esc(status)}</code>) khỏi Hàng đợi Render không?</p>
       <p class="help-text">${esc(fileNote)}</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:18px;">
         <button class="btn btn-secondary" type="button" id="cancelDelJobBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelJobBtn">Xóa bản ghi</button>
       </div>`
    );
    $("cancelDelJobBtn").addEventListener("click", closeModal);
    $("confirmDelJobBtn").addEventListener("click", async () => {
      const btn = $("confirmDelJobBtn");
      btn.disabled = true;
      btn.textContent = "Đang xóa...";
      try {
        await apiFetch(`/api/renders/${encodeURIComponent(jobId)}`, { method: "DELETE" });
        closeModal();
        toast("Đã xóa bản ghi khỏi Hàng đợi Render.", "success");
        await refreshAll();
      } catch (err) {
        btn.disabled = false;
        btn.textContent = "Xóa bản ghi";
        toast(`Không thể xóa job: ${err.message}`, "error");
      }
    });
  }

  function confirmDeleteRenderFile(jobId, title) {
    openModal(
      "Xác nhận xóa file video MP4 trên đĩa",
      `<p>Bạn có chắc chắn muốn xóa vĩnh viễn file <strong>MP4 đã xuất</strong> của <strong>${esc(title)}</strong> khỏi thư mục <code>storage/exports/</code> không?</p>
       <p class="help-text">Hành động này chỉ xóa file MP4 trên ổ cứng và không thể khôi phục. Dự án gốc và Storyboard không bị ảnh hưởng.</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:18px;">
         <button class="btn btn-secondary" type="button" id="cancelDelJobFileBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelJobFileBtn">Xóa file MP4</button>
       </div>`
    );
    $("cancelDelJobFileBtn").addEventListener("click", closeModal);
    $("confirmDelJobFileBtn").addEventListener("click", async () => {
      // Release any active <video> element streaming this file so Windows doesn't lock it.
      qsa("video.video-player").forEach((v) => {
        if ((v.getAttribute("src") || "").includes(jobId)) {
          v.pause();
          v.removeAttribute("src");
          v.load();
        }
      });
      try {
        await apiFetch(`/api/renders/${encodeURIComponent(jobId)}/file`, { method: "DELETE" });
        closeModal();
        toast("Đã xóa file MP4 trên đĩa.", "success");
        await refreshAll();
      } catch (err) {
        const msg = String(err.message || "");
        if (msg === "Not Found" || msg.includes("404")) {
          toast(
            "Server đang chạy bản cũ chưa nạp API xóa file MP4. Hãy tắt (Ctrl+C) và chạy lại: python -m kaytiee web --port 8000",
            "error"
          );
        } else {
          toast(`Xóa file thất bại: ${msg}`, "error");
        }
      }
    });
  }

  async function handleCreateManualCharacter(e) {
    e.preventDefault();
    try {
      const species = $("charSpecies").value;
      await apiFetch("/api/characters/manual", {
        method: "POST",
        body: JSON.stringify({
          name: $("charName").value.trim(),
          role: $("charRole").value.trim() || "Original Character",
          species_type: species,
          style: species === "stickman" ? "stickman" : "2d_cartoon",
          visual_style: species === "stickman" ? "minimalist_stickman" : "2d_cartoon",
          outfit_style: $("charOutfit").value,
        }),
      });
      $("charName").value = "";
      toast("Đã tạo và lưu nhân vật vào Thư viện!", "success");
      await refreshAll();
    } catch (err) {
      toast(`Không thể tạo nhân vật: ${err.message}`, "error");
    }
  }

  async function handleDuplicateCharacter(charId) {
    try {
      await apiFetch(`/api/characters/${encodeURIComponent(charId)}/duplicate`, { method: "POST" });
      toast("Đã nhân bản nhân vật.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Nhân bản thất bại: ${err.message}`, "error");
    }
  }

  function confirmDeleteEntity(entityType, id, title) {
    const label = entityType === "storyboard" ? "Storyboard Storytelling" : "Dự án Affiliate";
    openModal(
      "Xác nhận xóa dự án",
      `<p>Bạn có chắc chắn muốn xóa ${esc(label)} <strong>${esc(title)}</strong> không?</p>
       <p class="help-text">Hành động này sẽ xóa vĩnh viễn dự án khỏi danh sách <strong>Dự án</strong> và đồng thời xóa luôn khỏi mục <strong>Duyệt &amp; Xuất bản</strong>. Không thể hoàn tác.</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:18px;">
         <button class="btn btn-secondary" type="button" id="cancelDelEntityBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelEntityBtn">Xác nhận xóa</button>
       </div>`
    );
    $("cancelDelEntityBtn").addEventListener("click", closeModal);
    $("confirmDelEntityBtn").addEventListener("click", async () => {
      const endpoint =
        entityType === "storyboard"
          ? `/api/storyboards/${encodeURIComponent(id)}`
          : `/api/projects/${encodeURIComponent(id)}`;
      try {
        await apiFetch(endpoint, { method: "DELETE" });
        if (state.activeStoryboard && state.activeStoryboard.id === id) {
          state.activeStoryboard = null;
          $("storyPlanResult").hidden = true;
        }
        closeModal();
        toast("Đã xóa dự án khỏi hệ thống và mục Duyệt.", "success");
        await refreshAll();
      } catch (err) {
        const msg = String(err.message || "");
        if (msg.includes("Method Not Allowed") || msg.includes("405")) {
          toast(
            "Server đang chạy phiên bản cũ chưa có API Xóa. Hãy tắt (Ctrl+C) và chạy lại: python -m kaytiee web --port 8000",
            "error"
          );
        } else {
          toast(`Xóa dự án thất bại: ${msg}`, "error");
        }
      }
    });
  }

  function confirmDeleteCharacter(charId, name) {
    openModal(
      "Xác nhận xóa nhân vật",
      `<p>Bạn có chắc muốn xóa nhân vật <strong>${esc(name)}</strong> khỏi Thư viện?</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
         <button class="btn btn-secondary" type="button" id="cancelDelCharBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelCharBtn">Xóa vĩnh viễn</button>
       </div>`
    );
    $("cancelDelCharBtn").addEventListener("click", closeModal);
    $("confirmDelCharBtn").addEventListener("click", async () => {
      try {
        await apiFetch(`/api/characters/${encodeURIComponent(charId)}`, { method: "DELETE" });
        closeModal();
        toast("Đã xóa nhân vật.", "success");
        await refreshAll();
      } catch (err) {
        toast(`Xóa thất bại: ${err.message}`, "error");
      }
    });
  }

  async function handleImportProduct(e) {
    e.preventDefault();
    const btn = $("importProductBtn");
    btn.disabled = true;
    btn.textContent = "Đang trích xuất...";
    try {
      await apiFetch("/api/products/import", {
        method: "POST",
        body: JSON.stringify({
          product_url: $("importProductUrl").value.trim(),
          name: $("importProductName").value.trim() || null,
          niche: $("importProductNiche").value.trim() || "technology",
        }),
      });
      $("importProductUrl").value = "";
      $("importProductName").value = "";
      toast("Đã trích xuất và lưu sản phẩm cùng bằng chứng nguồn!", "success");
      await refreshAll();
    } catch (err) {
      toast(`Trích xuất thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Trích xuất & Lưu sản phẩm";
    }
  }

  async function handleReExtractProduct(productId) {
    try {
      await apiFetch(`/api/products/${encodeURIComponent(productId)}/re-extract`, { method: "POST" });
      toast("Đã cập nhật trích xuất mới nhất cho sản phẩm.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Trích xuất lại thất bại: ${err.message}`, "error");
    }
  }

  async function handleVoicePreview(e) {
    e.preventDefault();
    const btn = $("voicePreviewBtn");
    btn.disabled = true;
    btn.textContent = "Đang tổng hợp âm thanh...";
    try {
      const resp = await apiFetch("/api/voices/preview", {
        method: "POST",
        body: JSON.stringify({
          voice_profile_id: $("previewVoiceSelect").value,
          delivery_style: $("previewVoiceStyle").value,
          text: $("previewVoiceText").value.trim(),
        }),
      });
      const blob = await resp.blob();
      if (state.previewAudioUrl) URL.revokeObjectURL(state.previewAudioUrl);
      state.previewAudioUrl = URL.createObjectURL(blob);
      const audio = $("voicePreviewAudio");
      audio.src = state.previewAudioUrl;
      audio.hidden = false;
      const prov = resp.headers.get("X-Kaytiee-Voice-Provider") || "unknown";
      const expr = resp.headers.get("X-Kaytiee-Voice-Expressive") === "true" ? "Có cảm xúc" : "Giọng phẳng (Offline)";
      const dur = resp.headers.get("X-Kaytiee-Voice-Duration") || "?";
      $("voicePreviewMeta").textContent = `${prov} · ${expr} · ${dur}s`;
      toast("Đã tạo bản nghe thử âm thanh!", "success");
    } catch (err) {
      toast(`Không tạo được bản nghe thử: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.innerHTML = `<svg class="ico ico-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg><span>Tạo bản nghe thử</span>`;
    }
  }

  async function handleSaveCredential(providerId) {
    const input = $(`credInput_${providerId}`);
    const raw = (input ? input.value : "").trim();
    if (!raw) {
      toast("Vui lòng nhập API Key trước khi lưu.", "error");
      return;
    }
    try {
      const res = await apiFetch(`/api/providers/${encodeURIComponent(providerId)}/credential`, {
        method: "PUT",
        body: JSON.stringify({ api_key: raw }),
      });
      input.value = "";
      toast(`Đã lưu API Key an toàn vào ${res.storage_backend} (${res.masked_hint || "••••"}).`, "success");
      await refreshAll();
    } catch (err) {
      toast(`Lưu API Key thất bại: ${err.message}`, "error");
    }
  }

  async function handleDeleteCredential(providerId) {
    try {
      await apiFetch(`/api/providers/${encodeURIComponent(providerId)}/credential`, {
        method: "DELETE",
      });
      toast("Đã xóa API Key khỏi kho bảo mật hệ điều hành.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Xóa API Key thất bại: ${err.message}`, "error");
    }
  }

  async function handleTestProvider(providerId) {
    try {
      const res = await apiFetch(`/api/providers/${encodeURIComponent(providerId)}/test`, {
        method: "POST",
      });
      toast(res.message || (res.ok ? "Kết nối thành công!" : "Kết nối thất bại."), res.ok ? "success" : "error");
      await refreshAll();
    } catch (err) {
      toast(`Kiểm tra kết nối thất bại: ${err.message}`, "error");
    }
  }

  async function handleAddCustomModel(providerId) {
    const idEl = $(`customModelId_${providerId}`);
    const capEl = $(`customModelCap_${providerId}`);
    const modelId = (idEl ? idEl.value : "").trim();
    if (!modelId) {
      toast("Vui lòng nhập Model ID trước khi thêm.", "error");
      return;
    }
    try {
      await apiFetch(`/api/providers/${encodeURIComponent(providerId)}/models`, {
        method: "POST",
        body: JSON.stringify({
          id: modelId,
          capability: capEl ? capEl.value : "text",
          select_immediately: true,
        }),
      });
      idEl.value = "";
      toast(`Đã thêm và chọn model '${modelId}'!`, "success");
      await refreshAll();
    } catch (err) {
      toast(`Thêm model thất bại: ${err.message}`, "error");
    }
  }

  async function handleDeleteCustomModel(providerId, modelId) {
    try {
      await apiFetch(
        `/api/providers/${encodeURIComponent(providerId)}/models/${encodeURIComponent(modelId)}`,
        { method: "DELETE" }
      );
      toast(`Đã xóa model tùy chỉnh '${modelId}'.`, "success");
      await refreshAll();
    } catch (err) {
      toast(`Xóa model thất bại: ${err.message}`, "error");
    }
  }

  async function handleDiscoverModels(providerId, btnEl) {
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Đang đồng bộ...";
    }
    try {
      const res = await apiFetch(
        `/api/providers/${encodeURIComponent(providerId)}/discover-models`,
        { method: "POST" }
      );
      toast(`Đã đồng bộ ${res.discovered_count} model từ Gemini API (miễn phí)!`, "success");
      await refreshAll();
    } catch (err) {
      toast(`Đồng bộ model thất bại: ${err.message}`, "error");
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = "Đồng bộ từ API";
      }
    }
  }

  async function handleToggleSkill(skillId) {
    try {
      const detail = await apiFetch(`/api/skills/${encodeURIComponent(skillId)}`);
      await apiFetch(`/api/skills/${encodeURIComponent(skillId)}`, {
        method: "PUT",
        body: JSON.stringify({
          name: detail.name,
          version: detail.version,
          description: detail.description,
          supported_styles: detail.supported_styles,
          pipeline_stage: detail.pipeline_stage,
          max_context_chars: detail.max_context_chars,
          enabled: !detail.enabled,
          instructions: detail.instructions,
        }),
      });
      toast(`Đã ${detail.enabled ? "tắt" : "bật"} Skill '${detail.name}'.`, "success");
      await loadUsageAndDiagnostics();
    } catch (err) {
      toast(`Không đổi được trạng thái Skill: ${err.message}`, "error");
    }
  }

  async function openSkillEditorModal(skillId) {
    let existing = null;
    if (skillId) {
      try {
        existing = await apiFetch(`/api/skills/${encodeURIComponent(skillId)}`);
      } catch (err) {
        toast(`Không tải được chi tiết Skill: ${err.message}`, "error");
        return;
      }
    }
    const stages = state.skillStages.length
      ? state.skillStages
      : ["research", "character", "storyboard", "copywriting", "animation", "voice", "editing", "video_qa"];
    const styles = state.skillStyles.length
      ? state.skillStyles
      : ["product_ad", "stickman_explainer", "stickman_storytelling", "2d_cartoon", "general_explainer", "custom"];
    const selectedStyles = new Set(existing ? existing.supported_styles : ["stickman_explainer", "2d_cartoon"]);

    openModal(
      existing ? `Chỉnh sửa Skill: ${existing.name}` : "Tạo Skill AI mới",
      `<form id="skillEditorForm" class="form-grid">
        <div class="field">
          <label for="skId">Skill ID (chữ thường, gạch ngang/dưới) *</label>
          <input id="skId" type="text" required value="${esc(existing ? existing.id : "")}" ${existing ? "disabled" : ""} placeholder="vd: tiktok_viral_hook">
        </div>
        <div class="field">
          <label for="skName">Tên hiển thị *</label>
          <input id="skName" type="text" required value="${esc(existing ? existing.name : "")}" placeholder="VD: TikTok Viral Hook">
        </div>
        <div class="field">
          <label for="skStage">Giai đoạn áp dụng</label>
          <select id="skStage">
            ${stages.map((st) => `<option value="${esc(st)}" ${existing && existing.pipeline_stage === st ? "selected" : ""}>${esc(st)}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label for="skEnabled">Trạng thái</label>
          <select id="skEnabled">
            <option value="true" ${!existing || existing.enabled ? "selected" : ""}>Đang bật</option>
            <option value="false" ${existing && !existing.enabled ? "selected" : ""}>Tạm tắt</option>
          </select>
        </div>
        <div class="field field-full">
          <label for="skDesc">Mô tả ngắn *</label>
          <input id="skDesc" type="text" required value="${esc(existing ? existing.description : "")}" placeholder="Skill này hướng dẫn AI làm gì...">
        </div>
        <div class="field field-full">
          <label>Phong cách video hỗ trợ *</label>
          <div class="checkbox-row">
            ${styles
              .map(
                (st) =>
                  `<label class="checkbox-pill"><input type="checkbox" name="skStyle" value="${esc(st)}" ${selectedStyles.has(st) ? "checked" : ""}> ${esc(st)}</label>`
              )
              .join("")}
          </div>
        </div>
        <div class="field field-full">
          <label for="skBody">Nội dung hướng dẫn (Markdown Instructions) *</label>
          <textarea id="skBody" required style="min-height:190px; font-family:monospace; font-size:13px;">${esc(existing ? existing.instructions : "")}</textarea>
        </div>
        <div class="field field-full" style="flex-direction:row; justify-content:flex-end; gap:8px;">
          <button class="btn btn-secondary" type="button" id="cancelSkillEditBtn">Hủy</button>
          <button class="btn btn-primary" type="submit">${existing ? "Lưu thay đổi" : "Tạo Skill"}</button>
        </div>
      </form>`
    );

    $("cancelSkillEditBtn").addEventListener("click", closeModal);
    $("skillEditorForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const chosenStyles = qsa('input[name="skStyle"]:checked').map((el) => el.value);
      if (!chosenStyles.length) {
        toast("Chọn ít nhất 1 phong cách video.", "error");
        return;
      }
      const payload = {
        id: existing ? existing.id : $("skId").value.trim().toLowerCase(),
        name: $("skName").value.trim(),
        version: existing ? existing.version : "1.0.0",
        description: $("skDesc").value.trim(),
        supported_styles: chosenStyles,
        pipeline_stage: $("skStage").value,
        enabled: $("skEnabled").value === "true",
        instructions: $("skBody").value.trim(),
      };
      try {
        if (existing) {
          await apiFetch(`/api/skills/${encodeURIComponent(existing.id)}`, {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          toast(`Đã cập nhật Skill '${payload.name}'!`, "success");
        } else {
          await apiFetch("/api/skills", {
            method: "POST",
            body: JSON.stringify(payload),
          });
          toast(`Đã tạo Skill mới '${payload.name}'!`, "success");
        }
        closeModal();
        await loadUsageAndDiagnostics();
      } catch (err) {
        toast(`Lưu Skill thất bại: ${err.message}`, "error");
      }
    });
  }

  function confirmDeleteSkill(skillId, name) {
    openModal(
      "Xác nhận xóa Skill",
      `<p>Bạn có chắc chắn muốn xóa Skill <strong>${esc(name)}</strong> (<code>${esc(skillId)}</code>) không?</p>
       <p class="help-text">File <code>SKILL.md</code> tương ứng sẽ bị xóa khỏi thư mục skills và không thể hoàn tác.</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:18px;">
         <button class="btn btn-secondary" type="button" id="cancelDelSkillBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelSkillBtn">Xác nhận xóa</button>
       </div>`
    );
    $("cancelDelSkillBtn").addEventListener("click", closeModal);
    $("confirmDelSkillBtn").addEventListener("click", async () => {
      try {
        await apiFetch(`/api/skills/${encodeURIComponent(skillId)}`, { method: "DELETE" });
        closeModal();
        toast(`Đã xóa Skill '${name}'.`, "success");
        await loadUsageAndDiagnostics();
      } catch (err) {
        toast(`Xóa Skill thất bại: ${err.message}`, "error");
      }
    });
  }

  // -------------------- Reference Video Studio Actions --------------------

  async function handleReferenceUpload(file) {
    const statusEl = $("refUploadStatus");
    if (statusEl) statusEl.textContent = `Đang tải lên và kiểm tra ffprobe: ${file.name}...`;
    try {
      const resp = await fetch("/api/references/upload", {
        method: "POST",
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Filename": encodeURIComponent(file.name),
        },
        body: file,
      });
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try {
          const err = await resp.json();
          detail = err.detail || detail;
        } catch (_) {}
        throw new Error(detail);
      }
      const rec = await resp.json();
      if (statusEl) {
        statusEl.textContent = `Đã tải '${rec.name}' (${rec.metadata.duration_seconds}s, ${rec.metadata.width}x${rec.metadata.height}). Bấm Phân tích để tạo Style Profile.`;
      }
      toast(`Đã tải video tham chiếu '${rec.name}'!`, "success");
      await refreshAll();
    } catch (err) {
      if (statusEl) statusEl.textContent = `Lỗi tải lên: ${err.message}`;
      toast(`Tải video tham chiếu thất bại: ${err.message}`, "error");
    }
  }

  async function handleAnalyzeReference(refId, btnEl) {
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Đang phân tích FFmpeg...";
    }
    try {
      const res = await apiFetch(`/api/references/${encodeURIComponent(refId)}/analyze`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      toast(`Đã phân tích & tạo Style Profile '${res.style_profile.name}'!`, "success");
      await refreshAll();
    } catch (err) {
      toast(`Phân tích video thất bại: ${err.message}`, "error");
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = "Phân tích lại";
      }
    }
  }

  function confirmDeleteReference(refId, name) {
    openModal(
      "Xác nhận xóa video tham chiếu",
      `<p>Bạn có chắc chắn muốn xóa video tham chiếu <strong>${esc(name)}</strong> không?</p>
       <p class="help-text">File video và khung hình trích xuất sẽ bị xóa khỏi thư mục references. Style Profile đã lưu vẫn được giữ nguyên.</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
         <button class="btn btn-secondary" type="button" id="cancelDelRefBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelRefBtn">Xác nhận xóa</button>
       </div>`
    );
    $("cancelDelRefBtn").addEventListener("click", closeModal);
    $("confirmDelRefBtn").addEventListener("click", async () => {
      try {
        await apiFetch(`/api/references/${encodeURIComponent(refId)}`, { method: "DELETE" });
        closeModal();
        toast("Đã xóa video tham chiếu.", "success");
        await refreshAll();
      } catch (err) {
        toast(`Xóa thất bại: ${err.message}`, "error");
      }
    });
  }

  function handleApplyStyleProfile(profileId) {
    const prof = state.styleProfiles.find((p) => p.id === profileId);
    if (!prof) return;
    if ($("storyStyleProfile")) $("storyStyleProfile").value = prof.id;
    if ($("affStyleProfile")) $("affStyleProfile").value = prof.id;
    if ($("storyAspect") && prof.recommended_aspect_ratio) {
      $("storyAspect").value = prof.recommended_aspect_ratio;
    }
    if ($("storyStyle") && prof.recommended_video_style) {
      $("storyStyle").value = prof.recommended_video_style;
    }
    navigate("create");
    toast(`Đã áp dụng Style Profile '${prof.name}' vào Create Studio!`, "success");
  }

  function openStyleProfileModal(profileId) {
    const sp = state.styleProfiles.find((p) => p.id === profileId);
    if (!sp) return;
    openModal(
      `Chỉnh sửa Style Profile: ${sp.name}`,
      `<form id="styleProfileEditForm" class="form-grid">
        <div class="field field-full">
          <label for="spName">Tên Style Profile *</label>
          <input id="spName" type="text" required value="${esc(sp.name)}">
        </div>
        <div class="field field-full">
          <label for="spDesc">Mô tả</label>
          <input id="spDesc" type="text" value="${esc(sp.description || "")}">
        </div>
        <div class="field field-full">
          <label for="spLighting">Định hướng ánh sáng</label>
          <input id="spLighting" type="text" value="${esc(sp.lighting_direction || "")}">
        </div>
        <div class="field field-full">
          <label for="spPacing">Nhịp dựng (Pacing)</label>
          <input id="spPacing" type="text" value="${esc(sp.scene_pacing || "")}">
        </div>
        <div class="field field-full">
          <label for="spPrompt">Hướng dẫn Prompt tái sử dụng</label>
          <textarea id="spPrompt" style="min-height:150px;">${esc(sp.reusable_prompt_instructions || "")}</textarea>
        </div>
        <div class="field field-full" style="flex-direction:row; justify-content:flex-end; gap:8px;">
          <button class="btn btn-secondary" type="button" id="cancelSpBtn">Hủy</button>
          <button class="btn btn-primary" type="submit">Lưu Style Profile</button>
        </div>
      </form>`
    );
    $("cancelSpBtn").addEventListener("click", closeModal);
    $("styleProfileEditForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try {
        await apiFetch(`/api/style-profiles/${encodeURIComponent(sp.id)}`, {
          method: "PUT",
          body: JSON.stringify({
            name: $("spName").value.trim(),
            description: $("spDesc").value.trim(),
            lighting_direction: $("spLighting").value.trim(),
            scene_pacing: $("spPacing").value.trim(),
            reusable_prompt_instructions: $("spPrompt").value.trim(),
          }),
        });
        closeModal();
        toast("Đã cập nhật Style Profile!", "success");
        await refreshAll();
      } catch (err) {
        toast(`Cập nhật thất bại: ${err.message}`, "error");
      }
    });
  }

  async function handleDuplicateStyleProfile(profileId) {
    try {
      await apiFetch(`/api/style-profiles/${encodeURIComponent(profileId)}/duplicate`, {
        method: "POST",
      });
      toast("Đã nhân bản Style Profile.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Nhân bản thất bại: ${err.message}`, "error");
    }
  }

  function confirmDeleteStyleProfile(profileId, name) {
    openModal(
      "Xác nhận xóa Style Profile",
      `<p>Bạn có chắc chắn muốn xóa Style Profile <strong>${esc(name)}</strong> không?</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
         <button class="btn btn-secondary" type="button" id="cancelDelSpBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmDelSpBtn">Xác nhận xóa</button>
       </div>`
    );
    $("cancelDelSpBtn").addEventListener("click", closeModal);
    $("confirmDelSpBtn").addEventListener("click", async () => {
      try {
        await apiFetch(`/api/style-profiles/${encodeURIComponent(profileId)}`, { method: "DELETE" });
        closeModal();
        toast("Đã xóa Style Profile.", "success");
        await refreshAll();
      } catch (err) {
        toast(`Xóa thất bại: ${err.message}`, "error");
      }
    });
  }

  // -------------------- Boot --------------------

  async function boot() {
    await unregisterStaleServiceWorkers();
    initTheme();
    updateGreeting();
    bindEvents();
    updateStoryCharCount();
    const initialHash = window.location.hash.replace(/^#/, "") || "home";
    navigate(initialHash);
    await refreshAll();
    updateDurationEstimate();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
