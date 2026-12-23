/* KaaS — AI Creative Studio Frontend (Vanilla ES6, Local-Only, Zero Plaintext Secrets) */
(() => {
  "use strict";

  const PAGE_TITLES = {
    home: "Trang chủ",
    create: "Create Studio",
    edit: "Chỉnh sửa Video (Edit)",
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
    activeAffiliateId: null,
    pollTimer: null,
    previewAudioUrl: null,
    charUploadFiles: [],
    charUploadPrimaryIdx: 0,
    providerCapChecks: {},
    credits: null,
    edits: [],
    editTemplates: [],
    activeEdit: null,
    selectedSegId: null,
    editUndoStack: [],
    editRedoStack: [],
    editPlayerMode: "source",
    editRenderJobId: null,
    editPollTimer: null,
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
      if ($("storyVectorUploadNotice")) $("storyVectorUploadNotice").hidden = true;
      return;
    }
    $("storyCharMiniImg").src = char.preview_url || char.sheet_svg_url;
    $("storyCharMiniName").textContent = char.name;
    const refCount = Number(char.reference_count || 0);
    const badge = $("storyCharMiniRefBadge");
    if (badge) {
      badge.textContent = refCount > 0 ? `${refCount} ảnh tham chiếu` : "Vector preset";
      badge.className = refCount > 0 ? "pill pill-success" : "pill";
    }
    $("storyCharMiniMeta").textContent = `${char.role || char.style} · ${char.visual_style || char.style} · v${char.version || 1}`;
    box.hidden = false;

    const vecNotice = $("storyVectorUploadNotice");
    if (vecNotice) {
      const mode = $("storyRenderMode") ? $("storyRenderMode").value : "vector";
      vecNotice.hidden = !(mode === "vector" && refCount > 0);
    }
  }

  function deriveVideoStyle(contentMode, visualStyle) {
    if (visualStyle === "minimalist_stickman") {
      return contentMode === "storytelling" ? "stickman_storytelling" : "stickman_explainer";
    }
    if (visualStyle === "custom") return "custom";
    if (contentMode === "explainer") return "general_explainer";
    return "2d_cartoon";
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
        creditsRes,
        editsRes,
        editTemplatesRes,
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
        apiFetch("/api/billing/credits").catch(() => null),
        apiFetch("/api/edits").catch(() => ({ items: [] })),
        apiFetch("/api/edit-templates").catch(() => ({ items: [] })),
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
      state.credits = creditsRes;
      state.edits = (editsRes && editsRes.items) || [];
      state.editTemplates = (editTemplatesRes && editTemplatesRes.items) || [];

      renderShellStatus();
      renderBillingPanel();
      renderHome();
      renderCreateDropdowns();
      renderEditTab();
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

  function renderBillingPanel() {
    const c = state.credits;
    const pill = $("creditBalancePill");
    if (pill && c) {
      const modeTag = c.mode === "credit_enforced" ? "Credit" : "BYOK";
      pill.innerHTML = `<span>${esc(modeTag)}: <strong>${esc(c.balance)}</strong> cr</span>`;
    }
    if (!c) return;
    if ($("billingWalletBalanceBadge")) {
      $("billingWalletBalanceBadge").textContent = `Số dư: ${c.balance} credit (${
        c.mode === "credit_enforced" ? "Đang bật thu Credit" : "BYOK nội bộ"
      })`;
    }
    if ($("billingModeSelect")) $("billingModeSelect").value = c.mode || "byok_free";
    const r = c.rates || {};
    if ($("rateKeyframeInput")) $("rateKeyframeInput").value = r.keyframe_motion_per_scene ?? 2;
    if ($("rateOmniInput")) $("rateOmniInput").value = r.omni_video_per_scene ?? 5;
    if ($("rateTtsInput")) $("rateTtsInput").value = r.tts_per_30s ?? 1;

    const listEl = $("creditLedgerList");
    if (listEl) {
      const txs = c.transactions || [];
      listEl.innerHTML = txs.length
        ? txs
            .map(
              (tx) => `
            <div class="list-item">
              <div class="list-item-main">
                <div class="list-item-title">${esc(tx.tx_type.toUpperCase())} · ${tx.delta >= 0 ? "+" : ""}${esc(tx.delta)} credit (Số dư: ${esc(tx.balance_after)})</div>
                <div class="list-item-meta">${esc(tx.note || "")} · ${esc(formatTime(tx.created_at))}</div>
              </div>
              <span class="pill ${tx.delta >= 0 ? "pill-success" : "pill-warn"}">${tx.delta >= 0 ? "+" : ""}${esc(tx.delta)}</span>
            </div>`
            )
            .join("")
        : `<div class="help-text">Chưa có giao dịch credit nào.</div>`;
    }
    updateStoryCreditEstimate();
  }

  async function updateStoryCreditEstimate() {
    const badge = $("storyCreditEstimate");
    const sb = state.activeStoryboard;
    if (!badge || !sb) return;
    const renderMode = $("storyRenderMode") ? $("storyRenderMode").value : "vector";
    const livePref = $("storyLiveGemini") ? $("storyLiveGemini").value : "auto";
    const useLive = livePref === "true" || (livePref === "auto" && renderMode !== "vector");
    try {
      const est = await apiFetch("/api/billing/estimate", {
        method: "POST",
        body: JSON.stringify({
          render_mode: renderMode,
          scenes_count: (sb.scenes || []).length || 1,
          duration_seconds: Number(sb.total_duration_seconds || 30),
          use_live_gemini: useLive,
          voice_profile_id: $("storyVoice") ? $("storyVoice").value || null : null,
        }),
      });
      if (est.mode === "credit_enforced") {
        badge.textContent = `Chi phí: ${est.estimated_credits} credit (Số dư: ${est.current_balance})`;
        badge.className = est.sufficient ? "pill pill-cyan" : "pill pill-warn";
      } else {
        badge.textContent = `Ước tính: ${est.estimated_credits} credit (BYOK: 0 trừ ví)`;
        badge.className = "pill pill-cyan";
      }
    } catch (_) {
      // ignore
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
      .map((c) => {
        const refTag = Number(c.reference_count || 0) > 0 ? `${c.reference_count} ảnh` : c.style;
        return `<option value="${esc(c.id)}">${esc(c.name)} (${esc(refTag)})</option>`;
      })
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

    const envBgSel = $("storyEnvBackground");
    if (envBgSel) {
      const prevBg = envBgSel.value;
      const bgFiles = (state.backgrounds && state.backgrounds.items) || [];
      envBgSel.innerHTML =
        `<option value="">— Để AI tự thiết kế bối cảnh theo kịch bản —</option>` +
        bgFiles.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join("");
      if (prevBg && bgFiles.includes(prevBg)) envBgSel.value = prevBg;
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
      charsGrid.innerHTML = `<div class="empty-state"><h4>Chưa có nhân vật</h4><p>Hãy tải ảnh nhân vật ở khung phía trên để bắt đầu.</p></div>`;
    } else {
      charsGrid.innerHTML = state.characters
        .map((c) => {
          const refCount = Number(c.reference_count || 0);
          const previewSrc = c.preview_url || c.sheet_svg_url;
          const refPill =
            refCount > 0
              ? `<span class="pill pill-success">${esc(refCount)} ảnh tham chiếu</span>`
              : `<span class="pill">Vector mẫu</span>`;
          return `
          <div class="char-card">
            <div class="char-preview" style="cursor:pointer;" data-inspect-char="${esc(c.id)}">
              <img src="${esc(previewSrc)}" alt="${esc(c.name)}" loading="lazy">
            </div>
            <div class="char-body">
              <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; flex-wrap:wrap;">
                <strong>${esc(c.name)}</strong>
                ${refPill}
              </div>
              <div class="help-text">${esc(c.role || "")} · ${esc(c.visual_style || c.species_type || c.style)} · v${esc(c.version || 1)}</div>
              <div class="help-text" style="font-size:11.5px;">Cập nhật: ${esc(formatTime(c.updated_at || c.created_at))}</div>
              <div style="display:flex; gap:6px; margin-top:auto; flex-wrap:wrap;">
                <button class="btn btn-primary btn-sm" type="button" data-inspect-char="${esc(c.id)}">Chi tiết &amp; Ảnh</button>
                <button class="btn btn-secondary btn-sm" type="button" data-dup-char="${esc(c.id)}">Nhân bản</button>
                <button class="btn btn-danger btn-sm" type="button" data-del-char="${esc(c.id)}" data-del-name="${esc(c.name)}">Xóa</button>
              </div>
            </div>
          </div>`;
        })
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
    const bgDetails =
      (state.backgrounds && state.backgrounds.details) ||
      ((state.backgrounds && state.backgrounds.items) || []).map((f) => ({
        filename: f,
        url: `/api/backgrounds/${encodeURIComponent(f)}`,
        size_bytes: 0,
      }));
    $("backgroundsList").innerHTML = bgDetails.length
      ? bgDetails
          .map(
            (bg) => `
          <div class="char-ref-tile">
            <img src="${esc(bg.url)}" alt="${esc(bg.filename)}" loading="lazy">
            <div style="font-size:12px; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${esc(bg.filename)}">${esc(bg.filename)}</div>
            <div class="help-text" style="font-size:11px;">${bg.size_bytes ? esc(formatBytesShort(bg.size_bytes)) : "Ảnh nền cục bộ"}</div>
            <button class="btn btn-danger btn-sm" style="margin-top:auto;" type="button" data-del-bg="${esc(bg.filename)}">Xóa ảnh</button>
          </div>`
          )
          .join("")
      : `<div class="empty-state" style="grid-column:1/-1;"><h4>Chưa có ảnh bối cảnh cục bộ</h4><p>Tải ảnh .png / .jpg / .webp ở khung trên để dùng làm môi trường tham chiếu cho AI.</p></div>`;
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
              ${
                res.image_model || res.video_model || res.tts_model
                  ? `<div class="list-item-meta" style="margin-top:3px;">
                      Models thực tế: IMAGE=<code>${esc(res.image_model || "—")}</code> · VIDEO=<code>${esc(res.video_model || "—")}</code> · TTS=<code>${esc(res.tts_model || "—")}</code>${
                        res.environment_reference_used
                          ? ` · Bối cảnh=<code>${esc(res.environment_reference_used)}</code>`
                          : ""
                      }
                    </div>`
                  : ""
              }
              ${
                (res.fallback_reasons || []).length
                  ? `<div class="notice-banner notice-banner-warn" style="margin-top:6px;"><strong>Fallback đã xảy ra:</strong> ${esc(res.fallback_reasons.join(" | "))}</div>`
                  : ""
              }
              ${
                (res.pipeline_log || []).length
                  ? `<details class="advanced-box" style="margin-top:8px;">
                      <summary>Nhật ký Pipeline từng bước (${res.pipeline_log.length} bước)</summary>
                      <div style="font-size:12px; display:flex; flex-direction:column; gap:4px; margin-top:6px;">
                        ${res.pipeline_log
                          .map(
                            (st) =>
                              `<div><code>${esc(st.step)}</code> [${esc(st.status)}] → <strong>${esc(st.provider)}</strong> (${esc(st.model)})${st.detail ? ` — ${esc(st.detail)}` : ""}</div>`
                          )
                          .join("")}
                      </div>
                    </details>`
                  : ""
              }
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
          ${
            state.providerCapChecks[p.id]
              ? `<div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:10px; padding-top:10px; border-top:1px solid var(--border);">
                  ${Object.entries(state.providerCapChecks[p.id])
                    .map(
                      ([cap, info]) =>
                        `<span class="pill ${info.ok ? "pill-success" : "pill-warn"}" title="${esc(info.message || "")}">${esc(cap.toUpperCase())}: ${esc(info.model)} (${info.ok ? "OK" : esc(info.status || "Lỗi")})</span>`
                    )
                    .join("")}
                </div>`
              : ""
          }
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

      const inspectChar = e.target.closest("[data-inspect-char]");
      if (inspectChar) {
        openCharacterDetailModal(inspectChar.dataset.inspectChar);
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

      const delBg = e.target.closest("[data-del-bg]");
      if (delBg) {
        (async () => {
          try {
            await apiFetch(`/api/backgrounds/${encodeURIComponent(delBg.dataset.delBg)}`, {
              method: "DELETE",
            });
            toast("Đã xóa ảnh bối cảnh.", "success");
            await refreshAll();
          } catch (err) {
            toast(`Xóa ảnh bối cảnh thất bại: ${err.message}`, "error");
          }
        })();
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
    if ($("storyRenderMode")) {
      $("storyRenderMode").addEventListener("change", () => {
        updateStoryCharPreview();
        updateStoryCreditEstimate();
      });
    }
    if ($("storyLiveGemini")) {
      $("storyLiveGemini").addEventListener("change", updateStoryCreditEstimate);
    }
    if ($("storyVoice")) {
      $("storyVoice").addEventListener("change", updateStoryCreditEstimate);
    }
    if ($("bulkDeleteProjectsBtn")) {
      $("bulkDeleteProjectsBtn").addEventListener("click", confirmBulkDeleteProjects);
    }
    if ($("bulkDeleteRendersBtn")) {
      $("bulkDeleteRendersBtn").addEventListener("click", confirmBulkDeleteRenders);
    }
    if ($("bulkDeleteBgsBtn")) {
      $("bulkDeleteBgsBtn").addEventListener("click", confirmBulkDeleteBackgrounds);
    }
    if ($("billingTopup100Btn")) {
      $("billingTopup100Btn").addEventListener("click", () => handleTopupCredits(100));
    }
    if ($("billingTopup500Btn")) {
      $("billingTopup500Btn").addEventListener("click", () => handleTopupCredits(500));
    }
    if ($("saveBillingConfigBtn")) {
      $("saveBillingConfigBtn").addEventListener("click", handleSaveBillingConfig);
    }
    if ($("storyQuickImportCharBtn")) {
      $("storyQuickImportCharBtn").addEventListener("click", openQuickImportCharacterModal);
    }
    $("storyTopic").addEventListener("input", updateStoryCharCount);
    $("storyNotes").addEventListener("input", updateStoryCharCount);

    // Character Studio Upload-First Dropzone
    bindCharUploadWidget({
      dropzoneId: "charUploadDropzone",
      inputId: "charUploadInput",
      browseBtnId: "charBrowseFilesBtn",
      clearBtnId: "charImportClearBtn",
      formId: "charImportForm",
    });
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
    if ($("storySaveScenesBtn")) {
      $("storySaveScenesBtn").addEventListener("click", handleSaveStoryboardScenes);
    }
    $("storyApproveAndRenderBtn").addEventListener("click", handleApproveAndRenderStoryboard);
    $("affiliateCreateForm").addEventListener("submit", handleCreateAffiliate);
    if ($("affRenderVideoBtn")) {
      $("affRenderVideoBtn").addEventListener("click", handleRenderAffiliateVideo);
    }
    $("manualCharForm").addEventListener("submit", handleCreateManualCharacter);
    $("productImportForm").addEventListener("submit", handleImportProduct);
    $("voicePreviewForm").addEventListener("submit", handleVoicePreview);
    const bgUploadForm = $("bgUploadForm");
    if (bgUploadForm) {
      bgUploadForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const inp = $("bgUploadInput");
        if (!inp || !inp.files || !inp.files.length) {
          toast("Vui lòng chọn ít nhất 1 ảnh bối cảnh (PNG/JPG/WEBP).", "error");
          return;
        }
        const btn = $("bgUploadBtn");
        btn.disabled = true;
        btn.textContent = "Đang tải lên...";
        try {
          const fd = new FormData();
          Array.from(inp.files).forEach((f) => fd.append("files", f, f.name));
          const res = await fetch("/api/backgrounds/upload", { method: "POST", body: fd });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
          inp.value = "";
          toast(`Đã tải lên ${data.count} ảnh bối cảnh thành công!`, "success");
          await refreshAll();
        } catch (err) {
          toast(`Tải ảnh bối cảnh thất bại: ${err.message}`, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "Tải lên bối cảnh";
        }
      });
    }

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
      const styleProfScope = $("storyStyleProfileScope") ? $("storyStyleProfileScope").value : "visual_only";
      const contentMode = $("storyContentMode") ? $("storyContentMode").value : "storytelling";
      const visualStyle = $("storyVisualStyle") ? $("storyVisualStyle").value : "2d_cartoon";
      const payload = {
        topic: $("storyTopic").value.trim(),
        video_style: deriveVideoStyle(contentMode, visualStyle),
        content_mode: contentMode,
        visual_style: visualStyle,
        language: $("storyLanguage").value,
        character_id: $("storyCharacter").value || "kay_explainer",
        voice_profile_id: $("storyVoice").value || null,
        aspect_ratio: $("storyAspect").value,
        target_duration_seconds: Math.max(10, Math.min(600, durVal || 30)),
        style_profile_id: styleProfId || null,
        style_profile_scope: styleProfScope,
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
      const actualDur =
        sb.total_duration_seconds != null
          ? Number(sb.total_duration_seconds).toFixed(1)
          : (sb.scenes || []).reduce((acc, s) => acc + Number(s.duration_seconds || 0), 0).toFixed(1);
      const targetStr = sb.target_duration_seconds ? `Mục tiêu ${sb.target_duration_seconds}s · ` : "";
      const profStr = sb.style_profile_name ? ` · Style: ${sb.style_profile_name}` : "";
      const modeLabel = sb.content_mode === "explainer" ? "Explainer" : "Storytelling";
      $("storyPlanMeta").textContent = `${modeLabel} (${sb.visual_style || sb.video_style}) · ${sb.scenes.length} cảnh · ${targetStr}Thực tế ${actualDur}s${profStr} · Provider: ${sb.provider} (${sb.model})`;
      if ($("storyMockNotice")) {
        $("storyMockNotice").hidden = !(sb.is_mock || sb.provider === "mock");
      }
      $("storyScenesList").innerHTML = sb.scenes
        .map((sc, idx) => {
          const beatTag = sc.story_beat ? `<span class="scene-beat-pill">${esc(sc.story_beat)}</span>` : "";
          const actionText = sc.character_action || "";
          const envText = sc.environment_prompt || "";
          const sfxText = sc.sound_effects ? ` · SFX: ${esc(sc.sound_effects)}` : "";
          return `
          <div class="scene-card" data-scene-idx="${idx}">
            <div class="scene-head">
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                <strong>Cảnh ${esc(sc.scene_index)}</strong>
                ${beatTag}
                <label style="font-size:12px; display:inline-flex; align-items:center; gap:4px;">
                  Thời lượng:
                  <input type="number" class="scene-edit-dur" data-scene-idx="${idx}" min="1.5" max="30" step="0.5" value="${esc(sc.duration_seconds)}" style="width:68px; padding:3px 6px;">s
                </label>
              </div>
              <span class="pill">${esc(sc.pose)} · ${esc(sc.expression)} · ${esc(sc.camera || "static")}${sfxText}</span>
            </div>
            <div class="field" style="margin-top:8px;">
              <label style="font-size:11.5px;">Lời thoại / Lời kể</label>
              <textarea class="scene-edit-narration" data-scene-idx="${idx}" rows="2">${esc(sc.narration)}</textarea>
            </div>
            <div class="form-grid" style="margin-top:6px;">
              <div class="field">
                <label style="font-size:11.5px;">Hành động nhân vật</label>
                <input type="text" class="scene-edit-action" data-scene-idx="${idx}" value="${esc(actionText)}" placeholder="Mô tả hành động...">
              </div>
              <div class="field">
                <label style="font-size:11.5px;">Bối cảnh &amp; Ánh sáng</label>
                <input type="text" class="scene-edit-env" data-scene-idx="${idx}" value="${esc(envText)}" placeholder="Mô tả bối cảnh cảnh này...">
              </div>
            </div>
          </div>`;
        })
        .join("");
      $("storyPlanResult").hidden = false;
      updateStoryCreditEstimate();
      toast("Đã tạo Storyboard thành công! Hãy kiểm tra các cảnh rồi bấm Duyệt & Render.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Tạo Storyboard thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "1. Tạo Kế hoạch & Storyboard";
    }
  }

  async function handleSaveStoryboardScenes() {
    const sb = state.activeStoryboard;
    if (!sb) return;
    const btn = $("storySaveScenesBtn");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Đang lưu...";
    }
    try {
      const updatedScenes = (sb.scenes || []).map((sc, idx) => {
        const durEl = qs(`.scene-edit-dur[data-scene-idx="${idx}"]`);
        const narEl = qs(`.scene-edit-narration[data-scene-idx="${idx}"]`);
        const actEl = qs(`.scene-edit-action[data-scene-idx="${idx}"]`);
        const envEl = qs(`.scene-edit-env[data-scene-idx="${idx}"]`);
        const newDur = Math.max(1.5, Math.min(30, Number(durEl ? durEl.value : sc.duration_seconds) || sc.duration_seconds));
        const newNar = (narEl ? narEl.value : sc.narration).trim() || sc.narration;
        return {
          ...sc,
          duration_seconds: newDur,
          narration: newNar,
          character_action: (actEl ? actEl.value : sc.character_action || "").trim() || null,
          environment_prompt: (envEl ? envEl.value : sc.environment_prompt || "").trim() || null,
        };
      });
      const saved = await apiFetch(`/api/storyboards/${encodeURIComponent(sb.id)}`, {
        method: "PUT",
        body: JSON.stringify({ scenes: updatedScenes }),
      });
      state.activeStoryboard = saved;
      const targetStr = saved.target_duration_seconds ? `Mục tiêu ${saved.target_duration_seconds}s · ` : "";
      const profStr = saved.style_profile_name ? ` · Style: ${saved.style_profile_name}` : "";
      const modeLabel = saved.content_mode === "explainer" ? "Explainer" : "Storytelling";
      $("storyPlanMeta").textContent = `${modeLabel} (${saved.visual_style || saved.video_style}) · ${saved.scenes.length} cảnh · ${targetStr}Thực tế ${Number(saved.total_duration_seconds).toFixed(1)}s${profStr} · Provider: ${saved.provider} (${saved.model})`;
      toast("Đã lưu chỉnh sửa các cảnh Storyboard!", "success");
      await refreshAll();
    } catch (err) {
      toast(`Lưu chỉnh sửa thất bại: ${err.message}`, "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Lưu chỉnh sửa cảnh";
      }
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
      const renderMode = $("storyRenderMode").value;
      const livePref = $("storyLiveGemini") ? $("storyLiveGemini").value : "auto";
      const useLiveGemini =
        livePref === "true" || (livePref === "auto" && renderMode !== "vector");
      await apiFetch(`/api/storyboards/${encodeURIComponent(sb.id)}/render`, {
        method: "POST",
        body: JSON.stringify({
          voice_profile_id: $("storyVoice").value || sb.voice_profile_id,
          render_mode: renderMode,
          environment_background: $("storyEnvBackground") ? $("storyEnvBackground").value || null : null,
          hook_banner: $("storyHookBanner").value.trim() || null,
          use_live_gemini: useLiveGemini,
          allow_fallback: false,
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
      state.activeAffiliateId = res.id;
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
      toast("Đã tạo gói nội dung Affiliate! Bạn có thể bấm '2. Duyệt & Tạo Video Affiliate' ngay.", "success");
      await refreshAll();
    } catch (err) {
      toast(`Tạo nội dung Affiliate thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Tạo gói Affiliate";
    }
  }

  async function handleRenderAffiliateVideo() {
    const pkgId = state.activeAffiliateId;
    if (!pkgId) {
      toast("Hãy tạo gói nội dung Affiliate trước khi render video.", "error");
      return;
    }
    const btn = $("affRenderVideoBtn");
    btn.disabled = true;
    btn.textContent = "Đang đưa vào hàng đợi Video...";
    try {
      const mode = $("affRenderMode") ? $("affRenderMode").value : "keyframe_motion";
      const charId = $("storyCharacter") ? $("storyCharacter").value || "milo_cartoon" : "milo_cartoon";
      const voiceId = $("storyVoice") ? $("storyVoice").value || "vi_energetic_kore" : "vi_energetic_kore";
      await apiFetch(`/api/projects/${encodeURIComponent(pkgId)}/render-video`, {
        method: "POST",
        body: JSON.stringify({
          render_mode: mode,
          character_id: charId,
          voice_profile_id: voiceId,
          use_live_gemini: mode !== "vector",
          allow_fallback: false,
          approve_now: true,
        }),
      });
      toast("Đã duyệt gói Affiliate và đưa Video vào hàng đợi Render!", "success");
      await refreshAll();
      navigate("review");
    } catch (err) {
      toast(`Không thể tạo Video Affiliate: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "2. Duyệt & Tạo Video Affiliate";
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

  const CHAR_ALLOWED_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp"]);
  const CHAR_MAX_FILES = 6;
  const CHAR_MAX_BYTES = 5 * 1024 * 1024;

  function formatBytesShort(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function validateStagedCharFiles(incomingFiles, currentList) {
    const next = [...currentList];
    const errors = [];
    for (const file of Array.from(incomingFiles || [])) {
      if (next.length >= CHAR_MAX_FILES) {
        errors.push(`Tối đa ${CHAR_MAX_FILES} ảnh tham chiếu cho mỗi nhân vật.`);
        break;
      }
      const lower = (file.name || "").toLowerCase();
      const ext = lower.includes(".") ? lower.slice(lower.lastIndexOf(".")) : "";
      if (!CHAR_ALLOWED_EXTS.has(ext)) {
        errors.push(`File '${file.name}' không được hỗ trợ (chỉ nhận PNG, JPG/JPEG, WEBP).`);
        continue;
      }
      if (file.size <= 0) {
        errors.push(`File '${file.name}' bị rỗng.`);
        continue;
      }
      if (file.size > CHAR_MAX_BYTES) {
        errors.push(`File '${file.name}' vượt quá 5 MB (${formatBytesShort(file.size)}).`);
        continue;
      }
      next.push(file);
    }
    return { files: next, errors };
  }

  function renderCharUploadPreviews() {
    const grid = $("charUploadPreviewGrid");
    if (!grid) return;
    if (!state.charUploadFiles.length) {
      grid.hidden = true;
      grid.innerHTML = "";
      return;
    }
    if (state.charUploadPrimaryIdx >= state.charUploadFiles.length) {
      state.charUploadPrimaryIdx = 0;
    }
    grid.hidden = false;
    grid.innerHTML = state.charUploadFiles
      .map((file, idx) => {
        const url = URL.createObjectURL(file);
        const isPrimary = idx === state.charUploadPrimaryIdx;
        return `
        <div class="char-upload-thumb ${isPrimary ? "is-primary" : ""}">
          <img src="${esc(url)}" alt="${esc(file.name)}">
          <div style="font-size:12px; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${esc(file.name)}">${esc(file.name)}</div>
          <div class="help-text" style="font-size:11px;">${esc(formatBytesShort(file.size))}</div>
          <div style="display:flex; justify-content:space-between; align-items:center; gap:4px; margin-top:auto;">
            <label style="display:flex; align-items:center; gap:4px; font-size:11.5px; cursor:pointer;">
              <input type="radio" name="charPrimaryRadio" value="${idx}" ${isPrimary ? "checked" : ""}> Ảnh chính
            </label>
            <button type="button" class="btn btn-ghost btn-sm" style="padding:2px 6px; font-size:11px;" data-remove-staged-char-img="${idx}">Xóa</button>
          </div>
        </div>`;
      })
      .join("");

    qsa('input[name="charPrimaryRadio"]', grid).forEach((radio) => {
      radio.addEventListener("change", () => {
        state.charUploadPrimaryIdx = Number(radio.value) || 0;
        renderCharUploadPreviews();
      });
    });
    qsa("[data-remove-staged-char-img]", grid).forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.removeStagedCharImg);
        state.charUploadFiles.splice(idx, 1);
        if (state.charUploadPrimaryIdx >= state.charUploadFiles.length) {
          state.charUploadPrimaryIdx = Math.max(0, state.charUploadFiles.length - 1);
        }
        renderCharUploadPreviews();
      });
    });
  }

  function showCharImportFeedback(kind, text) {
    const el = $("charImportFeedback");
    if (!el) return;
    if (!text) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    const cls = kind === "error" ? "notice-banner-warn" : "notice-banner-info";
    el.hidden = false;
    el.innerHTML = `<div class="notice-banner ${cls}">${esc(text)}</div>`;
  }

  function bindCharUploadWidget({ dropzoneId, inputId, browseBtnId, clearBtnId, formId }) {
    const dropzone = $(dropzoneId);
    const input = $(inputId);
    const browseBtn = $(browseBtnId);
    const clearBtn = $(clearBtnId);
    const form = $(formId);
    if (!dropzone || !input || !form) return;

    const addFiles = (fileList) => {
      const { files, errors } = validateStagedCharFiles(fileList, state.charUploadFiles);
      state.charUploadFiles = files;
      renderCharUploadPreviews();
      if (errors.length) {
        showCharImportFeedback("error", errors.join(" "));
      } else {
        showCharImportFeedback("", "");
      }
    };

    if (browseBtn) {
      browseBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        input.click();
      });
    }
    dropzone.addEventListener("click", () => input.click());
    dropzone.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        input.click();
      }
    });
    dropzone.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      dropzone.classList.add("dragover");
    });
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
    dropzone.addEventListener("drop", (ev) => {
      ev.preventDefault();
      dropzone.classList.remove("dragover");
      if (ev.dataTransfer && ev.dataTransfer.files) addFiles(ev.dataTransfer.files);
    });
    input.addEventListener("change", () => {
      if (input.files) addFiles(input.files);
      input.value = "";
    });
    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        state.charUploadFiles = [];
        state.charUploadPrimaryIdx = 0;
        renderCharUploadPreviews();
        showCharImportFeedback("", "");
      });
    }
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (!state.charUploadFiles.length) {
        showCharImportFeedback("error", "Vui lòng chọn ít nhất 1 ảnh tham chiếu nhân vật (PNG/JPG/WEBP).");
        return;
      }
      const btn = $("charImportSubmitBtn");
      btn.disabled = true;
      btn.textContent = "Đang tải lên & lưu...";
      showCharImportFeedback("", "");
      try {
        const fd = new FormData();
        state.charUploadFiles.forEach((f) => fd.append("files", f, f.name));
        fd.append("name", ($("charImportName").value || "").trim());
        fd.append("role", ($("charImportRole").value || "Nhân vật chính").trim());
        fd.append("description", ($("charImportDesc").value || "").trim());
        fd.append("personality", ($("charImportPersonality").value || "").trim());
        fd.append("visual_style", $("charImportVisualStyle").value || "2d_cartoon");
        fd.append("primary_index", String(state.charUploadPrimaryIdx || 0));

        const res = await fetch("/api/characters/import", { method: "POST", body: fd });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(payload.detail || `HTTP ${res.status}`);
        }
        state.charUploadFiles = [];
        state.charUploadPrimaryIdx = 0;
        renderCharUploadPreviews();
        form.reset();
        toast(`Đã lưu nhân vật '${payload.name}' với ${payload.reference_count} ảnh tham chiếu!`, "success");
        await refreshAll();
      } catch (err) {
        showCharImportFeedback("error", err.message || "Tải ảnh nhân vật thất bại.");
        toast(`Import nhân vật thất bại: ${err.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Save to Character Library";
      }
    });
  }

  async function openCharacterDetailModal(charId) {
    try {
      const c = await apiFetch(`/api/characters/${encodeURIComponent(charId)}`);
      const assets = c.reference_assets || [];
      const galleryHtml = assets.length
        ? `<div class="char-ref-gallery">
            ${assets
              .map(
                (a) => `
              <div class="char-ref-tile ${a.is_primary ? "is-primary" : ""}">
                <img src="${esc(a.url)}" alt="${esc(a.original_filename)}">
                <div style="font-size:11.5px; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${esc(a.original_filename)}">${esc(a.original_filename)}</div>
                <div class="help-text" style="font-size:11px;">${esc(a.width)}×${esc(a.height)} · ${esc(formatBytesShort(a.size_bytes))}</div>
                <div style="display:flex; gap:4px; flex-wrap:wrap; margin-top:auto;">
                  ${
                    a.is_primary
                      ? `<span class="pill pill-brand" style="font-size:10.5px;">Ảnh chính</span>`
                      : `<button class="btn btn-secondary btn-sm" style="padding:3px 7px; font-size:11px;" type="button" data-char-set-primary="${esc(a.id)}">Đặt chính</button>`
                  }
                  <button class="btn btn-danger btn-sm" style="padding:3px 7px; font-size:11px;" type="button" data-char-remove-img="${esc(a.id)}">Xóa</button>
                </div>
              </div>`
              )
              .join("")}
          </div>`
        : `<div class="notice-banner notice-banner-info">Nhân vật này chưa có ảnh tham chiếu upload (hiện dùng SVG Character Sheet mặc định).</div>`;

      const historyHtml = (c.revision_history || []).length
        ? `<ul style="margin:6px 0 0 18px; font-size:12px; color:var(--text-muted);">${c.revision_history
            .slice(-5)
            .reverse()
            .map((h) => `<li>v${esc(h.version)}: ${esc(h.note || "Updated")} (${esc(formatTime(h.timestamp))})</li>`)
            .join("")}</ul>`
        : `<div class="help-text">Phiên bản gốc v${esc(c.version || 1)}</div>`;

      openModal(
        `Nhân vật: ${c.name} (v${c.version || 1})`,
        `<div style="display:flex; flex-direction:column; gap:14px;">
          <div>
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
              <strong>Ảnh tham chiếu (${assets.length}/${CHAR_MAX_FILES})</strong>
              <div style="display:flex; gap:6px; flex-wrap:wrap;">
                <input id="modalAddRefInput" type="file" accept=".png,.jpg,.jpeg,.webp" multiple hidden>
                <input id="modalReplacePrimInput" type="file" accept=".png,.jpg,.jpeg,.webp" hidden>
                <button id="modalAddRefBtn" class="btn btn-primary btn-sm" type="button" ${assets.length >= CHAR_MAX_FILES ? "disabled" : ""}>+ Thêm ảnh</button>
                <button id="modalReplacePrimBtn" class="btn btn-secondary btn-sm" type="button">Thay ảnh chính</button>
              </div>
            </div>
            ${galleryHtml}
          </div>

          <form id="modalEditCharForm" class="form-grid" style="padding-top:10px; border-top:1px solid var(--border);">
            <div class="field">
              <label for="mCharName">Tên nhân vật</label>
              <input id="mCharName" type="text" required value="${esc(c.name)}">
            </div>
            <div class="field">
              <label for="mCharRole">Vai trò</label>
              <input id="mCharRole" type="text" value="${esc(c.role || "")}">
            </div>
            <div class="field field-full">
              <label for="mCharDesc">Mô tả ngoại hình</label>
              <textarea id="mCharDesc" rows="2">${esc(c.description || "")}</textarea>
            </div>
            <div class="field field-full">
              <label for="mCharPers">Tính cách</label>
              <input id="mCharPers" type="text" value="${esc(c.personality || "")}">
            </div>
            <div class="field field-full" style="display:flex; justify-content:flex-end; gap:8px;">
              <button class="btn btn-primary btn-sm" type="submit">Lưu thay đổi Metadata</button>
            </div>
          </form>

          <details class="advanced-box">
            <summary>Lịch sử phiên bản &amp; SVG Sheet dự phòng</summary>
            ${historyHtml}
            <img src="${esc(c.sheet_svg_url)}" alt="SVG Sheet" style="width:100%; border-radius:8px; margin-top:8px;">
          </details>
        </div>`
      );

      const modalBody = $("modalBody");
      const addInput = $("modalAddRefInput");
      const repInput = $("modalReplacePrimInput");
      if ($("modalAddRefBtn") && addInput) {
        $("modalAddRefBtn").addEventListener("click", () => addInput.click());
        addInput.addEventListener("change", async () => {
          if (!addInput.files || !addInput.files.length) return;
          const fd = new FormData();
          Array.from(addInput.files).forEach((f) => fd.append("files", f, f.name));
          try {
            const resp = await fetch(`/api/characters/${encodeURIComponent(charId)}/reference-images`, {
              method: "POST",
              body: fd,
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
            toast("Đã thêm ảnh tham chiếu thành công!", "success");
            await refreshAll();
            openCharacterDetailModal(charId);
          } catch (err) {
            toast(`Thêm ảnh thất bại: ${err.message}`, "error");
          }
        });
      }
      if ($("modalReplacePrimBtn") && repInput) {
        $("modalReplacePrimBtn").addEventListener("click", () => repInput.click());
        repInput.addEventListener("change", async () => {
          if (!repInput.files || !repInput.files[0]) return;
          const fd = new FormData();
          fd.append("files", repInput.files[0], repInput.files[0].name);
          fd.append("replace_primary", "true");
          try {
            const resp = await fetch(`/api/characters/${encodeURIComponent(charId)}/reference-images`, {
              method: "POST",
              body: fd,
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
            toast("Đã thay ảnh tham chiếu chính!", "success");
            await refreshAll();
            openCharacterDetailModal(charId);
          } catch (err) {
            toast(`Thay ảnh chính thất bại: ${err.message}`, "error");
          }
        });
      }
      qsa("[data-char-set-primary]", modalBody).forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await apiFetch(
              `/api/characters/${encodeURIComponent(charId)}/reference-images/${encodeURIComponent(btn.dataset.charSetPrimary)}/primary`,
              { method: "PUT" }
            );
            toast("Đã cập nhật ảnh tham chiếu chính!", "success");
            await refreshAll();
            openCharacterDetailModal(charId);
          } catch (err) {
            toast(`Không thể đặt ảnh chính: ${err.message}`, "error");
          }
        });
      });
      qsa("[data-char-remove-img]", modalBody).forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await apiFetch(
              `/api/characters/${encodeURIComponent(charId)}/reference-images/${encodeURIComponent(btn.dataset.charRemoveImg)}`,
              { method: "DELETE" }
            );
            toast("Đã xóa ảnh tham chiếu.", "success");
            await refreshAll();
            openCharacterDetailModal(charId);
          } catch (err) {
            toast(`Xóa ảnh thất bại: ${err.message}`, "error");
          }
        });
      });
      $("modalEditCharForm").addEventListener("submit", async (ev) => {
        ev.preventDefault();
        try {
          await apiFetch(`/api/characters/${encodeURIComponent(charId)}`, {
            method: "PUT",
            body: JSON.stringify({
              name: $("mCharName").value.trim(),
              role: $("mCharRole").value.trim(),
              description: $("mCharDesc").value.trim(),
              personality: $("mCharPers").value.trim(),
              note: "Updated metadata in Character Detail Modal",
            }),
          });
          toast("Đã cập nhật thông tin nhân vật!", "success");
          await refreshAll();
          openCharacterDetailModal(charId);
        } catch (err) {
          toast(`Cập nhật thất bại: ${err.message}`, "error");
        }
      });
    } catch (err) {
      toast(`Không mở được chi tiết nhân vật: ${err.message}`, "error");
    }
  }

  function openQuickImportCharacterModal() {
    let quickFiles = [];
    let quickPrimary = 0;

    openModal(
      "Import Character nhanh (giữ nguyên ý tưởng Storytelling)",
      `<form id="quickCharImportForm" style="display:flex; flex-direction:column; gap:12px;">
        <div id="quickCharDropzone" class="char-upload-dropzone" tabindex="0" role="button">
          <input id="quickCharInput" type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp" multiple hidden>
          <div style="font-weight:600;">Kéo thả hoặc bấm để chọn 1–6 ảnh nhân vật (PNG/JPG/WEBP ≤ 5 MB)</div>
        </div>
        <div id="quickCharPreviewGrid" class="char-upload-grid" hidden></div>
        <div class="form-grid">
          <div class="field">
            <label for="quickCharName">Tên nhân vật *</label>
            <input id="quickCharName" type="text" required maxlength="80" placeholder="VD: Cô bé Minh">
          </div>
          <div class="field">
            <label for="quickCharRole">Vai trò</label>
            <input id="quickCharRole" type="text" maxlength="160" value="Nhân vật chính">
          </div>
          <div class="field field-full">
            <label for="quickCharDesc">Mô tả ngoại hình</label>
            <textarea id="quickCharDesc" rows="2" maxlength="600" placeholder="Đặc điểm nhận diện chính..."></textarea>
          </div>
        </div>
        <div id="quickCharFeedback" hidden></div>
        <div style="display:flex; justify-content:flex-end; gap:8px;">
          <button class="btn btn-secondary" type="button" id="quickCharCancelBtn">Đóng</button>
          <button class="btn btn-primary" type="submit" id="quickCharSubmitBtn">Lưu vào Character Library</button>
        </div>
      </form>`
    );

    const renderQuickGrid = () => {
      const grid = $("quickCharPreviewGrid");
      if (!grid) return;
      if (!quickFiles.length) {
        grid.hidden = true;
        grid.innerHTML = "";
        return;
      }
      grid.hidden = false;
      grid.innerHTML = quickFiles
        .map((f, idx) => {
          const url = URL.createObjectURL(f);
          return `
          <div class="char-upload-thumb ${idx === quickPrimary ? "is-primary" : ""}">
            <img src="${esc(url)}" alt="${esc(f.name)}">
            <div style="font-size:11.5px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(f.name)}</div>
            <div style="display:flex; justify-content:space-between; align-items:center;">
              <label style="font-size:11px; cursor:pointer;"><input type="radio" name="quickCharPrim" value="${idx}" ${idx === quickPrimary ? "checked" : ""}> Chính</label>
              <button type="button" class="btn btn-ghost btn-sm" style="padding:2px 6px; font-size:11px;" data-quick-rm="${idx}">Xóa</button>
            </div>
          </div>`;
        })
        .join("");
      qsa('input[name="quickCharPrim"]', grid).forEach((r) =>
        r.addEventListener("change", () => {
          quickPrimary = Number(r.value) || 0;
          renderQuickGrid();
        })
      );
      qsa("[data-quick-rm]", grid).forEach((b) =>
        b.addEventListener("click", () => {
          quickFiles.splice(Number(b.dataset.quickRm), 1);
          quickPrimary = Math.min(quickPrimary, Math.max(0, quickFiles.length - 1));
          renderQuickGrid();
        })
      );
    };

    const dz = $("quickCharDropzone");
    const inp = $("quickCharInput");
    const addQuick = (fl) => {
      const { files, errors } = validateStagedCharFiles(fl, quickFiles);
      quickFiles = files;
      renderQuickGrid();
      const fb = $("quickCharFeedback");
      if (errors.length) {
        fb.hidden = false;
        fb.innerHTML = `<div class="notice-banner notice-banner-warn">${esc(errors.join(" "))}</div>`;
      } else {
        fb.hidden = true;
      }
    };
    dz.addEventListener("click", () => inp.click());
    dz.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      dz.classList.add("dragover");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (ev) => {
      ev.preventDefault();
      dz.classList.remove("dragover");
      if (ev.dataTransfer && ev.dataTransfer.files) addQuick(ev.dataTransfer.files);
    });
    inp.addEventListener("change", () => {
      if (inp.files) addQuick(inp.files);
      inp.value = "";
    });
    $("quickCharCancelBtn").addEventListener("click", closeModal);
    $("quickCharImportForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (!quickFiles.length) {
        $("quickCharFeedback").hidden = false;
        $("quickCharFeedback").innerHTML = `<div class="notice-banner notice-banner-warn">Vui lòng chọn ít nhất 1 ảnh nhân vật.</div>`;
        return;
      }
      const btn = $("quickCharSubmitBtn");
      btn.disabled = true;
      btn.textContent = "Đang lưu...";
      try {
        const fd = new FormData();
        quickFiles.forEach((f) => fd.append("files", f, f.name));
        fd.append("name", ($("quickCharName").value || "").trim());
        fd.append("role", ($("quickCharRole").value || "Nhân vật chính").trim());
        fd.append("description", ($("quickCharDesc").value || "").trim());
        fd.append("primary_index", String(quickPrimary || 0));
        const res = await fetch("/api/characters/import", { method: "POST", body: fd });
        const created = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(created.detail || `HTTP ${res.status}`);
        await refreshAll();
        toast(`Đã lưu '${created.name}' vào Character Library!`, "success");
        // Confirm before replacing currently selected character in Storytelling Workspace
        openModal(
          "Import Character thành công",
          `<div style="display:flex; gap:12px; align-items:center; margin-bottom:14px;">
            <img src="${esc(created.preview_url)}" alt="${esc(created.name)}" style="width:72px; height:72px; object-fit:contain; border-radius:10px; border:1px solid var(--border);">
            <div>
              <strong>${esc(created.name)}</strong>
              <div class="help-text">${esc(created.reference_count)} ảnh tham chiếu đã được lưu vào thư viện.</div>
            </div>
          </div>
          <p class="help-text">Bạn có muốn chuyển <strong>Nhân vật chính</strong> của Storytelling hiện tại sang <strong>${esc(created.name)}</strong> không? (Nội dung chủ đề &amp; ghi chú của bạn vẫn được giữ nguyên.)</p>
          <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
            <button class="btn btn-secondary" type="button" id="keepCurrentCharBtn">Giữ nhân vật hiện tại</button>
            <button class="btn btn-primary" type="button" id="selectNewCharBtn">Chọn '${esc(created.name)}' ngay</button>
          </div>`
        );
        $("keepCurrentCharBtn").addEventListener("click", closeModal);
        $("selectNewCharBtn").addEventListener("click", () => {
          if ($("storyCharacter")) {
            $("storyCharacter").value = created.id;
            updateStoryCharPreview();
          }
          closeModal();
          toast(`Đã chọn '${created.name}' làm nhân vật chính!`, "success");
        });
      } catch (err) {
        $("quickCharFeedback").hidden = false;
        $("quickCharFeedback").innerHTML = `<div class="notice-banner notice-banner-warn">${esc(err.message)}</div>`;
        btn.disabled = false;
        btn.textContent = "Lưu vào Character Library";
      }
    });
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
      const discNote =
        res.discovered_count > 0
          ? ` Tự động tìm thấy ${res.discovered_count} model khả dụng!`
          : "";
      toast(
        `Đã lưu API Key an toàn vào ${res.storage_backend} (${res.masked_hint || "••••"}).${discNote}`,
        "success"
      );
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

  function confirmBulkDeleteProjects() {
    openModal(
      "Xóa tất cả dự án",
      `<p>Bạn có chắc chắn muốn xóa hàng loạt dự án (bao gồm Storyboard &amp; Affiliate và lịch sử duyệt tương ứng) không?</p>
       <div class="field" style="margin-top:10px;">
         <label for="bulkProjScope">Phạm vi xóa</label>
         <select id="bulkProjScope">
           <option value="all">Tất cả (Storytelling + Affiliate)</option>
           <option value="storyboards">Chỉ Storyboard Storytelling</option>
           <option value="affiliate">Chỉ dự án Affiliate</option>
         </select>
       </div>
       <p class="help-text" style="margin-top:8px;">Hành động này không thể hoàn tác. File video MP4 đã xuất vẫn được giữ nguyên.</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
         <button class="btn btn-secondary" type="button" id="cancelBulkProjBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmBulkProjBtn">Xác nhận xóa tất cả</button>
       </div>`
    );
    $("cancelBulkProjBtn").addEventListener("click", closeModal);
    $("confirmBulkProjBtn").addEventListener("click", async () => {
      const scope = $("bulkProjScope") ? $("bulkProjScope").value : "all";
      try {
        const res = await apiFetch(`/api/projects/bulk?scope=${encodeURIComponent(scope)}`, {
          method: "DELETE",
        });
        state.activeStoryboard = null;
        if ($("storyPlanResult")) $("storyPlanResult").hidden = true;
        closeModal();
        toast(`Đã xóa ${res.total_deleted} dự án thành công.`, "success");
        await refreshAll();
      } catch (err) {
        toast(`Xóa tất cả dự án thất bại: ${err.message}`, "error");
      }
    });
  }

  function confirmBulkDeleteRenders() {
    openModal(
      "Dọn hàng đợi Render (Xóa tất cả)",
      `<p>Xóa hàng loạt các bản ghi render (các job đang chạy <code>running</code> sẽ luôn được bảo vệ an toàn).</p>
       <div class="field" style="margin-top:10px;">
         <label for="bulkRenderScope">Phạm vi dọn dẹp</label>
         <select id="bulkRenderScope">
           <option value="finished">Tất cả job đã kết thúc (Completed + Failed + Cancelled)</option>
           <option value="failed">Chỉ job lỗi / đã hủy (Failed + Cancelled)</option>
           <option value="all">Tất cả job không đang chạy (bao gồm Queued)</option>
         </select>
       </div>
       <label style="display:flex; align-items:center; gap:8px; margin-top:10px; font-size:13px; cursor:pointer;">
         <input id="bulkRenderDelFiles" type="checkbox">
         <span>Đồng thời xóa các file MP4 &amp; thumbnail trên đĩa của các job bị xóa</span>
       </label>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
         <button class="btn btn-secondary" type="button" id="cancelBulkRenBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmBulkRenBtn">Xác nhận dọn hàng đợi</button>
       </div>`
    );
    $("cancelBulkRenBtn").addEventListener("click", closeModal);
    $("confirmBulkRenBtn").addEventListener("click", async () => {
      const scope = $("bulkRenderScope") ? $("bulkRenderScope").value : "finished";
      const delFiles = Boolean($("bulkRenderDelFiles") && $("bulkRenderDelFiles").checked);
      try {
        const res = await apiFetch(
          `/api/renders/bulk?scope=${encodeURIComponent(scope)}&delete_files=${delFiles ? "true" : "false"}`,
          { method: "DELETE" }
        );
        closeModal();
        toast(
          `Đã dọn ${res.deleted_count} bản ghi render${res.files_deleted ? ` và ${res.files_deleted} file media` : ""}.`,
          "success"
        );
        await refreshAll();
      } catch (err) {
        toast(`Dọn hàng đợi thất bại: ${err.message}`, "error");
      }
    });
  }

  function confirmBulkDeleteBackgrounds() {
    openModal(
      "Xóa tất cả ảnh bối cảnh",
      `<p>Bạn có chắc chắn muốn xóa toàn bộ ảnh bối cảnh đã tải lên trong thư viện không?</p>
       <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
         <button class="btn btn-secondary" type="button" id="cancelBulkBgBtn">Hủy</button>
         <button class="btn btn-danger" type="button" id="confirmBulkBgBtn">Xác nhận xóa tất cả</button>
       </div>`
    );
    $("cancelBulkBgBtn").addEventListener("click", closeModal);
    $("confirmBulkBgBtn").addEventListener("click", async () => {
      try {
        const res = await apiFetch("/api/backgrounds", { method: "DELETE" });
        closeModal();
        toast(`Đã xóa ${res.deleted_count} ảnh bối cảnh.`, "success");
        await refreshAll();
      } catch (err) {
        toast(`Xóa bối cảnh thất bại: ${err.message}`, "error");
      }
    });
  }

  async function handleTopupCredits(amount) {
    try {
      await apiFetch("/api/billing/topup", {
        method: "POST",
        body: JSON.stringify({ amount, note: `Nạp nhanh +${amount} credit từ KaaS Settings` }),
      });
      toast(`Đã nạp +${amount} credit vào ví!`, "success");
      await refreshAll();
    } catch (err) {
      toast(`Nạp credit thất bại: ${err.message}`, "error");
    }
  }

  async function handleSaveBillingConfig() {
    try {
      await apiFetch("/api/billing/config", {
        method: "PUT",
        body: JSON.stringify({
          mode: $("billingModeSelect") ? $("billingModeSelect").value : "byok_free",
          rates: {
            keyframe_motion_per_scene: Number($("rateKeyframeInput") ? $("rateKeyframeInput").value : 2),
            omni_video_per_scene: Number($("rateOmniInput") ? $("rateOmniInput").value : 5),
            tts_per_30s: Number($("rateTtsInput") ? $("rateTtsInput").value : 1),
          },
        }),
      });
      toast("Đã lưu cấu hình Credit & chế độ kinh doanh!", "success");
      await refreshAll();
    } catch (err) {
      toast(`Lưu cấu hình Credit thất bại: ${err.message}`, "error");
    }
  }

  async function handleTestProvider(providerId) {
    try {
      const res = await apiFetch(`/api/providers/${encodeURIComponent(providerId)}/test`, {
        method: "POST",
      });
      if (res.capabilities) {
        state.providerCapChecks[providerId] = res.capabilities;
      }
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
    if ($("storyVisualStyle") && prof.recommended_video_style) {
      const styleMap = {
        stickman_explainer: "minimalist_stickman",
        stickman_storytelling: "minimalist_stickman",
        "2d_cartoon": "2d_cartoon",
        custom: "custom",
      };
      const mapped = styleMap[prof.recommended_video_style];
      if (mapped) $("storyVisualStyle").value = mapped;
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

  // -------------------- Essential Video Edit (Rough-Cut Tab) --------------------

  function fmtMs(ms) {
    const safe = Math.max(0, Math.round(Number(ms) || 0));
    const totalSec = safe / 1000;
    const mins = Math.floor(totalSec / 60);
    const secs = (totalSec % 60).toFixed(1).padStart(4, "0");
    return `${String(mins).padStart(2, "0")}:${secs}`;
  }

  function cloneEditProject(proj) {
    return JSON.parse(JSON.stringify(proj));
  }

  function pushEditUndoSnapshot() {
    if (!state.activeEdit) return;
    state.editUndoStack.push(cloneEditProject(state.activeEdit));
    if (state.editUndoStack.length > 40) state.editUndoStack.shift();
    state.editRedoStack = [];
    updateEditUndoRedoButtons();
  }

  function updateEditUndoRedoButtons() {
    if ($("editUndoBtn")) $("editUndoBtn").disabled = state.editUndoStack.length === 0;
    if ($("editRedoBtn")) $("editRedoBtn").disabled = state.editRedoStack.length === 0;
  }

  function undoEdit() {
    if (!state.editUndoStack.length || !state.activeEdit) return;
    state.editRedoStack.push(cloneEditProject(state.activeEdit));
    state.activeEdit = state.editUndoStack.pop();
    renderEditWorkspace();
    toast("Đã hoàn tác (Undo).", "info");
  }

  function redoEdit() {
    if (!state.editRedoStack.length || !state.activeEdit) return;
    state.editUndoStack.push(cloneEditProject(state.activeEdit));
    state.activeEdit = state.editRedoStack.pop();
    renderEditWorkspace();
    toast("Đã làm lại (Redo).", "info");
  }

  function getSelectedSegment() {
    const proj = state.activeEdit;
    if (!proj || !proj.segments || !proj.segments.length) return null;
    const found = proj.segments.find((s) => s.id === state.selectedSegId);
    if (found) return found;
    state.selectedSegId = proj.segments[0].id;
    return proj.segments[0];
  }

  function renderEditTab() {
    const badge = $("navBadgeEdits");
    if (badge) {
      badge.textContent = String(state.edits.length);
      badge.hidden = state.edits.length === 0;
    }

    const sel = $("editProjectSelect");
    if (sel) {
      const curId = state.activeEdit ? state.activeEdit.id : "";
      if (!state.edits.length) {
        sel.innerHTML = `<option value="">— Chưa có dự án —</option>`;
      } else {
        sel.innerHTML = state.edits
          .map(
            (e) =>
              `<option value="${esc(e.id)}" ${e.id === curId ? "selected" : ""}>${esc(e.title)} (${esc(e.status)})</option>`
          )
          .join("");
      }
      if (!state.activeEdit && state.edits.length) {
        selectEditProject(state.edits[0].id);
      }
    }

    const renderSel = $("editFromRenderSelect");
    if (renderSel) {
      const completed = (state.renders || []).filter((r) => r.status === "completed");
      renderSel.innerHTML =
        `<option value="">Từ video đã render...</option>` +
        completed
          .map(
            (r) =>
              `<option value="${esc(r.id)}">${esc(r.title || r.id)} (${esc(r.render_mode || "video")})</option>`
          )
          .join("");
    }

    const tplSel = $("editTemplateSelect");
    if (tplSel) {
      tplSel.innerHTML =
        `<option value="">Bản mẫu Template (${state.editTemplates.length})...</option>` +
        (state.editTemplates || [])
          .map(
            (t) =>
              `<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.framing?.aspect_ratio || "9:16")}${t.framing?.blur_background ? " · Blur" : ""})</option>`
          )
          .join("");
    }

    const refSel = $("editRefStyleSelect");
    if (refSel) {
      refSel.innerHTML =
        `<option value="">Áp từ Tham chiếu (${(state.styleProfiles || []).length})...</option>` +
        (state.styleProfiles || [])
          .map((sp) => `<option value="${esc(sp.id)}">${esc(sp.name)}</option>`)
          .join("");
    }

    renderEditWorkspace();
  }

  async function selectEditProject(editId) {
    if (!editId) {
      state.activeEdit = null;
      state.selectedSegId = null;
      state.editUndoStack = [];
      state.editRedoStack = [];
      renderEditWorkspace();
      return;
    }
    try {
      const proj = await apiFetch(`/api/edits/${encodeURIComponent(editId)}`);
      state.activeEdit = proj;
      state.selectedSegId = proj.segments && proj.segments[0] ? proj.segments[0].id : null;
      state.editUndoStack = [];
      state.editRedoStack = [];
      state.editPlayerMode = "source";
      renderEditWorkspace();
      loadEditVideoSource();
    } catch (err) {
      toast(`Không tải được dự án chỉnh sửa: ${err.message}`, "error");
    }
  }

  function loadEditVideoSource() {
    const video = $("editVideoPlayer");
    const proj = state.activeEdit;
    if (!video || !proj) return;

    if (state.editPlayerMode === "preview" && proj.last_preview_job_id) {
      const url = `/api/renders/${encodeURIComponent(proj.last_preview_job_id)}/download?t=${Date.now()}`;
      if (video.dataset.loadedSrc !== url) {
        video.dataset.loadedSrc = url;
        video.src = url;
        video.playbackRate = 1.0;
        video.volume = 1.0;
      }
      return;
    }

    const seg = getSelectedSegment();
    if (!seg) return;
    const url = `/api/edits/${encodeURIComponent(proj.id)}/source?segment_id=${encodeURIComponent(seg.id)}`;
    if (video.dataset.loadedSrc !== url) {
      video.dataset.loadedSrc = url;
      video.src = url;
      video.onloadedmetadata = () => {
        try {
          video.currentTime = (seg.start_ms || 0) / 1000;
        } catch (_) {
          // Ignore seek errors before ready.
        }
      };
    }
    video.playbackRate = Math.min(2.0, Math.max(0.5, Number(seg.speed || 1.0)));
    const effVol = Math.min(
      1.0,
      Math.max(0.0, Number(seg.volume ?? 1.0) * Number(proj.audio?.clip_volume ?? 1.0))
    );
    video.volume = effVol;
  }

  function renderEditWorkspace() {
    const proj = state.activeEdit;
    const emptyEl = $("editEmptyState");
    const wsEl = $("editWorkspace");
    const hasProj = Boolean(proj);
    if (emptyEl) emptyEl.hidden = hasProj;
    if (wsEl) wsEl.hidden = !hasProj;

    if ($("editSaveBtn")) $("editSaveBtn").disabled = !hasProj;
    if ($("editApplyTemplateBtn")) $("editApplyTemplateBtn").disabled = !hasProj;
    if ($("editSaveTemplateBtn")) $("editSaveTemplateBtn").disabled = !hasProj;
    if ($("editApplyRefStyleBtn")) $("editApplyRefStyleBtn").disabled = !hasProj;
    if ($("editRenderPreviewBtn")) $("editRenderPreviewBtn").disabled = !hasProj;
    if ($("editRenderFinalBtn")) $("editRenderFinalBtn").disabled = !hasProj;
    updateEditUndoRedoButtons();

    if (!proj) {
      if ($("editTitleInput")) $("editTitleInput").value = "";
      if ($("editStatusPillWrap")) $("editStatusPillWrap").innerHTML = "";
      return;
    }

    if ($("editTitleInput") && document.activeElement !== $("editTitleInput")) {
      $("editTitleInput").value = proj.title || "";
    }
    if ($("editStatusPillWrap")) {
      const normStatus = (proj.status || "draft").toLowerCase();
      $("editStatusPillWrap").innerHTML = statusPill(normStatus);
    }
    if ($("editPlayPreviewBtn")) {
      $("editPlayPreviewBtn").disabled = !proj.last_preview_job_id;
      $("editPlayPreviewBtn").className =
        state.editPlayerMode === "preview" ? "btn btn-sm btn-primary" : "btn btn-sm btn-secondary";
    }
    if ($("editPlaySourceBtn")) {
      $("editPlaySourceBtn").className =
        state.editPlayerMode === "source" ? "btn btn-sm btn-primary" : "btn btn-sm btn-secondary";
    }

    // Inspector: Hook & Captions
    if ($("editHookTitleInput") && document.activeElement !== $("editHookTitleInput")) {
      $("editHookTitleInput").value = proj.hook_title || "";
    }
    renderEditCaptions();

    // Inspector: Audio & Frame
    const audio = proj.audio || { clip_volume: 1, bgm_volume: 0.15, voice_volume: 1 };
    if ($("editClipVolRange")) $("editClipVolRange").value = String(audio.clip_volume ?? 1);
    if ($("editClipVolVal")) $("editClipVolVal").textContent = `${Number(audio.clip_volume ?? 1).toFixed(2)}x`;
    if ($("editBgmPathInput") && document.activeElement !== $("editBgmPathInput")) {
      $("editBgmPathInput").value = audio.bgm_path || "";
    }
    if ($("editBgmVolRange")) $("editBgmVolRange").value = String(audio.bgm_volume ?? 0.15);
    if ($("editBgmVolVal")) $("editBgmVolVal").textContent = `${Number(audio.bgm_volume ?? 0.15).toFixed(2)}x`;
    if ($("editVoicePathInput") && document.activeElement !== $("editVoicePathInput")) {
      $("editVoicePathInput").value = audio.voice_path || "";
    }
    if ($("editVoiceVolRange")) $("editVoiceVolRange").value = String(audio.voice_volume ?? 1);
    if ($("editVoiceVolVal")) $("editVoiceVolVal").textContent = `${Number(audio.voice_volume ?? 1).toFixed(2)}x`;

    const framing = proj.framing || {
      aspect_ratio: "9:16",
      fit_mode: "fit",
      blur_background: false,
      logo_path: null,
      logo_position: "top-right",
      logo_scale: 0.14,
      logo_opacity: 0.85,
    };
    if ($("editAspectSelect")) $("editAspectSelect").value = framing.aspect_ratio || "9:16";
    if ($("editFitModeSelect")) $("editFitModeSelect").value = framing.fit_mode || "fit";
    if ($("editBlurBgCheck")) $("editBlurBgCheck").checked = Boolean(framing.blur_background);
    if ($("editLogoPathInput") && document.activeElement !== $("editLogoPathInput")) {
      $("editLogoPathInput").value = framing.logo_path || "";
    }
    if ($("editLogoPosSelect")) $("editLogoPosSelect").value = framing.logo_position || "top-right";
    if ($("editLogoOpacityRange")) $("editLogoOpacityRange").value = String(framing.logo_opacity ?? 0.85);
    if ($("editLogoOpacityVal")) {
      $("editLogoOpacityVal").textContent = `${Math.round(Number(framing.logo_opacity ?? 0.85) * 100)}%`;
    }

    renderEditTimeline();
  }

  function renderEditCaptions() {
    const list = $("editCaptionsList");
    const proj = state.activeEdit;
    if (!list || !proj) return;
    const caps = proj.captions || [];
    if (!caps.length) {
      list.innerHTML = `<div style="color:var(--text-muted); font-size:13px;">Chưa có dòng phụ đề nào. Bấm "+ Thêm phụ đề" để chèn.</div>`;
      return;
    }
    list.innerHTML = caps
      .map(
        (c, idx) => `
      <div class="edit-caption-row" data-cap-idx="${idx}">
        <input type="number" min="0" step="100" value="${c.start_ms}" data-cap-field="start_ms" title="Bắt đầu (ms)">
        <input type="number" min="100" step="100" value="${c.end_ms}" data-cap-field="end_ms" title="Kết thúc (ms)">
        <input type="text" value="${esc(c.text)}" data-cap-field="text" placeholder="Nội dung phụ đề tiếng Việt...">
        <button type="button" class="btn btn-danger btn-sm" data-cap-del="${idx}" title="Xóa dòng phụ đề">✕</button>
      </div>`
      )
      .join("");
  }

  function renderEditTimeline() {
    const strip = $("editTimelineStrip");
    const ctrl = $("editSegmentControls");
    const summary = $("editTimelineSummary");
    const proj = state.activeEdit;
    if (!strip || !proj) return;

    const segs = [...(proj.segments || [])].sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
    proj.segments = segs;
    const kept = segs.filter((s) => s.keep);
    const totalMs = kept.reduce(
      (acc, s) => acc + Math.max(1, Math.round((s.end_ms - s.start_ms) / (s.speed || 1))),
      0
    );
    if (summary) {
      summary.textContent = `${kept.length}/${segs.length} đoạn đang giữ · Tổng thời lượng dự kiến ${fmtMs(totalMs)}`;
    }

    const activeSeg = getSelectedSegment();
    strip.innerHTML = segs
      .map((s, idx) => {
        const effMs = Math.max(1, Math.round((s.end_ms - s.start_ms) / (s.speed || 1)));
        const isAct = activeSeg && s.id === activeSeg.id;
        return `
        <div class="edit-seg-card ${isAct ? "active" : ""} ${s.keep ? "" : "deleted"}" data-seg-select="${esc(s.id)}">
          <div class="edit-seg-title">
            <span>#${idx + 1} ${esc(s.label || "Đoạn")}</span>
            <span class="pill ${s.keep ? "pill-success" : "pill-danger"}">${s.keep ? "Giữ" : "Đã xóa"}</span>
          </div>
          <div class="edit-seg-meta">${fmtMs(s.start_ms)} → ${fmtMs(s.end_ms)} (${fmtMs(effMs)})</div>
          <div class="edit-seg-meta">Tốc độ ${Number(s.speed).toFixed(2)}x · Âm ${Number(s.volume).toFixed(2)}x</div>
        </div>`;
      })
      .join("");

    if (!ctrl || !activeSeg) {
      if (ctrl) ctrl.hidden = true;
      return;
    }
    const idx = segs.findIndex((s) => s.id === activeSeg.id);
    const maxBound = Math.max(activeSeg.end_ms + 5000, 60000);
    ctrl.hidden = false;
    ctrl.innerHTML = `
      <div class="edit-seg-btn-row">
        <button type="button" class="btn btn-secondary btn-sm" id="editSegMoveUpBtn" ${idx <= 0 ? "disabled" : ""}>← Lên trước</button>
        <button type="button" class="btn btn-secondary btn-sm" id="editSegMoveDownBtn" ${idx >= segs.length - 1 ? "disabled" : ""}>Xuống sau →</button>
        <button type="button" class="btn ${activeSeg.keep ? "btn-danger" : "btn-primary"} btn-sm" id="editSegToggleKeepBtn">
          ${activeSeg.keep ? "Xóa mềm đoạn này" : "Khôi phục đoạn này"}
        </button>
      </div>
      <div class="field">
        <label>Bắt đầu: <strong>${fmtMs(activeSeg.start_ms)}</strong> (${activeSeg.start_ms} ms)</label>
        <input id="editSegStartInput" type="number" min="0" step="100" value="${activeSeg.start_ms}">
        <input id="editSegStartSlider" type="range" min="0" max="${Math.max(100, activeSeg.end_ms - 100)}" step="100" value="${activeSeg.start_ms}">
      </div>
      <div class="field">
        <label>Kết thúc: <strong>${fmtMs(activeSeg.end_ms)}</strong> (${activeSeg.end_ms} ms)</label>
        <input id="editSegEndInput" type="number" min="${activeSeg.start_ms + 100}" step="100" value="${activeSeg.end_ms}">
        <input id="editSegEndSlider" type="range" min="${activeSeg.start_ms + 100}" max="${maxBound}" step="100" value="${activeSeg.end_ms}">
      </div>
      <div class="field">
        <label>Tốc độ (Speed): <strong>${Number(activeSeg.speed).toFixed(2)}x</strong></label>
        <input id="editSegSpeedRange" type="range" min="0.5" max="2" step="0.05" value="${activeSeg.speed}">
      </div>
      <div class="field">
        <label>Âm lượng đoạn (Volume): <strong>${Number(activeSeg.volume).toFixed(2)}x</strong></label>
        <input id="editSegVolRange" type="range" min="0" max="2" step="0.05" value="${activeSeg.volume}">
      </div>
    `;

    $("editSegMoveUpBtn").addEventListener("click", () => moveActiveSegment(-1));
    $("editSegMoveDownBtn").addEventListener("click", () => moveActiveSegment(1));
    $("editSegToggleKeepBtn").addEventListener("click", () => {
      pushEditUndoSnapshot();
      activeSeg.keep = !activeSeg.keep;
      renderEditTimeline();
    });

    const updateStart = (val) => {
      const next = Math.max(0, Math.min(activeSeg.end_ms - 100, Math.round(Number(val) || 0)));
      pushEditUndoSnapshot();
      activeSeg.start_ms = next;
      renderEditTimeline();
    };
    const updateEnd = (val) => {
      const next = Math.max(activeSeg.start_ms + 100, Math.round(Number(val) || activeSeg.start_ms + 100));
      pushEditUndoSnapshot();
      activeSeg.end_ms = next;
      renderEditTimeline();
    };
    $("editSegStartInput").addEventListener("change", (e) => updateStart(e.target.value));
    $("editSegStartSlider").addEventListener("change", (e) => updateStart(e.target.value));
    $("editSegEndInput").addEventListener("change", (e) => updateEnd(e.target.value));
    $("editSegEndSlider").addEventListener("change", (e) => updateEnd(e.target.value));
    $("editSegSpeedRange").addEventListener("change", (e) => {
      pushEditUndoSnapshot();
      activeSeg.speed = Number(e.target.value);
      loadEditVideoSource();
      renderEditTimeline();
    });
    $("editSegVolRange").addEventListener("change", (e) => {
      pushEditUndoSnapshot();
      activeSeg.volume = Number(e.target.value);
      loadEditVideoSource();
      renderEditTimeline();
    });
  }

  function moveActiveSegment(dir) {
    const proj = state.activeEdit;
    const seg = getSelectedSegment();
    if (!proj || !seg) return;
    const idx = proj.segments.findIndex((s) => s.id === seg.id);
    const target = idx + dir;
    if (target < 0 || target >= proj.segments.length) return;
    pushEditUndoSnapshot();
    const tmp = proj.segments[idx];
    proj.segments[idx] = proj.segments[target];
    proj.segments[target] = tmp;
    proj.segments.forEach((s, i) => {
      s.order = i;
    });
    renderEditTimeline();
  }

  function splitActiveSegmentAtPlayhead() {
    const proj = state.activeEdit;
    const seg = getSelectedSegment();
    const video = $("editVideoPlayer");
    if (!proj || !seg || !video) return;
    const splitMs = Math.round((video.currentTime || 0) * 1000);
    if (!(seg.start_ms < splitMs && splitMs < seg.end_ms)) {
      toast(
        `Hãy tua video vào giữa đoạn (${fmtMs(seg.start_ms)} – ${fmtMs(seg.end_ms)}) để tách.`,
        "error"
      );
      return;
    }
    pushEditUndoSnapshot();
    const idx = proj.segments.findIndex((s) => s.id === seg.id);
    const left = { ...seg, end_ms: splitMs, label: seg.label ? `${seg.label} (1)` : "Đoạn (1)" };
    const right = {
      ...seg,
      id: `seg_${Math.random().toString(16).slice(2, 10)}`,
      start_ms: splitMs,
      label: seg.label ? `${seg.label} (2)` : "Đoạn (2)",
    };
    proj.segments.splice(idx, 1, left, right);
    proj.segments.forEach((s, i) => {
      s.order = i;
    });
    state.selectedSegId = right.id;
    renderEditTimeline();
    toast(`Đã tách đoạn tại ${fmtMs(splitMs)}!`, "success");
  }

  async function saveActiveEditProject(silent = false) {
    const proj = state.activeEdit;
    if (!proj) return null;
    const payload = {
      title: ($("editTitleInput")?.value || proj.title || "Dự án chỉnh sửa").trim(),
      segments: proj.segments,
      hook_title: proj.hook_title || "",
      captions: proj.captions || [],
      audio: proj.audio || { clip_volume: 1, bgm_volume: 0.15, voice_volume: 1 },
      framing: proj.framing || { aspect_ratio: "9:16", fit_mode: "fit" },
    };
    const saved = await apiFetch(`/api/edits/${encodeURIComponent(proj.id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    state.activeEdit = saved;
    const listIdx = state.edits.findIndex((e) => e.id === saved.id);
    if (listIdx >= 0) state.edits[listIdx] = saved;
    renderEditWorkspace();
    if (!silent) toast("Đã lưu dự án chỉnh sửa!", "success");
    return saved;
  }

  async function triggerEditRender(mode) {
    if (!state.activeEdit) return;
    try {
      await saveActiveEditProject(true);
      const res = await apiFetch(`/api/edits/${encodeURIComponent(state.activeEdit.id)}/render`, {
        method: "POST",
        body: JSON.stringify({ mode }),
      });
      state.editRenderJobId = res.job_id || res.id;
      toast(
        mode === "preview"
          ? "Đã đưa bản Preview (540p) vào hàng đợi render..."
          : "Đã đưa bản Export Final (1080p) vào hàng đợi render...",
        "info"
      );
      pollEditRenderStatus(state.editRenderJobId, mode);
    } catch (err) {
      toast(`Không thể render: ${err.message}`, "error");
    }
  }

  function pollEditRenderStatus(jobId, mode) {
    if (state.editPollTimer) window.clearInterval(state.editPollTimer);
    const box = $("editRenderStatusBox");
    if (box) {
      box.hidden = false;
      box.innerHTML = `<span>Đang render ${mode === "preview" ? "Preview 540p" : "Final 1080p"} (job <code>${esc(jobId)}</code>)...</span>`;
    }
    const tick = async () => {
      try {
        const job = await apiFetch(`/api/renders/${encodeURIComponent(jobId)}`);
        if (box) {
          box.hidden = false;
          if (job.status === "completed") {
            const dl = job.download_url || `/api/renders/${encodeURIComponent(jobId)}/download`;
            box.innerHTML = `
              <span><strong>Hoàn tất!</strong> (${esc(job.render_mode || mode)}) — ${
                mode === "final" ? "Đã chuyển sang <strong>READY_FOR_REVIEW</strong>." : "Sẵn sàng xem trước."
              }</span>
              <span style="display:flex; gap:8px;">
                <a class="btn btn-secondary btn-sm" href="${esc(dl)}?download=true">Tải MP4</a>
              </span>`;
            window.clearInterval(state.editPollTimer);
            state.editPollTimer = null;
            if (state.activeEdit) {
              const refreshed = await apiFetch(
                `/api/edits/${encodeURIComponent(state.activeEdit.id)}`
              );
              state.activeEdit = refreshed;
              if (mode === "preview") {
                state.editPlayerMode = "preview";
                loadEditVideoSource();
              }
              renderEditWorkspace();
            }
            await refreshAll();
          } else if (job.status === "failed" || job.status === "cancelled") {
            box.innerHTML = `<span style="color:var(--danger);">Render thất bại: ${esc(job.error || job.status)}</span>`;
            window.clearInterval(state.editPollTimer);
            state.editPollTimer = null;
          } else {
            box.innerHTML = `<span>Đang xử lý: <strong>${esc(job.stage || job.status)}</strong> (${job.progress || 0}%)...</span>`;
          }
        }
      } catch (_) {
        // Ignore transient poll error.
      }
    };
    tick();
    state.editPollTimer = window.setInterval(tick, 1500);
  }

  function bindEditEvents() {
    $("editProjectSelect")?.addEventListener("change", (e) => selectEditProject(e.target.value));
    $("editTitleInput")?.addEventListener("input", (e) => {
      if (state.activeEdit) state.activeEdit.title = e.target.value;
    });

    const triggerUpload = () => $("editUploadInput")?.click();
    $("editUploadBtn")?.addEventListener("click", triggerUpload);
    $("editEmptyUploadBtn")?.addEventListener("click", triggerUpload);
    $("editUploadInput")?.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      fd.append("title", `Edit · ${file.name.replace(/\.[^.]+$/, "")}`);
      try {
        toast("Đang tải video lên workspace...", "info");
        const resp = await fetch("/api/edits/upload", { method: "POST", body: fd });
        if (!resp.ok) {
          const err = await resp.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${resp.status}`);
        }
        const created = await resp.json();
        state.edits.unshift(created);
        await selectEditProject(created.id);
        renderEditTab();
        toast("Đã tạo dự án chỉnh sửa từ video tải lên!", "success");
      } catch (err) {
        toast(`Tải video thất bại: ${err.message}`, "error");
      } finally {
        e.target.value = "";
      }
    });

    $("editCreateFromRenderBtn")?.addEventListener("click", async () => {
      const jobId = $("editFromRenderSelect")?.value;
      if (!jobId) {
        toast("Hãy chọn một video đã render trước.", "error");
        return;
      }
      try {
        const created = await apiFetch("/api/edits", {
          method: "POST",
          body: JSON.stringify({ source_render_job_id: jobId }),
        });
        state.edits.unshift(created);
        await selectEditProject(created.id);
        renderEditTab();
        toast("Đã mở video vào trình chỉnh sửa!", "success");
      } catch (err) {
        toast(`Không tạo được dự án: ${err.message}`, "error");
      }
    });

    $("editUndoBtn")?.addEventListener("click", undoEdit);
    $("editRedoBtn")?.addEventListener("click", redoEdit);
    $("editSaveBtn")?.addEventListener("click", async () => {
      try {
        await saveActiveEditProject(false);
      } catch (err) {
        toast(`Lưu thất bại: ${err.message}`, "error");
      }
    });
    $("editRenderPreviewBtn")?.addEventListener("click", () => triggerEditRender("preview"));
    $("editRenderFinalBtn")?.addEventListener("click", () => triggerEditRender("final"));

    $("editPlaySourceBtn")?.addEventListener("click", () => {
      state.editPlayerMode = "source";
      renderEditWorkspace();
      loadEditVideoSource();
    });
    $("editPlayPreviewBtn")?.addEventListener("click", () => {
      state.editPlayerMode = "preview";
      renderEditWorkspace();
      loadEditVideoSource();
    });

    const video = $("editVideoPlayer");
    if (video) {
      video.addEventListener("timeupdate", () => {
        const curMs = Math.round((video.currentTime || 0) * 1000);
        const durMs = Math.round((video.duration || 0) * 1000);
        if ($("editTimeReadout")) {
          $("editTimeReadout").textContent = `${fmtMs(curMs)} / ${fmtMs(durMs)}`;
        }
        if (state.editPlayerMode === "source" && state.activeEdit) {
          const seg = getSelectedSegment();
          if (seg && curMs >= seg.end_ms && !video.paused) {
            video.pause();
          }
        }
      });
    }

    $("editSetInBtn")?.addEventListener("click", () => {
      const seg = getSelectedSegment();
      if (!seg || !video) return;
      const ms = Math.round((video.currentTime || 0) * 1000);
      if (ms >= seg.end_ms - 100) {
        toast("Điểm đầu phải nhỏ hơn điểm cuối.", "error");
        return;
      }
      pushEditUndoSnapshot();
      seg.start_ms = Math.max(0, ms);
      renderEditTimeline();
    });

    $("editSetOutBtn")?.addEventListener("click", () => {
      const seg = getSelectedSegment();
      if (!seg || !video) return;
      const ms = Math.round((video.currentTime || 0) * 1000);
      if (ms <= seg.start_ms + 100) {
        toast("Điểm cuối phải lớn hơn điểm đầu.", "error");
        return;
      }
      pushEditUndoSnapshot();
      seg.end_ms = ms;
      renderEditTimeline();
    });

    $("editSplitPlayheadBtn")?.addEventListener("click", splitActiveSegmentAtPlayhead);

    qsa("[data-edit-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.editTab;
        qsa("[data-edit-tab]").forEach((b) => b.classList.toggle("active", b === btn));
        if ($("editPaneCaptions")) $("editPaneCaptions").hidden = tab !== "captions";
        if ($("editPaneAudio")) $("editPaneAudio").hidden = tab !== "audio";
      });
    });

    $("editHookTitleInput")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.hook_title = e.target.value;
    });

    $("editAddCaptionBtn")?.addEventListener("click", () => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      const curMs = Math.round(((video && video.currentTime) || 0) * 1000);
      state.activeEdit.captions = state.activeEdit.captions || [];
      state.activeEdit.captions.push({
        id: `cap_${Math.random().toString(16).slice(2, 10)}`,
        start_ms: curMs,
        end_ms: curMs + 2000,
        text: "Nội dung phụ đề...",
      });
      renderEditCaptions();
    });

    $("editCaptionsList")?.addEventListener("change", (e) => {
      const row = e.target.closest("[data-cap-idx]");
      if (!row || !state.activeEdit) return;
      const idx = Number(row.dataset.capIdx);
      const field = e.target.dataset.capField;
      if (!field || !state.activeEdit.captions[idx]) return;
      pushEditUndoSnapshot();
      if (field === "start_ms" || field === "end_ms") {
        state.activeEdit.captions[idx][field] = Math.max(0, Math.round(Number(e.target.value) || 0));
      } else {
        state.activeEdit.captions[idx][field] = e.target.value;
      }
    });

    $("editCaptionsList")?.addEventListener("click", (e) => {
      const del = e.target.closest("[data-cap-del]");
      if (!del || !state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.captions.splice(Number(del.dataset.capDel), 1);
      renderEditCaptions();
    });

    $("editClipVolRange")?.addEventListener("input", (e) => {
      if (!state.activeEdit) return;
      state.activeEdit.audio.clip_volume = Number(e.target.value);
      if ($("editClipVolVal")) $("editClipVolVal").textContent = `${Number(e.target.value).toFixed(2)}x`;
      loadEditVideoSource();
    });
    $("editBgmVolRange")?.addEventListener("input", (e) => {
      if (!state.activeEdit) return;
      state.activeEdit.audio.bgm_volume = Number(e.target.value);
      if ($("editBgmVolVal")) $("editBgmVolVal").textContent = `${Number(e.target.value).toFixed(2)}x`;
    });
    $("editVoiceVolRange")?.addEventListener("input", (e) => {
      if (!state.activeEdit) return;
      state.activeEdit.audio.voice_volume = Number(e.target.value);
      if ($("editVoiceVolVal")) $("editVoiceVolVal").textContent = `${Number(e.target.value).toFixed(2)}x`;
    });
    $("editBgmPathInput")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.audio.bgm_path = e.target.value.trim() || null;
    });
    $("editVoicePathInput")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.audio.voice_path = e.target.value.trim() || null;
    });
    $("editAspectSelect")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.framing.aspect_ratio = e.target.value;
    });
    $("editFitModeSelect")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.framing.fit_mode = e.target.value;
    });
    $("editBlurBgCheck")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.framing.blur_background = Boolean(e.target.checked);
    });
    $("editLogoPathInput")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.framing.logo_path = e.target.value.trim() || null;
    });
    $("editLogoPosSelect")?.addEventListener("change", (e) => {
      if (!state.activeEdit) return;
      pushEditUndoSnapshot();
      state.activeEdit.framing.logo_position = e.target.value;
    });
    $("editLogoOpacityRange")?.addEventListener("input", (e) => {
      if (!state.activeEdit) return;
      state.activeEdit.framing.logo_opacity = Number(e.target.value);
      if ($("editLogoOpacityVal")) {
        $("editLogoOpacityVal").textContent = `${Math.round(Number(e.target.value) * 100)}%`;
      }
    });

    $("editSaveTemplateBtn")?.addEventListener("click", () => {
      const proj = state.activeEdit;
      if (!proj) return;
      openModal(
        "Lưu Bản mẫu Render Template",
        `<form id="saveEditTplForm" class="form-grid">
          <div class="field field-full">
            <label for="saveEditTplName">Tên bản mẫu *</label>
            <input id="saveEditTplName" type="text" required value="${esc(`${proj.title} Template`)}">
          </div>
          <div class="field field-full" style="flex-direction:row; justify-content:flex-end; gap:8px;">
            <button class="btn btn-secondary" type="button" id="cancelSaveTplBtn">Hủy</button>
            <button class="btn btn-primary" type="submit">Lưu Template</button>
          </div>
        </form>`
      );
      $("cancelSaveTplBtn")?.addEventListener("click", closeModal);
      $("saveEditTplForm")?.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const name = ($("saveEditTplName")?.value || "").trim();
        if (!name) return;
        try {
          await apiFetch("/api/edit-templates", {
            method: "POST",
            body: JSON.stringify({
              name,
              framing: proj.framing,
              audio: proj.audio,
              hook_title_default: proj.hook_title || "",
            }),
          });
          closeModal();
          toast(`Đã lưu bản mẫu '${name}'!`, "success");
          await refreshAll();
        } catch (err) {
          toast(`Lưu Template thất bại: ${err.message}`, "error");
        }
      });
    });

    $("editApplyTemplateBtn")?.addEventListener("click", () => {
      const proj = state.activeEdit;
      const tplId = $("editTemplateSelect")?.value;
      const tpl = (state.editTemplates || []).find((t) => t.id === tplId);
      if (!proj || !tpl) {
        toast("Hãy chọn một Bản mẫu Template trước.", "error");
        return;
      }
      pushEditUndoSnapshot();
      proj.framing = cloneEditProject(tpl.framing);
      proj.audio = cloneEditProject(tpl.audio);
      if (!proj.hook_title && tpl.hook_title_default) {
        proj.hook_title = tpl.hook_title_default;
      }
      renderEditWorkspace();
      toast(`Đã áp dụng Template '${tpl.name}'!`, "success");
    });

    $("editApplyRefStyleBtn")?.addEventListener("click", () => {
      const proj = state.activeEdit;
      const spId = $("editRefStyleSelect")?.value;
      const sp = (state.styleProfiles || []).find((p) => p.id === spId);
      if (!proj || !sp) {
        toast("Hãy chọn một Style Profile tham chiếu trước.", "error");
        return;
      }
      const rt = sp.render_template || {};
      pushEditUndoSnapshot();
      if (rt.aspect_ratio) proj.framing.aspect_ratio = rt.aspect_ratio;
      if (rt.fit_mode) proj.framing.fit_mode = rt.fit_mode;
      if (typeof rt.blur_background === "boolean") {
        proj.framing.blur_background = rt.blur_background;
      }
      if (typeof rt.bgm_volume === "number") proj.audio.bgm_volume = rt.bgm_volume;
      if (!proj.hook_title && rt.hook_title_suggestion) {
        proj.hook_title = rt.hook_title_suggestion;
      }
      renderEditWorkspace();
      toast(`Đã áp cấu hình mẫu từ tham chiếu '${sp.name}'!`, "success");
    });

    $("editAutoCaptionBtn")?.addEventListener("click", () => {
      const proj = state.activeEdit;
      if (!proj) return;
      openModal(
        "AI Tạo / Dịch Phụ đề & Tiêu đề Hook",
        `<form id="autoCaptionForm" class="form-grid">
          <div class="field field-full">
            <label for="autoCaptionHint">Gợi ý chủ đề hoặc yêu cầu dịch (tùy chọn)</label>
            <input id="autoCaptionHint" type="text" placeholder="VD: Dịch sang tiếng Việt tự nhiên, nhấn mạnh ưu đãi...">
          </div>
          <div class="field field-full" style="flex-direction:row; justify-content:flex-end; gap:8px;">
            <button class="btn btn-secondary" type="button" id="cancelAutoCapBtn">Hủy</button>
            <button class="btn btn-primary" type="submit">✨ Tạo phụ đề ngay</button>
          </div>
        </form>`
      );
      $("cancelAutoCapBtn")?.addEventListener("click", closeModal);
      $("autoCaptionForm")?.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const hint = ($("autoCaptionHint")?.value || "").trim();
        closeModal();
        try {
          await saveActiveEditProject(true);
          toast("AI đang tạo/dịch phụ đề & Hook...", "info");
          const updated = await apiFetch(
            `/api/edits/${encodeURIComponent(proj.id)}/auto-captions`,
            {
              method: "POST",
              body: JSON.stringify({ topic_hint: hint, target_language: "vi" }),
            }
          );
          pushEditUndoSnapshot();
          state.activeEdit = updated;
          renderEditWorkspace();
          toast("AI đã cập nhật phụ đề & tiêu đề Hook!", "success");
        } catch (err) {
          toast(`AI tạo phụ đề thất bại: ${err.message}`, "error");
        }
      });
    });

    $("editBatchRenderBtn")?.addEventListener("click", () => {
      if (!state.edits.length) {
        toast("Chưa có dự án Edit nào để Batch Render.", "error");
        return;
      }
      const tplId = $("editTemplateSelect")?.value || null;
      openModal(
        "Xác nhận Batch Render hàng loạt",
        `<p>Đưa toàn bộ <strong>${state.edits.length} dự án Edit</strong> vào hàng đợi Export Final (1080p)${
          tplId ? " kèm áp dụng <strong>Template đang chọn</strong>" : ""
        }?</p>
         <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:16px;">
           <button class="btn btn-secondary" type="button" id="cancelBatchBtn">Hủy</button>
           <button class="btn btn-primary" type="button" id="confirmBatchBtn">Chạy Batch Render</button>
         </div>`
      );
      $("cancelBatchBtn")?.addEventListener("click", closeModal);
      $("confirmBatchBtn")?.addEventListener("click", async () => {
        closeModal();
        try {
          const res = await apiFetch("/api/edits/batch-render", {
            method: "POST",
            body: JSON.stringify({
              edit_ids: state.edits.map((e) => e.id),
              template_id: tplId,
              mode: "final",
            }),
          });
          toast(`Đã đưa ${res.count} video vào hàng đợi Batch Render!`, "success");
          await refreshAll();
        } catch (err) {
          toast(`Batch Render thất bại: ${err.message}`, "error");
        }
      });
    });

    $("editTimelineStrip")?.addEventListener("click", (e) => {
      const card = e.target.closest("[data-seg-select]");
      if (!card) return;
      state.selectedSegId = card.dataset.segSelect;
      state.editPlayerMode = "source";
      renderEditTimeline();
      loadEditVideoSource();
    });

    document.addEventListener("keydown", (e) => {
      if (state.currentView !== "edit" || !state.activeEdit) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !e.shiftKey) {
        e.preventDefault();
        undoEdit();
      } else if (
        (e.ctrlKey || e.metaKey) &&
        (e.key.toLowerCase() === "y" || (e.shiftKey && e.key.toLowerCase() === "z"))
      ) {
        e.preventDefault();
        redoEdit();
      }
    });
  }

  // -------------------- Boot --------------------

  async function boot() {
    await unregisterStaleServiceWorkers();
    initTheme();
    updateGreeting();
    bindEvents();
    bindEditEvents();
    updateStoryCharCount();
    const initialHash = window.location.hash.replace(/^#/, "") || "home";
    navigate(initialHash);
    await refreshAll();
    updateDurationEstimate();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
