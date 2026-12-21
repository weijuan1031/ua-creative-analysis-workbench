const state = {
  selectedFile: null,
  currentRecord: null,
  currentBatch: null,
  activeBatchContext: null, // { batchId, batchName, batchRef, recordIds: [], currentIdx: 0 }
  batchModalTargetId: null, // null = create new, string = append to existing batch
  showAllFrames: false,
  contentMode: "auto", // "auto" | "buying_ad" | "douyin_viral"
  activeTab: "all", // "all" | "segments" | "comments" | "frames" | "logic"
  lastFailedJobId: null,
  extReady: false,
  extensionPath: "",
  mktHostLoggedIn: false,
  zeusHostLoggedIn: false,
  assetSource: "", // "" | "zeus" | "mkt" (manual 2-choice for numeric IDs)
  batchEnabled: true,
  analysisMode: "gemini_api",
  geminiConfigured: false,
  geminiModel: "gemini-3-flash-preview",
  codexConfigured: false,
  codexModel: "",
  codexSource: "ccswitch_auto",
  ollamaConfigured: false,
  geminiWebUrl: "https://gemini.google.com/app",
  aiStudioUrl: "https://aistudio.google.com/prompts/new_chat",
  batchPerfMode: "ex_whale", // "ex_whale" | "raw"
  batchPerfSort: "default", // "default" | "spend" | "pay_amt" | "roi" | "ret1" | "pay_rate"
  batchPerfFilter: "all", // "all" | "__whale__" | <category>
  batchUserTagFilter: "all", // "all" | "__has_notes__" | <user tag>
  batchPerfBatchId: "",
  perfVideoMap: {},
  currentUser: null,
  isAdmin: false,
  hasAdmin: true,
  hasAnyUser: true,
  teams: [
    { code: "creative", label: "创意组" },
    { code: "design", label: "设计组" },
    { code: "ua_toutiao", label: "投放（头条）" },
    { code: "ua_tencent", label: "投放（腾讯）" },
    { code: "management", label: "管理/其他" },
  ],
  productOptions: ["仙侠Demo", "武侠Demo"],
  extToken: "",
  extTokenExp: 0,
  homeBatchScope: "all",
  libScope: "all",
  historyScope: "all",
  adminUsers: [],
  homeAuditOwnerId: "",
  libAuditOwnerId: "",
  histAuditOwnerId: "",
  batchCreateVis: "private",
  visModalMode: "private",
};

const CANONICAL_ASSET_CATEGORIES = [
  "爆量标杆",
  "剧情类",
  "展示类",
  "玩法类",
  "解说混剪类",
  "福利类",
  "IP/星广类",
  "热点参考",
];
const MAX_LIBRARY_BATCH_ITEMS = 50;
const LIB_ASSETS_PAGE_SIZE = 60;
const QUICK_CACHE_MAX = 60;
const DELETE_AUTH_HEADERS = { "X-Requested-With": "XMLHttpRequest" };

function inferFallbackAssetCategory(record) {
  if (!record || typeof record !== "object") return "剧情类";
  const raw = String(record.archive_category || "").trim();
  if (raw && CANONICAL_ASSET_CATEGORIES.includes(raw)) return raw;
  if (record.starred) return "爆量标杆";
  const isDouyin =
    record.analysis_type === "douyin_viral" ||
    (record.report && record.report.report_kind === "douyin_viral");
  if (isDouyin) return "热点参考";
  const rep = record.report || {};
  const hay = [
    record.title || "",
    rep.hook_type || "",
    ...(Array.isArray(rep.flow_chain) ? rep.flow_chain : []),
    ...(Array.isArray(rep.core_tags) ? rep.core_tags : []),
  ]
    .join(" ")
    .toLowerCase();
  if (/ip|星广|情怀|男主角|女主角|紫衣侠女|仙侠Demo1|端游|28年|主题曲/.test(hay)) return "IP/星广类";
  if (/福利|白嫖|抽卡|十连|礼包|兑换码|送神兽|送vip|开局送/.test(hay)) return "福利类";
  if (/解说|混剪|口播|测评|安利|盘点|真人出镜/.test(hay)) return "解说混剪类";
  if (/玩法|实机|副本|爬塔|养成|抽箱|合成|策略|布阵|回合/.test(hay)) return "玩法类";
  if (/展示|特效|大招|cg|建模|立绘|美术|技能|战斗画面/.test(hay)) return "展示类";
  return "剧情类";
}

const pendingExtRequests = new Map();
const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/* ============================================================
 * Minimal 1.5px Linear SVG Icon Set (Zero Emoji)
 * ============================================================ */
function svgIcon(name, size = 14) {
  const s = Number(size) || 14;
  const base = `width="${s}" height="${s}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"`;
  switch (name) {
    case "play":
      return `<svg ${base}><polygon points="4.5,3 12.8,8 4.5,13" fill="currentColor" stroke="none"/></svg>`;
    case "pause":
      return `<svg ${base}><rect x="4" y="3.2" width="2.8" height="9.6" rx="0.6" fill="currentColor" stroke="none"/><rect x="9.2" y="3.2" width="2.8" height="9.6" rx="0.6" fill="currentColor" stroke="none"/></svg>`;
    case "wave":
      return `<svg ${base}><path d="M2 8v0M4.5 5.5v5M7 3v10M9.5 5v6M12 3.8v8.4M14 7v2"/></svg>`;
    case "mic":
      return `<svg ${base}><rect x="5.8" y="2.2" width="4.4" height="7" rx="2.2"/><path d="M3.5 7.8a4.5 4.5 0 0 0 9 0M8 12.3v1.8M5.8 14.1h4.4"/></svg>`;
    case "mute":
      return `<svg ${base}><path d="M3 6.2h2.4L8.5 3.6v8.8L5.4 9.8H3V6.2Z"/><path d="M11 6l3 4M14 6l-3 4"/></svg>`;
    case "video":
      return `<svg ${base}><rect x="2" y="3.5" width="12" height="9" rx="1.4"/><polygon points="6.6,6 10.4,8 6.6,10" fill="currentColor" stroke="none"/></svg>`;
    case "chevronRight":
      return `<svg ${base}><path d="M6 3.5L10.5 8L6 12.5"/></svg>`;
    case "thumbUp":
      return `<svg ${base}><path d="M5.2 7.2L7.6 2.8a1.3 1.3 0 0 1 2.4.7v2.7h2.7a1.3 1.3 0 0 1 1.3 1.5l-.8 5a1.3 1.3 0 0 1-1.3 1.1H5.2V7.2Z"/><rect x="2.2" y="7.2" width="3" height="6.6" rx="0.6"/></svg>`;
    case "comment":
      return `<svg ${base}><path d="M2.5 3.5h11a1 1 0 0 1 1 1v6.2a1 1 0 0 1-1 1H6.2L3 14.2v-2.5h-.5a1 1 0 0 1-1-1V4.5a1 1 0 0 1 1-1Z"/></svg>`;
    case "share":
      return `<svg ${base}><path d="M9.5 3.2L14 7.5l-4.5 4.3V9.2C5.8 9.2 3.5 10.6 2 13c.6-4.1 3-6.8 7.5-7.2V3.2Z"/></svg>`;
    case "bookmark":
      return `<svg ${base}><path d="M4 2.5h8a1 1 0 0 1 1 1v10.3L8 10.8l-5 3V3.5a1 1 0 0 1 1-1Z"/></svg>`;
    case "externalLink":
      return `<svg ${base}><path d="M9.5 2.5h4v4M13.5 2.5L7.5 8.5"/><path d="M12.5 9.2v3.3a1 1 0 0 1-1 1h-8a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1h3.3"/></svg>`;
    case "trash":
      return `<svg ${base}><path d="M2.5 4.2h11M6 4.2V2.8a.8.8 0 0 1 .8-.8h2.4a.8.8 0 0 1 .8.8v1.4M4.2 4.2l.6 8.8a1 1 0 0 0 1 .9h4.4a1 1 0 0 0 1-.9l.6-8.8M6.8 6.8v4.5M9.2 6.8v4.5"/></svg>`;
    default:
      return "";
  }
}

function isDouyinText(str) {
  return /douyin\.com|iesdouyin\.com/i.test(String(str || ""));
}

function isRecordDouyinMode(record) {
  return Boolean(
    record && (record.analysis_type === "douyin_viral" || (record.report || {}).report_kind === "douyin_viral")
  );
}

function formatCnCount(val) {
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0) return "-";
  if (n >= 10000) return `${(n / 10000).toFixed(1)}万`;
  return n.toLocaleString("zh-CN");
}

function showToast(msg) {
  const el = $("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.add("hidden"), 2800);
}

async function copyText(text, okMsg = "已复制到剪贴板") {
  try {
    await navigator.clipboard.writeText(text);
    showToast(okMsg);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast(okMsg);
  }
}

/* ============================================================
 * Theme Switcher (Light default / Dark Screening Mode)
 * ============================================================ */
function applyTheme(theme, persist = true) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  const moon = $("themeIconMoon");
  const sun = $("themeIconSun");
  const btn = $("themeToggleBtn");
  if (moon) moon.classList.toggle("hidden", next === "dark");
  if (sun) sun.classList.toggle("hidden", next !== "dark");
  if (btn) {
    btn.title = next === "dark" ? "切换浅色模式" : "切换暗色审片模式";
    btn.setAttribute("aria-pressed", String(next === "dark"));
  }
  if (persist) {
    try {
      localStorage.setItem("xj_theme", next);
    } catch {
      // ignore storage failure
    }
  }
}

function initThemeToggle() {
  const initial = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  applyTheme(initial, false);
  $("themeToggleBtn")?.addEventListener("click", () => {
    const current = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
    applyTheme(current === "dark" ? "light" : "dark", true);
  });
}

function getActiveEngineShortLabel() {
  if (state.analysisMode === "codex_api") return state.codexModel || "Codex";
  if (state.analysisMode === "remote_ollama") return "Ollama";
  if (state.analysisMode === "gemini_web") return "Gemini 手动导入";
  if (state.analysisMode === "smart_dual" && !state.geminiConfigured && state.codexConfigured) {
    return state.codexModel || "Codex 备用";
  }
  return "Gemini";
}

function syncContentModeHint() {
  const hint = $("contentModeHint");
  if (!hint) return;
  const q = ($("queryInput")?.value || "").trim();
  const eng = getActiveEngineShortLabel();
  const effSrc = resolveEffectiveAssetSource(q, state.assetSource || "auto");
  if (state.contentMode === "douyin_viral") {
    hint.textContent = `已指定「泛娱乐热点」模式：走 ${eng} 拆解前 10s 吸睛钩子、高赞热评与去皮起量公式`;
    hint.classList.add("is-douyin-detected");
  } else if (state.contentMode === "buying_ad") {
    const srcTag = effSrc === "zeus" ? "宙斯后台" : effSrc === "mkt" ? "MKT 后台" : "请先选 MKT / 宙斯后台";
    hint.textContent = `已指定「游戏买量广告」模式（${srcTag}）：走 ${eng} 执行前 3s 钩子 + 细粒度卖点与跑量转化拆解`;
    hint.classList.add("is-douyin-detected");
  } else if (effSrc === "zeus") {
    hint.textContent = `已指向「宙斯后台 (zeus.example.com)」：支持《武侠Demo》等设计 ID / 链接直接无水印拉片 (${eng})`;
    hint.classList.add("is-douyin-detected");
  } else if (effSrc === "mkt") {
    hint.textContent = `已指向「MKT 后台 (mkt.example.com)」：支持《仙侠Demo》等设计 ID / 链接直接无水印拉片 (${eng})`;
    hint.classList.add("is-douyin-detected");
  } else if (isDouyinText(q)) {
    hint.textContent = `抖音链接秒级分流（零额外 AI 开销）：1 分钟以内 → 买量素材拉片 (${eng})；超 1 分 30 秒 → 热点起量拆解 (${eng})`;
    hint.classList.add("is-douyin-detected");
  } else {
    hint.textContent = `输入纯数字设计 ID 请先选择 MKT / 宙斯后台；1 分钟内视频 → 买量拉片 (${eng})；超 1 分 30 秒抖音长片 → 热点拆解 (${eng})`;
    hint.classList.remove("is-douyin-detected");
  }
}

function setContentMode(mode) {
  const valid = ["auto", "buying_ad", "douyin_viral"];
  state.contentMode = valid.includes(mode) ? mode : "auto";
  document.querySelectorAll("#contentModeBar .mode-seg-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.mode === state.contentMode);
  });
  const compactSel = $("compactModeSelect");
  if (compactSel && compactSel.value !== state.contentMode) {
    compactSel.value = state.contentMode;
  }
  syncContentModeHint();
}

/* ============================================================
 * Workspace Mode (Home Launchpad <-> Topbar Compact Search)
 * ============================================================ */
function setWorkspaceMode(mode) {
  const isReport = mode === "report";
  document.body.classList.toggle("is-report-mode", isReport);
  const form = $("analyzeForm");
  const heroMount = $("heroSearchMount");
  const topbarMount = $("topbarSearchMount");
  const searchSection = $("searchSection");
  const queryInput = $("queryInput");
  const submitBtn = $("submitBtn");

  if (isReport) {
    if (form && topbarMount && form.parentElement !== topbarMount) {
      topbarMount.appendChild(form);
    }
    topbarMount?.classList.remove("hidden");
    searchSection?.classList.add("hidden");
    if (queryInput) queryInput.placeholder = "输入 MKT / 宙斯设计 ID、素材网址或抖音视频链接…";
    if (submitBtn) submitBtn.textContent = "诊断";
  } else {
    if (form && heroMount && form.parentElement !== heroMount) {
      heroMount.appendChild(form);
    }
    topbarMount?.classList.add("hidden");
    searchSection?.classList.remove("hidden");
    if (queryInput) queryInput.placeholder = "输入 MKT / 宙斯设计 ID、宙斯网址（zeus.example.com…）、抖音分享链接，或拖入本地 MP4…";
    if (submitBtn) submitBtn.textContent = "开始诊断";
  }
  setTimeout(() => {
    if (typeof syncTopbarHeightVar === "function") syncTopbarHeightVar();
  }, 0);
}

/* ============================================================
 * Arco Underline Tabs (all / playable / logic / segments / comments / frames)
 * ============================================================ */
function setActiveReportTab(tab) {
  const isDouyin = isRecordDouyinMode(state.currentRecord);
  const valid = isDouyin
    ? ["all", "playable", "logic", "segments", "comments", "frames"]
    : ["all", "segments", "frames", "logic"];
  const next = valid.includes(tab) ? tab : "all";
  state.activeTab = next;

  document.querySelectorAll("#reportTabsBar .arco-tab").forEach((btn) => {
    const active = btn.dataset.tab === next;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  const dyOverview = $("douyinSynopsisCard");
  const panelPlay = $("panelPlayableHighlights");
  const panelSeg = $("panelSegments");
  const panelCom = $("panelComments");
  const panelFrm = $("panelFrames");
  const panelLog = $("panelLogic");
  const rec = state.currentRecord || {};
  const hasFrames = Boolean((rec.media_info || {}).frames?.length);
  const hasPlayable = isDouyin && Boolean(((rec.report || {}).playable_highlights || []).length);

  if (next === "all") {
    dyOverview?.classList.toggle("hidden", !isDouyin);
    panelPlay?.classList.toggle("hidden", !hasPlayable);
    panelPlay?.classList.remove("tab-focused");
    panelSeg?.classList.remove("hidden", "tab-focused");
    panelCom?.classList.toggle("hidden", !isDouyin);
    panelCom?.classList.remove("tab-focused");
    panelFrm?.classList.toggle("hidden", !hasFrames);
    panelFrm?.classList.remove("tab-focused");
    panelLog?.classList.remove("hidden", "tab-focused");
  } else {
    dyOverview?.classList.add("hidden");
    if (panelPlay) {
      panelPlay.classList.toggle("hidden", !(isDouyin && next === "playable"));
      panelPlay.classList.toggle("tab-focused", next === "playable");
    }
    if (panelSeg) {
      panelSeg.classList.toggle("hidden", next !== "segments");
      panelSeg.classList.toggle("tab-focused", next === "segments");
    }
    if (panelCom) {
      panelCom.classList.toggle("hidden", !(isDouyin && next === "comments"));
      panelCom.classList.toggle("tab-focused", next === "comments");
    }
    if (panelFrm) {
      panelFrm.classList.toggle("hidden", next !== "frames");
      panelFrm.classList.toggle("tab-focused", next === "frames");
    }
    if (panelLog) {
      panelLog.classList.toggle("hidden", next !== "logic");
      panelLog.classList.toggle("tab-focused", next === "logic");
    }
  }
}

/* ============================================================
 * Chrome Companion Extension Messaging
 * ============================================================ */
const pendingExtAuthResets = new Map();
const pendingExtOpenPageReqs = new Map();

function resetExtensionAuthCircuit(platform = "all") {
  if (!state.extReady && !getExtVersion()) return Promise.resolve(false);
  const cleanPlat = platform === "mkt" || platform === "zeus" ? platform : "all";
  return new Promise((resolve) => {
    const requestId = "rst_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7);
    const timer = setTimeout(() => {
      pendingExtAuthResets.delete(requestId);
      resolve(false);
    }, 350);
    pendingExtAuthResets.set(requestId, (ok) => {
      clearTimeout(timer);
      resolve(Boolean(ok));
    });
    window.postMessage(
      { type: "XJ_EXT_RESET_AUTH", requestId, platform: cleanPlat },
      window.location.origin
    );
  });
}

window.addEventListener("message", (event) => {
  if (event.source !== window || !event.data) return;
  const msg = event.data;
  if (msg.type === "XJ_EXT_READY") {
    state.extReady = true;
    updateExtPill();
  } else if (msg.type === "XJ_EXT_OPEN_EXTENSIONS_ACK") {
    const cb = pendingExtOpenPageReqs.get(msg.requestId);
    if (cb) {
      pendingExtOpenPageReqs.delete(msg.requestId);
      cb(Boolean(msg.ok));
    }
  } else if (msg.type === "XJ_EXT_RESET_AUTH_ACK") {
    const cb = pendingExtAuthResets.get(msg.requestId);
    if (cb) {
      pendingExtAuthResets.delete(msg.requestId);
      cb(msg.ok);
    }
  } else if (msg.type === "XJ_PROGRESS") {
    if (pendingExtRequests.has(msg.requestId) && msg.message) {
      $("loadingSub").textContent = msg.message;
    }
  } else if (msg.type === "XJ_FETCH_RESULT") {
    const req = pendingExtRequests.get(msg.requestId);
    if (req) {
      pendingExtRequests.delete(msg.requestId);
      req.resolve(msg);
    }
  }
});

function getRecommendedExtVersion() {
  return String(state.recommendedExtensionVersion || "1.2.7").trim() || "1.2.7";
}

function openChromeExtensionsPage() {
  const extVer = getExtVersion();
  const latestVer = getRecommendedExtVersion();
  const fallbackCopy = (hintText) => {
    copyText("chrome://extensions", hintText);
  };
  if (!(state.extReady || extVer)) {
    fallbackCopy("首次安装受 Chrome 安全限制：已复制 chrome://extensions，请新建标签页粘贴回车打开（装好伴侣后即可 1 键直跳）");
    return;
  }
  const requestId = "extpg_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7);
  const timer = setTimeout(() => {
    if (pendingExtOpenPageReqs.has(requestId)) {
      pendingExtOpenPageReqs.delete(requestId);
      fallbackCopy(`已复制 chrome://extensions（粘贴到地址栏回车打开；升级至 v${latestVer} 后点此将直接 1 秒跳转）`);
    }
  }, 420);
  pendingExtOpenPageReqs.set(requestId, (ok) => {
    clearTimeout(timer);
    if (!ok) {
      fallbackCopy("已复制 chrome://extensions，请在 Chrome 地址栏粘贴回车打开");
    }
  });
  window.postMessage({ type: "XJ_EXT_OPEN_EXTENSIONS_PAGE", requestId }, window.location.origin);
}

function isExtZeusReady() {
  const extVer = getExtVersion();
  return Boolean(extVer && isVersionAtLeast(extVer, "1.2.6"));
}

function updateExtPill() {
  const dot = $("extStatusDot");
  const txt = $("extStatusText");
  const btn = $("extStatusBtn");
  const hostNote = $("hostLoginStatusNote");
  const liveBanner = $("extModalLiveBanner");
  const latestVer = getRecommendedExtVersion();
  if ($("extModalLatestVer1")) $("extModalLatestVer1").textContent = `v${latestVer}`;
  if ($("extModalLatestVer2")) $("extModalLatestVer2").textContent = latestVer;
  const dlBtn = $("downloadExtZipBtn");
  if (dlBtn) dlBtn.href = `/static/mkt_companion_ext.zip?v=${encodeURIComponent(latestVer)}`;

  if (hostNote) {
    const mktTxt = state.mktHostLoggedIn ? "MKT 已登录" : "MKT 未登录";
    const zeusTxt = state.zeusHostLoggedIn ? "宙斯已登录" : "宙斯未登录";
    hostNote.textContent = `当前主机公共会话状态：${mktTxt} · ${zeusTxt}`;
  }
  const extVer = getExtVersion();
  const extSupportsZeus = isExtZeusReady();
  const isLatest = Boolean(extVer && isVersionAtLeast(extVer, latestVer));

  if (liveBanner) {
    if ((state.extReady || extVer) && isLatest) {
      liveBanner.textContent = `当前已连接：双后台伴侣 v${extVer}（已是最新版，支持一键直跳扩展页与 MKT / 宙斯防多弹窗拉片）。如需给同事分享或重装，可直接点下方下载。`;
    } else if ((state.extReady || extVer) && extSupportsZeus) {
      liveBanner.textContent = `当前已连接：双后台伴侣 v${extVer}（可正常拉片，服务器已有新版 v${latestVer}：插件弹窗新增一键下载与直达 Chrome 扩展页，推荐点下方更新）。`;
    } else if (state.extReady || extVer) {
      liveBanner.textContent = `检测到旧版伴侣 v${extVer || "旧版"}，请先点下方按钮下载最新版 v${latestVer} 并到扩展页刷新。`;
    } else {
      liveBanner.textContent = `尚未检测到 Chrome 双后台伴侣插件：点下方按钮一键下载 v${latestVer} 压缩包，解压后在扩展页「加载已解压的扩展程序」即可。`;
    }
  }

  if (!dot || !txt || !btn) return;
  if ((state.extReady || extVer) && extSupportsZeus) {
    state.extReady = true;
    dot.className = "status-dot dot-ok";
    txt.textContent = isLatest ? "双后台伴侣" : `伴侣可升 v${latestVer}`;
    btn.title = isLatest
      ? `Chrome 伴侣扩展 v${extVer} 已连接（点击可下载最新包或 1 键直达 Chrome 扩展程序页）`
      : `当前 v${extVer} 可用，服务器已有新版 v${latestVer}（点击打开下载与一键跳转）`;
    $("batchModalExtWarn")?.classList.add("hidden");
    $("batchViewExtWarn")?.classList.add("hidden");
  } else if (state.extReady || extVer) {
    state.extReady = true;
    dot.className = "status-dot dot-warn";
    txt.textContent = `伴侣需升 v${latestVer}`;
    btn.title = `检测到旧版伴侣 ${extVer ? "v" + extVer : ""}；点击此处下载并升级 v${latestVer}`;
  } else if (state.mktHostLoggedIn && state.zeusHostLoggedIn) {
    dot.className = "status-dot dot-ok";
    txt.textContent = "双后台已就绪";
    btn.title = "公司主机已登录 MKT 与宙斯双后台（点击也可下载双后台伴侣插件）";
    $("batchModalExtWarn")?.classList.add("hidden");
    $("batchViewExtWarn")?.classList.add("hidden");
  } else if (state.mktHostLoggedIn || state.zeusHostLoggedIn) {
    dot.className = "status-dot dot-ok";
    txt.textContent = state.zeusHostLoggedIn ? "宙斯已就绪" : "MKT 已就绪";
    btn.title = state.zeusHostLoggedIn
      ? "公司主机已登录宙斯后台（点击可下载伴侣插件或补登 MKT）"
      : "公司主机已登录 MKT 后台（点击可下载伴侣插件或补登宙斯）";
  } else {
    dot.className = "status-dot dot-warn";
    txt.textContent = "配置双后台拉片";
    btn.title = `点击安装 Chrome 双后台伴侣 v${latestVer}（支持一键更新与直达扩展页）`;
  }
}

function normalizeAssetSource(val) {
  const s = String(val || "auto").trim().toLowerCase();
  return s === "zeus" || s === "mkt" ? s : "auto";
}

function isStrictZeusUrl(urlStr) {
  try {
    const u = new URL(urlStr);
    return u.protocol === "https:" && u.hostname.toLowerCase() === "zeus.example.com";
  } catch {
    return false;
  }
}

function hasZeusPrefix(rawText) {
  return /^(?:zeus|宙斯)\s*[:：]\s*\d{4,12}$/i.test(String(rawText || "").trim());
}

function resolveEffectiveAssetSource(query, preferredSource = "auto") {
  const q = String(query || "").trim();
  const u = extractFirstUrl(q);
  if ((u && isStrictZeusUrl(u)) || hasZeusPrefix(q)) return "zeus";
  if (u && isStrictMktUrl(u)) return "mkt";
  return normalizeAssetSource(preferredSource);
}

function formatAssetSourceLabel(src) {
  const s = normalizeAssetSource(src);
  if (s === "zeus") return "宙斯后台";
  if (s === "mkt") return "MKT 后台";
  return "";
}

function isVersionAtLeast(ver, minVer) {
  const a = String(ver || "").split(".").map((n) => parseInt(n, 10) || 0);
  const b = String(minVer || "").split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const av = a[i] || 0;
    const bv = b[i] || 0;
    if (av > bv) return true;
    if (av < bv) return false;
  }
  return true;
}

async function ensureExtToken() {
  if (!state.currentUser) return "";
  const nowSec = Math.floor(Date.now() / 1000);
  if (state.extToken && state.extTokenExp > nowSec + 300) {
    return state.extToken;
  }
  try {
    const r = await fetch("/api/auth/ext-token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    if (!r.ok) return "";
    const d = await r.json();
    state.extToken = String(d.ext_token || "");
    state.extTokenExp = Number(d.expires_at || 0);
    if (state.extToken) {
      window.postMessage({ type: "XJ_EXT_SYNC_TOKEN", token: state.extToken }, window.location.origin);
    }
    return state.extToken;
  } catch {
    return "";
  }
}

function getSingleAnalyzeVisibilityFields() {
  const sel = $("singleVisSelect");
  const vis = (sel && sel.value) || "private";
  const myTeam = state.currentUser?.team_group || "";
  return {
    visibility: vis,
    visible_teams: vis === "team" && myTeam ? JSON.stringify([myTeam]) : "",
  };
}

async function callExtensionMktSearchAndAnalyze(searchQuery, formFields, assetSource = "auto") {
  const src = normalizeAssetSource(assetSource || (formFields && formFields.asset_source));
  const extTok = await ensureExtToken();
  const visFields = formFields && formFields.batch_id ? {} : getSingleAnalyzeVisibilityFields();
  const mergedFields = {
    ...visFields,
    ...(formFields || {}),
    asset_source: src,
    ...(extTok ? { ext_token: extTok } : {}),
  };
  return new Promise((resolve) => {
    const requestId = "req_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7);
    const timer = setTimeout(() => {
      if (pendingExtRequests.has(requestId)) {
        pendingExtRequests.delete(requestId);
        resolve({ ok: false, error: "后台搜索拉片超时，请重试或直接拖入 MP4。" });
      }
    }, 180000);

    pendingExtRequests.set(requestId, {
      resolve: (res) => {
        clearTimeout(timer);
        resolve(res);
      },
    });
    window.postMessage(
      { type: "XJ_MKT_SEARCH_AND_ANALYZE", requestId, searchQuery, assetSource: src, formFields: mergedFields },
      window.location.origin
    );
  });
}

function getExtVersion() {
  return document.documentElement.dataset.xjExtVersion || "";
}

function isStrictMktUrl(urlStr) {
  try {
    const host = new URL(urlStr).hostname.toLowerCase();
    return host === "mkt.example.com" || host.endsWith(".mkt.example.com");
  } catch {
    return false;
  }
}

function isMktSearchQuery(rawText) {
  const s = (rawText || "").trim();
  if (!s) return false;
  if (isDouyinText(s)) return false;
  if (hasZeusPrefix(s)) return true;
  if (/^https?:\/\/market\.shouyou\.xy\.com\/file\/video_list/i.test(s)) return true;
  if (/^https?:\/\//i.test(s)) return false;
  if (/^\d{4,10}$/.test(s)) return true;
  if (/^\d{4,10}-\d{4,10}-.+/.test(s)) return true;
  if (s.length <= 90 && !/[。！？\n]/.test(s)) return true;
  return false;
}

async function callExtensionFetchAndAnalyze(url, formFields, assetSource = "auto") {
  const src = normalizeAssetSource(assetSource || (formFields && formFields.asset_source));
  const extTok = await ensureExtToken();
  const visFields = formFields && formFields.batch_id ? {} : getSingleAnalyzeVisibilityFields();
  const mergedFields = {
    ...visFields,
    ...(formFields || {}),
    asset_source: src,
    ...(extTok ? { ext_token: extTok } : {}),
  };
  return new Promise((resolve) => {
    const requestId = "req_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7);
    const timer = setTimeout(() => {
      if (pendingExtRequests.has(requestId)) {
        pendingExtRequests.delete(requestId);
        resolve({ ok: false, error: "扩展拉片超时，请重试或直接拖入 MP4。" });
      }
    }, 180000);

    pendingExtRequests.set(requestId, {
      resolve: (res) => {
        clearTimeout(timer);
        resolve(res);
      },
    });
    window.postMessage(
      { type: "XJ_FETCH_AND_ANALYZE", requestId, url, assetSource: src, formFields: mergedFields },
      window.location.origin
    );
  });
}

function setSelectedFile(file) {
  if (!file) return;
  state.selectedFile = file;
  $("filePreviewName").textContent = file.name;
  $("filePreviewSize").textContent = `${(file.size / (1024 * 1024)).toFixed(2)} MB`;
  $("filePreviewBar").classList.remove("hidden");
}

function clearSelectedFile() {
  state.selectedFile = null;
  $("fileInput").value = "";
  $("filePreviewBar").classList.add("hidden");
}

/* ============================================================
 * Sticky Dual-Column Player + Full-Scenario Floating PiP & Mini-Pill
 * Single <video id="videoPlayer"> node: zero clone / zero audio overlap
 * ============================================================ */
const pipState = {
  hasVideo: false,
  isFloating: false,
  isCollapsed: false,
  manualPinned: false,
  dismissedUntilReturn: false,
  slotOutOfView: false,
  sizeMode: "standard", // "standard" (410px) | "large" (540px)
  customPos: null,      // { left, top } when dragged
  isDragging: false,
  isScrubbing: false,
  lastInlineHeight: 0,
  returningToTopUntil: 0,
  scrollEndCleanup: null,
  hasUserInteracted: false,
  pendingSeekTs: null,
  followPlayback: false,
  userScrolledLeftUntil: 0,
  userScrolledPageUntil: 0,
  programmaticLeftScrollUntil: 0,
  programmaticPageScrollUntil: 0,
  activeSegIndex: -1,
  activeTranscriptIdx: -1,
  activeFrameIdx: -1,
  activePlayableIdx: -1,
  lastPlayingState: false,
  lastIconPlayingState: null,
  parsedSegments: [],    // sorted by start, each stores origIndex -> data-seg-idx
  transcriptItems: [],   // [{ idx, start, end }]
  frameItems: [],        // [{ idx, ts }]
  playableItems: [],     // [{ idx, start, end }]
};

const __dualColMql =
  typeof window.matchMedia === "function" ? window.matchMedia("(width >= 860px)") : null;
let __pipObserver = null;
let __scrollEvalRaf = 0;

function isDualColumnLayout() {
  const panel = $("mediaStudioCard");
  if (panel && !panel.classList.contains("hidden")) {
    return getComputedStyle(panel).position === "sticky";
  }
  return __dualColMql ? __dualColMql.matches : window.innerWidth >= 860;
}

function formatVideoTime(sec) {
  const safe = Math.max(0, Number(sec) || 0);
  const mins = Math.floor(safe / 60);
  const rem = safe - mins * 60;
  const wholeSec = Math.floor(rem);
  const tenth = Math.floor((rem - wholeSec) * 10 + 1e-6);
  const carrySec = tenth >= 10 ? wholeSec + 1 : wholeSec;
  const finalTenth = tenth >= 10 ? 0 : tenth;
  const finalMins = mins + Math.floor(carrySec / 60);
  const finalSec = carrySec % 60;
  return `${String(finalMins).padStart(2, "0")}:${String(finalSec).padStart(2, "0")}.${finalTenth}`;
}

function parseTimeStrToSec(str) {
  if (str == null) return null;
  const s = String(str).trim();
  const hms = s.match(/^(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$/);
  if (hms) return Number(hms[1]) * 3600 + Number(hms[2]) * 60 + Number(hms[3]);
  const ms = s.match(/(\d+):(\d+(?:\.\d+)?)/);
  if (ms) return Number(ms[1]) * 60 + Number(ms[2]);
  const num = Number(s.replace(/s$/i, ""));
  return Number.isFinite(num) ? num : null;
}

function buildParsedSegments(segments) {
  const list = (segments || []).map((s, idx) => {
    let start = typeof s.start_sec === "number" && Number.isFinite(s.start_sec) ? s.start_sec : null;
    let end = typeof s.end_sec === "number" && Number.isFinite(s.end_sec) ? s.end_sec : null;
    if (s.time_range) {
      const parts = String(s.time_range).split(/\s*[-–—~至]\s*/);
      if (start === null && parts[0]) start = parseTimeStrToSec(parts[0]);
      if (end === null && parts[1]) end = parseTimeStrToSec(parts[1]);
    }
    return {
      origIndex: idx,
      start: start !== null ? Math.max(0, start) : 0,
      end: end !== null ? Math.max(0, end) : null,
      headline: String(s.headline || `第 ${idx + 1} 段`).trim(),
      timeRange: String(s.time_range || "").trim(),
    };
  });
  // Sort chronologically so out-of-order model segments never compute inverted end times
  list.sort((a, b) => a.start - b.start || a.origIndex - b.origIndex);
  for (let i = 0; i < list.length; i++) {
    if (list[i].end === null || list[i].end <= list[i].start) {
      list[i].end = i + 1 < list.length ? Math.max(list[i].start, list[i + 1].start) : Infinity;
    }
  }
  return list;
}

function buildPlayableRanges(playableList) {
  const list = (playableList || []).map((ph, idx) => {
    let start = typeof ph.start_sec === "number" && Number.isFinite(ph.start_sec) ? ph.start_sec : null;
    let end = null;
    if (ph.time_range) {
      const parts = String(ph.time_range).split(/\s*[-–—~至]\s*/);
      if (start === null && parts[0]) start = parseTimeStrToSec(parts[0]);
      if (parts[1]) end = parseTimeStrToSec(parts[1]);
    }
    const sVal = start !== null ? Math.max(0, start) : 0;
    const eVal = end !== null && end > sVal ? end : sVal + 6;
    return { idx, start: sVal, end: eVal };
  });
  return list;
}

function findSegmentEntryAtTime(currentTime) {
  const segs = pipState.parsedSegments;
  if (!segs.length) return null;
  const t = Math.max(0, Number(currentTime) || 0);
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    const isLast = i === segs.length - 1;
    if (t + 0.05 >= s.start && (t < s.end - 0.02 || isLast)) {
      return s;
    }
  }
  let matched = segs[0];
  for (let i = 0; i < segs.length; i++) {
    if (t + 0.05 >= segs[i].start) matched = segs[i];
  }
  return matched;
}

function findTranscriptIndexAtTime(currentTime) {
  const items = pipState.transcriptItems;
  if (!items.length) return -1;
  const t = Math.max(0, Number(currentTime) || 0);
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    if (t + 0.08 >= it.start && t <= it.end + 0.15) {
      return it.idx;
    }
  }
  let latest = -1;
  for (let i = 0; i < items.length; i++) {
    if (t + 0.05 >= items[i].start) latest = items[i].idx;
  }
  return latest;
}

function findFrameIndexAtTime(currentTime) {
  const items = pipState.frameItems;
  if (!items.length) return -1;
  const t = Math.max(0, Number(currentTime) || 0);
  let matched = items[0].idx;
  for (let i = 0; i < items.length; i++) {
    if (t + 0.25 >= items[i].ts) {
      matched = items[i].idx;
    }
  }
  return matched;
}

function findPlayableIndexAtTime(currentTime) {
  const items = pipState.playableItems;
  if (!items.length) return -1;
  const t = Math.max(0, Number(currentTime) || 0);
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    if (t + 0.08 >= it.start && t <= it.end + 0.15) {
      return it.idx;
    }
  }
  return -1;
}

function scrollChildIntoContainer(child, container) {
  if (!child || !container) return;
  if (container.scrollHeight <= container.clientHeight + 2) return;
  const cRect = container.getBoundingClientRect();
  const elRect = child.getBoundingClientRect();
  const pad = 10;
  if (elRect.top < cRect.top + pad) {
    pipState.programmaticLeftScrollUntil = Date.now() + 750;
    container.scrollTo({
      top: Math.max(0, container.scrollTop - (cRect.top + pad - elRect.top)),
      behavior: "smooth",
    });
  } else if (elRect.bottom > cRect.bottom - pad) {
    pipState.programmaticLeftScrollUntil = Date.now() + 750;
    container.scrollTo({
      top: container.scrollTop + (elRect.bottom - (cRect.bottom - pad)),
      behavior: "smooth",
    });
  }
}

function syncTopbarHeightVar() {
  const topbar = document.querySelector(".topbar");
  if (!topbar) return;
  const h = Math.round(topbar.getBoundingClientRect().height);
  if (h > 0) {
    document.documentElement.style.setProperty("--topbar-h", `${h}px`);
  }
}

function syncFloatingOcclusionVar() {
  const shell = $("videoPlayerShell");
  if (pipState.isFloating && !isDualColumnLayout() && shell) {
    const h = Math.round(shell.getBoundingClientRect().height || shell.offsetHeight || (pipState.isCollapsed ? 52 : 280));
    document.documentElement.style.setProperty("--float-occlusion-h", `${h + 24}px`);
  } else {
    document.documentElement.style.setProperty("--float-occlusion-h", "0px");
  }
}

function getStickyTopbarHeight() {
  const topbar = document.querySelector(".topbar");
  if (!topbar) return 0;
  return getComputedStyle(topbar).position === "sticky" ? topbar.getBoundingClientRect().height : 0;
}

function getSlotVisibilityRatio() {
  const slot = $("videoDockSlot");
  if (!slot || slot.classList.contains("hidden")) return 1;
  const rect = slot.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return 1;
  let topBound = getStickyTopbarHeight();
  let bottomBound = window.innerHeight;
  let leftBound = 0;
  let rightBound = window.innerWidth;

  const panel = $("mediaStudioCard");
  if (panel && !panel.classList.contains("hidden")) {
    const ovY = getComputedStyle(panel).overflowY;
    if (ovY === "hidden" || ovY === "auto" || ovY === "scroll" || ovY === "clip") {
      const pRect = panel.getBoundingClientRect();
      topBound = Math.max(topBound, pRect.top);
      bottomBound = Math.min(bottomBound, pRect.bottom);
      leftBound = Math.max(leftBound, pRect.left);
      rightBound = Math.min(rightBound, pRect.right);
    }
  }

  const visibleH = Math.max(0, Math.min(rect.bottom, bottomBound) - Math.max(rect.top, topBound));
  const visibleW = Math.max(0, Math.min(rect.right, rightBound) - Math.max(rect.left, leftBound));
  return (visibleH * visibleW) / (rect.height * rect.width);
}

function isSlotOutOfViewNow() {
  if (!pipState.hasVideo) return false;
  if ($("reportSection")?.classList.contains("hidden")) return false;
  return getSlotVisibilityRatio() < 0.45;
}

function isSlotComfortablyInViewNow() {
  if (!pipState.hasVideo) return true;
  if ($("reportSection")?.classList.contains("hidden")) return true;
  return getSlotVisibilityRatio() >= 0.55;
}

function measureInlineSlotHeight() {
  if (pipState.isFloating) return;
  const slot = $("videoDockSlot");
  const shell = $("videoPlayerShell");
  const rectH = slot ? slot.getBoundingClientRect().height : 0;
  const h = rectH || (shell && shell.offsetHeight) || (slot && slot.offsetHeight) || 0;
  if (h >= 80) {
    pipState.lastInlineHeight = h;
  }
}

function applyCustomFloatingPos(left, top) {
  const shell = $("videoPlayerShell");
  if (!shell || !pipState.isFloating) return;
  const margin = window.innerWidth <= 640 ? 10 : 12;
  const minTop = Math.max(margin, Math.round(getStickyTopbarHeight()) + 8);
  const w = shell.offsetWidth || (pipState.isCollapsed ? 460 : pipState.sizeMode === "large" ? 540 : 410);
  const h = shell.offsetHeight || (pipState.isCollapsed ? 52 : 280);
  const maxLeft = Math.max(margin, window.innerWidth - w - margin);
  const maxTop = Math.max(minTop, window.innerHeight - h - margin);
  const clampedLeft = Math.round(Math.min(Math.max(margin, left), maxLeft));
  const clampedTop = Math.round(Math.min(Math.max(minTop, top), maxTop));
  pipState.customPos = { left: clampedLeft, top: clampedTop };
  shell.style.left = `${clampedLeft}px`;
  shell.style.top = `${clampedTop}px`;
  shell.style.right = "auto";
  shell.style.bottom = "auto";
}

function clearInlineShellPosition(shell) {
  if (!shell) return;
  shell.style.left = "";
  shell.style.top = "";
  shell.style.right = "";
  shell.style.bottom = "";
}

function syncPinButtonUI() {
  const pinBtn = $("pinFloatingBtn");
  const pinText = $("pinFloatingText");
  if (!pinBtn) return;
  const active = pipState.isFloating;
  pinBtn.classList.toggle("is-pinned", active);
  if (pinText) pinText.textContent = active ? "收回原位" : "悬浮小窗";
  pinBtn.title = active ? "将悬浮小窗收回左栏原位（不暂停播放）" : "将视频拉出为可拖拽悬浮小窗";
}

function syncSizeButtonUI() {
  const shell = $("videoPlayerShell");
  const sizeBtn = $("floatSizeBtn");
  const isLarge = pipState.sizeMode === "large";
  if (shell) {
    shell.classList.toggle("is-large", isLarge && !pipState.isCollapsed);
    shell.classList.toggle("is-collapsed", pipState.isFloating && pipState.isCollapsed);
  }
  if (sizeBtn) {
    sizeBtn.textContent = isLarge ? "标准" : "大窗";
    sizeBtn.classList.toggle("is-active", isLarge);
    sizeBtn.title = isLarge ? "切回标准小窗 (410px)" : "切换为大窗 (540px)";
  }
  const topBtn = $("floatTopBtn");
  if (topBtn) {
    topBtn.classList.toggle("hidden", isSlotComfortablyInViewNow());
  }
}

function syncFollowToggleUI() {
  const btn = $("followPlaybackBtn");
  if (!btn) return;
  btn.classList.toggle("is-active", pipState.followPlayback);
  btn.setAttribute("aria-pressed", String(pipState.followPlayback));
}

function syncPlaybackUI(overrideTime, { allowFollowScroll = false } = {}) {
  const videoEl = $("videoPlayer");
  const t = typeof overrideTime === "number" ? overrideTime : videoEl ? videoEl.currentTime || 0 : 0;
  const dur = videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : 0;
  const isPlaying = Boolean(videoEl && !videoEl.paused && !videoEl.ended);
  const timeText = formatVideoTime(t);
  const durText = dur > 0 ? formatVideoTime(dur) : "00:00.0";

  const floatTime = $("floatingTimeBadge");
  const inlineTime = $("inlineTimeBadge");
  if (floatTime) floatTime.textContent = timeText;
  if (inlineTime) inlineTime.textContent = timeText;
  const floatDur = $("floatDurationText");
  if (floatDur) floatDur.textContent = `${timeText} / ${durText}`;

  const pct = dur > 0 ? Math.max(0, Math.min(100, (t / dur) * 100)) : 0;
  const seekFill = $("playerSeekFill");
  const seekThumb = $("playerSeekThumb");
  const seekTrack = $("playerSeekTrack");
  if (seekFill) seekFill.style.width = `${pct.toFixed(2)}%`;
  if (seekThumb) seekThumb.style.left = `${pct.toFixed(2)}%`;
  if (seekTrack) seekTrack.setAttribute("aria-valuenow", String(Math.round(pct)));

  $("floatingPlayDot")?.classList.toggle("is-playing", isPlaying);
  $("inlinePlayDot")?.classList.toggle("is-playing", isPlaying);

  if (isPlaying !== pipState.lastIconPlayingState) {
    const iconEl = $("playPauseIcon");
    const textEl = $("playPauseText");
    if (iconEl) iconEl.innerHTML = svgIcon(isPlaying ? "pause" : "play", 12);
    if (textEl) textEl.textContent = isPlaying ? "暂停" : "播放";
    pipState.lastIconPlayingState = isPlaying;
  }

  const matchedSeg = findSegmentEntryAtTime(t);
  const segOrigIdx = matchedSeg ? matchedSeg.origIndex : -1;
  const fallbackTitle = (state.currentRecord && state.currentRecord.title) || "原片回放";
  const labelText = matchedSeg ? matchedSeg.headline : fallbackTitle;

  const floatTitle = $("floatingSegTitle");
  const inlineTitle = $("inlineSegTitle");
  if (floatTitle) floatTitle.textContent = `· ${labelText}`;
  if (inlineTitle) inlineTitle.textContent = labelText;

  const activeNow = pipState.hasVideo && (pipState.hasUserInteracted || isPlaying || t > 0.05);
  const targetSegIdx = activeNow && segOrigIdx >= 0 ? segOrigIdx : -1;
  const nowTs = Date.now();

  if (targetSegIdx !== pipState.activeSegIndex || isPlaying !== pipState.lastPlayingState) {
    const segChanged = targetSegIdx !== pipState.activeSegIndex;
    if (pipState.activeSegIndex >= 0 && pipState.activeSegIndex !== targetSegIdx) {
      const prevNode = document.querySelector(`#flowChainBar .flow-node[data-seg-idx="${pipState.activeSegIndex}"]`);
      const prevRow = document.querySelector(`#segmentsBody .seg-row[data-seg-idx="${pipState.activeSegIndex}"]`);
      if (prevNode) prevNode.classList.remove("is-active", "is-playing");
      if (prevRow) prevRow.classList.remove("is-active", "is-playing");
    }
    if (targetSegIdx >= 0) {
      const nextNode = document.querySelector(`#flowChainBar .flow-node[data-seg-idx="${targetSegIdx}"]`);
      const nextRow = document.querySelector(`#segmentsBody .seg-row[data-seg-idx="${targetSegIdx}"]`);
      if (nextNode) {
        nextNode.classList.add("is-active");
        nextNode.classList.toggle("is-playing", isPlaying);
      }
      if (nextRow) {
        nextRow.classList.add("is-active");
        nextRow.classList.toggle("is-playing", isPlaying);
        if (
          allowFollowScroll &&
          segChanged &&
          pipState.followPlayback &&
          isPlaying &&
          nowTs > pipState.userScrolledPageUntil &&
          !$("panelSegments")?.classList.contains("hidden")
        ) {
          const segTable = $("segmentsBody") || $("panelSegments");
          const tRect = segTable ? segTable.getBoundingClientRect() : null;
          const topBound = getStickyTopbarHeight() + 16;
          const floatShell = $("videoPlayerShell");
          const floatOcc =
            pipState.isFloating && !isDualColumnLayout() && floatShell
              ? Math.round(floatShell.getBoundingClientRect().height || 0) + 24
              : 0;
          const bottomBound = window.innerHeight - floatOcc - 24;
          const tableIntersectsViewport = Boolean(
            tRect && tRect.bottom > topBound + 40 && tRect.top < window.innerHeight - 40
          );
          if (tableIntersectsViewport) {
            const r = nextRow.getBoundingClientRect();
            if (r.top < topBound || r.bottom > bottomBound) {
              syncFloatingOcclusionVar();
              pipState.programmaticPageScrollUntil = Date.now() + 850;
              nextRow.scrollIntoView({ block: "nearest", behavior: "smooth" });
            }
          }
        }
      }
    }
    pipState.activeSegIndex = targetSegIdx;
    pipState.lastPlayingState = isPlaying;
  }

  // Sync active transcript line & gentle in-container scroll follow
  const targetTrIdx = activeNow ? findTranscriptIndexAtTime(t) : -1;
  if (targetTrIdx !== pipState.activeTranscriptIdx) {
    if (pipState.activeTranscriptIdx >= 0) {
      document
        .querySelector(`#transcriptBox .transcript-seg[data-tr-idx="${pipState.activeTranscriptIdx}"]`)
        ?.classList.remove("is-active");
    }
    if (targetTrIdx >= 0) {
      const nextTr = document.querySelector(`#transcriptBox .transcript-seg[data-tr-idx="${targetTrIdx}"]`);
      if (nextTr) {
        nextTr.classList.add("is-active");
        if (allowFollowScroll && pipState.followPlayback && isPlaying && nowTs > pipState.userScrolledLeftUntil) {
          const trContainer = isDualColumnLayout()
            ? $("studioScrollArea")
            : document.querySelector("#transcriptBox .transcript-list");
          scrollChildIntoContainer(nextTr, trContainer);
        }
      }
    }
    pipState.activeTranscriptIdx = targetTrIdx;
  }

  // Sync active keyframe tile
  const targetFrmIdx = activeNow ? findFrameIndexAtTime(t) : -1;
  if (targetFrmIdx !== pipState.activeFrameIdx) {
    if (pipState.activeFrameIdx >= 0) {
      document
        .querySelector(`#filmstripGrid .frame-tile[data-frame-idx="${pipState.activeFrameIdx}"]`)
        ?.classList.remove("is-active");
    }
    if (targetFrmIdx >= 0) {
      document
        .querySelector(`#filmstripGrid .frame-tile[data-frame-idx="${targetFrmIdx}"]`)
        ?.classList.add("is-active");
    }
    pipState.activeFrameIdx = targetFrmIdx;
  }

  // Sync active Douyin playable highlight card
  const targetPlayIdx = activeNow ? findPlayableIndexAtTime(t) : -1;
  if (targetPlayIdx !== pipState.activePlayableIdx) {
    if (pipState.activePlayableIdx >= 0) {
      document
        .querySelector(`#playableHighlightsGrid .playable-card[data-play-idx="${pipState.activePlayableIdx}"]`)
        ?.classList.remove("is-active");
    }
    if (targetPlayIdx >= 0) {
      document
        .querySelector(`#playableHighlightsGrid .playable-card[data-play-idx="${targetPlayIdx}"]`)
        ?.classList.add("is-active");
    }
    pipState.activePlayableIdx = targetPlayIdx;
  }
}

function enterFloating() {
  if (!pipState.hasVideo) return;
  if (document.pictureInPictureElement) return;
  const slot = $("videoDockSlot");
  const shell = $("videoPlayerShell");
  if (!slot || !shell || slot.classList.contains("hidden")) return;
  if (pipState.isFloating) {
    syncSizeButtonUI();
    syncPinButtonUI();
    syncPlaybackUI();
    return;
  }

  measureInlineSlotHeight();
  const liveH = slot.getBoundingClientRect().height;
  const measured = (liveH >= 80 ? liveH : 0) || pipState.lastInlineHeight || 220;
  const lockedHeight = Math.max(120, Math.round(measured));
  slot.style.height = `${lockedHeight}px`;
  slot.classList.add("is-floating-active");

  pipState.isFloating = true;
  shell.classList.add("is-floating");
  syncSizeButtonUI();

  if (pipState.customPos) {
    applyCustomFloatingPos(pipState.customPos.left, pipState.customPos.top);
  } else {
    clearInlineShellPosition(shell);
  }

  syncPinButtonUI();
  syncPlaybackUI();
  requestAnimationFrame(syncFloatingOcclusionVar);
}

function exitFloating() {
  const slot = $("videoDockSlot");
  const shell = $("videoPlayerShell");
  pipState.isFloating = false;
  pipState.isCollapsed = false;
  pipState.isDragging = false;
  if (shell) {
    shell.classList.remove("is-floating", "is-collapsed", "is-dragging");
    clearInlineShellPosition(shell);
  }
  if (slot) {
    slot.classList.remove("is-floating-active");
    slot.style.height = "";
  }
  syncSizeButtonUI();
  syncPinButtonUI();
  syncFloatingOcclusionVar();
}

function setFloatingCollapsed(collapsed) {
  if (!pipState.isFloating) return;
  pipState.isCollapsed = Boolean(collapsed);
  syncSizeButtonUI();
  requestAnimationFrame(() => {
    if (pipState.isFloating && pipState.customPos) {
      applyCustomFloatingPos(pipState.customPos.left, pipState.customPos.top);
    }
    syncFloatingOcclusionVar();
  });
}

function ensureVideoVisible({ expandCollapsed = false } = {}) {
  if (!pipState.hasVideo) return;
  if (pipState.isFloating) {
    if (expandCollapsed && pipState.isCollapsed) {
      setFloatingCollapsed(false);
    }
    return;
  }
  if (isSlotComfortablyInViewNow()) return;

  if (isDualColumnLayout()) {
    const panel = $("mediaStudioCard");
    if (panel && panel.scrollTop > 0) {
      panel.scrollTop = 0;
    }
    if (isSlotComfortablyInViewNow()) return;
  }
  enterFloating();
}

function cleanupScrollEndWatcher() {
  if (typeof pipState.scrollEndCleanup === "function") {
    pipState.scrollEndCleanup();
    pipState.scrollEndCleanup = null;
  }
}

function resetFloatingVideo({ pause = true, clearSrc = false } = {}) {
  cleanupScrollEndWatcher();
  const videoEl = $("videoPlayer");
  if (videoEl) {
    if (pause) {
      try {
        videoEl.pause();
        if (videoEl.readyState >= 1) videoEl.currentTime = 0;
      } catch {
        // ignore
      }
    }
    if (clearSrc) {
      videoEl.removeAttribute("src");
      try {
        videoEl.load();
      } catch {
        // ignore
      }
    }
  }
  $("videoErrorBox")?.classList.add("hidden");
  pipState.manualPinned = false;
  pipState.isCollapsed = false;
  pipState.dismissedUntilReturn = false;
  pipState.slotOutOfView = false;
  pipState.customPos = null;
  pipState.isDragging = false;
  pipState.isScrubbing = false;
  pipState.lastInlineHeight = 0;
  pipState.returningToTopUntil = 0;
  pipState.hasUserInteracted = false;
  pipState.pendingSeekTs = null;
  pipState.sizeMode = "standard";
  pipState.activeSegIndex = -1;
  pipState.activeTranscriptIdx = -1;
  pipState.activeFrameIdx = -1;
  pipState.activePlayableIdx = -1;
  pipState.lastPlayingState = false;

  exitFloating();

  document
    .querySelectorAll(
      "#flowChainBar .flow-node.is-active, #segmentsBody .seg-row.is-active, #transcriptBox .transcript-seg.is-active, #filmstripGrid .frame-tile.is-active, #playableHighlightsGrid .playable-card.is-active"
    )
    .forEach((el) => {
      el.classList.remove("is-active", "is-playing");
    });
  syncPlaybackUI(0);
}

function evaluateAutoFloat() {
  if (!pipState.hasVideo || $("reportSection")?.classList.contains("hidden")) {
    if (pipState.isFloating) {
      pipState.manualPinned = false;
      exitFloating();
    }
    return;
  }

  if (document.pictureInPictureElement) {
    if (pipState.isFloating) exitFloating();
    return;
  }

  const topBtn = $("floatTopBtn");
  const comfortablyInView = isSlotComfortablyInViewNow();
  if (topBtn && pipState.isFloating) {
    topBtn.classList.toggle("hidden", comfortablyInView);
  }

  if (comfortablyInView) {
    pipState.slotOutOfView = false;
    pipState.dismissedUntilReturn = false;
    pipState.returningToTopUntil = 0;
    if (pipState.isFloating && !pipState.manualPinned) {
      exitFloating();
    }
    return;
  }

  if (isSlotOutOfViewNow()) {
    pipState.slotOutOfView = true;
    if (Date.now() < pipState.returningToTopUntil) return;
    const videoEl = $("videoPlayer");
    const isPlaying = Boolean(videoEl && !videoEl.paused && !videoEl.ended);
    if (!pipState.isFloating && !pipState.dismissedUntilReturn && (isPlaying || pipState.manualPinned)) {
      enterFloating();
    }
  }
}

function scheduleAutoFloatEval() {
  if (__scrollEvalRaf) return;
  __scrollEvalRaf = requestAnimationFrame(() => {
    __scrollEvalRaf = 0;
    evaluateAutoFloat();
  });
}

function setupVideoDockObserver() {
  const slot = $("videoDockSlot");
  if (!slot || typeof IntersectionObserver === "undefined") return;
  if (__pipObserver) {
    __pipObserver.disconnect();
    __pipObserver = null;
  }
  __pipObserver = new IntersectionObserver(
    () => {
      scheduleAutoFloatEval();
    },
    { threshold: [0, 0.25, 0.45, 0.55, 0.85, 1] }
  );
  __pipObserver.observe(slot);
}

function seekVideo(ts) {
  const videoEl = $("videoPlayer");
  if (!videoEl || !pipState.hasVideo) {
    showToast("当前记录暂无本地原片视频，可直接浏览右侧分镜与结构拆解");
    return;
  }

  const target = Math.max(0, Number(ts) || 0);
  pipState.dismissedUntilReturn = false;
  pipState.hasUserInteracted = true;

  ensureVideoVisible({ expandCollapsed: true });

  if (videoEl.readyState >= 1) {
    const maxT = Number.isFinite(videoEl.duration) ? Math.max(0, videoEl.duration - 0.05) : target;
    videoEl.currentTime = Math.min(target, maxT);
    pipState.pendingSeekTs = null;
  } else {
    pipState.pendingSeekTs = target;
  }

  videoEl.play().catch(() => {});
  syncPlaybackUI(target);
}

function bindSeekActivation(el, ts) {
  if (!el) return;
  const trigger = () => seekVideo(ts);
  el.addEventListener("click", trigger);
  el.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.code === "Space") {
      e.preventDefault();
      e.stopPropagation();
      trigger();
    }
  });
}

function toggleVideoPlayPause() {
  const videoEl = $("videoPlayer");
  if (!videoEl || !pipState.hasVideo) {
    showToast("当前记录暂无本地原片视频");
    return;
  }
  pipState.hasUserInteracted = true;
  if (videoEl.paused || videoEl.ended) {
    pipState.dismissedUntilReturn = false;
    ensureVideoVisible({ expandCollapsed: false });
    videoEl.play().catch(() => {});
  } else {
    videoEl.pause();
  }
}

function nudgeVideo(deltaSec) {
  const videoEl = $("videoPlayer");
  if (!videoEl || !pipState.hasVideo) return;
  pipState.hasUserInteracted = true;
  const dur = Number.isFinite(videoEl.duration) ? videoEl.duration : Infinity;
  const next = Math.max(0, Math.min(dur, (videoEl.currentTime || 0) + Number(deltaSec || 0)));
  videoEl.currentTime = next;
  syncPlaybackUI(next);
}

function toggleFloatingSize() {
  pipState.sizeMode = pipState.sizeMode === "large" ? "standard" : "large";
  syncSizeButtonUI();
  requestAnimationFrame(() => {
    if (pipState.isFloating && pipState.customPos) {
      applyCustomFloatingPos(pipState.customPos.left, pipState.customPos.top);
    }
    syncFloatingOcclusionVar();
  });
}

function dockBackInPlace() {
  // Dock back into left studio slot WITHOUT pausing playback and WITHOUT scrolling the page.
  // Mark dismissedUntilReturn when slot is currently out of view so evaluateAutoFloat will not re-pop it immediately.
  pipState.manualPinned = false;
  pipState.isCollapsed = false;
  pipState.customPos = null;
  pipState.dismissedUntilReturn = !isSlotComfortablyInViewNow();
  exitFloating();
  syncPlaybackUI();
}

function closeFloatingAndPause() {
  const videoEl = $("videoPlayer");
  if (videoEl) {
    try {
      videoEl.pause();
    } catch {
      // ignore
    }
  }
  pipState.manualPinned = false;
  pipState.isCollapsed = false;
  pipState.customPos = null;
  pipState.dismissedUntilReturn = !isSlotComfortablyInViewNow();
  exitFloating();
  syncPlaybackUI();
}

function scrollBackToStudioAndDock() {
  cleanupScrollEndWatcher();
  pipState.manualPinned = false;
  pipState.isCollapsed = false;
  pipState.customPos = null;
  pipState.dismissedUntilReturn = false;
  pipState.returningToTopUntil = Date.now() + 1200;
  exitFloating();

  const onScrollEnd = () => {
    pipState.returningToTopUntil = 0;
    cleanupScrollEndWatcher();
  };
  const fallbackTimer = setTimeout(onScrollEnd, 1300);
  window.addEventListener("scrollend", onScrollEnd, { once: true });
  pipState.scrollEndCleanup = () => {
    clearTimeout(fallbackTimer);
    window.removeEventListener("scrollend", onScrollEnd);
  };

  const studio = $("mediaStudioCard");
  pipState.programmaticPageScrollUntil = Date.now() + 1300;
  if (studio && !studio.classList.contains("hidden")) {
    const topOffset = getStickyTopbarHeight() + 14;
    const targetY = Math.max(0, studio.getBoundingClientRect().top + window.scrollY - topOffset);
    window.scrollTo({ top: targetY, behavior: "smooth" });
  } else {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
}

function toggleManualPin() {
  if (!pipState.hasVideo) return;
  if (pipState.isFloating) {
    dockBackInPlace();
  } else {
    pipState.manualPinned = true;
    pipState.isCollapsed = false;
    pipState.customPos = null;
    pipState.dismissedUntilReturn = false;
    enterFloating();
  }
}

function initFloatingVideoControls() {
  const videoEl = $("videoPlayer");
  const header = $("floatingVideoHeader");
  const controlsBar = $("floatingVideoControls");
  const shell = $("videoPlayerShell");
  const placeholder = $("videoDockPlaceholder");
  const seekTrack = $("playerSeekTrack");

  if (videoEl) {
    videoEl.addEventListener("loadedmetadata", () => {
      $("videoErrorBox")?.classList.add("hidden");
      measureInlineSlotHeight();
      if (pipState.pendingSeekTs !== null) {
        const target = pipState.pendingSeekTs;
        pipState.pendingSeekTs = null;
        const maxT = Number.isFinite(videoEl.duration) ? Math.max(0, videoEl.duration - 0.05) : target;
        videoEl.currentTime = Math.min(target, maxT);
      }
      syncPlaybackUI();
    });
    videoEl.addEventListener("durationchange", () => syncPlaybackUI());
    videoEl.addEventListener("play", () => {
      pipState.hasUserInteracted = true;
      pipState.dismissedUntilReturn = false;
      syncPlaybackUI();
      scheduleAutoFloatEval();
    });
    videoEl.addEventListener("pause", () => syncPlaybackUI());
    videoEl.addEventListener("ended", () => syncPlaybackUI());
    videoEl.addEventListener("timeupdate", () => {
      if (!pipState.isScrubbing) syncPlaybackUI(undefined, { allowFollowScroll: true });
    });
    videoEl.addEventListener("seeked", () => syncPlaybackUI());
    videoEl.addEventListener("enterpictureinpicture", () => {
      if (pipState.isFloating) exitFloating();
    });
    videoEl.addEventListener("leavepictureinpicture", () => {
      scheduleAutoFloatEval();
    });
    videoEl.addEventListener("error", () => {
      if (!pipState.hasVideo || !videoEl.getAttribute("src")) return;
      pipState.hasVideo = false;
      pipState.manualPinned = false;
      exitFloating();
      $("pinFloatingBtn")?.classList.add("hidden");
      const errBox = $("videoErrorBox");
      if (errBox) {
        errBox.textContent = "原片缓存不可用，可点击顶部「重新诊断」或直接浏览右侧分镜与结构拆解。";
        errBox.classList.remove("hidden");
      }
    });
  }

  $("pinFloatingBtn")?.addEventListener("click", toggleManualPin);
  $("floatPlayPauseBtn")?.addEventListener("click", toggleVideoPlayPause);
  $("floatBack3Btn")?.addEventListener("click", () => nudgeVideo(-3));
  $("floatFwd3Btn")?.addEventListener("click", () => nudgeVideo(3));
  $("floatSizeBtn")?.addEventListener("click", toggleFloatingSize);
  $("floatCollapseBtn")?.addEventListener("click", () => setFloatingCollapsed(true));
  $("floatDockBtn")?.addEventListener("click", dockBackInPlace);
  $("floatTopBtn")?.addEventListener("click", scrollBackToStudioAndDock);
  $("floatCloseBtn")?.addEventListener("click", closeFloatingAndPause);
  $("pillExpandBtn")?.addEventListener("click", () => setFloatingCollapsed(false));
  $("pillDockBtn")?.addEventListener("click", dockBackInPlace);
  $("pillCloseBtn")?.addEventListener("click", closeFloatingAndPause);

  $("followPlaybackBtn")?.addEventListener("click", () => {
    pipState.followPlayback = !pipState.followPlayback;
    if (pipState.followPlayback) {
      pipState.userScrolledLeftUntil = 0;
      pipState.userScrolledPageUntil = 0;
    }
    syncFollowToggleUI();
  });
  syncFollowToggleUI();

  // Pause auto-follow whenever the user manually scrolls (wheel, touch, scrollbar drag, PageDown, keyboard scroll)
  const onLeftScroll = () => {
    if (Date.now() > pipState.programmaticLeftScrollUntil) {
      pipState.userScrolledLeftUntil = Date.now() + 4500;
    }
  };
  const onPageScroll = () => {
    if (Date.now() > pipState.programmaticPageScrollUntil) {
      pipState.userScrolledPageUntil = Date.now() + 4500;
    }
    scheduleAutoFloatEval();
  };
  $("studioScrollArea")?.addEventListener("scroll", onLeftScroll, { passive: true });
  $("studioScrollArea")?.addEventListener("wheel", () => {
    pipState.userScrolledLeftUntil = Date.now() + 4500;
  }, { passive: true });
  window.addEventListener("wheel", () => {
    pipState.userScrolledPageUntil = Date.now() + 4500;
  }, { passive: true });
  window.addEventListener("touchmove", () => {
    pipState.userScrolledPageUntil = Date.now() + 4500;
  }, { passive: true });

  // Track sticky topbar dynamic height (e.g. two-row wrap at 860~1019px) via ResizeObserver
  syncTopbarHeightVar();
  const topbarEl = document.querySelector(".topbar");
  if (topbarEl && typeof ResizeObserver !== "undefined") {
    const topbarRo = new ResizeObserver(() => {
      syncTopbarHeightVar();
      scheduleAutoFloatEval();
    });
    topbarRo.observe(topbarEl);
  }

  // Interactive mini seek bar (click & drag scrub + keyboard arrows)
  if (seekTrack && videoEl) {
    const seekByClientX = (clientX) => {
      if (!pipState.hasVideo || !Number.isFinite(videoEl.duration) || videoEl.duration <= 0) return;
      const rect = seekTrack.getBoundingClientRect();
      if (rect.width <= 0) return;
      const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      const target = ratio * videoEl.duration;
      pipState.hasUserInteracted = true;
      videoEl.currentTime = target;
      syncPlaybackUI(target);
    };

    seekTrack.addEventListener("pointerdown", (e) => {
      if (!pipState.hasVideo) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      pipState.isScrubbing = true;
      seekTrack.classList.add("is-scrubbing");
      seekByClientX(e.clientX);
      try {
        seekTrack.setPointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    });

    window.addEventListener("pointermove", (e) => {
      if (!pipState.isScrubbing) return;
      seekByClientX(e.clientX);
    });

    const endScrub = () => {
      if (!pipState.isScrubbing) return;
      pipState.isScrubbing = false;
      seekTrack.classList.remove("is-scrubbing");
    };
    window.addEventListener("pointerup", endScrub);
    window.addEventListener("pointercancel", endScrub);

    seekTrack.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        e.stopPropagation();
        nudgeVideo(-3);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        e.stopPropagation();
        nudgeVideo(3);
      }
    });
  }

  if (placeholder) {
    placeholder.addEventListener("click", dockBackInPlace);
    placeholder.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.code === "Space") {
        e.preventDefault();
        e.stopPropagation();
        dockBackInPlace();
      }
    });
  }

  // Smooth pointer-based dragging (supports both expanded header AND collapsed mini-pill bar)
  if (shell) {
    let startX = 0;
    let startY = 0;
    let origLeft = 0;
    let origTop = 0;

    const beginDrag = (e, captureEl) => {
      if (!pipState.isFloating) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if (e.target.closest("button, a, input, [role='slider']")) return;
      e.preventDefault();
      const rect = shell.getBoundingClientRect();
      startX = e.clientX;
      startY = e.clientY;
      origLeft = rect.left;
      origTop = rect.top;
      pipState.isDragging = true;
      shell.classList.add("is-dragging");
      applyCustomFloatingPos(origLeft, origTop);
      try {
        captureEl.setPointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    };

    if (header) {
      header.addEventListener("pointerdown", (e) => beginDrag(e, header));
    }
    if (controlsBar) {
      controlsBar.addEventListener("pointerdown", (e) => {
        if (!pipState.isFloating || !pipState.isCollapsed) return;
        beginDrag(e, controlsBar);
      });
    }

    window.addEventListener("pointermove", (e) => {
      if (!pipState.isDragging || !pipState.isFloating) return;
      applyCustomFloatingPos(origLeft + (e.clientX - startX), origTop + (e.clientY - startY));
    });

    const endDrag = () => {
      if (!pipState.isDragging) return;
      pipState.isDragging = false;
      shell.classList.remove("is-dragging");
    };
    window.addEventListener("pointerup", endDrag);
    window.addEventListener("pointercancel", endDrag);
  }

  // Keyboard Escape, Spacebar play/pause & ArrowLeft/ArrowRight +/-3s
  window.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Escape") {
      closeAllActionMenus();
      $("importGeminiModal")?.classList.add("hidden");
      $("extModal")?.classList.add("hidden");
      $("settingsModal")?.classList.add("hidden");
      $("historyDrawer")?.classList.add("hidden");
      $("batchesDrawer")?.classList.add("hidden");
      $("accountModal")?.classList.add("hidden");
      $("batchVisModal")?.classList.add("hidden");
      closeBatchCreateModal();
      return;
    }

    const isSpace = e.code === "Space";
    const isArrowSeek = e.key === "ArrowLeft" || e.key === "ArrowRight";
    if (!isSpace && !isArrowSeek) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isSpace && e.repeat) return;
    if (!pipState.hasVideo) return;
    if ($("reportSection")?.classList.contains("hidden")) return;
    if (
      !$("importGeminiModal")?.classList.contains("hidden") ||
      !$("extModal")?.classList.contains("hidden") ||
      !$("settingsModal")?.classList.contains("hidden") ||
      !$("historyDrawer")?.classList.contains("hidden") ||
      !$("batchesDrawer")?.classList.contains("hidden") ||
      !$("accountModal")?.classList.contains("hidden") ||
      !$("batchVisModal")?.classList.contains("hidden") ||
      !$("authGateModal")?.classList.contains("hidden") ||
      !$("batchCreateModal")?.classList.contains("hidden")
    ) {
      return;
    }

    const active = document.activeElement;
    if (active) {
      const tag = active.tagName;
      const role = active.getAttribute("role");
      if (
        tag === "INPUT" ||
        tag === "TEXTAREA" ||
        tag === "SELECT" ||
        tag === "VIDEO" ||
        active.isContentEditable
      ) {
        return;
      }
      if (isSpace) {
        if (
          active === placeholder ||
          active === $("brandHome") ||
          role === "button" ||
          ((tag === "BUTTON" || tag === "A") &&
            !active.closest("#videoPlayerShell") &&
            !active.closest("#flowChainBar"))
        ) {
          return;
        }
      }
      if (isArrowSeek) {
        if (
          role === "tab" ||
          role === "menuitem" ||
          role === "slider" ||
          active.closest('[role="tablist"], [role="menu"], .dropdown-menu') ||
          ((tag === "BUTTON" || tag === "A") &&
            !active.closest("#videoPlayerShell") &&
            !active.closest("#flowChainBar"))
        ) {
          return;
        }
      }
    }

    e.preventDefault();
    if (isSpace) {
      toggleVideoPlayPause();
    } else if (e.key === "ArrowLeft") {
      nudgeVideo(-3);
    } else if (e.key === "ArrowRight") {
      nudgeVideo(3);
    }
  });

  window.addEventListener("scroll", onPageScroll, { passive: true });
  const handleLayoutChange = () => {
    syncTopbarHeightVar();
    if (pipState.isFloating && pipState.customPos) {
      applyCustomFloatingPos(pipState.customPos.left, pipState.customPos.top);
    } else if (!pipState.isFloating) {
      measureInlineSlotHeight();
    }
    syncFloatingOcclusionVar();
    scheduleAutoFloatEval();
  };
  window.addEventListener("resize", handleLayoutChange);
  if (__dualColMql && typeof __dualColMql.addEventListener === "function") {
    __dualColMql.addEventListener("change", handleLayoutChange);
  }

  syncPlaybackUI(0);
  setupVideoDockObserver();
}

/* ============================================================
 * Meta & Engine Status
 * ============================================================ */
let __metaLoadedOnce = false;
let __metaReadyResolve = null;
const __metaReadyPromise = new Promise((resolve) => {
  __metaReadyResolve = resolve;
});

async function loadMeta() {
  try {
    const res = await fetch("/api/meta");
    const data = await res.json();
    state.extensionPath = data.extension_path || "";
    state.recommendedExtensionVersion = data.recommended_extension_version || data.min_extension_version || "1.2.7";
    state.mktHostLoggedIn = Boolean(data.mkt_logged_in);
    state.zeusHostLoggedIn = Boolean(data.zeus_host_logged_in);
    state.lanEnabled = Boolean(data.lan_enabled);
    state.batchEnabled = data.batch_enabled !== false;
    state.envLabel = String(data.env_label || "").trim();
    state.maxWorkers = Number((data.queue || {}).max_workers || 6);
    state.analysisMode = data.analysis_mode || "gemini_api";
    if (Array.isArray(data.teams) && data.teams.length) {
      state.teams = data.teams;
    }
    if (Array.isArray(data.products) && data.products.length) {
      mergeProductOptions(data.products);
    }
    if (Array.isArray(data.admin_users)) {
      state.adminUsers = data.admin_users;
    }
    state.hasAdmin = data.has_admin !== false;
    state.hasAnyUser = data.has_any_user !== false;
    state.requiresBootstrapToken = Boolean(data.requires_bootstrap_token);
    state.currentUser = data.authenticated && data.current_user ? data.current_user : null;
    state.isAdmin = Boolean(data.is_admin);
    hydrateInitiatedBatchIdsForCurrentUser();
    applyAuthUiState();

    // Gate Batch Collection / Asset Library UI strictly by backend feature flag & login state
    $("batchesBtn")?.classList.toggle("hidden", !state.batchEnabled || !state.currentUser);
    $("openBatchCreateBtn")?.classList.toggle("hidden", !state.batchEnabled);
    $("homeOpenLibraryBtn")?.classList.toggle("hidden", !state.batchEnabled);
    if (!state.batchEnabled || !state.currentUser) {
      $("homeBatchesSection")?.classList.add("hidden");
    }
    const envBadge = $("envModeBadge");
    if (envBadge) {
      if (state.envLabel) {
        envBadge.textContent = state.envLabel;
        envBadge.classList.remove("hidden");
      } else {
        envBadge.classList.add("hidden");
      }
    }
    const suiteNav = $("suiteSwitcherNav");
    if (suiteNav) {
      suiteNav.classList.toggle("hidden", !Boolean(data.adx_radar_enabled));
    }
    state.geminiConfigured = Boolean(data.gemini_configured);
    state.geminiModel = data.gemini_model || "gemini-3-flash-preview";
    state.codexConfigured = Boolean(data.codex_configured);
    state.codexModel = data.codex_model || "";
    state.codexSource = data.codex_source || "ccswitch_auto";
    state.ollamaConfigured = Boolean(data.ollama_configured);
    if (data.gemini_web_url) state.geminiWebUrl = data.gemini_web_url;
    if (data.ai_studio_url) state.aiStudioUrl = data.ai_studio_url;
    if ($("extPathBox")) $("extPathBox").textContent = state.extensionPath || "仅部署主机本机可见";
    if ($("openGeminiWebBtn")) $("openGeminiWebBtn").href = state.geminiWebUrl;
    if ($("openAiStudioBtn")) $("openAiStudioBtn").href = state.aiStudioUrl;

    const btn = $("ollamaStatusBtn");
    const dot = $("engineStatusDot");
    const txt = $("engineStatusText");
    if (btn && dot && txt) {
      if (state.analysisMode === "gemini_api" && data.gemini_configured) {
        dot.className = "status-dot dot-ok";
        txt.textContent = `Gemini 优先 · ${data.gemini_model || "gemini-3-flash"}`;
        btn.title = `Gemini 原生视频 API 优先（使用赠金额度，不消耗 GPT 密钥）：${data.gemini_model}`;
      } else if (state.analysisMode === "gemini_api") {
        dot.className = "status-dot dot-warn";
        txt.textContent = "Gemini 未填密钥";
        btn.title = "点击填写 Google AI Studio API 密钥（优先使用赠金额度）";
      } else if (state.analysisMode === "smart_dual") {
        if (data.gemini_configured) {
          dot.className = "status-dot dot-ok";
          txt.textContent = `Gemini 优先 (${data.gemini_model || "gemini-3-flash"})`;
          btn.title = `智能托管（Gemini 优先）：买量与热点全量优先走 ${data.gemini_model || "Gemini API"}，不消耗 GPT 额度`;
        } else if (data.codex_configured) {
          dot.className = "status-dot dot-warn";
          txt.textContent = `备用回退 (${data.codex_model || "Codex"})`;
          btn.title = "未配置 Gemini 密钥，当前临时回退至 Codex 视觉引擎（建议配置 Gemini API 优先使用赠金额度）";
        } else {
          dot.className = "status-dot dot-warn";
          txt.textContent = "引擎未就绪";
          btn.title = "点击配置 Gemini API 密钥（推荐）或备用视觉引擎";
        }
      } else if (state.analysisMode === "codex_api" && data.codex_configured) {
        const srcTag = data.codex_source === "ccswitch_auto" ? "CC Switch" : "自定义 API";
        dot.className = "status-dot dot-brand";
        txt.textContent = `手动备用 · ${data.codex_model || "Codex 视觉"}`;
        btn.title = `手动切换的 Codex 视觉备用引擎：${data.codex_model}（${srcTag}）`;
      } else if (state.analysisMode === "codex_api") {
        dot.className = "status-dot dot-warn";
        txt.textContent = "未检测到 Codex 配置";
        btn.title = "未检测到本机 CC Switch / Codex 配置，建议切换为 Gemini 原生视频 API";
      } else if (state.analysisMode === "remote_ollama" && data.ollama_configured) {
        dot.className = "status-dot dot-ok";
        txt.textContent = `备用 · ${data.ollama_model || "远程 Ollama"}`;
        btn.title = `远程 Ollama 本地备用：${data.ollama_model}${data.ollama_host ? ` @ ${data.ollama_host}:${data.ollama_port}` : ""}`;
      } else if (state.analysisMode === "remote_ollama") {
        dot.className = "status-dot dot-warn";
        txt.textContent = "Ollama 未配置";
        btn.title = "点击配置远程 Ollama 服务器";
      } else {
        dot.className = "status-dot dot-brand";
        txt.textContent = "Gemini 手动导入";
        btn.title = "当前为 Gemini 网页手动导入模式";
      }
    }
    syncContentModeHint();
    updateExtPill();
    window.postMessage({ type: "XJ_EXT_PING" }, window.location.origin);
  } catch (err) {
    console.error(err);
  } finally {
    if (!__metaLoadedOnce) {
      __metaLoadedOnce = true;
      if (__metaReadyResolve) __metaReadyResolve();
    }
  }
}

function extractFirstUrl(text) {
  const m = (text || "").match(/https?:\/\/[A-Za-z0-9._~:/?#\[\]@!$&()*+,;=%-]+/);
  return m ? m[0].replace(/[.,;!?)'"]+$/, "") : null;
}

/* ============================================================
 * Job Queue Polling & Analysis Triggers
 * ============================================================ */
let __pollTimer = null;
let __tickTimer = null;
let __viewNavSeq = 0;
let __activeClientJobId = "";

function stopJobTimers() {
  clearInterval(__pollTimer);
  clearInterval(__tickTimer);
  __pollTimer = null;
  __tickTimer = null;
  __activeClientJobId = "";
}

function showProgressCard(title, sub, pct = 4) {
  $("jobErrorCard").classList.add("hidden");
  $("loadingSection").classList.remove("hidden");
  $("loadingTitle").textContent = title;
  $("loadingSub").textContent = sub;
  $("progressFill").style.width = `${pct}%`;
  $("jobPctText").textContent = `${pct}%`;
  $("jobBatchPill").classList.add("hidden");
  $("jobRetryPill").classList.add("hidden");
  $("jobElapsedPill").textContent = "已耗时 0.0s";
  if (window.scrollY > 80) {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
}

function showJobError(jobId, msg) {
  stopJobTimers();
  $("submitBtn").disabled = false;
  $("loadingSection").classList.add("hidden");
  state.lastFailedJobId = jobId || null;
  const finalMsg = msg || "任务执行失败，请检查视觉分析引擎设置后重试。";
  $("jobErrorMsg").textContent = finalMsg;
  $("retryJobBtn").classList.toggle("hidden", !jobId);
  $("jobErrorCard").classList.remove("hidden");
  if (window.scrollY > 80) {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  showToast(`诊断未完成：${finalMsg.slice(0, 40)}`);
}

function startPollingJob(jobId, initialTitle) {
  stopJobTimers();
  const navSeq = ++__viewNavSeq;
  __activeClientJobId = String(jobId || "");
  state.lastFailedJobId = null;
  const startedAt = Date.now();
  showProgressCard(initialTitle || "已提交至诊断队列…", "正在等待队列响应…", 5);

  __tickTimer = setInterval(() => {
    if (navSeq !== __viewNavSeq || __activeClientJobId !== String(jobId || "")) return;
    const sec = ((Date.now() - startedAt) / 1000).toFixed(1);
    $("jobElapsedPill").textContent = `已耗时 ${sec}s`;
  }, 200);

  const pollOnce = async () => {
    if (navSeq !== __viewNavSeq || __activeClientJobId !== String(jobId || "")) return;
    try {
      const r = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
      if (navSeq !== __viewNavSeq || __activeClientJobId !== String(jobId || "")) return;
      const st = await r.json();
      if (navSeq !== __viewNavSeq || __activeClientJobId !== String(jobId || "")) return;
      if (!r.ok) {
        showJobError(jobId, st.detail || "任务状态查询失败");
        return;
      }

      const pct = Math.max(2, Math.min(100, Number(st.percent || 0)));
      $("progressFill").style.width = `${pct}%`;
      $("jobPctText").textContent = `${pct}%`;

      if (st.status === "queued") {
        const etaTxt = st.eta_sec > 0 ? ` · 预计约 ${st.eta_sec}s` : "";
        $("loadingTitle").textContent =
          st.queue_ahead > 0
            ? `公平并发排队中（前方 ${st.queue_ahead} 条${etaTxt}）`
            : "已进入公平并发队列，即将开始执行…";
        $("loadingSub").textContent = st.stage || "按人公平轮转调度，单条诊断自动走快车道";
      } else {
        $("loadingTitle").textContent = st.stage || "正在执行拉片与视觉诊断…";
        $("loadingSub").textContent =
          st.batch_total > 0
            ? `远程 Ollama 分批识图模式 · 当前第 ${st.batch_current}/${st.batch_total} 批`
            : state.analysisMode === "gemini_api" || (state.analysisMode === "smart_dual" && state.geminiConfigured)
            ? `完整原始 MP4 优先直传 Gemini (${state.geminiModel || "gemini-3-flash-preview"}) · 不消耗 GPT 额度`
            : state.analysisMode === "codex_api" || state.analysisMode === "smart_dual"
            ? `本机抽帧 + 音轨/口播转写 → ${state.codexModel || "Codex 视觉引擎"} 全片结构化诊断`
            : "本机抽帧 + 去水印 OCR + 口播转写 → 买量逻辑拆解";
      }

      if (st.batch_total > 0) {
        $("jobBatchPill").textContent = `批次 ${st.batch_current}/${st.batch_total}`;
        $("jobBatchPill").classList.remove("hidden");
      } else {
        $("jobBatchPill").classList.add("hidden");
      }

      if (st.retry_count > 0) {
        $("jobRetryPill").textContent = `已重试 ${st.retry_count} 次`;
        $("jobRetryPill").classList.remove("hidden");
      } else {
        $("jobRetryPill").classList.add("hidden");
      }

      if (st.status === "completed" && st.record) {
        stopJobTimers();
        $("submitBtn").disabled = false;
        $("loadingSection").classList.add("hidden");
        renderReport(st.record);
      } else if (st.status === "failed") {
        showJobError(jobId, st.error || st.stage || "诊断分析失败");
      }
    } catch (err) {
      console.warn("poll error:", err);
    }
  };

  pollOnce();
  __pollTimer = setInterval(pollOnce, 750);
}

async function runAnalyze({ demoMode = "" } = {}) {
  const query = $("queryInput").value.trim();
  if (!demoMode && !state.selectedFile && !query) {
    showToast("请先输入设计 ID（MKT / 宙斯）、粘贴链接或拖入本地 MP4");
    return;
  }
  if (
    !demoMode &&
    !state.selectedFile &&
    /^\d{4,12}$/.test(query) &&
    state.assetSource !== "mkt" &&
    state.assetSource !== "zeus"
  ) {
    $("assetSourceSelect")?.classList.add("is-invalid");
    $("assetSourceSelect")?.focus();
    showToast("输入纯数字设计 ID 时，请先手动选择素材后台（MKT 后台 / 宙斯后台二选一）");
    return;
  }
  const navSeq = ++__viewNavSeq;
  state.activeBatchContext = null;

  $("submitBtn").disabled = true;
  $("jobErrorCard").classList.add("hidden");

  const effectiveSource = resolveEffectiveAssetSource(query, state.assetSource || "auto");

  // Instant Cross-User / Cross-Time History Cache Pre-flight Lookup:
  // Any already-analyzed MKT/Zeus video_id, design_id, URL, Douyin URL/short-link, or exact title
  // loads immediately in <0.1s without waking Chrome Extension or re-running AI.
  if (!demoMode && !state.selectedFile && query) {
    try {
      const lookRes = await fetch("/api/history/lookup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          content_mode: state.contentMode || "auto",
          asset_source: effectiveSource,
        }),
      });
      if (lookRes.ok) {
        const lookData = await lookRes.json();
        if (lookData && lookData.hit && lookData.record) {
          stopJobTimers();
          $("submitBtn").disabled = false;
          $("loadingSection").classList.add("hidden");
          renderReport(lookData.record);
          showToast("已命中历史诊断库，秒级直调现成报告（如需重跑可点「重新诊断」）");
          return;
        }
      }
    } catch {
      // Non-fatal: proceed with normal fetch/analyze pipeline
    }
  }

  const pastedUrl = !demoMode && !state.selectedFile ? extractFirstUrl(query) : null;
  const isDouyinUrl = Boolean(pastedUrl && isDouyinText(pastedUrl));
  const wantDouyin = Boolean(!demoMode && state.contentMode === "douyin_viral");
  const isMktListUrl = Boolean(!isDouyinUrl && !wantDouyin && pastedUrl && /market\.shouyou\.xy\.com\/file\/video_list/i.test(pastedUrl));
  const isMktDirectUrl = Boolean(!isDouyinUrl && !wantDouyin && pastedUrl && isStrictMktUrl(pastedUrl) && !isMktListUrl);
  const isZeusUrl = Boolean(!isDouyinUrl && !wantDouyin && pastedUrl && isStrictZeusUrl(pastedUrl));
  const isZeusPref = hasZeusPrefix(query);
  const wantExtSearch = Boolean(
    !demoMode && !isDouyinUrl && !wantDouyin && !state.selectedFile && (isMktListUrl || isZeusPref || (!pastedUrl && isMktSearchQuery(query)))
  );
  const extConnected = Boolean(state.extReady || getExtVersion());
  const extVer = getExtVersion();
  const needsZeusExt = Boolean(isZeusUrl || isZeusPref || effectiveSource === "zeus");
  const extSupportsZeus = !extVer || isVersionAtLeast(extVer, "1.2.6");

  if ((isMktDirectUrl || isZeusUrl || wantExtSearch) && extConnected && (!needsZeusExt || extSupportsZeus || !state.zeusHostLoggedIn)) {
    state.extReady = true;
    const supportsV126 = !extVer || isVersionAtLeast(extVer, "1.2.6");

    if (extVer && !supportsV126) {
      $("submitBtn").disabled = false;
      showJobError(
        null,
        `当前 Chrome 伴侣扩展版本（v${extVer}）过旧，请点击顶栏「伴侣需升 v1.2.6」更新扩展并刷新本页后重试。`
      );
      return;
    }

    const srcLabel = effectiveSource === "zeus" ? "宙斯后台" : effectiveSource === "mkt" ? "MKT 后台" : "MKT / 宙斯双后台";
    showProgressCard(
      wantExtSearch
        ? `正在通过 Chrome 伴侣检索 ${srcLabel} 素材「${query.slice(0, 36)}」…`
        : `正在通过 Chrome 伴侣共用登录态直拉 ${srcLabel} 原片…`,
      state.analysisMode === "codex_api"
        ? `拉取原片后自动抽帧、音效检测并由 ${state.codexModel || "Codex 视觉引擎"} 完成结构拆解`
        : "拉取原片后自动抽帧、声学检测并生成结构拆解报告",
      6
    );

    stopJobTimers();
    const extT0 = Date.now();
    __tickTimer = setInterval(() => {
      if (navSeq !== __viewNavSeq) return;
      const sec = ((Date.now() - extT0) / 1000).toFixed(1);
      $("jobElapsedPill").textContent = `已耗时 ${sec}s`;
    }, 300);
    // Do NOT poll global /api/jobs/active here: on 4-worker LAN it leaks other teammates' progress.
    // Extension emits per-request XJ_PROGRESS updates until our own extRes.job.job_id is returned.

    try {
      if (effectiveSource === "mkt" || effectiveSource === "zeus") {
        __extAuthPausedMap.delete(effectiveSource);
      } else {
        __extAuthPausedMap.clear();
      }
      const extFormFields = {
        query,
        content_mode: state.contentMode || "auto",
        asset_source: effectiveSource,
        reset_auth_circuit: "1",
      };
      const extRes = wantExtSearch
        ? await callExtensionMktSearchAndAnalyze(query, extFormFields, effectiveSource)
        : await callExtensionFetchAndAnalyze(pastedUrl, extFormFields, effectiveSource);

      if (navSeq !== __viewNavSeq) {
        $("submitBtn").disabled = false;
        return;
      }
      if (extRes && extRes.ok && extRes.job && extRes.job.cached_hit && extRes.job.record) {
        stopJobTimers();
        $("submitBtn").disabled = false;
        $("loadingSection").classList.add("hidden");
        renderReport(extRes.job.record);
        showToast("已命中历史诊断库，直接调取现成报告（如需重跑可点「重新诊断」）");
        return;
      }
      if (extRes && extRes.ok && extRes.job && extRes.job.job_id) {
        startPollingJob(extRes.job.job_id, "原片已拉取，正在执行拉片与视觉诊断…");
        return;
      }
      if (extRes && extRes.ok && extRes.record) {
        stopJobTimers();
        $("submitBtn").disabled = false;
        $("loadingSection").classList.add("hidden");
        renderReport(extRes.record);
        return;
      }
      showJobError(null, (extRes && extRes.error) || "MKT 检索或拉片失败");
    } catch (err) {
      if (navSeq !== __viewNavSeq) {
        $("submitBtn").disabled = false;
        return;
      }
      showJobError(null, "扩展拉片异常：" + err.message);
    }
    return;
  }

  showProgressCard(
    state.selectedFile
      ? `正在上传「${state.selectedFile.name}」并识别拆解模式…`
      : demoMode
      ? "正在加载示范素材报告…"
      : isDouyinUrl
      ? "正在拉取抖音无水印视频，并识别属于「游戏买量广告」或「泛娱乐热点」…"
      : "正在提交素材…",
    state.contentMode === "douyin_viral"
      ? "前 10s 重点分析 + 粗略脉络 + 高赞热评与去皮起量公式"
      : state.contentMode === "buying_ad"
      ? "MKT 买量标准：前 3s 黄金钩子 + 逐段卖点节奏与跑量转化拆解"
      : "智能区分买量广告（前 3s 精细拉片）与泛娱乐热点（前 10s 粗拆）",
    4
  );

  const fd = new FormData();
  fd.append("query", query);
  fd.append("content_mode", state.contentMode || "auto");
  fd.append("asset_source", effectiveSource);
  const singleVis = getSingleAnalyzeVisibilityFields();
  fd.append("visibility", singleVis.visibility);
  if (singleVis.visible_teams) fd.append("visible_teams", singleVis.visible_teams);
  if (demoMode) fd.append("demo_mode", demoMode);
  if (state.selectedFile && !demoMode) fd.append("file", state.selectedFile);

  try {
    const res = await fetch("/api/analyze/start", { method: "POST", body: fd });
    const job = await res.json();
    if (navSeq !== __viewNavSeq) {
      $("submitBtn").disabled = false;
      return;
    }
    if (!res.ok) throw new Error(job.detail || "提交任务失败");
    if (job.cached_hit && job.record) {
      stopJobTimers();
      $("submitBtn").disabled = false;
      $("loadingSection").classList.add("hidden");
      if (state.selectedFile) clearSelectedFile();
      renderReport(job.record);
      showToast("检测到该视频已分析过，直接秒级调取现成报告");
      return;
    }
    startPollingJob(
      job.job_id,
      state.selectedFile
        ? `正在诊断「${state.selectedFile.name}」…`
        : isDouyinUrl
        ? "正在拉取抖音视频与高赞热评，即将拆解前 10 秒钩子与起量逻辑…"
        : "正在诊断素材…"
    );
  } catch (err) {
    showJobError(null, err.message);
  }
}

async function retryFailedJob() {
  if (!state.lastFailedJobId) return;
  $("submitBtn").disabled = true;
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(state.lastFailedJobId)}/retry`, { method: "POST" });
    const job = await res.json();
    if (!res.ok) throw new Error(job.detail || "重试失败");
    startPollingJob(job.job_id, "已重新入队（复用本地缓存原片）…");
  } catch (err) {
    showJobError(state.lastFailedJobId, err.message);
  }
}

async function reanalyzeCurrentWithOllama(overrideContentMode = "") {
  const rec = state.currentRecord;
  if (!rec || !rec.local_upload_name) {
    showToast("当前记录没有本地缓存的原片文件");
    return;
  }
  const navSeq = ++__viewNavSeq;
  if (rec.id) invalidateQuickRecordCache(rec.id);
  const useEngine =
    state.analysisMode === "remote_ollama"
      ? "remote_ollama"
      : state.analysisMode === "codex_api"
      ? "codex_api"
      : state.analysisMode === "smart_dual"
      ? "smart_dual"
      : "gemini_api";
  const recMode = overrideContentMode || rec.explicit_content_mode || "auto";
  $("submitBtn").disabled = true;
  try {
    const res = await fetch("/api/analyze/reanalyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        local_upload_name: rec.local_upload_name,
        title: rec.title || "",
        raw_query: rec.raw_query || "",
        engine: useEngine,
        content_mode: recMode,
      }),
    });
    const job = await res.json();
    if (navSeq !== __viewNavSeq) {
      $("submitBtn").disabled = false;
      return;
    }
    if (!res.ok) throw new Error(job.detail || "重跑失败");
    const label =
      useEngine === "gemini_api" || (useEngine === "smart_dual" && state.geminiConfigured)
        ? `Gemini 原生视频 (${state.geminiModel || "gemini-3-flash-preview"})`
        : useEngine === "codex_api" || useEngine === "smart_dual"
        ? state.codexModel || "Codex 视觉模型"
        : "远程 Ollama";
    const modeTag =
      recMode === "douyin_viral"
        ? "泛娱乐热点模式（前10s）"
        : recMode === "buying_ad"
        ? "游戏买量广告模式（前3s）"
        : "按时长自动分流";
    startPollingJob(job.job_id, `正在以【${modeTag}】使用 ${label} 重新诊断「${rec.title}」…`);
  } catch (err) {
    showJobError(null, err.message);
  }
}

/* ============================================================
 * Frame Curation & Report Rendering
 * ============================================================ */
function stripLegalOcrNoise(raw) {
  if (!raw) return "";
  const parts = String(raw)
    .split(/\s*\/\s*/)
    .map((s) => s.trim())
    .filter(
      (s) =>
        s &&
        !/广告素材宣传|宣传场景|触发相应模块|驶发相应模块|段发相应模块|达到一定关卡|仅作展示|以游戏内实际|适龄提示|抵制不良游戏/.test(s)
    );
  return parts.join(" · ");
}

function getDisplayFrames(frames) {
  if (!frames || !frames.length) return [];
  const hasExplicitFlag = frames.some((f) => typeof f.show_in_ui === "boolean");
  if (hasExplicitFlag) {
    const curated = frames.filter((f) => f.show_in_ui);
    if (curated.length) return curated;
  }
  const out = [];
  for (const f of frames) {
    const ts = Number(f.timestamp || 0);
    const motion = f.motion_from_prev;
    if (out.length > 0 && typeof motion === "number" && motion < 11.5) continue;
    if (out.length > 0 && ts <= 2.6 && Number(out[out.length - 1].timestamp || 0) <= 1.2 && typeof motion === "number" && motion < 18) {
      continue;
    }
    out.push(f);
  }
  return out.length ? out.slice(0, 12) : frames.slice(0, 12);
}

function resolveFrameSummary(frame, segments) {
  if (frame.brief_caption && frame.brief_caption.trim()) {
    return { text: frame.brief_caption.trim(), isFallback: false };
  }
  const ts = Number(frame.timestamp || 0);
  if (segments && segments.length) {
    let best = segments[0];
    let bestDiff = Math.abs(Number(best.start_sec || 0) - ts);
    for (const s of segments) {
      const d = Math.abs(Number(s.start_sec || 0) - ts);
      if (d < bestDiff) {
        best = s;
        bestDiff = d;
      }
    }
    if (best && best.headline) {
      return { text: best.headline, isFallback: false };
    }
  }
  const cleanOcr = stripLegalOcrNoise(frame.ocr_text);
  if (cleanOcr) return { text: cleanOcr.slice(0, 22), isFallback: true };
  return { text: "关键画面节点", isFallback: true };
}

function renderFilmstripGrid(record) {
  const media = record.media_info || {};
  const frames = media.frames || [];
  const segments = (record.report || {}).segments || [];
  const curated = getDisplayFrames(frames);
  const showingAll = state.showAllFrames && frames.length > curated.length;
  const list = showingAll ? frames : curated;

  const tabCountEl = $("tabCountFrames");
  if (tabCountEl) tabCountEl.textContent = String(curated.length || frames.length || 0);

  const toggleBtn = $("toggleAllFramesBtn");
  if (toggleBtn) {
    if (frames.length > curated.length) {
      toggleBtn.classList.remove("hidden");
      toggleBtn.textContent = showingAll ? `仅看精选 ${curated.length} 帧` : `展开全部 ${frames.length} 帧`;
    } else {
      toggleBtn.classList.add("hidden");
    }
  }

  const hintEl = $("filmstripHint");
  const isDouyin = isRecordDouyinMode(record);
  if (hintEl) {
    if (!frames.length) {
      hintEl.textContent = "本条记录未提取分镜帧";
    } else if (isDouyin) {
      hintEl.textContent = showingAll
        ? `当前展示后台全部 ${frames.length} 张粗粒度抽帧（前 10s 重点采帧 + 后段大跨度抽样），点击跳秒`
        : `精选 ${curated.length} 张粗粒度代表节点（前 10s 重点 + 后段剧情脉络），点击跳秒`;
    } else {
      hintEl.textContent = showingAll
        ? `当前展示后台全部 ${frames.length} 张原始抽帧（含前 3 秒钩子帧），点击跳秒`
        : `精选 ${curated.length} 张高价值不同画面（已去重），点击跳秒`;
    }
  }

  const grid = $("filmstripGrid");
  if (!list.length) {
    pipState.frameItems = [];
    pipState.activeFrameIdx = -1;
    grid.innerHTML = `<div class="muted-small" style="padding:16px 0;">暂无可展示的分镜帧画面。</div>`;
    return;
  }

  pipState.frameItems = list.map((f, idx) => ({ idx, ts: Number(f.timestamp) || 0 }));
  pipState.activeFrameIdx = -1;

  grid.innerHTML = list
    .map((f, idx) => {
      const sum = resolveFrameSummary(f, segments);
      const cleanOcr = stripLegalOcrNoise(f.ocr_text);
      const tip = cleanOcr ? `${sum.text}（画面文字：${cleanOcr}）` : sum.text;
      const ts = Number(f.timestamp) || 0;
      return `
      <div class="frame-tile" data-frame-idx="${idx}" data-ts="${ts}" role="button" tabindex="0" title="${esc(tip)}">
        <div class="frame-thumb-wrap">
          <img src="${esc(f.url)}" alt="${esc(sum.text)}" loading="lazy" />
          <span class="frame-time-badge mono-num">${esc(f.time_str)}</span>
        </div>
        <div class="frame-summary ${sum.isFallback ? "frame-summary-muted" : ""}">${esc(sum.text)}</div>
      </div>`;
    })
    .join("");
  grid.querySelectorAll(".frame-tile").forEach((t) => bindSeekActivation(t, t.dataset.ts));
  syncPlaybackUI();
}

function classifySegTag(tag) {
  const t = String(tag || "");
  if (/高爆|秒杀|爆装|爆率|视觉冲击|爽感|神兵|碾压|暴击|解气|发疯|整顿|跑酷|高自由度/.test(t)) return "seg-tag seg-tag-hot";
  if (/片头|反差|钩子|口播|悬念|UGC|真人|痛点|吐槽|错位|逃单|恶客|打工人/.test(t)) return "seg-tag seg-tag-hook";
  return "seg-tag";
}

function renderInsightCard(raw, idx) {
  const txt = String(raw || "").trim();
  const num = String(idx + 1).padStart(2, "0");
  const m = txt.match(/^([^：:]{2,22})[：:]\s*(.+)$/);
  if (m) {
    return `
      <div class="insight-card">
        <span class="insight-num mono-num">${num}</span>
        <div class="insight-body"><span class="insight-lead">${esc(m[1])}：</span>${esc(m[2])}</div>
      </div>`;
  }
  return `
    <div class="insight-card">
      <span class="insight-num mono-num">${num}</span>
      <div class="insight-body">${esc(txt)}</div>
    </div>`;
}

function buildCleanCopyText(record) {
  const r = record.report || {};
  const isDouyin = isRecordDouyinMode(record);
  const chain = (r.flow_chain || []).join(" → ");
  const segs = (r.segments || []).map((s) => {
    const tags = (s.tags || []).length ? ` [${s.tags.join(" / ")}]` : "";
    const vis = s.visual_focus || s.key_elements || "";
    const aud = s.audio_focus ? `\n  声画：${s.audio_focus}` : "";
    return `${s.time_range}｜${s.headline}${tags}\n  画面：${vis}${aud}\n  作用：${s.logic_role}`;
  });
  if (isDouyin) {
    const dy = record.douyin_meta || {};
    const cm = r.comment_insights || {};
    const funLines = (cm.fun_points || []).map((fp) => `- ${fp}`);
    const phLines = (r.playable_highlights || []).map(
      (ph, idx) =>
        `  ${idx + 1}. [${ph.time_range}] ${ph.title}\n     设计细节：${ph.design_detail}\n     吸睛原因：${ph.why_fun}`
    );
    const vfLines = Array.isArray(r.viral_formulas) && r.viral_formulas.length
      ? r.viral_formulas.map(
          (vf, idx) =>
            `  公式0${idx + 1}｜${vf.formula_name}\n     底层原理：${vf.core_mechanic}\n     通用骨架：${vf.reusable_skeleton}`
        )
      : (r.viral_logic || (r.core_logic || {}).why_it_works || []).map((w) => `- ${w}`);
    const statLine = dy.uploader
      ? `创作者：@${dy.uploader} ｜ 点赞 ${formatCnCount(dy.like_count)} · 转发 ${formatCnCount(dy.share_count)} · 评论 ${formatCnCount(dy.comment_count)}`
      : "";
    return [
      `【抖音爆款拆解 · ${record.title}】(${r.audio_mode || ""})`,
      ...(statLine ? [statLine] : []),
      `核心爽感与吸引主线：${r.core_attraction || r.video_synopsis || "-"}`,
      `黄金前10秒留人拆解：${r.hook_10s || (r.core_logic || {}).hook_3s || "-"}`,
      ...(r.why_high_freedom ? [`为什么觉得自由度高好玩：${r.why_high_freedom}`] : []),
      "",
      ...(phLines.length ? ["【好玩桥段与视觉玩法亮点】", ...phLines, ""] : []),
      "【去皮后的底层起量逻辑公式（供买量构思套用）】",
      ...vfLines,
      "",
      `底层受众爽感心理：${r.user_psychology || "-"}`,
      ...(r.pacing_formula ? [`完播节奏升级公式：${r.pacing_formula}`] : []),
      "",
      ...(cm.vibe_summary ? [`评论区验证风向：${cm.vibe_summary}`] : []),
      ...(funLines.length ? ["高赞热评信号：", ...funLines, ""] : []),
      `阶段脉络：${chain}`,
      ...segs,
    ].join("\n");
  }
  const core = r.core_logic || {};
  return [
    `【${record.title}】(${r.audio_mode || ""})`,
    `整片结构：${chain}`,
    "",
    ...segs,
    "",
    `前3秒完播钩子：${core.hook_3s || ""}`,
    `全片起承转合：${core.overall_flow || ""}`,
    ...(core.why_it_works || []).map((w) => `- ${w}`),
  ].join("\n");
}

function formatAudioDb(amplitude) {
  const v = Number(amplitude);
  if (!Number.isFinite(v) || v <= 0.0001) return "-60 dB";
  const db = 20 * Math.log10(Math.min(1, v));
  return `${db.toFixed(1)} dB`;
}

function closeAllActionMenus() {
  ["copyMenu", "moreMenu"].forEach((prefix) => {
    $(`${prefix}Dropdown`)?.classList.add("hidden");
    $(`${prefix}Btn`)?.setAttribute("aria-expanded", "false");
  });
}

function initActionDropdowns() {
  ["copyMenu", "moreMenu"].forEach((prefix) => {
    const btn = $(`${prefix}Btn`);
    const menu = $(`${prefix}Dropdown`);
    if (!btn || !menu) return;
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = menu.classList.contains("hidden");
      closeAllActionMenus();
      if (willOpen) {
        menu.classList.remove("hidden");
        btn.setAttribute("aria-expanded", "true");
      }
    });
    menu.addEventListener("click", () => closeAllActionMenus());
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".action-dropdown")) {
      closeAllActionMenus();
    }
  });
}

async function loadHomeRecentHistory() {
  const sec = $("homeRecentSection");
  const grid = $("homeRecentGrid");
  if (!sec || !grid) return;
  try {
    const res = await fetch("/api/history?q=");
    if (!res.ok) return;
    const data = await res.json();
    const items = (data.items || []).slice(0, 5);
    if (!items.length) {
      sec.classList.add("hidden");
      return;
    }
    grid.innerHTML = items
      .map((item) => {
        const badge =
          item.analysis_type === "douyin_viral"
            ? "抖音爆款"
            : item.analysis_source === "codex_api"
            ? "旗舰AI"
            : item.analysis_source === "gemini_api" || item.has_gemini
            ? "Gemini"
            : item.analysis_source === "remote_ollama"
            ? "Ollama"
            : "拉片";
        const dateStr = String(item.created_at || "").slice(5, 16);
        const matStr = String(item.material_id || item.id || "");
        const desStr = item.design_id && String(item.design_id) !== matStr ? ` · 设计ID: ${item.design_id}` : "";
        return `
        <div class="recent-card" data-id="${esc(item.id)}" role="button" tabindex="0">
          <div class="recent-thumb-wrap">
            ${item.thumb_url ? `<img src="${esc(item.thumb_url)}" alt="" loading="lazy" />` : svgIcon("video", 22)}
            <span class="recent-badge">${badge}</span>
          </div>
          <div class="recent-card-body">
            <div class="recent-card-title" title="${esc(item.title)}">${esc(item.title)}</div>
            <div class="recent-card-meta mono-num">ID: ${esc(matStr)}${esc(desStr)}${dateStr ? ` · ${esc(dateStr)}` : ""}</div>
          </div>
        </div>`;
      })
      .join("");
    grid.querySelectorAll(".recent-card").forEach((card) => {
      const openRec = async () => {
        const navSeq = ++__viewNavSeq;
        state.activeBatchContext = null;
        const r = await fetch(`/api/history/${encodeURIComponent(card.dataset.id)}`);
        if (!r.ok || navSeq !== __viewNavSeq) return;
        const rec = await r.json();
        if (navSeq !== __viewNavSeq) return;
        renderReport(rec);
      };
      card.addEventListener("click", openRec);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.code === "Space") {
          e.preventDefault();
          openRec();
        }
      });
    });
    sec.classList.remove("hidden");
  } catch {
    // non-fatal
  }
}

function renderReport(record) {
  stopJobTimers();
  closeAllActionMenus();
  resetFloatingVideo({ pause: true, clearSrc: false });
  state.currentRecord = record;
  state.showAllFrames = false;

  $("loadingSection")?.classList.add("hidden");
  $("jobErrorCard")?.classList.add("hidden");
  $("batchViewSection")?.classList.add("hidden");
  $("libraryViewSection")?.classList.add("hidden");
  setWorkspaceMode("report");
  $("reportSection").classList.remove("hidden");
  syncReportBatchPresenterBar(record);

  // Sync Performance Metrics Strip, Compare Window button, and Team Notes Panel
  renderReportPerfStrip(record);
  const popWinBtn = $("reportPopWinBtn");
  if (popWinBtn) {
    const canPop = Boolean(record && record.id && record.source_label !== "拉片示范");
    popWinBtn.classList.toggle("hidden", !canPop);
    popWinBtn.onclick = canPop
      ? () => {
          const ctxBatch = (state.activeBatchContext && state.activeBatchContext.batch) || null;
          const ctxItems = ctxBatch
            ? (ctxBatch.items || []).filter((it) => it.status === "completed" && it.record_id && !it.missing_record)
            : [];
          openQuickInspectWin(record.id, {
            batch: ctxBatch,
            items: ctxItems,
            weeklyMap: (ctxBatch && ctxBatch.trend_report && ctxBatch.trend_report.material_weekly_briefs) || {},
            perfMetrics: resolvePerfMetricsForRecord(record.id, record, ctxBatch),
          });
        }
      : null;
  }
  renderReportNotesPanel(record);

  // Sync Star, Archive Category & Visibility controls inside Single Report Header (strictly gated on can_edit!)
  const isRealRecForLib = Boolean(state.batchEnabled && record.id && record.source_label !== "拉片示范");
  const canEditRec = Boolean(isRealRecForLib && record.can_edit !== false);
  const rStarBtn = $("reportStarBtn");
  const rStarTxt = $("reportStarText");
  const rCatSel = $("reportCategorySelect");
  if (rStarBtn && rStarTxt) {
    rStarBtn.classList.toggle("hidden", !canEditRec);
    const isSt = Boolean(record.starred);
    rStarBtn.classList.toggle("is-starred", isSt);
    rStarTxt.textContent = isSt ? "已标好素材" : "标为好素材";
  }
  if (rCatSel) {
    rCatSel.classList.toggle("hidden", !canEditRec);
    if (canEditRec) {
      const cat = inferFallbackAssetCategory(record);
      record.archive_category = cat;
      if (Array.from(rCatSel.options).some((o) => o.value === cat)) {
        rCatSel.value = cat;
      }
    }
  }
  const rVisBadge = $("reportVisBadge");
  const rVisBtn = $("reportVisSettingsBtn");
  if (rVisBadge) {
    if (isRealRecForLib) {
      const rv = record.visibility || "public";
      rVisBadge.textContent = record.visibility_label || (rv === "private" ? "仅自己可见" : rv === "team" ? "组内分享" : "全组公开");
      rVisBadge.className = `vis-pill ${rv === "private" ? "is-private" : rv === "team" ? "is-team" : "is-public"}`;
      rVisBadge.classList.remove("hidden");
    } else {
      rVisBadge.classList.add("hidden");
    }
  }
  const rAuditBadge = $("reportAuditBadge");
  if (rAuditBadge) {
    rAuditBadge.classList.toggle("hidden", !Boolean(record && record.admin_audit_view));
  }
  if (rVisBtn) {
    rVisBtn.classList.toggle("hidden", !canEditRec);
  }

  const report = record.report || {};
  const media = record.media_info || {};
  const audio = record.audio_info || {};
  const tr = record.transcript_info || {};
  const ingest = record.ingest_info || {};
  const dyMeta = record.douyin_meta || {};
  const frames = media.frames || [];
  const isDouyin = isRecordDouyinMode(record);

  const kindPill = $("reportKindPill");
  if (kindPill) {
    kindPill.textContent = isDouyin ? "泛娱乐热点拆解" : "游戏买量素材拉片";
    kindPill.className = isDouyin ? "tag tag-douyin" : "tag tag-brand";
  }

  $("reportTitle").textContent = record.title || (isDouyin ? "热点短视频拆解报告" : "买量素材诊断报告");
  const matId = record.material_id || record.id || "";
  if (matId) {
    const hasDyId = Boolean(dyMeta.aweme_id && String(matId) === String(dyMeta.aweme_id));
    const desSuffix =
      record.design_id && String(record.design_id) !== String(matId) ? ` · 设计ID: ${record.design_id}` : "";
    $("materialIdPill").textContent = `${hasDyId ? "抖音ID" : "ID"}: ${matId}${desSuffix}`;
    $("materialIdPill").classList.remove("hidden");
  } else {
    $("materialIdPill").classList.add("hidden");
  }

  const audioModePill = $("audioModePill");
  if (report.audio_mode) {
    audioModePill.textContent = report.audio_mode;
    audioModePill.classList.remove("hidden");
  } else {
    audioModePill.classList.add("hidden");
  }

  $("reportMetaLine").textContent = `${record.created_at || "-"} · 总耗时 ${record.elapsed_sec ?? "-"}s · ${report.engine || "本地分析"}`;

  // Douyin Engagement Stats Strip (shown whenever scraped from Douyin — both for Douyin ads AND Douyin hotspots!)
  const dyStrip = $("douyinStatsStrip");
  if (dyStrip) {
    const hasStats = Boolean(
      dyMeta.uploader ||
        dyMeta.like_count != null ||
        dyMeta.share_count != null ||
        dyMeta.comment_count != null ||
        dyMeta.resolved_url ||
        dyMeta.share_url
    );
    if (hasStats) {
      const pills = [];
      if (dyMeta.uploader) {
        pills.push(`<span class="dy-stat-pill dy-stat-author">@${esc(dyMeta.uploader)}</span>`);
      }
      if (dyMeta.like_count != null) {
        pills.push(
          `<span class="dy-stat-pill">${svgIcon("thumbUp", 12)}<span>点赞</span><strong class="mono-num">${esc(formatCnCount(dyMeta.like_count))}</strong></span>`
        );
      }
      if (dyMeta.share_count != null) {
        pills.push(
          `<span class="dy-stat-pill">${svgIcon("share", 12)}<span>转发</span><strong class="mono-num">${esc(formatCnCount(dyMeta.share_count))}</strong></span>`
        );
      }
      if (dyMeta.comment_count != null) {
        pills.push(
          `<span class="dy-stat-pill">${svgIcon("comment", 12)}<span>评论</span><strong class="mono-num">${esc(formatCnCount(dyMeta.comment_count))}</strong></span>`
        );
      }
      if (dyMeta.collect_count != null) {
        pills.push(
          `<span class="dy-stat-pill">${svgIcon("bookmark", 12)}<span>收藏</span><strong class="mono-num">${esc(formatCnCount(dyMeta.collect_count))}</strong></span>`
        );
      }
      const origUrl = dyMeta.resolved_url || dyMeta.share_url || "";
      if (/^https?:\/\//i.test(origUrl)) {
        pills.push(
          `<a class="dy-ext-link" href="${esc(origUrl)}" target="_blank" rel="noopener noreferrer">${svgIcon("externalLink", 12)}<span>查看原抖音视频</span></a>`
        );
      }
      dyStrip.innerHTML = pills.join("");
      dyStrip.classList.remove("hidden");
    } else {
      dyStrip.innerHTML = "";
      dyStrip.classList.add("hidden");
    }
  }

  const reBtn = $("reanalyzeOllamaBtn");
  const reBtnText = $("reanalyzeBtnText");
  const swBtn = $("switchModeReanalyzeBtn");
  const swBtnText = $("switchModeBtnText");
  const canReanalyze = Boolean(
    record.local_upload_name &&
      state.analysisMode !== "gemini_web" &&
      (record.can_edit !== false || record.visibility === "public")
  );
  reBtn.classList.toggle("hidden", !canReanalyze);
  if (swBtn) {
    swBtn.classList.toggle("hidden", !canReanalyze);
    if (canReanalyze && swBtnText) {
      swBtnText.textContent = isDouyin ? "按买量广告重拆" : "按热点视频重拆";
    }
  }
  if (canReanalyze && reBtnText) {
    reBtnText.textContent = state.analysisMode === "remote_ollama" ? "Ollama 重跑" : "重新诊断";
  }

  const hasRealRecord = Boolean(record.id && record.source_label !== "拉片示范");
  const hasMp4 = Boolean(record.local_upload_name || (media.media_type === "video" && media.video_url));
  const hubCard = $("geminiWorkbenchCard");
  const showFullGeminiHub = state.analysisMode === "gemini_web" && (hasRealRecord || hasMp4);
  if (hasRealRecord || hasMp4) {
    hubCard.classList.toggle("hidden", !showFullGeminiHub);
    const isGeminiImported =
      report.analysis_source === "gemini_web" || report.analysis_source === "google_ai_studio";
    const bindBadge = $("geminiBindBadge");
    if (isGeminiImported) {
      const plat = report.analysis_source === "google_ai_studio" ? "Google AI Studio" : "Gemini 网页版";
      bindBadge.textContent = `已绑定 ${plat} 报告 (${report.imported_at || "已归档"})`;
      bindBadge.className = "tag tag-ok";
    } else {
      bindBadge.textContent = `素材 ID ${matId} · 待导入 Gemini 报告`;
      bindBadge.className = "tag tag-warn";
    }

    const safeVidUrl = safeMediaPlayUrl(media.video_url);
    const mp4DownloadUrl = hasRealRecord
      ? `/api/records/${encodeURIComponent(record.id)}/download-mp4`
      : safeVidUrl || "#";
    const exportBtn = $("exportMp4Btn");
    const studioExportLink = $("studioExportMp4Link");
    if (hasMp4) {
      exportBtn.href = mp4DownloadUrl;
      exportBtn.classList.remove("hidden");
      studioExportLink.href = mp4DownloadUrl;
      studioExportLink.classList.remove("hidden");
    } else {
      exportBtn.classList.add("hidden");
      studioExportLink.classList.add("hidden");
    }
    const canEditGemini = Boolean(hasRealRecord && record.can_edit !== false);
    $("revealMp4Btn").classList.toggle("hidden", !(hasMp4 && hasRealRecord));
    $("openImportGeminiBtn").classList.toggle("hidden", !canEditGemini);
    $("inlineImportGeminiBtn").classList.toggle("hidden", !canEditGemini);
    $("moreMenuWrap")?.classList.toggle("hidden", !(hasMp4 || canEditGemini));
  } else {
    hubCard.classList.add("hidden");
    $("studioExportMp4Link").classList.add("hidden");
    $("inlineImportGeminiBtn").classList.add("hidden");
    $("moreMenuWrap")?.classList.add("hidden");
  }

  // Compact Notice Banner
  const notices = [];
  if (ingest.ingest_notice) notices.push(ingest.ingest_notice);
  if (record.ollama_error) {
    notices.push(`视觉推理异常（已保留本地拉片结果，可检查引擎设置或导出原片给 Gemini）：${record.ollama_error}`);
  }
  const noticeEl = $("noticeBanner");
  if (notices.length) {
    const btns = [];
    if (ingest.suggested_login_site === "mkt") {
      btns.push(`<button type="button" class="action-btn action-primary" id="noticeMktLoginBtn">主机登录 MKT 后台</button>`);
    }
    if (ingest.suggested_login_site === "zeus") {
      btns.push(`<button type="button" class="action-btn action-primary" id="noticeZeusLoginBtn">配置 / 登录宙斯后台</button>`);
    }
    if (ingest.suggested_login_site === "extension" && !isExtZeusReady()) {
      btns.push(`<button type="button" class="action-btn action-primary" id="noticeInstallExt">升级双后台伴侣 v1.2.6</button>`);
    }
    if (ingest.suggested_login_site === "douyin") {
      btns.push(`<button type="button" class="action-btn action-primary" id="noticeDouyinLoginBtn">登录抖音保存会话</button>`);
    }
    noticeEl.innerHTML = `<div style="flex:1;">${notices.map((n) => `<div>${esc(n)}</div>`).join("")}</div><div style="display:flex;gap:8px;">${btns.join("")}</div>`;
    noticeEl.classList.remove("hidden");
    if ($("noticeInstallExt")) $("noticeInstallExt").onclick = () => $("extModal").classList.remove("hidden");
    if ($("noticeZeusLoginBtn")) {
      $("noticeZeusLoginBtn").onclick = async () => {
        if (location.hostname !== "127.0.0.1" && location.hostname !== "localhost") {
          $("extModal")?.classList.remove("hidden");
          return;
        }
        try {
          const r = await fetch("/api/zeus/login", { method: "POST" });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || "无法打开宙斯登录窗");
          showToast(d.message || "已弹出宙斯登录窗，完成登录后即可免插件拉片");
          setTimeout(loadMeta, 5000);
        } catch (err) {
          showToast(err.message);
        }
      };
    }
    if ($("noticeMktLoginBtn")) {
      $("noticeMktLoginBtn").onclick = async () => {
        if (location.hostname !== "127.0.0.1" && location.hostname !== "localhost") {
          showToast("请在部署本服务的公司电脑本机 (127.0.0.1:8765) 点击登录一次 MKT 后台");
          return;
        }
        try {
          const r = await fetch("/api/mkt/login", { method: "POST" });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || "启动登录窗口失败");
          showToast(d.message || "已在主机弹出 MKT 登录窗口，完成 OA 登录后全组即可免插件拉片");
        } catch (err) {
          showToast("MKT 登录启动失败：" + err.message);
        }
      };
    }
    if ($("noticeDouyinLoginBtn")) {
      $("noticeDouyinLoginBtn").onclick = async () => {
        try {
          const r = await fetch("/api/douyin/login", { method: "POST" });
          const d = await r.json();
          showToast(d.message || "已弹出抖音登录窗口，扫码登录并关闭窗口后即可自动抓取");
        } catch (err) {
          showToast("启动抖音登录窗口失败：" + err.message);
        }
      };
    }
  } else {
    noticeEl.classList.add("hidden");
  }

  // LEFT STICKY STUDIO COLUMN (Video + Waveform + Transcript)
  const hasStudioMedia = Boolean(
    media.video_url || frames.length > 0 || audio.analyzed || audio.reason || (tr.enabled && (tr.segments || []).length)
  );
  const workspaceGrid = $("workspaceGrid");
  if (hasStudioMedia) {
    $("mediaStudioCard").classList.remove("hidden");
    workspaceGrid.classList.remove("no-media-layout");

    const tech = [];
    if (media.duration) tech.push(`${media.duration}s`);
    if (media.resolution) tech.push(media.resolution);
    if (media.orientation) tech.push(media.orientation);
    $("mediaTechPills").innerHTML = tech.map((t) => `<span class="tag tag-neutral mono-num">${esc(t)}</span>`).join("");

    const videoEl = $("videoPlayer");
    const slotEl = $("videoDockSlot");
    const pinBtn = $("pinFloatingBtn");
    const imgEl = $("imagePreview");
    const safePlaySrc = safeMediaPlayUrl(media.video_url);
    if (media.media_type === "video" && safePlaySrc) {
      pipState.hasVideo = true;
      pipState.pendingSeekTs = null;
      videoEl.src = safePlaySrc;
      slotEl.classList.remove("hidden");
      pinBtn.classList.remove("hidden");
      imgEl.classList.add("hidden");
      setupVideoDockObserver();
    } else {
      pipState.hasVideo = false;
      pipState.pendingSeekTs = null;
      videoEl.pause();
      videoEl.removeAttribute("src");
      try {
        videoEl.load();
      } catch {
        // ignore
      }
      slotEl.classList.add("hidden");
      pinBtn.classList.add("hidden");
      if (frames[0]?.url) {
        imgEl.src = frames[0].url;
        imgEl.classList.remove("hidden");
      } else {
        imgEl.classList.add("hidden");
      }
    }

    const sbLink = $("downloadStoryboardLink");
    if (media.storyboard_url) {
      sbLink.href = media.storyboard_url;
      sbLink.download = `${(record.title || "storyboard").replace(/[\\/:*?"<>|]/g, "_")}_分镜图.jpg`;
      sbLink.classList.remove("hidden");
    } else {
      sbLink.classList.add("hidden");
    }

    const audioBox = $("audioDynamicsBox");
    const spikes = audio.sfx_spikes || [];
    if (audio.analyzed) {
      const env = audio.envelope_preview || [];
      const maxVal = Math.max(...env, 0.05);
      const hookSec = Number(audio.hook_window_sec) || (isDouyin ? 10 : 3);
      const barSec = Number(audio.bar_sec) || 0.5;
      const hookBars = Number(audio.hook_bar_count) || Math.max(1, Math.round(hookSec / barSec));
      const peakAmp = isDouyin ? (audio.first_10s_peak ?? audio.first_3s_peak) : audio.first_3s_peak;
      const peakDb = formatAudioDb(peakAmp);
      const rmsDb = formatAudioDb(audio.avg_rms);
      const silencePct = `${Math.round((audio.silence_ratio || 0) * 100)}%`;
      audioBox.innerHTML = `
        <div class="sub-sec-head">
          <div class="sub-sec-title">${svgIcon("wave", 14)}<span>前 ${hookSec} 秒与全片声浪曲线</span></div>
          <span class="wave-legend"><span class="wave-legend-swatch"></span>前 ${hookSec}s 黄金区</span>
        </div>
        <div class="audio-summary-line">${esc(audio.hook_audio_signal)}</div>
        <div class="audio-stats-grid">
          <div class="audio-stat-cell">
            <span class="audio-stat-label">前 ${hookSec}s 峰值</span>
            <span class="audio-stat-val is-brand mono-num">${esc(peakDb)}</span>
          </div>
          <div class="audio-stat-cell">
            <span class="audio-stat-label">全片均响</span>
            <span class="audio-stat-val mono-num">${esc(rmsDb)}</span>
          </div>
          <div class="audio-stat-cell">
            <span class="audio-stat-label">静音占比</span>
            <span class="audio-stat-val mono-num">${esc(silencePct)}</span>
          </div>
          <div class="audio-stat-cell">
            <span class="audio-stat-label">显著音效</span>
            <span class="audio-stat-val mono-num">${spikes.length} 处</span>
          </div>
        </div>
        <div class="audio-bars">
          ${env
            .map((v, i) => {
              const h = Math.max(8, Math.round((v / maxVal) * 100));
              const ts = (i * barSec).toFixed(2);
              return `<div class="audio-bar ${i < hookBars ? "hook-zone" : ""}" data-ts="${ts}" style="height:${h}%" title="点击跳至 ${(i * barSec).toFixed(1)}s · 响度 ${formatAudioDb(v)}"></div>`;
            })
            .join("")}
        </div>
        ${
          spikes.length
            ? `<div class="sfx-chips"><span class="sfx-label">音效跳点</span>${spikes
                .map((sp) => {
                  const ts = Number(sp.timestamp) || 0;
                  return `<button type="button" class="sfx-chip mono-num" data-ts="${ts}" title="${esc(sp.type_label || sp.note || "")}">${esc(sp.time_str)}${sp.short_tag ? ` ${esc(sp.short_tag)}` : ""}</button>`;
                })
                .join("")}</div>`
            : ""
        }`;
      audioBox.classList.remove("hidden");
      audioBox.querySelectorAll(".sfx-chip, .audio-bar").forEach((c) => c.addEventListener("click", () => seekVideo(c.dataset.ts)));
    } else if (audio.reason) {
      audioBox.innerHTML = `<div class="muted-small">音轨检测：${esc(audio.reason)}</div>`;
      audioBox.classList.remove("hidden");
    } else {
      audioBox.classList.add("hidden");
    }

    const trBox = $("transcriptBox");
    const scrollArea = $("studioScrollArea");
    if (scrollArea) scrollArea.scrollTop = 0;
    if (tr.enabled && (tr.segments || []).length) {
      pipState.transcriptItems = tr.segments.map((s, idx) => {
        const st = Number(s.start) || 0;
        const ed = Number(s.end);
        return {
          idx,
          start: st,
          end: Number.isFinite(ed) && ed > st ? ed : st + 2.5,
        };
      });
      trBox.innerHTML = `
        <div class="sub-sec-head">
          <div class="sub-sec-title">${svgIcon("mic", 14)}<span>口播 / 台词时间轴</span></div>
          <span class="tag tag-neutral mono-num">${tr.segments.length} 句</span>
        </div>
        <div class="transcript-list">
          ${tr.segments
            .map(
              (s, idx) => `
            <div class="transcript-seg" data-tr-idx="${idx}" data-ts="${Number(s.start) || 0}" role="button" tabindex="0">
              <span class="transcript-time mono-num">${esc(s.time_str)}</span>
              <span>${esc(s.text)}</span>
            </div>`
            )
            .join("")}
        </div>`;
      trBox.classList.remove("hidden");
      trBox.querySelectorAll(".transcript-seg").forEach((el) => bindSeekActivation(el, el.dataset.ts));
      trBox.querySelector(".transcript-list")?.addEventListener(
        "scroll",
        () => {
          if (Date.now() > pipState.programmaticLeftScrollUntil) {
            pipState.userScrolledLeftUntil = Date.now() + 4500;
          }
        },
        { passive: true }
      );
    } else if (tr.enabled) {
      pipState.transcriptItems = [];
      trBox.innerHTML = `
        <div class="sub-sec-head" style="margin-bottom:0;">
          <div class="sub-sec-title" style="color:var(--ink-2);font-weight:500;">${svgIcon("mute", 14)}<span>无明显人声口播（纯画面 / 音效 / BGM 驱动）</span></div>
        </div>`;
      trBox.classList.remove("hidden");
    } else {
      pipState.transcriptItems = [];
      trBox.classList.add("hidden");
    }
  } else {
    pipState.hasVideo = false;
    pipState.transcriptItems = [];
    resetFloatingVideo({ pause: true, clearSrc: true });
    $("videoDockSlot").classList.add("hidden");
    $("pinFloatingBtn").classList.add("hidden");
    $("mediaStudioCard").classList.add("hidden");
    $("downloadStoryboardLink").classList.add("hidden");
    workspaceGrid.classList.add("no-media-layout");
  }

  // Dynamic Mode Labels & Douyin Overview / Playable Highlights / Comments Rendering
  $("analysisWorkspaceCard")?.classList.toggle("is-douyin-layout", isDouyin);

  const playableList = Array.isArray(report.playable_highlights) ? report.playable_highlights : [];
  const tabPlayBtn = $("tabBtnPlayable");
  const tabSegLbl = $("tabLabelSegments");
  const tabFrmLbl = $("tabLabelFrames");
  const tabLogLbl = $("tabLabelLogic");
  const tabComBtn = $("tabBtnComments");
  if (tabSegLbl) tabSegLbl.textContent = isDouyin ? "前10s与节奏脉络" : "逐段结构拆解";
  if (tabFrmLbl) tabFrmLbl.textContent = isDouyin ? "代表关键帧" : "高价值分镜帧";
  if (tabLogLbl) tabLogLbl.textContent = isDouyin ? "底层起量公式" : "底层跑量逻辑";
  tabPlayBtn?.classList.toggle("hidden", !(isDouyin && playableList.length));
  if ($("tabCountPlayable")) $("tabCountPlayable").textContent = String(playableList.length);
  tabComBtn?.classList.toggle("hidden", !isDouyin);

  if ($("panelSegmentsTitle")) {
    $("panelSegmentsTitle").textContent = isDouyin ? "前 10 秒与全片阶段脉络" : "逐段结构拆解";
  }
  if ($("panelSegmentsDesc")) {
    $("panelSegmentsDesc").textContent = isDouyin
      ? "按全片爽点递进与玩法转折切分阶段（点击时间或缩略图联动左侧视频回放）"
      : "按时间轴拆解画面、声画与买量转化作用";
  }
  if ($("panelFramesTitle")) {
    $("panelFramesTitle").textContent = isDouyin ? "代表关键帧概览" : "高价值分镜帧";
  }
  if ($("panelLogicTitle")) {
    $("panelLogicTitle").textContent = isDouyin ? "去皮后的「底层起量逻辑公式」" : "底层跑量逻辑";
  }
  if ($("panelLogicDesc")) {
    $("panelLogicDesc").textContent = isDouyin
      ? "剥离原片表面剧情，提炼可跨游戏复用的底层起量原理与通用买量骨架（如何融入自家游戏角色交由人工构思）"
      : "前 3 秒完播机制、全片叙事弧线与可复用优化建议";
  }
  if ($("logicHookTitle")) {
    $("logicHookTitle").textContent = isDouyin ? "底层受众爽感心理（利用什么人性？）" : "前 3 秒完播钩子";
  }
  if ($("logicArcTitle")) {
    $("logicArcTitle").textContent = isDouyin ? "长视频完播与节奏升级公式" : "全片起承转合";
  }
  if ($("logicInsightsTitle")) {
    $("logicInsightsTitle").textContent = isDouyin
      ? "可迁移的底层起量逻辑模型（供买量策划与实习生直接套用）"
      : "核心买量洞察与优化建议";
  }

  // Douyin Top Overview Card (Core Catharsis + Golden First 10s + Why High Freedom)
  if (isDouyin) {
    const coreFallback = report.core_logic || {};
    $("douyinSynopsisText").textContent =
      report.core_attraction || report.video_synopsis || (report.flow_chain || []).join(" → ") || "-";
    $("douyinHook10sTop").textContent = report.hook_10s || coreFallback.hook_3s || "-";
    const freeBox = $("douyinHighFreedomBox");
    const freeTitle = $("douyinHighFreedomTitle");
    const freeTxt = $("douyinHighFreedomText");
    if (freeBox && freeTxt) {
      const wf = (report.mechanic_deep_dive || report.why_high_freedom || "").trim();
      if (wf) {
        if (freeTitle) {
          freeTitle.textContent =
            (report.mechanic_deep_dive_title || "").trim() || "为什么观众觉得「自由度高 / 挺好玩」？";
        }
        freeTxt.textContent = wf;
        freeBox.classList.remove("hidden");
      } else {
        freeTxt.textContent = "";
        freeBox.classList.add("hidden");
      }
    }
    const hashRow = $("douyinHashtagsRow");
    const tags = Array.isArray(dyMeta.hashtags) ? dyMeta.hashtags.filter(Boolean) : [];
    if (hashRow) {
      if (tags.length) {
        hashRow.innerHTML = tags.map((t) => `<span class="dy-hash-tag">#${esc(t)}</span>`).join("");
        hashRow.classList.remove("hidden");
      } else {
        hashRow.innerHTML = "";
        hashRow.classList.add("hidden");
      }
    }
  }

  // Douyin Playable & Visual Highlights Cards
  const playGrid = $("playableHighlightsGrid");
  if (playGrid) {
    if (isDouyin && playableList.length) {
      pipState.playableItems = buildPlayableRanges(playableList);
      playGrid.innerHTML = playableList
        .map((ph, idx) => {
          const stSec = Number(ph.start_sec) || 0;
          const tagsHtml = (ph.tags || [])
            .map((t) => `<span class="${classifySegTag(t)}">${esc(t)}</span>`)
            .join("");
          return `
          <div class="playable-card" data-play-idx="${idx}">
            <div class="playable-thumb-box" data-ts="${stSec}" role="button" tabindex="0" title="点击跳转回放该好玩段落">
              ${ph.frame_url ? `<img src="${esc(ph.frame_url)}" alt="${esc(ph.title)}" loading="lazy" />` : ""}
              <span class="playable-time-badge mono-num">${esc(ph.time_range || "")}</span>
              <span class="seg-play-badge" aria-hidden="true">${svgIcon("play", 10)}</span>
            </div>
            <div class="playable-body">
              <div class="playable-head">
                <span class="playable-idx mono-num">亮点 ${String(idx + 1).padStart(2, "0")}</span>
                <span class="playable-title" data-ts="${stSec}" role="button" tabindex="0" title="点击跳转回放该好玩段落">${esc(ph.title)}</span>
                ${tagsHtml}
              </div>
              <div class="playable-detail-row">
                <span class="seg-k seg-k-vis">画面与玩法</span>
                <span class="seg-v">${esc(ph.design_detail)}</span>
              </div>
              <div class="playable-detail-row">
                <span class="seg-k seg-k-aud">吸睛与启发</span>
                <span class="seg-v">${esc(ph.why_fun)}</span>
              </div>
            </div>
          </div>`;
        })
        .join("");
      playGrid.querySelectorAll("[data-ts]").forEach((el) => bindSeekActivation(el, el.dataset.ts));
    } else {
      pipState.playableItems = [];
      playGrid.innerHTML = "";
    }
  }

  // Douyin Hot Comments & Fun Memes Section
  const hotComments = Array.isArray(dyMeta.hot_comments) ? dyMeta.hot_comments : [];
  const cmInsights = report.comment_insights || {};
  const funPoints = Array.isArray(cmInsights.fun_points) ? cmInsights.fun_points : [];
  if ($("tabCountComments")) {
    $("tabCountComments").textContent = String(hotComments.length || funPoints.length || 0);
  }
  if (isDouyin) {
    const totalBadge = $("hotCommentsTotalBadge");
    if (totalBadge) {
      if (dyMeta.comment_count != null || hotComments.length) {
        const totalStr = dyMeta.comment_count != null ? `全网评论 ${formatCnCount(dyMeta.comment_count)} · ` : "";
        totalBadge.textContent = `${totalStr}采样热评 ${hotComments.length} 条`;
        totalBadge.classList.remove("hidden");
      } else {
        totalBadge.classList.add("hidden");
      }
    }

    const vibeBar = $("commentVibeBar");
    if (vibeBar) {
      if (cmInsights.vibe_summary) {
        vibeBar.innerHTML = `${svgIcon("comment", 14)}<div><span class="comment-vibe-label">评论区整体风向：</span>${esc(cmInsights.vibe_summary)}</div>`;
        vibeBar.classList.remove("hidden");
      } else {
        vibeBar.classList.add("hidden");
      }
    }

    const fpList = $("commentFunPointsList");
    if (fpList) {
      if (funPoints.length) {
        fpList.innerHTML = funPoints.map((fp, idx) => renderInsightCard(fp, idx)).join("");
      } else {
        fpList.innerHTML = `<div class="muted-small">暂未提炼到高赞评论梗点（若未抓取到评论，可在提示栏登录抖音会话后重跑）。</div>`;
      }
    }

    const sampleWrap = $("hotCommentsSampleWrap");
    const sampleGrid = $("hotCommentsGrid");
    if (sampleWrap && sampleGrid) {
      if (hotComments.length) {
        sampleGrid.innerHTML = hotComments
          .slice(0, 12)
          .map((cm, idx) => {
            const replies = Array.isArray(cm.top_replies) ? cm.top_replies : [];
            const repliesHtml = replies.length
              ? `<div class="hc-replies">${replies
                  .slice(0, 2)
                  .map(
                    (rp) =>
                      `<div class="hc-reply-item"><span class="hc-reply-user">${esc(rp.user || "网友")}：</span>${esc(rp.text || "")}</div>`
                  )
                  .join("")}</div>`
              : "";
            return `
            <div class="hot-comment-card">
              <div class="hc-top">
                <div class="hc-user-wrap">
                  <span class="hc-rank mono-num ${idx < 3 ? "is-top3" : ""}">TOP ${idx + 1}</span>
                  <span class="hc-user">${esc(cm.user || "抖音网友")}</span>
                  ${cm.ip ? `<span class="hc-ip">${esc(cm.ip)}</span>` : ""}
                </div>
                <span class="hc-likes mono-num">${svgIcon("thumbUp", 11)}<span>${esc(formatCnCount(cm.likes))}</span></span>
              </div>
              <div class="hc-text">${esc(cm.text || "")}</div>
              ${repliesHtml}
            </div>`;
          })
          .join("");
        sampleWrap.classList.remove("hidden");
      } else {
        sampleGrid.innerHTML = "";
        sampleWrap.classList.add("hidden");
      }
    }
  }

  // RIGHT PANEL SECTION 1: Flow Chain + Arco Table
  const segments = report.segments || [];
  pipState.parsedSegments = buildParsedSegments(segments);
  $("tabCountSegments").textContent = String(segments.length);

  const flowRaw = report.flow_chain || [];
  const totalDur = Number(media.duration) || 0;
  const chainItems = segments.length
    ? segments.map((s) => ({ label: s.headline, time: s.time_range, start: Number(s.start_sec) || 0 }))
    : flowRaw.map((txt, idx) => {
        const estStart =
          flowRaw.length > 1 && totalDur > 0 ? Number(((idx / flowRaw.length) * totalDur).toFixed(1)) : 0;
        return { label: txt, time: "", start: estStart };
      });

  $("flowChainBar").innerHTML = chainItems
    .map((item, idx) => {
      const startTimeLabel = item.time ? String(item.time).split(/\s*[-–—~至]\s*/)[0].trim() : "";
      return (
        `<span class="flow-step-unit">` +
        `${idx > 0 ? `<span class="flow-arrow" aria-hidden="true">${svgIcon("chevronRight", 12)}</span>` : ""}` +
        `<button type="button" class="flow-node" data-ts="${Number(item.start) || 0}" data-seg-idx="${idx}">` +
        `<span class="seg-live-dot" aria-hidden="true"></span>` +
        `<span class="flow-step-idx mono-num">${String(idx + 1).padStart(2, "0")}</span>` +
        `${startTimeLabel ? `<span class="flow-node-time mono-num">${esc(startTimeLabel)}</span>` : ""}` +
        `<span>${esc(item.label)}</span></button></span>`
      );
    })
    .join("");
  $("flowChainBar").querySelectorAll(".flow-node").forEach((n) => n.addEventListener("click", () => seekVideo(n.dataset.ts)));

  $("segmentsBody").innerHTML = segments
    .map((s, idx) => {
      const startSec = Number(s.start_sec) || 0;
      const tagsHtml = (s.tags || []).length
        ? `<div class="seg-tags">${s.tags.map((t) => `<span class="${classifySegTag(t)}">${esc(t)}</span>`).join("")}</div>`
        : "";
      const hasStructured = Boolean(s.visual_focus || s.audio_focus);
      const visText = s.visual_focus || "";
      const audText = s.audio_focus || "";
      const rawElem = s.key_elements || "";
      const detailNeedsExpand = visText.length > 44 || audText.length > 44 || rawElem.length > 68;
      const detailsHtml = hasStructured
        ? `<div class="seg-detail-grid">
            ${
              visText
                ? `<div class="seg-detail-cell"><span class="seg-k seg-k-vis">${isDouyin ? "情节" : "画面"}</span><span class="seg-detail-text">${esc(visText)}</span></div>`
                : ""
            }
            ${
              audText
                ? `<div class="seg-detail-cell"><span class="seg-k seg-k-aud">声画</span><span class="seg-detail-text">${esc(audText)}</span></div>`
                : ""
            }
          </div>`
        : rawElem
        ? `<div class="seg-detail-cell"><span class="seg-k seg-k-vis">要点</span><span class="seg-detail-text">${esc(rawElem)}</span></div>`
        : "";

      return `
      <div class="seg-card seg-row" data-seg-idx="${idx}">
        <div class="seg-card-media">
          <div class="seg-time mono-num" data-ts="${startSec}" role="button" tabindex="0" title="点击跳转视频回放">
            <span class="seg-live-dot" aria-hidden="true"></span>
            <span>${esc(s.time_range)}</span>
          </div>
          ${
            s.frame_url
              ? `<div class="seg-thumb-box" data-ts="${startSec}" role="button" tabindex="0" title="点击跳转视频回放"><img class="seg-thumb" src="${esc(s.frame_url)}" alt="" loading="lazy" /><span class="seg-play-badge" aria-hidden="true">${svgIcon("play", 10)}</span></div>`
              : ""
          }
        </div>
        <div class="seg-card-main">
          <div class="seg-card-head">
            <span class="seg-step-num mono-num">${String(idx + 1).padStart(2, "0")}</span>
            <span class="seg-headline-title" data-ts="${startSec}" role="button" tabindex="0" title="点击跳转视频回放">${esc(s.headline)}</span>
            ${tagsHtml}
            ${
              detailNeedsExpand
                ? `<button type="button" class="seg-card-expand-btn" data-toggle-seg-expand="${idx}">展开细节</button>`
                : ""
            }
          </div>
          ${
            s.logic_role
              ? `<div class="seg-logic-callout">
                  <span class="seg-logic-k">${isDouyin ? "起量作用" : "转化重点"}</span>
                  <span class="seg-logic-v">${esc(s.logic_role)}</span>
                </div>`
              : ""
          }
          ${detailsHtml}
        </div>
      </div>`;
    })
    .join("");
  $("segmentsBody").querySelectorAll("[data-ts]").forEach((el) => bindSeekActivation(el, el.dataset.ts));
  $("segmentsBody").querySelectorAll("[data-toggle-seg-expand]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const card = btn.closest(".seg-card");
      if (!card) return;
      const expanded = card.classList.toggle("is-expanded");
      btn.textContent = expanded ? "收起细节" : "展开细节";
    });
  });

  // RIGHT PANEL SECTION 2: High-Value Keyframes
  renderFilmstripGrid(record);

  // RIGHT PANEL SECTION 3: Core Buying Logic / Douyin Transferable Viral Formulas
  const core = report.core_logic || {};
  if (isDouyin) {
    $("logicHook3s").textContent = report.user_psychology || core.overall_flow || "-";
    $("logicOverallFlow").textContent = report.pacing_formula || report.hook_10s || core.hook_3s || "-";
    const formulas = Array.isArray(report.viral_formulas) ? report.viral_formulas : [];
    if (formulas.length) {
      $("logicWhyList").innerHTML = formulas
        .map(
          (vf, idx) => `
          <div class="viral-formula-card">
            <div class="vf-head">
              <span class="vf-badge mono-num">公式 ${String(idx + 1).padStart(2, "0")}</span>
              <span class="vf-title">${esc(vf.formula_name)}</span>
            </div>
            <div class="vf-row">
              <span class="seg-k seg-k-vis">底层起量原理</span>
              <span class="seg-v">${esc(vf.core_mechanic)}</span>
            </div>
            <div class="vf-row vf-skeleton-box">
              <span class="seg-k seg-k-aud">通用买量骨架</span>
              <span class="seg-v">${esc(vf.reusable_skeleton)}</span>
            </div>
          </div>`
        )
        .join("");
    } else {
      const viralItems =
        Array.isArray(report.viral_logic) && report.viral_logic.length ? report.viral_logic : core.why_it_works || [];
      $("logicWhyList").innerHTML = viralItems.length
        ? viralItems.map((w, idx) => renderInsightCard(w, idx)).join("")
        : renderInsightCard("-", 0);
    }
  } else {
    $("logicHook3s").textContent = core.hook_3s || "-";
    $("logicOverallFlow").textContent = core.overall_flow || "-";
    const whyItems = core.why_it_works || [];
    $("logicWhyList").innerHTML = whyItems.length
      ? whyItems.map((w, idx) => renderInsightCard(w, idx)).join("")
      : renderInsightCard("-", 0);
  }

  const notesBox = $("geminiNotesBox");
  const rawPre = $("geminiRawPre");
  const rawText = (report.gemini_notes || report.gemini_raw_text || "").trim();
  if (rawText && (report.analysis_source === "gemini_web" || report.analysis_source === "google_ai_studio")) {
    rawPre.textContent = report.gemini_raw_text || rawText;
    notesBox.classList.remove("hidden");
  } else {
    notesBox.classList.add("hidden");
    notesBox.open = false;
  }

  setActiveReportTab("all");
  syncPlaybackUI(0);
  syncPinButtonUI();

  pipState.programmaticPageScrollUntil = Date.now() + 900;
  window.scrollTo({ top: 0, behavior: "smooth" });
}

/* ============================================================
 * Gemini Workflow Actions
 * ============================================================ */
async function copyProPromptForCurrent() {
  const rec = state.currentRecord;
  if (!rec) return;
  if (rec.id && rec.source_label !== "拉片示范") {
    try {
      const res = await fetch(`/api/records/${encodeURIComponent(rec.id)}/prompt`);
      if (res.ok) {
        const data = await res.json();
        if (data.prompt) {
          await copyText(data.prompt, "已复制专业 MP4 多模态拆解 Prompt，可直接粘贴到 Gemini / AI Studio");
          return;
        }
      }
    } catch (err) {
      console.warn("fetch pro prompt failed, fallback:", err);
    }
  }
  if (rec.copyable_prompt) {
    await copyText(rec.copyable_prompt, "已复制专业拆解 Prompt");
  } else {
    showToast("暂无可复制的 Prompt");
  }
}

async function revealCurrentMp4() {
  const rec = state.currentRecord;
  if (!rec || !rec.id) return;
  try {
    const res = await fetch(`/api/records/${encodeURIComponent(rec.id)}/reveal-mp4`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "定位失败");
    showToast("已在访达定位原片 MP4，可直接拖入 Gemini / Google AI Studio");
  } catch (err) {
    showToast(err.message);
  }
}

function openImportGeminiModal() {
  const rec = state.currentRecord;
  if (!rec || !rec.id || rec.source_label === "拉片示范") {
    showToast("请先打开一条实际拉取或上传的素材记录再导入报告");
    return;
  }
  $("importTargetTitle").textContent = rec.title || "未命名素材";
  $("importTargetMatId").textContent = rec.material_id || rec.id;
  $("importTargetRecId").textContent = rec.id;
  $("geminiImportTextarea").value = "";
  $("importGeminiError").classList.add("hidden");
  $("importGeminiModal").classList.remove("hidden");
  setTimeout(() => $("geminiImportTextarea").focus(), 50);
}

async function confirmImportGemini() {
  const rec = state.currentRecord;
  if (!rec || !rec.id) return;
  const rawText = $("geminiImportTextarea").value.trim();
  const errBox = $("importGeminiError");
  if (rawText.length < 10) {
    errBox.textContent = "请先粘贴 Gemini 网页版或 Google AI Studio 返回的完整分析内容。";
    errBox.classList.remove("hidden");
    return;
  }
  const sourceRadio = document.querySelector('input[name="geminiSourcePlatform"]:checked');
  const sourcePlatform = sourceRadio ? sourceRadio.value : "gemini_web";

  const btn = $("confirmImportGeminiBtn");
  btn.disabled = true;
  btn.textContent = "解析并绑定中…";
  errBox.classList.add("hidden");

  try {
    const res = await fetch(`/api/records/${encodeURIComponent(rec.id)}/import-gemini`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ raw_text: rawText, source_platform: sourcePlatform }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "导入解析失败");
    if (data.record?.id) invalidateQuickRecordCache(data.record.id);
    $("importGeminiModal").classList.add("hidden");
    renderReport(data.record);
    showToast(`已成功解析并关联到素材 ID：${data.record.material_id || data.record.id}`);
  } catch (err) {
    errBox.textContent = `导入失败：${err.message}`;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "解析并绑定到当前素材";
  }
}

/* ============================================================
 * Engine Settings Modal
 * ============================================================ */
function syncCodexManualVisibility() {
  const useLocal = $("codexUseLocalInput").checked;
  $("codexManualFields").classList.toggle("hidden", useLocal);
}

async function openSettingsModal() {
  if (!state.isAdmin) {
    showToast("引擎与 API 密钥仅限管理员配置，组员无需设置可直接诊断");
    return;
  }
  try {
    const res = await fetch("/api/settings");
    if (!res.ok) {
      const e = await res.json().catch(() => ({}));
      throw new Error(e.detail || "无权限读取设置");
    }
    const cfg = await res.json();
    const mode = cfg.analysis_mode || "gemini_api";
    if ($("modeSmartDualRadio")) $("modeSmartDualRadio").checked = mode === "smart_dual";
    if ($("modeGeminiApiRadio")) $("modeGeminiApiRadio").checked = mode === "gemini_api";
    $("modeCodexApiRadio").checked = mode === "codex_api";
    $("modeRemoteOllamaRadio").checked = mode === "remote_ollama";
    $("modeGeminiWebRadio").checked = mode === "gemini_web";
    $("ollamaSettingsDetails").open = mode === "remote_ollama";

    // Gemini Native Video API fields
    if ($("geminiModelInput")) $("geminiModelInput").value = cfg.gemini_model || "gemini-3-flash-preview";
    if ($("geminiProxyInput")) $("geminiProxyInput").value = cfg.gemini_proxy || "";
    if ($("geminiApiKeyInput")) {
      $("geminiApiKeyInput").value = "";
      $("geminiApiKeyInput").placeholder = cfg.gemini_has_key
        ? `已保存密钥 ${cfg.gemini_masked_key || ""}（留空保持不变）`
        : "粘贴 Google AI Studio 密钥（AQ. 或 AIza 开头）";
    }
    if ($("geminiApiKeysInput")) {
      $("geminiApiKeysInput").value = "";
      const extraCnt = Math.max(0, Number(cfg.gemini_key_pool_count || 0) - 1);
      $("geminiApiKeysInput").placeholder = extraCnt > 0
        ? `当前密钥池共 ${cfg.gemini_key_pool_count} 个 Key（含 ${extraCnt} 个备用，留空不修改，填 __CLEAR__ 清空备用）`
        : "每行粘贴 1 个备用 Key，40 人高峰并发将自动轮询防 429 限流";
    }
    const gemBanner = $("geminiAutoStatusBanner");
    if (gemBanner) {
      const proxyNote = cfg.gemini_detected_proxy
        ? `已自动识别代理 <code>${esc(cfg.gemini_detected_proxy)}</code>`
        : "直连模式";
      const poolNote = Number(cfg.gemini_key_pool_count || 0) > 1
        ? ` · 密钥池 <strong>${cfg.gemini_key_pool_count} 个 Key 轮询</strong>`
        : "";
      if (cfg.gemini_has_key) {
        gemBanner.innerHTML = `<strong>已就绪：</strong>密钥 <code>${esc(cfg.gemini_masked_key)}</code>${poolNote} · 模型 <code>${esc(cfg.gemini_model || "gemini-3-flash-preview")}</code> · ${proxyNote}<div class="muted-small" style="margin-top:3px;">整支 MP4 原片（动态画面 + 原声音效 + 口播）直传分析，分析完成后自动清理云端临时文件。</div>`;
      } else {
        gemBanner.innerHTML = `<strong>尚未填写密钥：</strong>请在下方粘贴从 Google AI Studio 创建的免费密钥（支持 <code>AQ.</code> 或 <code>AIza</code> 格式）· ${proxyNote}`;
      }
    }
    $("geminiTestResult")?.classList.add("hidden");

    const useLocal = cfg.codex_use_local !== false;
    $("codexUseLocalInput").checked = useLocal;
    $("codexBaseUrlInput").value = cfg.codex_base_url || cfg.codex_local_base_url || "";
    $("codexModelInput").value = cfg.codex_model || cfg.codex_local_model || "";
    $("codexWireApiInput").value = cfg.codex_wire_api || "responses";
    $("codexApiKeyInput").value = "";
    $("codexApiKeyInput").placeholder = cfg.codex_has_custom_key
      ? "已保存自定义 Key（留空保持不变）"
      : "留空将自动复用本机 CC Switch 凭证";

    const banner = $("codexAutoStatusBanner");
    if (cfg.codex_local_detected) {
      banner.innerHTML = `<strong>已自动检测到本机 CC Switch / Codex 活跃配置：</strong>模型 <code>${esc(cfg.codex_local_model)}</code> · 地址 <code>${esc(cfg.codex_local_base_url)}</code><div class="muted-small" style="margin-top:3px;">${esc(cfg.codex_token_hint || "")}</div>`;
    } else {
      banner.innerHTML = `<strong>未检测到本机 ~/.codex/config.toml：</strong>请先在 CC Switch 中启用 Codex 供应商，或取消勾选下方自动同步后手动填写 Base URL 与 Key。`;
    }
    syncCodexManualVisibility();
    $("codexTestResult").classList.add("hidden");

    $("ollamaEnabledInput").checked = Boolean(cfg.ollama_enabled);
    $("ollamaHostInput").value = cfg.ollama_host || "";
    $("ollamaPortInput").value = cfg.ollama_port || 11434;
    $("ollamaModelInput").value = cfg.ollama_model || "qwen3-vl:8b";
    $("batchSizeInput").value = cfg.batch_size || 2;
    $("imgMaxSideInput").value = cfg.image_max_side || 768;
    $("numCtxInput").value = cfg.num_ctx || 4096;
    $("maxRetriesInput").value = cfg.max_retries != null ? cfg.max_retries : 2;
    $("ollamaTestResult").classList.add("hidden");
    $("settingsModal").classList.remove("hidden");
  } catch (err) {
    showToast("读取设置失败：" + err.message);
  }
}

async function testGeminiConnection() {
  const box = $("geminiTestResult");
  const btn = $("testGeminiBtn");
  if (!box || !btn) return;
  btn.disabled = true;
  btn.textContent = "测试中…";
  box.className = "test-result-box test-ok";
  box.textContent = "正在验证 Google AI Studio 密钥与可用 Gemini 视频模型…";
  box.classList.remove("hidden");

  try {
    const res = await fetch("/api/gemini/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        gemini_api_key: $("geminiApiKeyInput")?.value.trim() || "",
        gemini_model: $("geminiModelInput")?.value.trim() || "gemini-3-flash-preview",
        gemini_proxy: $("geminiProxyInput")?.value.trim() || "",
      }),
    });
    const data = await res.json();
    const modelBtns = (data.models || [])
      .map((m) => `<button type="button" class="model-chip mono-num" data-gem-model="${esc(m)}">${esc(m)}</button>`)
      .join("");
    if (data.ok) {
      box.className = "test-result-box test-ok";
      box.innerHTML = `
        <div><strong>Gemini 原生视频接口连接成功：</strong>模型 <code>${esc(data.model)}</code> · 延迟 <span class="mono-num">${esc(data.latency_ms)}ms</span> · 通道 ${esc(data.proxy)}</div>
        ${data.hint ? `<div style="margin-top:4px;">${esc(data.hint)}</div>` : ""}
        ${modelBtns ? `<div class="model-chips"><span class="muted-small" style="align-self:center;">点击切换模型：</span>${modelBtns}</div>` : ""}
      `;
    } else {
      box.className = "test-result-box test-err";
      box.innerHTML = `
        <div><strong>连接未通过：</strong>${esc(data.error || "未知错误")}</div>
        ${modelBtns ? `<div class="model-chips" style="margin-top:6px;"><span class="muted-small" style="align-self:center;">点击改选可用模型：</span>${modelBtns}</div>` : ""}
      `;
    }
    box.querySelectorAll("[data-gem-model]").forEach((chip) => {
      chip.addEventListener("click", () => {
        if ($("geminiModelInput")) $("geminiModelInput").value = chip.dataset.gemModel;
        showToast(`已填入模型：${chip.dataset.gemModel}`);
      });
    });
  } catch (err) {
    box.className = "test-result-box test-err";
    box.innerHTML = `<strong>请求异常：</strong>${esc(err.message)}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "测试连接";
  }
}

async function testCodexConnection() {
  const box = $("codexTestResult");
  const btn = $("testCodexBtn");
  btn.disabled = true;
  btn.textContent = "测试中…";
  box.className = "test-result-box test-ok";
  box.textContent = "正在验证 CC Switch / Codex 旗舰视觉接口连通性…";
  box.classList.remove("hidden");

  try {
    const useLocal = $("codexUseLocalInput").checked;
    const res = await fetch("/api/codex/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        codex_use_local: useLocal,
        codex_base_url: useLocal ? "" : $("codexBaseUrlInput").value.trim(),
        codex_model: useLocal ? "" : $("codexModelInput").value.trim(),
        codex_wire_api: useLocal ? "responses" : $("codexWireApiInput").value.trim() || "responses",
        codex_api_key: useLocal ? "" : $("codexApiKeyInput").value.trim(),
      }),
    });
    const data = await res.json();
    if (data.ok) {
      box.className = "test-result-box test-ok";
      box.innerHTML = `
        <div><strong>旗舰视觉 API 连接成功：</strong>模型 <code>${esc(data.model)}</code> · 延迟 <span class="mono-num">${esc(data.latency_ms)}ms</span> · ${esc(data.base_url)}</div>
        ${data.hint ? `<div style="margin-top:4px;">${esc(data.hint)}</div>` : ""}
      `;
    } else {
      box.className = "test-result-box test-err";
      box.innerHTML = `<strong>连接失败：</strong>${esc(data.error || "未知错误")}`;
    }
  } catch (err) {
    box.className = "test-result-box test-err";
    box.innerHTML = `<strong>请求异常：</strong>${esc(err.message)}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "测试连接";
  }
}

async function testOllamaConnection() {
  const box = $("ollamaTestResult");
  const btn = $("testOllamaBtn");
  btn.disabled = true;
  btn.textContent = "测试中…";
  box.className = "test-result-box test-ok";
  box.textContent = "正在连接远程 Ollama 服务器并拉取已安装模型列表…";
  box.classList.remove("hidden");

  try {
    const res = await fetch("/api/ollama/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ollama_host: $("ollamaHostInput").value.trim(),
        ollama_port: Number($("ollamaPortInput").value || 11434),
        ollama_model: $("ollamaModelInput").value.trim(),
      }),
    });
    const data = await res.json();
    if (data.ok) {
      const modelBtns = (data.models || [])
        .map(
          (m) =>
            `<button type="button" class="model-chip mono-num" data-model="${esc(m.name)}">${esc(m.name)} (${esc(m.size_gb)}GB)</button>`
        )
        .join("");
      box.className = "test-result-box test-ok";
      box.innerHTML = `
        <div><strong>连接成功：</strong>Ollama v${esc(data.version)} · 延迟 <span class="mono-num">${esc(data.latency_ms)}ms</span> · ${esc(data.base_url)}</div>
        <div style="margin-top:4px;">${esc(data.hint)}</div>
        ${modelBtns ? `<div class="model-chips"><span class="muted-small" style="align-self:center;">点击填入模型：</span>${modelBtns}</div>` : ""}
      `;
      box.querySelectorAll(".model-chip").forEach((chip) => {
        chip.addEventListener("click", () => {
          $("ollamaModelInput").value = chip.dataset.model;
          showToast(`已填入模型：${chip.dataset.model}`);
        });
      });
    } else {
      box.className = "test-result-box test-err";
      box.innerHTML = `<strong>连接失败：</strong>${esc(data.error || "未知错误")}`;
    }
  } catch (err) {
    box.className = "test-result-box test-err";
    box.innerHTML = `<strong>请求异常：</strong>${esc(err.message)}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "测试连接";
  }
}

async function saveSettings() {
  const modeRadio = document.querySelector('input[name="analysisModeRadio"]:checked');
  const analysisMode = modeRadio ? modeRadio.value : "gemini_api";
  const codexUseLocal = $("codexUseLocalInput").checked;
  const rawExtraKeys = $("geminiApiKeysInput")?.value.trim();
  const payload = {
    analysis_mode: analysisMode,
    gemini_api_key: $("geminiApiKeyInput")?.value.trim() || "",
    ...(rawExtraKeys ? { gemini_api_keys: rawExtraKeys } : {}),
    gemini_model: $("geminiModelInput")?.value.trim() || "gemini-3-flash-preview",
    gemini_proxy: $("geminiProxyInput")?.value.trim() || "",
    codex_use_local: codexUseLocal,
    codex_base_url: codexUseLocal ? "" : $("codexBaseUrlInput").value.trim(),
    codex_model: codexUseLocal ? "" : $("codexModelInput").value.trim(),
    codex_wire_api: codexUseLocal ? "responses" : $("codexWireApiInput").value.trim() || "responses",
    codex_api_key: codexUseLocal ? "" : $("codexApiKeyInput").value.trim(),
    ollama_enabled: analysisMode === "remote_ollama" ? $("ollamaEnabledInput").checked : false,
    ollama_host: $("ollamaHostInput").value.trim(),
    ollama_port: Number($("ollamaPortInput").value || 11434),
    ollama_model: $("ollamaModelInput").value.trim() || "qwen3-vl:8b",
    batch_size: Number($("batchSizeInput").value || 2),
    image_max_side: Number($("imgMaxSideInput").value || 768),
    num_ctx: Number($("numCtxInput").value || 4096),
    max_retries: Number($("maxRetriesInput").value || 2),
  };
  const res = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    const modeMsg =
      analysisMode === "gemini_api"
        ? "已保存并切换为 Gemini 原生视频 API 优先模式（使用赠金额度，不消耗 GPT）"
        : analysisMode === "smart_dual"
        ? "已保存并切换为智能托管模式（默认优先走 Gemini API，不消耗 GPT 密钥）"
        : analysisMode === "codex_api"
        ? "已保存并切换为 CC Switch / Codex 手动备用模式"
        : analysisMode === "remote_ollama"
        ? "远程 Ollama 备用设置已保存"
        : "已保存并切换为 Gemini 网页手动导入模式";
    showToast(modeMsg);
    $("settingsModal").classList.add("hidden");
    loadMeta();
  } else {
    showToast("保存失败");
  }
}

/* ============================================================
 * History Drawer
 * ============================================================ */
let __historyReqSeq = 0;
let __historySearchTimer = null;

async function openHistoryDrawer(q = "") {
  if (!state.currentUser) {
    showAuthGateModal("login");
    return;
  }
  $("historyDrawer").classList.remove("hidden");
  const reqSeq = ++__historyReqSeq;
  const scope = state.historyScope || "all";
  const ownerParam = scope === "admin_all" && state.histAuditOwnerId ? `&owner_user_id=${encodeURIComponent(state.histAuditOwnerId)}` : "";
  syncAdminAuditControls();
  const res = await fetch(`/api/history?q=${encodeURIComponent(q)}&scope=${encodeURIComponent(scope)}${ownerParam}`);
  if (reqSeq !== __historyReqSeq) return;
  if (!res.ok) return;
  const data = await res.json();
  if (reqSeq !== __historyReqSeq) return;
  const list = $("historyList");
  if (!data.items || !data.items.length) {
    list.innerHTML = `<div class="muted-small" style="padding:20px;text-align:center;">当前范围下暂无诊断记录</div>`;
    return;
  }
  list.innerHTML = data.items
    .map((item) => {
      const matStr = String(item.material_id || item.id || "");
      const desStr = item.design_id && String(item.design_id) !== matStr ? ` · 设计ID: ${item.design_id}` : "";
      const isBrandBadge =
        item.analysis_type === "douyin_viral" ||
        item.analysis_source === "codex_api" ||
        item.analysis_source === "gemini_api" ||
        item.has_gemini;
      const badgeLabel =
        item.analysis_type === "douyin_viral"
          ? "抖音爆款"
          : item.analysis_source === "codex_api"
          ? "旗舰AI"
          : item.analysis_source === "gemini_api" || item.has_gemini
          ? "Gemini"
          : item.analysis_source === "remote_ollama"
          ? "Ollama"
          : "拉片";
      const visCls = item.visibility === "private" ? "is-private" : item.visibility === "team" ? "is-team" : "is-public";
      const visLbl = item.visibility_label || "全组公开";
      const ownerTag = item.owner_name ? ` · ${item.owner_name}` : "";
      return `
    <div class="history-item" data-id="${esc(item.id)}">
      ${
        item.thumb_url
          ? `<img class="history-thumb" src="${esc(item.thumb_url)}" alt="" />`
          : `<div class="history-thumb">${svgIcon("video", 18)}</div>`
      }
      <div class="history-body">
        <div class="history-badge-row">
          <span class="history-mini-badge ${isBrandBadge ? "badge-brand" : "badge-local"}">${badgeLabel}</span>
          <span class="vis-pill ${visCls}">${esc(visLbl)}</span>
          <span class="history-title">${esc(item.title)}</span>
        </div>
        <div class="history-sub mono-num">ID: ${esc(matStr)}${esc(desStr)}${esc(ownerTag)} · ${esc(item.flow_preview || item.created_at)}</div>
      </div>
      ${
        item.can_edit
          ? `<button type="button" class="history-del-btn" data-del-id="${esc(item.id)}" title="删除该条历史记录" aria-label="删除该条历史记录">${svgIcon("trash", 14)}</button>`
          : ""
      }
    </div>`;
    })
    .join("");
  list.querySelectorAll(".history-item").forEach((el) => {
    el.addEventListener("click", async (e) => {
      if (e.target.closest(".history-del-btn")) return;
      const navSeq = ++__viewNavSeq;
      state.activeBatchContext = null;
      const r = await fetch(`/api/history/${encodeURIComponent(el.dataset.id)}`);
      if (!r.ok || navSeq !== __viewNavSeq) return;
      const rec = await r.json();
      if (navSeq !== __viewNavSeq) return;
      $("historyDrawer").classList.add("hidden");
      renderReport(rec);
    });
  });
  list.querySelectorAll(".history-del-btn").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (btn.dataset.confirming !== "1") {
        btn.dataset.confirming = "1";
        btn.classList.add("is-confirming");
        btn.textContent = "确认删";
        btn.title = "再次点击确认删除";
        clearTimeout(btn.__confirmTimer);
        btn.__confirmTimer = setTimeout(() => {
          btn.dataset.confirming = "0";
          btn.classList.remove("is-confirming");
          btn.innerHTML = svgIcon("trash", 14);
          btn.title = "删除该条历史记录";
        }, 2800);
        return;
      }
      clearTimeout(btn.__confirmTimer);
      btn.disabled = true;
      const delId = btn.dataset.delId;
      try {
        const r = await fetch(`/api/history/${encodeURIComponent(delId)}`, {
          method: "DELETE",
          headers: DELETE_AUTH_HEADERS,
        });
        if (!r.ok) {
          const d = await r.json().catch(() => ({}));
          throw new Error(d.detail || `删除失败 (HTTP ${r.status})`);
        }
        invalidateQuickRecordCache(delId);
        closeQuickInspectWin({ recordId: delId });
        showToast("已删除该条历史记录");
        loadHomeRecentHistory();
        openHistoryDrawer($("historySearchInput")?.value || "");
        if (state.currentRecord && state.currentRecord.id === delId) {
          state.currentRecord = null;
          if (!$("reportSection")?.classList.contains("hidden")) {
            $("brandHome")?.click();
          }
        } else if (!$("libraryViewSection")?.classList.contains("hidden")) {
          openLibraryView(libState.activeTab || "assets", false);
        } else if (!$("batchViewSection")?.classList.contains("hidden") && state.currentBatch?.id) {
          openBatchView(state.currentBatch.id, false);
        }
      } catch (err) {
        btn.disabled = false;
        btn.dataset.confirming = "0";
        btn.classList.remove("is-confirming");
        btn.innerHTML = svgIcon("trash", 14);
        showToast(err.message || "删除失败");
      }
    });
  });
}

/* ============================================================
 * Batch Collections / Sharing Meeting Mode & Trend Insights
 * ============================================================ */
const __watchedBatchIds = new Set();
const __initiatedBatchIds = new Set();
const __notifiedBatchKeys = new Set();

function getInitiatedBatchesStorageKey(userId = state.currentUser?.id) {
  const uid = String(userId || "").trim();
  return uid ? `xj_initiated_batches:${uid}` : "";
}

function persistInitiatedBatchIds() {
  const key = getInitiatedBatchesStorageKey();
  if (!key) return;
  try {
    const arr = Array.from(__initiatedBatchIds).slice(-30);
    if (arr.length) sessionStorage.setItem(key, JSON.stringify(arr));
    else sessionStorage.removeItem(key);
  } catch {
    // ignore storage failure
  }
}

function hydrateInitiatedBatchIdsForCurrentUser() {
  __initiatedBatchIds.clear();
  const key = getInitiatedBatchesStorageKey();
  if (!key) return;
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      parsed.forEach((id) => {
        const s = String(id || "").trim();
        if (s) __initiatedBatchIds.add(s);
      });
    }
  } catch {
    // ignore storage failure
  }
}

function markBatchInitiatedInThisTab(batchId) {
  const id = String(batchId || "").trim();
  if (!id) return;
  __initiatedBatchIds.add(id);
  persistInitiatedBatchIds();
}

function unmarkBatchInitiatedInThisTab(batchId) {
  const id = String(batchId || "").trim();
  if (!id) return;
  __initiatedBatchIds.delete(id);
  persistInitiatedBatchIds();
}

function clearInitiatedBatchIdsInThisTab() {
  const key = getInitiatedBatchesStorageKey();
  __initiatedBatchIds.clear();
  try {
    if (key) sessionStorage.removeItem(key);
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const k = sessionStorage.key(i);
      if (k && k.startsWith("xj_initiated_batches:")) {
        sessionStorage.removeItem(k);
      }
    }
  } catch {
    // ignore storage failure
  }
}
const __extFetchingItemKeys = new Set();
const __extGlobalQueue = [];
let __extActiveWorkers = 0;
const MAX_EXT_PARALLEL = 2;
let __sharedAudioCtx = null;
let __batchWatchTimer = null;
let __batchDoneBannerTargetId = null;

function defaultTodayBatchName() {
  const d = new Date();
  return `${d.getMonth() + 1}/${d.getDate()} 素材复盘`;
}

function parseBatchInputPreview(rawText) {
  const text = String(rawText || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  if (!text) return [];
  const out = [];
  const seen = new Set();
  const add = (s) => {
    const clean = String(s || "").trim().replace(/^["']|["']$/g, "");
    if (!clean) return;
    const k = clean.toLowerCase();
    if (seen.has(k)) return;
    seen.add(k);
    out.push(clean);
  };
  for (const rawLine of text.split("\n")) {
    const line = rawLine.trim();
    if (!line) continue;
    if (/douyin\.com|iesdouyin\.com/i.test(line)) {
      const urls = line.match(/https?:\/\/[^\s,，、;；]+/g) || [];
      if (urls.length > 1) urls.forEach((u) => add(u.replace(/[.,;!?)'"]+$/, "")));
      else add(line);
      continue;
    }
    if (/https?:\/\//i.test(line)) {
      line.split(/[\s,，、;；\t]+/).forEach((p) => add(p.replace(/[.,;!?)'"]+$/, "")));
      continue;
    }
    if (/^\d{4,10}-\d{4,10}-/.test(line)) {
      add(line);
      continue;
    }
    const toks = line.split(/[,，、;；\t\s]+/).filter(Boolean);
    if (toks.length > 1 && toks.every((t) => /^\d{4,22}$/.test(t))) {
      toks.forEach(add);
    } else if (/[,，、;；\t]/.test(line)) {
      line.split(/[,，、;；\t]+/).forEach((t) => {
        const ts = t.trim();
        if (!ts) return;
        if (/^[\d\s]+$/.test(ts)) ts.split(/\s+/).forEach(add);
        else add(ts);
      });
    } else {
      add(line);
    }
  }
  return out.slice(0, 50);
}

function playBatchDoneChime() {
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    if (!__sharedAudioCtx || __sharedAudioCtx.state === "closed") {
      __sharedAudioCtx = new AC();
    }
    const ctx = __sharedAudioCtx;
    if (ctx.state === "suspended") {
      ctx.resume().catch(() => {});
    }
    const now = ctx.currentTime;
    [523.25, 659.25].forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + i * 0.12);
      gain.gain.setValueAtTime(0.001, now + i * 0.12);
      gain.gain.exponentialRampToValueAtTime(0.08, now + i * 0.12 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.12 + 0.24);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + i * 0.12);
      osc.stop(now + i * 0.12 + 0.26);
    });
  } catch {
    // ignore audio autoplay restriction
  }
}

function notifyBatchCompleted(batch) {
  const key = `${batch.id}:${batch.completed_count}:${batch.failed_count}`;
  if (__notifiedBatchKeys.has(key)) return;
  __notifiedBatchKeys.add(key);

  playBatchDoneChime();
  __batchDoneBannerTargetId = batch.id;
  const titleEl = $("batchDoneTitle");
  const subEl = $("batchDoneSub");
  const banner = $("batchDoneBanner");
  const name = batch.name || "素材合集";
  const failedNote = batch.failed_count > 0 ? `（另有 ${batch.failed_count} 条未成功）` : "";
  if (titleEl) titleEl.textContent = `「${name}」批量诊断已完成`;
  if (subEl) subEl.textContent = `已完成 ${batch.completed_count}/${batch.total_count} 条${failedNote}，点击直接进入分享会趋势总览`;
  banner?.classList.remove("hidden");

  try {
    if ("Notification" in window && Notification.permission === "granted") {
      const n = new Notification(`「${name}」批量诊断已完成`, {
        body: `共 ${batch.completed_count}/${batch.total_count} 条素材已就绪，点击进入工作台查看趋势洞察。`,
      });
      n.onclick = () => {
        window.focus();
        openBatchView(batch.id);
      };
    }
  } catch {
    // non-fatal
  }
}

const __extAuthPausedMap = new Map(); // platform ("mkt" | "zeus") -> { ts, msg }
const EXT_AUTH_PAUSE_TTL_MS = 90000;

function isExtPlatformAuthPaused(platform) {
  const key = platform === "zeus" ? "zeus" : "mkt";
  const rec = __extAuthPausedMap.get(key);
  if (!rec) return false;
  if (Date.now() - rec.ts > EXT_AUTH_PAUSE_TTL_MS) {
    __extAuthPausedMap.delete(key);
    return false;
  }
  return true;
}

function detectExtAuthPlatform(extRes, fallbackSource = "mkt") {
  if (!extRes || extRes.ok) return "";
  const explicitPlat = String(extRes.authPlatform || "").trim().toLowerCase();
  const msg = String(extRes.error || "");
  const isAuthErr =
    Boolean(extRes.authRequired) ||
    /还没登录|未登录|登录态已过期|登录已失效|完成登录|请先在 Chrome 打开.*(?:zeus|market|shouyou)|\/welcome|\/sso/i.test(msg);
  if (!isAuthErr) return "";
  if (explicitPlat === "zeus" || explicitPlat === "mkt") return explicitPlat;
  if (/宙斯|zeus\.corp/i.test(msg)) return "zeus";
  if (/MKT|shouyou\.xy/i.test(msg)) return "mkt";
  return fallbackSource === "zeus" ? "zeus" : "mkt";
}

async function abortQueuedExtTasksForPlatform(platform, pausedErrMsg) {
  const toAbort = [];
  const keep = [];
  for (const t of __extGlobalQueue) {
    const q = String(t.item?.raw_query || "").trim();
    const eff = resolveEffectiveAssetSource(q, t.item?.asset_source || t.assetSource || "auto");
    const tPlat = eff === "zeus" ? "zeus" : "mkt";
    if (tPlat === platform) toAbort.push(t);
    else keep.push(t);
  }
  __extGlobalQueue.length = 0;
  keep.forEach((t) => __extGlobalQueue.push(t));
  if (!toAbort.length) return 0;

  // Mark remaining queued items failed without calling the Chrome extension (prevents multi-tab storm)
  const chunkSize = 6;
  for (let i = 0; i < toAbort.length; i += chunkSize) {
    const slice = toAbort.slice(i, i + chunkSize);
    await Promise.all(
      slice.map(async (t) => {
        try {
          await fetch(`/api/batches/${encodeURIComponent(t.batchId)}/items/${encodeURIComponent(t.item.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "failed", error: pausedErrMsg }),
          });
        } catch {
          // ignore
        } finally {
          __extFetchingItemKeys.delete(t.lockKey);
        }
      })
    );
  }
  return toAbort.length;
}

async function drainExtGlobalQueue() {
  while (__extActiveWorkers < MAX_EXT_PARALLEL && __extGlobalQueue.length > 0) {
    const task = __extGlobalQueue.shift();
    if (!task) break;
    __extActiveWorkers++;
    (async () => {
      const { lockKey, batchId, contentMode, assetSource, item: it } = task;
      try {
        const q = String(it.raw_query || "").trim();
        const effectiveSource = resolveEffectiveAssetSource(q, it.asset_source || assetSource || "auto");
        const taskPlatform = effectiveSource === "zeus" ? "zeus" : "mkt";
        const srcTag = effectiveSource === "zeus" ? "宙斯" : effectiveSource === "mkt" ? "MKT" : "双后台";

        // Circuit breaker: if this platform just failed auth, fail fast without invoking extension
        if (isExtPlatformAuthPaused(taskPlatform)) {
          await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              status: "failed",
              error: `${srcTag}登录态已失效，已自动暂停批量拉片（避免反复弹出登录页）；请先完成登录后点「重试未成功」`,
            }),
          });
          return;
        }

        await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "processing", stage: `伴侣正在从${srcTag}拉取原片并上传并发队列…` }),
        });

        const pastedUrl = extractFirstUrl(q);
        const isMktListUrl = Boolean(pastedUrl && /market\.shouyou\.xy\.com\/file\/video_list/i.test(pastedUrl));
        const isMktDirectUrl = Boolean(pastedUrl && isStrictMktUrl(pastedUrl) && !isMktListUrl);
        const isZeusDirectUrl = Boolean(pastedUrl && isStrictZeusUrl(pastedUrl));
        const formFields = {
          query: q,
          content_mode: contentMode || "auto",
          asset_source: effectiveSource,
          batch_id: batchId,
          batch_item_id: it.item_id,
        };
        const extRes = isMktDirectUrl || isZeusDirectUrl
          ? await callExtensionFetchAndAnalyze(pastedUrl, formFields, effectiveSource)
          : await callExtensionMktSearchAndAnalyze(q, formFields, effectiveSource);

        const resolvedPlatRaw = String((extRes && extRes.resolvedPlatform) || "").trim().toLowerCase();
        const clearPausedPlat =
          resolvedPlatRaw === "mkt" || resolvedPlatRaw === "zeus"
            ? resolvedPlatRaw
            : effectiveSource === "mkt" || effectiveSource === "zeus"
            ? effectiveSource
            : "";

        if (extRes && extRes.ok && extRes.job && extRes.job.cached_hit && extRes.job.record) {
          if (clearPausedPlat) __extAuthPausedMap.delete(clearPausedPlat);
          await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              record_id: extRes.job.record.id,
              cached_hit: true,
              status: "completed",
            }),
          });
        } else if (extRes && extRes.ok && extRes.job && extRes.job.job_id) {
          if (clearPausedPlat) __extAuthPausedMap.delete(clearPausedPlat);
          await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              job_id: extRes.job.job_id,
              status: "queued",
              stage: `原片已传至公司主机，${state.maxWorkers || 6} 路公平并发队列处理中…`,
            }),
          });
        } else if (extRes && extRes.ok && extRes.record) {
          if (clearPausedPlat) __extAuthPausedMap.delete(clearPausedPlat);
          await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              record_id: extRes.record.id,
              status: "completed",
            }),
          });
        } else {
          const authPlat = detectExtAuthPlatform(extRes, taskPlatform);
          const errMsg = (extRes && extRes.error) || `${srcTag} 伴侣拉片失败`;
          let alreadyPaused = false;
          let platLabel = "";
          let pauseMsg = "";
          if (authPlat) {
            // Set circuit breaker synchronously BEFORE awaiting /bind to close the pre-await concurrency race!
            alreadyPaused = isExtPlatformAuthPaused(authPlat);
            platLabel = authPlat === "zeus" ? "宙斯后台" : "MKT 后台";
            pauseMsg = `${platLabel}登录已失效，已自动暂停批量拉片（避免反复弹出登录页）；请先完成登录后点「重试未成功」`;
            __extAuthPausedMap.set(authPlat, { ts: Date.now(), msg: pauseMsg });
          }
          await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              status: "failed",
              error: errMsg,
            }),
          });
          if (authPlat) {
            const abortedCnt = await abortQueuedExtTasksForPlatform(authPlat, pauseMsg);
            if (!alreadyPaused) {
              showToast(
                abortedCnt > 0
                  ? `检测到 ${platLabel} 未登录，已自动暂停剩余 ${abortedCnt} 条拉片（仅保留 1 个登录页）。完成登录后点「重试未成功」一键续跑！`
                  : `检测到 ${platLabel} 未登录，请完成登录后点「重试未成功」续跑。`
              );
            }
            refreshWatchedBatchesOnce();
          }
        }
      } catch (err) {
        try {
          await fetch(`/api/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(it.item_id)}/bind`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "failed", error: String(err.message || err) }),
          });
        } catch {
          // ignore
        }
      } finally {
        __extFetchingItemKeys.delete(lockKey);
        __extActiveWorkers = Math.max(0, __extActiveWorkers - 1);
        if (__extGlobalQueue.length > 0) {
          drainExtGlobalQueue();
        } else if (__extActiveWorkers === 0) {
          refreshWatchedBatchesOnce();
        }
      }
    })();
  }
}

async function pumpBatchExtensionItems(batch) {
  if (!batch || !batch.can_edit || !Array.isArray(batch.items)) return;
  if (!__initiatedBatchIds.has(batch.id)) return;
  const extConnected = Boolean(state.extReady || getExtVersion());
  const extSupportsZeus = isExtZeusReady();
  const pendingItems = batch.items.filter((it) => it.status === "pending_ext");
  if (!pendingItems.length || !extConnected) return;

  const pausedItems = [];
  for (const it of pendingItems) {
    const itemSrc = normalizeAssetSource(it.asset_source || batch.asset_source || "auto");
    const itemPlat = itemSrc === "zeus" ? "zeus" : "mkt";
    if (isExtPlatformAuthPaused(itemPlat)) {
      pausedItems.push({ it, itemPlat });
      continue;
    }
    if (!extSupportsZeus) {
      showToast("当前 Chrome 伴侣低于 v1.2.6，请点顶栏「伴侣需升 v1.2.6」更新扩展并刷新页面后重试");
      continue;
    }
    const lockKey = `${batch.id}:${it.item_id}`;
    if (__extFetchingItemKeys.has(lockKey)) continue;
    __extFetchingItemKeys.add(lockKey);
    __extGlobalQueue.push({
      lockKey,
      batchId: batch.id,
      contentMode: batch.content_mode || "auto",
      assetSource: itemSrc,
      item: it,
    });
  }
  if (pausedItems.length) {
    Promise.all(
      pausedItems.map(({ it, itemPlat }) => {
        const platLabel = itemPlat === "zeus" ? "宙斯后台" : "MKT 后台";
        return fetch(`/api/batches/${encodeURIComponent(batch.id)}/items/${encodeURIComponent(it.item_id)}/bind`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            status: "failed",
            error: `${platLabel}登录已失效，已自动暂停批量拉片（避免反复弹出登录页）；请先完成登录后点「重试未成功」`,
          }),
        }).catch(() => {});
      })
    ).then(() => refreshWatchedBatchesOnce());
  }
  drainExtGlobalQueue();
}

function updateTopbarBatchLiveBadge(batches) {
  const pill = $("batchesLiveBadge");
  if (!pill) return;
  const running = (batches || []).filter((b) => b.overall_status === "running" || b.trend_status === "generating");
  if (!running.length) {
    pill.classList.add("hidden");
    pill.textContent = "";
    return;
  }
  const top = running[0];
  if (top.overall_status === "running") {
    pill.textContent = `跑批 ${top.completed_count}/${top.total_count}`;
  } else {
    pill.textContent = "生成趋势中";
  }
  pill.classList.remove("hidden");
}

function ensureBatchWatcherLoop() {
  if (__batchWatchTimer) return;
  __batchWatchTimer = setInterval(refreshWatchedBatchesOnce, 2500);
}

async function refreshWatchedBatchesOnce() {
  try {
    const res = await fetch("/api/batches");
    if (!res.ok) return;
    const data = await res.json();
    const list = data.items || [];
    updateTopbarBatchLiveBadge(list);

    let stillNeedPoll = false;
    for (const b of list) {
      if (b.overall_status === "running" || b.trend_status === "generating") {
        stillNeedPoll = true;
        __watchedBatchIds.add(b.id);
      } else if (__watchedBatchIds.has(b.id)) {
        __watchedBatchIds.delete(b.id);
        notifyBatchCompleted(b);
        loadHomeBatches();
        loadHomeRecentHistory();
      }
    }

    // If user is currently viewing a batch that is active or just updated, refresh its detail view
    const viewingBatch = !$("batchViewSection")?.classList.contains("hidden") && state.currentBatch?.id;
    if (viewingBatch) {
      const curId = state.currentBatch.id;
      const matchSummary = list.find((x) => x.id === curId);
      if (
        matchSummary &&
        (matchSummary.overall_status === "running" ||
          matchSummary.trend_status === "generating" ||
          matchSummary.updated_at !== state.currentBatch.updated_at ||
          matchSummary.completed_count !== state.currentBatch.completed_count ||
          matchSummary.trend_status !== state.currentBatch.trend_status)
      ) {
        const pollNavSeq = __viewNavSeq;
        const dr = await fetch(`/api/batches/${encodeURIComponent(curId)}`);
        if (dr.ok) {
          const dd = await dr.json();
          if (
            dd.batch &&
            pollNavSeq === __viewNavSeq &&
            !$("batchViewSection")?.classList.contains("hidden") &&
            state.currentBatch?.id === curId
          ) {
            renderBatchView(dd.batch, { fromPoll: true });
            if (dd.batch.can_edit && dd.batch.pending_ext_count > 0 && __initiatedBatchIds.has(dd.batch.id)) {
              pumpBatchExtensionItems(dd.batch);
            }
          }
        }
      }
    }

    if (!stillNeedPoll && __watchedBatchIds.size === 0 && __batchWatchTimer) {
      clearInterval(__batchWatchTimer);
      __batchWatchTimer = null;
    }
  } catch {
    // transient poll ignore
  }
}

async function promptRenameBatch(batchId, currentName = "") {
  if (!batchId) return null;
  const nextName = window.prompt(
    "请输入新的合集名称（标准格式：产品-月份渠道用途-姓名，最多 80 字，如：仙侠Demo-11月抖小月度素材复盘-示例负责人）",
    currentName || ""
  );
  if (!nextName || !nextName.trim() || nextName.trim() === (currentName || "").trim()) return null;
  const trimmedName = nextName.trim().slice(0, 80);
  try {
    const r = await fetch(`/api/batches/${encodeURIComponent(batchId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: trimmedName }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      throw new Error(d.detail || "重命名失败");
    }
    const cleanName = String(d.name || (d.batch && d.batch.name) || trimmedName).trim();
    if (state.currentBatch && state.currentBatch.id === batchId) {
      state.currentBatch.name = cleanName;
      if ($("batchViewTitle")) $("batchViewTitle").textContent = cleanName;
    }
    if (state.activeBatchContext && state.activeBatchContext.batchId === batchId) {
      state.activeBatchContext.batchName = cleanName;
      if (state.activeBatchContext.batchRef) state.activeBatchContext.batchRef.name = cleanName;
      if ($("reportBatchNameText")) $("reportBatchNameText").textContent = `分享会合集：${cleanName}`;
    }
    loadHomeBatches();
    if (!$("libraryViewSection")?.classList.contains("hidden")) {
      openLibraryView(libState.activeTab || "batches", false);
    }
    showToast(`已重命名为「${cleanName}」`);
    return cleanName;
  } catch (err) {
    showToast("重命名失败：" + err.message);
    return null;
  }
}

async function loadHomeBatches() {
  const sec = $("homeBatchesSection");
  const grid = $("homeBatchesGrid");
  if (!sec || !grid) return;
  if (!state.batchEnabled || !state.currentUser) {
    sec.classList.add("hidden");
    return;
  }
  try {
    const scope = state.homeBatchScope || "all";
    const ownerParam = scope === "admin_all" && state.homeAuditOwnerId ? `&owner_user_id=${encodeURIComponent(state.homeAuditOwnerId)}` : "";
    syncAdminAuditControls();
    const res = await fetch(`/api/batches?scope=${encodeURIComponent(scope)}${ownerParam}`);
    if (!res.ok) return;
    const data = await res.json();
    const list = data.items || [];
    updateTopbarBatchLiveBadge(list);

    const anyRunning = list.some((b) => b.overall_status === "running" || b.trend_status === "generating");
    if (anyRunning) {
      list.forEach((b) => {
        if (b.overall_status === "running" || b.trend_status === "generating") __watchedBatchIds.add(b.id);
      });
      ensureBatchWatcherLoop();
    }

    if (!list.length) {
      if (scope === "all") {
        sec.classList.add("hidden");
        return;
      }
      grid.innerHTML = `<div class="muted-small" style="grid-column:1/-1;padding:18px;text-align:center;border:1px dashed var(--border);border-radius:var(--radius-card);">当前筛选范围下暂无复盘合集，可切换标签或点击右上角「+ 新建批量合集」。</div>`;
      sec.classList.remove("hidden");
      return;
    }

    const homeBatchById = new Map();
    list.slice(0, 6).forEach((b) => homeBatchById.set(b.id, b));

    grid.innerHTML = list
      .slice(0, 6)
      .map((b) => {
        const statusCls =
          b.overall_status === "running"
            ? "tag-brand"
            : b.overall_status === "completed"
            ? "tag-ok"
            : b.overall_status === "partial_failed"
            ? "tag-warn"
            : "tag-neutral";
        const statusTxt =
          b.overall_status === "running"
            ? `运行中 ${b.completed_count}/${b.total_count}`
            : b.overall_status === "completed"
            ? `${b.completed_count}/${b.total_count} 已完成`
            : `${b.completed_count}/${b.total_count} (异常 ${b.failed_count})`;
        const visCls = b.visibility === "private" ? "is-private" : b.visibility === "team" ? "is-team" : "is-public";
        const visLbl = b.visibility_label || "全组公开";
        const visBadgeHtml = b.can_edit
          ? `<button type="button" class="vis-pill ${visCls} is-editable" data-vis-batch-id="${esc(b.id)}" title="点击修改可见权限（仅自己 / 组内分享 / 全组公开）"><span>${esc(visLbl)}</span><svg class="vis-pill-caret" width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 6.5L8 10l3.5-3.5"/></svg></button>`
          : `<span class="vis-pill ${visCls}">${esc(visLbl)}</span>`;
        const ownerTxt = b.owner_name
          ? `${b.owner_name}${b.owner_team_label ? " · " + b.owner_team_label : ""}`
          : "";
        const thumbs = (b.thumbs || []).slice(0, 4);
        const thumbCells = [];
        for (let i = 0; i < 4; i++) {
          if (thumbs[i]) thumbCells.push(`<img src="${esc(thumbs[i])}" alt="" loading="lazy" />`);
          else thumbCells.push(`<div class="batch-home-thumb-ph">${svgIcon("video", 14)}</div>`);
        }
        const dateStr = String(b.updated_at || b.created_at || "").slice(5, 16);
        return `
        <div class="batch-home-card" data-batch-id="${esc(b.id)}" role="button" tabindex="0">
          <div class="batch-home-top">
            <div class="batch-home-name" title="${esc(b.name)}">${esc(b.name)}</div>
            <div class="batch-home-status-row">
              <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
                ${visBadgeHtml}
                <span class="tag ${statusCls} mono-num">${esc(statusTxt)}</span>
              </div>
              ${
                b.can_edit
                  ? `<div class="batch-card-inline-btns">
                      <button type="button" class="batch-card-rename-btn" data-vis-batch-id="${esc(b.id)}" title="修改可见范围（仅自己 / 组内分享 / 全组公开）">改权限</button>
                      <button type="button" class="batch-card-rename-btn" data-rename-batch-id="${esc(b.id)}" data-rename-batch-name="${esc(b.name)}" title="重命名该复盘合集">重命名</button>
                    </div>`
                  : ""
              }
            </div>
          </div>
          <div class="batch-home-thumbs">${thumbCells.join("")}</div>
          ${
            b.dominant_trend_tag
              ? `<div class="batch-home-trend" title="${esc(b.dominant_trend_tag)}">趋势：${esc(b.dominant_trend_tag)}</div>`
              : `<div class="muted-small">${b.trend_status === "generating" ? "正在生成本批趋势洞察…" : "点击进入分享会合集与趋势洞察"}</div>`
          }
          <div class="batch-home-meta mono-num">
            <span>${esc(ownerTxt || `缓存直调 ${b.cached_count} 条`)}</span>
            <span>${esc(dateStr)}</span>
          </div>
        </div>`;
      })
      .join("");

    grid.querySelectorAll(".batch-home-card").forEach((card) => {
      const open = () => openBatchView(card.dataset.batchId);
      card.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        open();
      });
      card.addEventListener("keydown", (e) => {
        if (e.target.closest("button")) return;
        if (e.key === "Enter" || e.code === "Space") {
          e.preventDefault();
          open();
        }
      });
    });
    grid.querySelectorAll("[data-vis-batch-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const target = homeBatchById.get(btn.dataset.visBatchId);
        if (target) openVisibilityModal("batch", target);
      });
    });
    grid.querySelectorAll("[data-rename-batch-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        promptRenameBatch(btn.dataset.renameBatchId, btn.dataset.renameBatchName || "");
      });
    });
    sec.classList.remove("hidden");
  } catch {
    // non-fatal
  }
}

async function openBatchesDrawer() {
  $("batchesDrawer")?.classList.remove("hidden");
  const listEl = $("batchesDrawerList");
  if (!listEl) return;
  listEl.innerHTML = `<div class="muted-small" style="padding:20px;text-align:center;">加载合集列表中…</div>`;
  try {
    const res = await fetch("/api/batches");
    const data = await res.json();
    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="muted-small" style="padding:24px;text-align:center;">暂无复盘合集，点击上方「+ 新建批量诊断合集」一次贴入多个 ID 后台跑批。</div>`;
      return;
    }
    listEl.innerHTML = items
      .map((b) => {
        const stTxt =
          b.overall_status === "running"
            ? `运行中 ${b.completed_count}/${b.total_count}`
            : `${b.completed_count}/${b.total_count} 条`;
        return `
        <div class="history-item" data-batch-id="${esc(b.id)}">
          ${
            b.thumbs && b.thumbs[0]
              ? `<img class="history-thumb" src="${esc(b.thumbs[0])}" alt="" />`
              : `<div class="history-thumb">${svgIcon("video", 18)}</div>`
          }
          <div class="history-body">
            <div class="history-badge-row">
              <span class="history-mini-badge ${b.overall_status === "running" ? "badge-brand" : "badge-local"} mono-num">${esc(stTxt)}</span>
              <span class="history-title">${esc(b.name)}</span>
            </div>
            <div class="history-sub">${esc(b.dominant_trend_tag || b.note || b.created_at)}</div>
          </div>
        </div>`;
      })
      .join("");
    listEl.querySelectorAll(".history-item").forEach((el) => {
      el.addEventListener("click", () => {
        $("batchesDrawer")?.classList.add("hidden");
        openBatchView(el.dataset.batchId);
      });
    });
  } catch (err) {
    listEl.innerHTML = `<div class="muted-small" style="padding:20px;text-align:center;">加载失败：${esc(err.message)}</div>`;
  }
}

let __precheckTimer = null;
let __precheckSeq = 0;

function appendBatchNeedsManualSource() {
  if (!state.batchModalTargetId) return false;
  const curSrc = normalizeAssetSource(state.currentBatch?.asset_source || "auto");
  return curSrc !== "mkt" && curSrc !== "zeus";
}

async function runBatchPrecheckPreview() {
  const raw = ($("batchRawTextarea")?.value || "").trim();
  const wrap = $("batchPrecheckWrap");
  const sumEl = $("batchPrecheckSummary");
  const chipsEl = $("batchPrecheckChips");
  const parsed = parseBatchInputPreview(raw);
  $("batchParsedCount").textContent = `已识别 ${parsed.length} 条`;

  if (!parsed.length) {
    wrap?.classList.add("hidden");
    return;
  }
  const needAppendSrc = appendBatchNeedsManualSource();
  if (!state.batchModalTargetId || needAppendSrc) {
    const pickedSrc = ($("batchSourceSelect")?.value || "").trim().toLowerCase();
    const pickedMode = ($("batchModeSelect")?.value || "").trim().toLowerCase();
    const missingReq = [];
    if (pickedSrc !== "mkt" && pickedSrc !== "zeus") missingReq.push("素材后台来源（MKT / 宙斯）");
    if (!state.batchModalTargetId && !["auto", "buying_ad", "douyin_viral"].includes(pickedMode)) {
      missingReq.push("拆解模式（三选一）");
    }
    if (missingReq.length) {
      if (wrap && sumEl && chipsEl) {
        sumEl.textContent = `已识别 ${parsed.length} 条 · 请先在上方手动选择必选项：${missingReq.join("、")}，选完后立即精准匹配历史库`;
        chipsEl.innerHTML = "";
        wrap.classList.remove("hidden");
      }
      return;
    }
  }
  const reqSeq = ++__precheckSeq;
  try {
    const mode = state.batchModalTargetId
      ? state.currentBatch?.content_mode || "auto"
      : ($("batchModeSelect")?.value || "").trim();
    const assetSource =
      state.batchModalTargetId && !needAppendSrc
        ? normalizeAssetSource(state.currentBatch?.asset_source || "auto")
        : normalizeAssetSource($("batchSourceSelect")?.value || "");
    const r = await fetch("/api/batches/precheck", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        raw_inputs: raw,
        content_mode: mode,
        asset_source: assetSource,
        batch_id: state.batchModalTargetId || "",
      }),
    });
    if (!r.ok || reqSeq !== __precheckSeq) return;
    const d = await r.json();
    if (reqSeq !== __precheckSeq) return;
    if (!wrap || !sumEl || !chipsEl) return;

    const parts = [];
    if (d.cached_count > 0) parts.push(`自动匹配历史秒调 ${d.cached_count} 条`);
    if (d.new_count > 0) parts.push(`需后台新跑 ${d.new_count} 条`);
    if (d.duplicate_count > 0) parts.push(`自动跳过重复 ${d.duplicate_count} 条`);
    sumEl.textContent = `自动 ID 预匹配结果：${parts.join(" · ") || "无新增素材"}`;
    chipsEl.innerHTML = (d.items || [])
      .map((it) => {
        if (it.state === "cached") {
          return `<span class="precheck-chip is-cached mono-num" title="${esc(it.title || "")}">${esc(it.raw_query)} · 命中历史秒调</span>`;
        }
        if (it.state === "duplicate") {
          return `<span class="precheck-chip is-dup mono-num" title="${esc(it.title || "")}">${esc(it.raw_query)} · 已在组内</span>`;
        }
        return `<span class="precheck-chip is-new mono-num">${esc(it.raw_query)} · 后台新跑</span>`;
      })
      .join("");
    wrap.classList.remove("hidden");
    const extConnected = Boolean(state.extReady || getExtVersion());
    const hasNewBackend = (d.items || []).some(
      (it) => it.state === "new" && !isDouyinText(it.raw_query || "")
    );
    const hostReadyForSrc =
      assetSource === "zeus"
        ? state.zeusHostLoggedIn
        : assetSource === "mkt"
        ? state.mktHostLoggedIn
        : state.mktHostLoggedIn || state.zeusHostLoggedIn;
    $("batchModalExtWarn")?.classList.toggle("hidden", !(hasNewBackend && !extConnected && !hostReadyForSrc));
  } catch {
    // non-fatal preview error
  }
}

function cleanBatchNameSegment(val) {
  return String(val || "")
    .trim()
    .replace(/^-+|-+$/g, "")
    .replace(/-+/g, "·");
}

function closeBatchCreateModal() {
  clearTimeout(__precheckTimer);
  __precheckTimer = null;
  __precheckSeq++;
  closeBatchProdMenu();
  $("batchCreateModal")?.classList.add("hidden");
}

let __prodComboActiveIdx = -1;

function mergeProductOptions(list) {
  const base = ["仙侠Demo", "武侠Demo"];
  const seen = new Set(base);
  const out = [...base];
  for (const item of Array.isArray(list) ? list : []) {
    const clean = cleanBatchNameSegment(item).slice(0, 20).trim();
    if (!clean || clean === "示例旧版" || clean === "示例旧版" || seen.has(clean)) continue;
    seen.add(clean);
    out.push(clean);
  }
  state.productOptions = out;
  return out;
}

async function refreshProductOptions() {
  if (!state.currentUser) return state.productOptions;
  try {
    const r = await fetch("/api/products");
    if (r.ok) {
      const data = await r.json();
      if (Array.isArray(data.products) && data.products.length) {
        mergeProductOptions(data.products);
        const menu = $("batchProdMenu");
        if (menu && !menu.classList.contains("hidden")) {
          renderBatchProdMenu(false);
        }
      }
    }
  } catch {
    // ignore transient network error
  }
  return state.productOptions;
}

function closeBatchProdMenu() {
  const menu = $("batchProdMenu");
  const inp = $("batchProdInput");
  if (menu) menu.classList.add("hidden");
  if (inp) inp.setAttribute("aria-expanded", "false");
  __prodComboActiveIdx = -1;
}

function selectBatchProdOption(val) {
  const inp = $("batchProdInput");
  if (!inp) return;
  inp.value = cleanBatchNameSegment(val).slice(0, 20);
  inp.classList.remove("is-invalid");
  closeBatchProdMenu();
  syncStructuredBatchName();
}

function renderBatchProdMenu(forceShowAll = false) {
  const menu = $("batchProdMenu");
  const inp = $("batchProdInput");
  if (!menu || !inp) return;
  const rawVal = cleanBatchNameSegment(inp.value).slice(0, 20);
  const q = rawVal.toLowerCase();
  const options = Array.isArray(state.productOptions) && state.productOptions.length
    ? state.productOptions
    : ["仙侠Demo", "武侠Demo"];
  const exactExists = options.some((p) => p.toLowerCase() === q);
  const filtered = forceShowAll || !q || exactExists
    ? options
    : options.filter((p) => p.toLowerCase().includes(q));

  const rows = [];
  filtered.forEach((p, idx) => {
    const isSel = rawVal && p === rawVal;
    const tag = idx < 2 && (p === "仙侠Demo" || p === "武侠Demo") ? "常用" : "团队已添加";
    rows.push(
      `<button type="button" class="prod-combo-item${isSel ? " is-selected" : ""}" role="option" data-prod-val="${esc(p)}" aria-selected="${isSel ? "true" : "false"}">` +
        `<span>${esc(p)}</span>` +
        `<span class="prod-combo-item-tag">${esc(tag)}</span>` +
      `</button>`
    );
  });
  if (rawVal && !exactExists) {
    rows.push(
      `<button type="button" class="prod-combo-item prod-combo-new" role="option" data-prod-val="${esc(rawVal)}">` +
        `<span>+ 使用新产品「${esc(rawVal)}」</span>` +
        `<span class="prod-combo-item-tag">提交后自动保存</span>` +
      `</button>`
    );
  }
  rows.push(
    `<div class="prod-combo-hint">可直接点击选择，或输入任意新游戏名（提交后自动沉淀给全组复用）</div>`
  );
  menu.innerHTML = rows.join("");
  __prodComboActiveIdx = -1;
}

function openBatchProdMenu(forceShowAll = false) {
  const menu = $("batchProdMenu");
  const inp = $("batchProdInput");
  if (!menu || !inp) return;
  renderBatchProdMenu(forceShowAll);
  menu.classList.remove("hidden");
  inp.setAttribute("aria-expanded", "true");
}

function populateBatchScopePresets() {
  const dl = $("batchScopePresets");
  if (!dl) return;
  const now = new Date();
  const m = now.getMonth() + 1;
  const prevM = m === 1 ? 12 : m - 1;
  const suggestions = [
    `${m}月抖小月度素材复盘`,
    `${m}月抖小周度素材复盘`,
    `${m}月IOS星广好素材复盘`,
    `${m}月微信小游戏素材复盘`,
    `${prevM}月抖小月度素材复盘`,
  ];
  dl.innerHTML = suggestions.map((s) => `<option value="${esc(s)}"></option>`).join("");
}

function syncStructuredBatchName() {
  const prod = cleanBatchNameSegment($("batchProdInput")?.value);
  const scope = cleanBatchNameSegment($("batchScopeInput")?.value);
  const owner = cleanBatchNameSegment($("batchOwnerInput")?.value);
  const ready = Boolean(prod && scope && owner);
  const fullName = ready ? `${prod}-${scope}-${owner}`.slice(0, 80) : "";

  if ($("batchNameInput")) $("batchNameInput").value = fullName;

  const preview = $("batchNamePreview");
  if (preview) {
    if (ready) {
      preview.textContent = `归档名：${fullName}`;
      preview.title = fullName;
      preview.classList.add("is-ready");
      preview.classList.remove("is-incomplete");
    } else {
      const missing = [];
      if (!prod) missing.push("产品");
      if (!scope) missing.push("月份渠道用途");
      if (!owner) missing.push("负责人姓名");
      preview.textContent = `待补全：${missing.join("、")}`;
      preview.title = "填齐 3 项后自动生成标准归档命名，例如：仙侠Demo-11月抖小月度素材复盘-示例负责人";
      preview.classList.add("is-incomplete");
      preview.classList.remove("is-ready");
    }
  }

  // Auto-align archive category from scope text unless user manually picked one
  // (NOTE: asset backend source & analysis mode are strictly manual choices — never auto-overwritten!)
  const catEl = $("batchCategoryInput");
  if (catEl && catEl.dataset.userTouched !== "1" && scope) {
    if (/月度|月报|整月/.test(scope)) {
      catEl.value = "月度复盘";
    } else if (/竞品/.test(scope)) {
      catEl.value = "竞品拆解";
    } else if (/热点|抖音/.test(scope)) {
      catEl.value = "热点参考";
    } else if (/爆量|好素材/.test(scope)) {
      catEl.value = "爆量好素材";
    } else if (/周/.test(scope)) {
      catEl.value = "周会复盘";
    }
  }

  return { prod, scope, owner, ready, fullName };
}

async function openBatchCreateModal(targetBatchId = null) {
  clearTimeout(__precheckTimer);
  __precheckTimer = null;
  __precheckSeq++;
  state.batchModalTargetId = targetBatchId;
  const isAppend = Boolean(targetBatchId);
  const needAppendSrc = isAppend && appendBatchNeedsManualSource();
  $("batchModalTitle").textContent = isAppend
    ? `向「${state.currentBatch?.name || "当前合集"}」追加素材（自动匹配历史 / 去重）`
    : `新建批量诊断合集（自动匹配历史 ID + 后台 ${state.maxWorkers || 6} 路公平并发）`;
  $("submitBatchModalBtn").textContent = isAppend ? "追加到当前合集并后台诊断" : "开始后台批量诊断";
  $("batchMetaFields").classList.toggle("hidden", isAppend);
  $("batchNoteRow").classList.toggle("hidden", isAppend && !needAppendSrc);
  $("batchSourceSelect")?.closest(".form-row")?.classList.toggle("hidden", isAppend && !needAppendSrc);
  $("batchModeSelect")?.closest(".form-row")?.classList.toggle("hidden", isAppend);
  $("batchCategoryInput")?.closest(".form-row")?.classList.toggle("hidden", isAppend);
  $("batchNoteInput")?.closest(".form-row")?.classList.toggle("hidden", isAppend);

  if (!isAppend) {
    populateBatchScopePresets();
    refreshProductOptions();
    let savedOwner = "";
    try {
      // Purge stale legacy "示例旧版" if present
      const oldProd = localStorage.getItem("xj_batch_prod") || "";
      if (oldProd === "示例旧版" || oldProd === "示例旧版") {
        localStorage.removeItem("xj_batch_prod");
      }
      savedOwner = localStorage.getItem("xj_batch_owner") || "";
    } catch {
      // ignore storage errors
    }
    if ($("batchProdInput")) {
      $("batchProdInput").value = "";
      $("batchProdInput").classList.remove("is-invalid");
    }
    closeBatchProdMenu();
    if ($("batchScopeInput")) {
      $("batchScopeInput").value = "";
      $("batchScopeInput").classList.remove("is-invalid");
    }
    if ($("batchOwnerInput")) {
      $("batchOwnerInput").value = (state.currentUser && state.currentUser.display_name) || savedOwner;
      $("batchOwnerInput").classList.remove("is-invalid");
    }
    $("batchNoteInput").value = "";
    if ($("batchModeSelect")) {
      $("batchModeSelect").value = "";
      $("batchModeSelect").classList.remove("is-invalid");
    }
    if ($("batchSourceSelect")) {
      $("batchSourceSelect").value = "";
      $("batchSourceSelect").dataset.userTouched = "0";
      $("batchSourceSelect").classList.remove("is-invalid");
    }
    if ($("batchCategoryInput")) {
      $("batchCategoryInput").value = "周会复盘";
      $("batchCategoryInput").dataset.userTouched = "0";
    }
    $("batchVisRow")?.classList.remove("hidden");
    setBatchCreateVisibility("private");
    syncStructuredBatchName();
  } else {
    $("batchVisRow")?.classList.add("hidden");
    if (needAppendSrc && $("batchSourceSelect")) {
      $("batchSourceSelect").value = "";
      $("batchSourceSelect").dataset.userTouched = "0";
      $("batchSourceSelect").classList.remove("is-invalid");
    }
  }
  $("batchRawTextarea").value = "";
  $("batchParsedCount").textContent = "已识别 0 条";
  $("batchPrecheckWrap")?.classList.add("hidden");
  $("batchModalExtWarn")?.classList.add("hidden");

  $("batchCreateModal").classList.remove("hidden");
  setTimeout(() => {
    if (!isAppend && $("batchProdInput") && !$("batchProdInput").value) {
      $("batchProdInput").focus();
    } else if (!isAppend && $("batchScopeInput")) {
      $("batchScopeInput").focus();
    } else if (needAppendSrc && $("batchSourceSelect")) {
      $("batchSourceSelect").focus();
    } else {
      $("batchRawTextarea").focus();
    }
  }, 40);
}

async function submitBatchModal() {
  const isAppend = Boolean(state.batchModalTargetId);
  const existingBatchSrc = normalizeAssetSource(state.currentBatch?.asset_source || "auto");
  const needAppendSrc = isAppend && existingBatchSrc !== "mkt" && existingBatchSrc !== "zeus";
  let structuredName = "";
  let chosenSource = "";
  let chosenMode = "";
  if (!isAppend) {
    const parts = syncStructuredBatchName();
    if (!parts.prod || parts.prod === "示例旧版" || parts.prod === "示例旧版") {
      $("batchProdInput")?.classList.add("is-invalid");
      $("batchProdInput")?.focus();
      openBatchProdMenu(true);
      showToast("请先选择或输入「1. 产品」（如：仙侠Demo、武侠Demo或其他游戏名）");
      return;
    }
    if (!parts.scope) {
      $("batchScopeInput")?.classList.add("is-invalid");
      $("batchScopeInput")?.focus();
      showToast("请先填写「2. 月份 + 渠道 + 用途」（如：11月抖小月度素材复盘）");
      return;
    }
    if (!parts.owner) {
      $("batchOwnerInput")?.classList.add("is-invalid");
      $("batchOwnerInput")?.focus();
      showToast("请先填写「3. 负责人姓名」（如：示例负责人），方便团队归档");
      return;
    }
    chosenSource = ($("batchSourceSelect")?.value || "").trim().toLowerCase();
    if (chosenSource !== "mkt" && chosenSource !== "zeus") {
      $("batchSourceSelect")?.classList.add("is-invalid");
      $("batchSourceSelect")?.focus();
      showToast("请先手动选择「素材后台来源」（MKT 后台 / 宙斯后台二选一）");
      return;
    }
    chosenMode = ($("batchModeSelect")?.value || "").trim().toLowerCase();
    if (!["auto", "buying_ad", "douyin_viral"].includes(chosenMode)) {
      $("batchModeSelect")?.classList.add("is-invalid");
      $("batchModeSelect")?.focus();
      showToast("请先手动选择「拆解模式」（智能判别 / 游戏买量广告 / 泛娱乐热点三选一）");
      return;
    }
    structuredName = parts.fullName;
    try {
      localStorage.setItem("xj_batch_owner", parts.owner);
    } catch {
      // ignore storage errors
    }
  } else if (needAppendSrc) {
    chosenSource = ($("batchSourceSelect")?.value || "").trim().toLowerCase();
    if (chosenSource !== "mkt" && chosenSource !== "zeus") {
      $("batchSourceSelect")?.classList.add("is-invalid");
      $("batchSourceSelect")?.focus();
      showToast("当前合集未绑定固定后台，追加素材前请先手动选择「素材后台来源」（MKT 后台 / 宙斯后台二选一）");
      return;
    }
  }

  const rawInputs = $("batchRawTextarea").value.trim();
  if (!rawInputs) {
    showToast("请先粘贴至少 1 个素材 ID 或链接");
    $("batchRawTextarea")?.focus();
    return;
  }

  // Request desktop notification permission quietly on user gesture
  try {
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
  } catch {
    // ignore
  }

  const btn = $("submitBatchModalBtn");
  btn.disabled = true;
  const origText = btn.textContent;
  btn.textContent = "提交中…";

  const extConnected = Boolean(state.extReady || getExtVersion());
  const extSupportsZeus = isExtZeusReady();
  try {
    const url = isAppend
      ? `/api/batches/${encodeURIComponent(state.batchModalTargetId)}/items`
      : "/api/batches";
    const batchAssetSource = isAppend
      ? needAppendSrc
        ? chosenSource
        : existingBatchSrc
      : chosenSource;
    const effectiveClientHasExt = extSupportsZeus;
    const body = isAppend
      ? {
          raw_inputs: rawInputs,
          record_ids: [],
          asset_source: batchAssetSource,
          client_has_ext: effectiveClientHasExt,
        }
      : {
          name: structuredName,
          product: cleanBatchNameSegment($("batchProdInput")?.value).slice(0, 20),
          note: $("batchNoteInput").value.trim(),
          category: $("batchCategoryInput")?.value || "周会复盘",
          raw_inputs: rawInputs,
          record_ids: [],
          content_mode: chosenMode,
          asset_source: batchAssetSource,
          client_has_ext: effectiveClientHasExt,
          visibility: state.batchCreateVis || "private",
          visible_teams: getCheckedTeamsFromContainer($("batchVisTeamChecks")),
        };
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "提交批量合集失败");

    if (Array.isArray(data.products) && data.products.length) {
      mergeProductOptions(data.products);
    } else if (!isAppend) {
      const enteredProd = cleanBatchNameSegment($("batchProdInput")?.value).slice(0, 20);
      if (enteredProd) mergeProductOptions([...(state.productOptions || []), enteredProd]);
    }
    closeBatchCreateModal();
    const batch = data.batch;
    markBatchInitiatedInThisTab(batch.id);
    if (batch.overall_status === "running" || batch.trend_status === "generating") {
      __watchedBatchIds.add(batch.id);
      ensureBatchWatcherLoop();
    }
    loadHomeBatches();
    renderBatchView(batch);
    if (batch.pending_ext_count > 0) {
      if (batchAssetSource === "mkt" || batchAssetSource === "zeus") {
        __extAuthPausedMap.delete(batchAssetSource);
      } else {
        __extAuthPausedMap.clear();
      }
      await resetExtensionAuthCircuit(batchAssetSource);
      pumpBatchExtensionItems(batch);
    }
    const cacheMsg = batch.cached_count > 0 ? `（其中 ${batch.cached_count} 条已秒调历史缓存）` : "";
    showToast(
      batch.overall_status === "running"
        ? `已启动后台批量诊断「${batch.name}」${cacheMsg}，完成后自动提醒`
        : `合集「${batch.name}」全部 ${batch.completed_count} 条已秒级就绪，正在聚合趋势洞察`
    );
  } catch (err) {
    showToast("提交失败：" + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = origText;
  }
}

async function openBatchView(batchId, updateHash = true) {
  if (!batchId) return;
  if (!state.batchEnabled) {
    showToast("当前环境已关闭批量合集功能");
    return;
  }
  stopJobTimers();
  const navSeq = ++__viewNavSeq;
  try {
    const res = await fetch(`/api/batches/${encodeURIComponent(batchId)}`);
    if (navSeq !== __viewNavSeq) return;
    const data = await res.json();
    if (navSeq !== __viewNavSeq) return;
    if (!res.ok) throw new Error(data.detail || "加载合集失败");
    renderBatchView(data.batch);
    if (data.batch.overall_status === "running" || data.batch.trend_status === "generating") {
      __watchedBatchIds.add(data.batch.id);
      ensureBatchWatcherLoop();
    }
    if (data.batch.pending_ext_count > 0 && __initiatedBatchIds.has(data.batch.id)) {
      pumpBatchExtensionItems(data.batch);
    }
    if (updateHash && navSeq === __viewNavSeq) {
      try {
        history.replaceState(null, "", `#batch=${encodeURIComponent(batchId)}`);
      } catch {
        // ignore
      }
    }
  } catch (err) {
    if (navSeq === __viewNavSeq) {
      showToast("打开合集失败：" + err.message);
    }
  }
}

function stripLeadingMaterialIds(raw) {
  let s = String(raw || "").trim();
  while (true) {
    const m = s.match(/^(\d{4,10})\s*[·\-_\s]+(.*)$/);
    if (!m) break;
    const num = Number(m[1]);
    // Preserve 4-digit calendar years (1998..2099) such as "2026 仙侠Demo新春福利"
    if (m[1].length === 4 && num >= 1998 && num <= 2099) break;
    const rest = (m[2] || "").trim();
    if (!rest) break;
    s = rest;
  }
  return s;
}

function shortMaterialName(title, matId = "") {
  let s = stripLeadingMaterialIds(title);
  if (!s) return matId ? `素材 ${matId}` : "未命名素材";
  // Remove common boilerplate prefixes/suffixes so human cue stands out
  s = s.replace(/\.(mp4|mov|webm|mkv)$/i, "");
  s = s.replace(/\b\d{3,4}[x×]\d{3,4}\b/gi, "");
  s = s.replace(/[\(（](外采|通用|横版|竖版|720p|1080p)[\)）]/gi, "");
  s = s.replace(/^IOS星广\d*月好素材\d*[-_—\s]*/i, "");
  s = s.replace(/\s+/g, " ").trim();
  if (s.length > 12) s = s.slice(0, 12) + "…";
  return s || (matId ? `素材 ${matId}` : "未命名素材");
}

function formatCompactMatId(rawId) {
  const s = String(rawId || "").trim();
  if (!s) return "";
  if (/^\d{14,}$/.test(s)) {
    return `抖音·…${s.slice(-6)}`;
  }
  return s;
}

function buildBatchItemLookup(batch) {
  const byKey = new Map();
  const ordered = [];
  const registerKey = (k, info, overwrite = true) => {
    const key = String(k || "").trim();
    if (!key) return;
    if (overwrite || !byKey.has(key)) byKey.set(key, info);
  };
  (batch.items || []).forEach((it, idx) => {
    const info = {
      idx: idx + 1,
      item_id: it.item_id || "",
      record_id: it.record_id || "",
      status: it.status || "",
      material_id: String(it.material_id || "").trim(),
      design_id: String(it.design_id || "").trim(),
      raw_query: String(it.raw_query || "").trim(),
      fullTitle: String(it.title || it.raw_query || "").trim(),
      shortName: shortMaterialName(it.title || it.raw_query || "", it.material_id || it.raw_query || ""),
      thumb_url: it.thumb_url || "",
      duration: it.duration || "",
      audio_mode: it.audio_mode || "",
      hook_preview: it.hook_preview || it.flow_preview || "",
      perf_metrics: it.perf_metrics || null,
      annotations: it.annotations || null,
    };
    ordered.push(info);
    // Support 4..24-digit IDs (MKT/Zeus 5-8 digits AND Douyin 18-20 digit video IDs) + exact record_id/raw_query
    [info.material_id, info.design_id, info.record_id].forEach((k) => {
      if (k) registerKey(k, info, true);
    });
    if (info.raw_query) {
      if (/^\d{4,24}$/.test(info.raw_query)) registerKey(info.raw_query, info, true);
      const qNums = info.raw_query.match(/\d{4,24}/g) || [];
      qNums.forEach((n) => registerKey(n, info, false));
    }
    const mNums = info.fullTitle.match(/\b\d{5,22}\b/g) || [];
    mNums.forEach((n) => registerKey(n, info, false));
  });
  return { byKey, ordered };
}

function resolveBatchItemsFromIds(idList, lookup, fallbackText = "") {
  const found = [];
  const seen = new Set();
  const pushKey = (k) => {
    const raw = String(k || "").trim();
    if (!raw) return;
    const direct = lookup.byKey.get(raw);
    if (direct && direct.record_id && !seen.has(direct.record_id)) {
      seen.add(direct.record_id);
      found.push(direct);
      return;
    }
    const nums = raw.match(/\d{4,24}/g) || [];
    for (const n of nums) {
      const hit = lookup.byKey.get(n);
      if (hit && hit.record_id && !seen.has(hit.record_id)) {
        seen.add(hit.record_id);
        found.push(hit);
      }
    }
  };
  (Array.isArray(idList) ? idList : []).forEach(pushKey);
  if (fallbackText) {
    const nums = String(fallbackText).match(/\b\d{4,24}\b/g) || [];
    nums.forEach(pushKey);
  }
  return found;
}

function renderVisualMaterialChips(items, showGoArrow = false, maxVisible = 4) {
  if (!items || !items.length) return "";
  const hasMore = maxVisible > 0 && items.length > maxVisible;
  const uid = "mc_" + Math.random().toString(36).slice(2, 8);
  const renderOne = (it, hiddenCls = "") => {
    const primaryId = it.design_id || it.material_id || it.raw_query;
    const displayId = formatCompactMatId(primaryId);
    const pm = it.perf_metrics || null;
    const ann = getCachedAnnotations(it.record_id) || it.annotations || null;
    const noteCnt = (ann && ann.comment_count) || 0;
    const tagCnt = (ann && Array.isArray(ann.tags) ? ann.tags.length : 0);
    let perfBadge = "";
    if (pm && (Number(pm.spend || 0) > 0 || Number(pm.pay_amt || 0) > 0 || Number(pm.roi_pct || 0) > 0)) {
      const pCls = pm.is_whale
        ? "is-whale"
        : Number(pm.roi_pct || 0) >= 30
        ? "is-good"
        : Number(pm.roi_pct || 0) < 15
        ? "is-bad"
        : "";
      const spendTxt = fmtCompactYuan(pm.spend);
      const roiTxt = `${Math.round(Number(pm.roi_pct || 0))}%`;
      perfBadge = `<span class="mat-chip-perf ${pCls} mono-num" title="消耗 ${esc(fmtYuan(pm.spend))} · 付费 ${esc(fmtYuan(pm.pay_amt))} · 回本 ${esc(Number(pm.roi_pct || 0).toFixed(1))}%">${esc(spendTxt)}·${esc(roiTxt)}</span>`;
    }
    const noteBadge =
      noteCnt > 0 || tagCnt > 0
        ? `<span class="mat-chip-note-dot mono-num" title="${tagCnt}个标签 · ${noteCnt}条评论">${noteCnt > 0 ? `评${noteCnt}` : `标${tagCnt}`}</span>`
        : "";
    return `
      <button type="button" class="mat-visual-chip ${hiddenCls}" data-jump-rec="${esc(it.record_id)}" data-hover-idx="${it.idx}" ${hiddenCls ? `data-extra-group="${uid}"` : ""} title="ID: ${esc(primaryId)} · 点击新开可拖拽对比小窗（支持同时多开视频对比）">
        ${it.thumb_url ? `<img class="mat-chip-thumb" src="${esc(it.thumb_url)}" alt="" loading="lazy" />` : ""}
        <span class="mat-chip-idx mono-num">#${String(it.idx).padStart(2, "0")}</span>
        <span class="mat-chip-id mono-num">${esc(displayId)}</span>
        <span class="mat-chip-name">${esc(it.shortName)}</span>
        ${perfBadge}
        ${noteBadge}
        ${showGoArrow ? `<span class="mat-chip-go">小窗</span>` : ""}
      </button>`;
  };
  const visibleHtml = (hasMore ? items.slice(0, maxVisible) : items).map((it) => renderOne(it)).join("");
  const extraHtml = hasMore ? items.slice(maxVisible).map((it) => renderOne(it, "hidden")).join("") : "";
  const moreBtn = hasMore
    ? `<button type="button" class="mat-chips-more-btn" data-expand-chips="${uid}" data-more-cnt="${items.length - maxVisible}">+ 其余 ${items.length - maxVisible} 条</button>`
    : "";
  return `<div class="mat-visual-chips">${visibleHtml}${extraHtml}${moreBtn}</div>`;
}

function linkifyBatchText(text, lookup) {
  const raw = String(text || "");
  if (!raw) return "";
  const parts = raw.split(/(\b\d{4,24}\b)/g);
  return parts
    .map((part) => {
      if (/^\d{4,24}$/.test(part)) {
        const hit = lookup.byKey.get(part);
        if (hit && hit.record_id) {
          const disp = formatCompactMatId(part);
          return `<button type="button" class="inline-mat-ref mono-num" data-jump-rec="${esc(hit.record_id)}" data-hover-idx="${hit.idx}" title="ID: ${esc(part)} · 点击看 #${String(hit.idx).padStart(2, "0")} ${esc(hit.fullTitle)}"><span class="inline-mat-idx">#${String(hit.idx).padStart(2, "0")}</span><span>${esc(disp)}</span></button>`;
        }
      }
      return esc(part);
    })
    .join("");
}

function splitConciseSentences(text, maxItems = 3) {
  const s = String(text || "").trim();
  if (!s) return [];
  const raw = s
    .split(/[。！？；;\n]+/)
    .map((x) => x.trim())
    .filter(Boolean);
  return raw.slice(0, maxItems);
}

function showBatchMatHoverPop(targetEl, info) {
  const pop = $("batchMatHoverPop");
  if (!pop || !info) return;
  const idLine = [
    info.material_id ? `视频ID ${info.material_id}` : "",
    info.design_id && info.design_id !== info.material_id ? `设计ID ${info.design_id}` : "",
    info.duration ? `${info.duration}s` : "",
    info.audio_mode || "",
  ]
    .filter(Boolean)
    .join(" · ");
  const pm = info.perf_metrics || null;
  let perfHtml = "";
  if (pm) {
    const roiCls = pm.is_whale ? "is-whale" : Number(pm.roi_pct || 0) >= 30 ? "is-good" : Number(pm.roi_pct || 0) < 15 ? "is-bad" : "";
    const subParts = [
      `付费 ${Number(pm.payers || 0)}人 (${Number(pm.pay_rate_pct || 0).toFixed(1)}%)`,
      `ARPU ¥${Math.round(Number(pm.arpu || 0))}`,
      `次留 ${Number(pm.ret1_pct || 0).toFixed(1)}%`,
    ];
    if (Number(pm.roles || 0) > 0) subParts.push(`${pm.roles}角`);
    perfHtml = `
      <div class="mat-hover-perf">
        <div class="mat-hover-perf-grid mono-num">
          <div class="mat-hover-perf-cell"><span class="mat-hover-perf-k">消耗</span><span class="mat-hover-perf-v">${esc(fmtYuan(pm.spend))}</span></div>
          <div class="mat-hover-perf-cell"><span class="mat-hover-perf-k">付费金额</span><span class="mat-hover-perf-v">${esc(fmtYuan(pm.pay_amt))}</span></div>
          <div class="mat-hover-perf-cell"><span class="mat-hover-perf-k">回本率</span><span class="mat-hover-perf-v ${roiCls}">${esc(Number(pm.roi_pct || 0).toFixed(1))}%</span></div>
        </div>
        <div class="mat-hover-perf-sub mono-num">${esc(subParts.join(" · "))}${pm.is_whale ? " · 撞大R" : ""}${pm.is_fallback_metrics && pm.metrics_source_batch ? ` · 关联自「${esc(pm.metrics_source_batch.slice(0, 12))}」` : ""}</div>
      </div>`;
  }
  const ann = getCachedAnnotations(info.record_id) || info.annotations || null;
  const tagsHtml =
    ann && Array.isArray(ann.tags) && ann.tags.length
      ? `<div class="mat-hover-tags">${ann.tags
          .slice(0, 4)
          .map((t) => `<span class="mat-tag-pill is-${esc(t.color || "blue")}">${esc(t.tag)}</span>`)
          .join("")}</div>`
      : "";
  pop.innerHTML = `
    ${info.thumb_url ? `<img class="mat-hover-thumb" src="${esc(info.thumb_url)}" alt="" />` : ""}
    <div class="mat-hover-body">
      <div class="mat-hover-title">#${String(info.idx).padStart(2, "0")} ${esc(info.fullTitle)}</div>
      ${idLine ? `<div class="mat-hover-meta mono-num">${esc(idLine)}</div>` : ""}
      ${perfHtml}
      ${tagsHtml}
      ${info.hook_preview ? `<div class="mat-hover-hook">${esc(info.hook_preview)}</div>` : ""}
      <div class="mat-hover-cta">点击打开可拖拽对比小窗（支持同时多开视频对比）</div>
    </div>`;
  pop.classList.remove("hidden");

  const r = targetEl.getBoundingClientRect();
  const pw = pop.offsetWidth || 304;
  const ph = pop.offsetHeight || 260;
  let left = r.left;
  if (left + pw > window.innerWidth - 14) left = window.innerWidth - pw - 14;
  if (left < 12) left = 12;
  let top = r.top - ph - 8;
  if (top < 60) top = r.bottom + 8;
  if (top + ph > window.innerHeight - 10) top = Math.max(60, window.innerHeight - ph - 10);
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

function hideBatchMatHoverPop() {
  $("batchMatHoverPop")?.classList.add("hidden");
}

function renderBatchView(batch, { fromPoll = false } = {}) {
  if (!batch) return;
  const prevBatchId = state.currentBatch?.id || "";
  if (!fromPoll) {
    stopJobTimers();
    hideBatchMatHoverPop();
    closeAllActionMenus();
  }
  resetFloatingVideo({ pause: true, clearSrc: false });
  state.currentBatch = batch;
  if (prevBatchId && prevBatchId !== batch.id) {
    state.batchUserTagFilter = "all";
    closeQuickInspectWin({ keepPinned: true });
  }
  (batch.items || []).forEach((it) => {
    if (it.record_id && it.annotations) {
      seedAnnotationsCacheIfMissing(it.record_id, it.annotations);
    }
  });

  $("loadingSection")?.classList.add("hidden");
  $("jobErrorCard")?.classList.add("hidden");
  $("reportSection")?.classList.add("hidden");
  $("libraryViewSection")?.classList.add("hidden");
  setWorkspaceMode("report");
  $("batchViewSection")?.classList.remove("hidden");

  $("batchViewTitle").textContent = batch.name || "素材复盘合集";
  const bCatSel = $("batchCategorySelect");
  if (bCatSel) {
    const bCat = batch.category || "周会复盘";
    if (Array.from(bCatSel.options).some((o) => o.value === bCat)) bCatSel.value = bCat;
  }
  const exportCsvLink = $("exportBatchCsvLink");
  if (exportCsvLink) {
    exportCsvLink.href = `/api/batches/${encodeURIComponent(batch.id)}/export-csv`;
  }
  const pinBtn = $("pinBatchBtn");
  if (pinBtn) {
    const isPinned = Boolean(batch.pinned);
    pinBtn.classList.toggle("is-pinned", isPinned);
    pinBtn.textContent = isPinned ? "已置顶" : "置顶";
  }
  const statusPill = $("batchViewStatusPill");
  if (batch.overall_status === "running") {
    statusPill.textContent = `后台并发中 ${batch.completed_count}/${batch.total_count}`;
    statusPill.className = "tag tag-brand mono-num";
  } else if (batch.overall_status === "completed") {
    statusPill.textContent = `全部完成 · ${batch.completed_count} 条`;
    statusPill.className = "tag tag-ok mono-num";
  } else if (batch.overall_status === "partial_failed") {
    statusPill.textContent = `完成 ${batch.completed_count}/${batch.total_count} · 异常 ${batch.failed_count}`;
    statusPill.className = "tag tag-warn mono-num";
  } else {
    statusPill.textContent = `${batch.total_count} 条素材`;
    statusPill.className = "tag tag-neutral mono-num";
  }

  const srcPill = $("batchViewSourcePill");
  if (srcPill) {
    const srcLabel = formatAssetSourceLabel(batch.asset_source);
    if (srcLabel) {
      srcPill.textContent = srcLabel;
      srcPill.className = batch.asset_source === "zeus" ? "tag tag-brand" : "tag tag-neutral";
      srcPill.classList.remove("hidden");
    } else {
      srcPill.classList.add("hidden");
    }
  }

  const visBadge = $("batchViewVisBadge");
  if (visBadge) {
    const vMode = batch.visibility || "public";
    visBadge.textContent = batch.visibility_label || (vMode === "private" ? "仅自己可见" : vMode === "team" ? "组内分享" : "全组公开");
    visBadge.className = `vis-pill ${vMode === "private" ? "is-private" : vMode === "team" ? "is-team" : "is-public"}`;
  }
  const bAuditBadge = $("batchAuditBadge");
  if (bAuditBadge) {
    bAuditBadge.classList.toggle("hidden", !Boolean(batch && batch.admin_audit_view));
  }
  const ownerTag = $("batchViewOwnerTag");
  if (ownerTag) {
    const oTxt = batch.owner_name
      ? `${batch.owner_name}${batch.owner_team_label ? " · " + batch.owner_team_label : ""}`
      : "";
    if (oTxt) {
      ownerTag.textContent = oTxt;
      ownerTag.classList.remove("hidden");
    } else {
      ownerTag.classList.add("hidden");
    }
  }
  const canEditBatch = Boolean(batch.can_edit);
  $("batchVisSettingsBtn")?.classList.toggle("hidden", !canEditBatch);
  $("renameBatchBtn")?.classList.toggle("hidden", !canEditBatch);
  $("batchCategorySelect")?.classList.toggle("hidden", !canEditBatch);
  $("importBatchMetricsBtn")?.classList.toggle("hidden", !canEditBatch);
  $("refreshBatchTrendBtn")?.classList.toggle("hidden", !canEditBatch);
  $("appendBatchBtn")?.classList.toggle("hidden", !canEditBatch);
  $("pinBatchBtn")?.classList.toggle("hidden", !canEditBatch);
  $("deleteBatchBtn")?.classList.toggle("hidden", !canEditBatch);
  $("reimportBatchMetricsBtn")?.classList.toggle("hidden", !canEditBatch);
  $("clearBatchMetricsBtn")?.classList.toggle("hidden", !canEditBatch);

  $("batchViewMetaLine").textContent = `创建于 ${batch.created_at || "-"} · 共 ${batch.total_count} 条（历史秒调 ${batch.cached_count} 条 · 新跑 ${Math.max(0, batch.completed_count - batch.cached_count)} 条）`;
  const noteEl = $("batchViewNoteLine");
  if (batch.note) {
    noteEl.textContent = batch.note;
    noteEl.classList.remove("hidden");
  } else {
    noteEl.classList.add("hidden");
  }

  // Live progress banner
  const liveBar = $("batchLiveBar");
  const hasPendingExt = Number(batch.pending_ext_count || 0) > 0;
  const isThisTabPumping = __initiatedBatchIds.has(batch.id);
  if (batch.overall_status === "running") {
    liveBar.classList.remove("hidden");
    const activeNum = (batch.running_count || 0) + (batch.pending_ext_count || 0);
    $("batchLiveText").textContent = hasPendingExt
      ? isThisTabPumping
        ? `双后台伴侣正在后台拉取 ${batch.pending_ext_count} 条原片并送入 ${state.maxWorkers || 6} 路公平并发队列（已完成 ${batch.completed_count}/${batch.total_count}）…`
        : `尚有 ${batch.pending_ext_count} 条原片等待浏览器伴侣接管拉取（原发起标签页未处于接管状态，已完成 ${batch.completed_count}/${batch.total_count}；如需在当前页续跑请点右上角「继续拉取待处理」）`
      : `公司主机正在后台 ${state.maxWorkers || 6} 路公平并发诊断 ${activeNum} 条新素材（已完成 ${batch.completed_count}/${batch.total_count}，可随时切换看其他报告，跑完自动提醒）…`;
    const pct = Math.max(4, Math.min(99, Number(batch.progress_pct || 5)));
    $("batchLivePct").textContent = `${pct}%`;
    $("batchLiveFill").style.width = `${pct}%`;
  } else {
    liveBar.classList.add("hidden");
  }

  // Retry failed / resume pending_ext button & ext warning banner
  const extSupportsZeus = isExtZeusReady();
  const retryBtn = $("retryBatchFailedBtn");
  if (retryBtn) {
    const hasFailed = Number(batch.failed_count || 0) > 0;
    const needResumePending = canEditBatch && hasPendingExt && !isThisTabPumping;
    retryBtn.classList.toggle("hidden", !(canEditBatch && (hasFailed || needResumePending)));
    if (hasFailed && needResumePending) {
      retryBtn.textContent = `重试/继续拉取 (${Number(batch.failed_count || 0) + Number(batch.pending_ext_count || 0)})`;
    } else if (hasFailed) {
      retryBtn.textContent = `重试未成功 (${batch.failed_count})`;
    } else if (needResumePending) {
      retryBtn.textContent = `继续拉取待处理 (${batch.pending_ext_count})`;
    } else {
      retryBtn.textContent = "重试未成功";
    }
  }
  const viewExtWarn = $("batchViewExtWarn");
  if (viewExtWarn) {
    const bSrc = normalizeAssetSource(batch.asset_source || "auto");
    const extReadyForBatch = extSupportsZeus;
    const hostReady =
      bSrc === "zeus"
        ? state.zeusHostLoggedIn
        : bSrc === "mkt"
        ? state.mktHostLoggedIn
        : state.mktHostLoggedIn || state.zeusHostLoggedIn;
    const hasFailedBackend = (batch.items || []).some(
      (it) => it.status === "failed" && !isDouyinText(it.raw_query || "")
    );
    viewExtWarn.classList.toggle(
      "hidden",
      !(canEditBatch && (hasFailedBackend || hasPendingExt) && !extReadyForBatch && !hostReady)
    );
  }

  // Refresh trend button state
  const trendBtn = $("refreshBatchTrendBtn");
  if (trendBtn) {
    trendBtn.disabled = batch.completed_count === 0 || batch.trend_status === "generating";
    trendBtn.textContent =
      batch.trend_status === "generating"
        ? "正在生成趋势洞察…"
        : batch.trend_report
        ? batch.trend_stale
          ? "有新素材 · 刷新趋势洞察"
          : "刷新趋势洞察"
        : "生成好素材趋势洞察";
  }

  // Render Local Quantitative KPI Strip
  const stats = batch.local_stats || {};
  const kpiRow = $("batchLocalKpiRow");
  if (kpiRow) {
    if (stats.total > 0) {
      const nonVoPct = Math.round((stats.non_voiceover_count * 100) / Math.max(1, stats.total));
      const vertPct = Math.round((stats.vertical_count * 100) / Math.max(1, stats.total));
      kpiRow.innerHTML = `
        <div class="batch-kpi-box">
          <div class="batch-kpi-label">已拆样本分布</div>
          <div class="batch-kpi-val mono-num">${stats.total} 条</div>
          <div class="batch-kpi-sub">买量 ${stats.buying_ad_count} 条 · 热点 ${stats.douyin_viral_count} 条</div>
        </div>
        <div class="batch-kpi-box">
          <div class="batch-kpi-label">平均时长 / 区间</div>
          <div class="batch-kpi-val mono-num">${stats.avg_duration_sec}s</div>
          <div class="batch-kpi-sub mono-num">${stats.min_duration_sec}s ~ ${stats.max_duration_sec}s</div>
        </div>
        <div class="batch-kpi-box">
          <div class="batch-kpi-label">画幅结构占比</div>
          <div class="batch-kpi-val mono-num">竖屏 ${vertPct}%</div>
          <div class="batch-kpi-sub">竖屏 ${stats.vertical_count} · 横屏 ${stats.horizontal_count}</div>
        </div>
        <div class="batch-kpi-box">
          <div class="batch-kpi-label">声画驱动类型</div>
          <div class="batch-kpi-val mono-num">无口播实机 ${nonVoPct}%</div>
          <div class="batch-kpi-sub">实机音 ${stats.non_voiceover_count} · 口播 ${stats.voiceover_count}</div>
        </div>`;
      kpiRow.classList.remove("hidden");
    } else {
      kpiRow.innerHTML = "";
      kpiRow.classList.add("hidden");
    }
  }

  // Render AI Trend Report Body (preserve active tab & expanded chips during 2.5s polling!)
  const trendTagEl = $("batchTrendTag");
  const trendEngEl = $("batchTrendEngine");
  const trendBody = $("batchTrendBody");
  const tr = batch.trend_report;
  const trendSig = [
    batch.id || "",
    batch.trend_status || "",
    batch.trend_generated_at || "",
    batch.trend_record_signature || "",
    batch.trend_error || "",
    tr ? "1" : "0",
    batch.trend_status === "generating" ? String(batch.completed_count || 0) : "",
    !tr && batch.trend_status !== "generating" ? String(batch.completed_count || 0) : "",
  ].join("|");
  const shouldRenderTrend = trendBody.dataset.trendSig !== trendSig;
  const prevActiveHookTab =
    trendBody.dataset.batchId === batch.id
      ? trendBody.querySelector(".hook-dim-tab.is-active")?.dataset?.hookTab || ""
      : "";

  if (!shouldRenderTrend) {
    // Keep existing trend DOM untouched so active category tab & expanded chips are preserved
  } else if (batch.trend_status === "generating") {
    trendTagEl.textContent = "正在汇总本合集全部素材，提炼好素材流派与下周趋势…";
    trendEngEl.classList.add("hidden");
    trendBody.innerHTML = `<div class="info-banner" style="margin:0;">正在基于已完成的 ${batch.completed_count} 条素材结构、前 3 秒钩子和声画特征生成周会趋势报告（约 5~10 秒）…</div>`;
  } else if (tr) {
    trendTagEl.textContent = tr.dominant_trend_tag || "本批好素材核心趋势";
    if (tr.engine) {
      trendEngEl.textContent = tr.engine;
      trendEngEl.classList.remove("hidden");
    } else {
      trendEngEl.classList.add("hidden");
    }

    const lookup = buildBatchItemLookup(batch);

    // 1. Standard 6-Direction Allocation (Left Panel)
    const allocList =
      Array.isArray(tr.direction_allocation) && tr.direction_allocation.length
        ? tr.direction_allocation
        : Array.isArray(tr.creative_type_distribution)
        ? tr.creative_type_distribution
        : [];
    const distHtml = allocList
      .map((d) => {
        const pct = Math.max(4, Math.min(100, Number(d.ratio_pct || 0)));
        const dName = d.direction || d.type_name || "未分类";
        const idList = d.design_ids || d.material_ids || [];
        const matchedItems = resolveBatchItemsFromIds(idList, lookup, d.why_it_works || "");
        const subTierText =
          !d.sub_breakdown && Array.isArray(d.sub_tiers) && d.sub_tiers.length
            ? d.sub_tiers
                .map((st) => `${st.label || ""}${st.ratio_pct != null ? ` ${st.ratio_pct}%` : st.count != null ? ` ${st.count}条` : ""}`)
                .filter(Boolean)
                .join(" · ")
            : d.sub_breakdown || "";
        return `
        <div class="trend-dist-row">
          <div class="trend-dist-head">
            <span class="trend-dist-name">${esc(dName)}</span>
            <span class="trend-dist-num mono-num">${esc(d.count)} 条 · ${esc(d.ratio_pct)}%</span>
          </div>
          <div class="trend-bar-track"><div class="trend-bar-fill" style="width:${pct}%"></div></div>
          ${subTierText ? `<div class="direction-sub-line">${esc(subTierText)}</div>` : ""}
          ${d.why_it_works ? `<div class="trend-dist-why">${linkifyBatchText(d.why_it_works, lookup)}</div>` : ""}
          ${matchedItems.length ? renderVisualMaterialChips(matchedItems, false, 4) : ""}
        </div>`;
      })
      .join("");

    // 2. Per-Direction Deep Dive & Expansion Ideas (Right Panel — Tabbed so 20-50 items stay super clean!)
    const deepDives = Array.isArray(tr.category_deep_dives) ? tr.category_deep_dives : [];
    const renderDeepDiveRightPanel = () => {
      if (!deepDives.length) {
        return `
          <div class="batch-subpanel-title"><span class="logic-k-bar"></span><span>分大类拆解总结与拓展方向</span></div>
          <div class="muted-small">点右上角「刷新趋势洞察」生成按固定 6 大方向归类的深度总结与画风/人物拓展方向。</div>`;
      }
      const tabsHtml = deepDives
        .map(
          (dd, i) => `
          <button type="button" class="hook-dim-tab ${i === 0 ? "is-active" : ""}" data-hook-tab="dd_${i}" role="tab" aria-selected="${i === 0 ? "true" : "false"}">
            <span>${esc(dd.direction || `方向${i + 1}`)}</span>
            <span class="hook-dim-cnt mono-num">${esc(dd.count || "")}</span>
          </button>`
        )
        .join("");
      const panesHtml = deepDives
        .map((dd, i) => {
          const repItems = resolveBatchItemsFromIds(
            dd.representative_ids || [],
            lookup,
            `${dd.core_formula || ""} ${(dd.expansion_ideas || []).map((e) => e.idea || "").join(" ")}`
          );
          const extRefRe = /团队(?:人物池|画风库|剧情库|参考库|历史验证|武器展示画风库|外部单机\s*RPG\s*融合库)|外部单机\s*RPG\s*融合库|历史验证参考库/i;
          const exps = (Array.isArray(dd.expansion_ideas) ? dd.expansion_ideas : []).filter((ex) => {
            if (!ex || typeof ex !== "object") return false;
            return !extRefRe.test(`${ex.basis || ""} ${ex.idea || ""}`);
          });
          return `
          <div class="hook-dim-pane ${i === 0 ? "" : "hidden"}" data-hook-pane="dd_${i}">
            <div class="hook-dim-caption">严格基于本批实测素材提炼（点击任意素材编号弹出可拖动速览小窗，不离页直接看原片）</div>
            ${dd.core_formula ? `<div class="deep-dive-formula-box"><strong>核心打法：</strong>${linkifyBatchText(dd.core_formula, lookup)}</div>` : ""}
            ${repItems.length ? `<div class="trend-hook-card"><div class="trend-hook-head"><span>代表好素材（点击小窗速览）</span></div>${renderVisualMaterialChips(repItems, true, 6)}</div>` : ""}
            ${
              exps.length
                ? `<div class="deep-dive-exp-list">${exps
                    .map(
                      (ex) => `
                      <div class="deep-dive-exp-row">
                        <span class="deep-dive-exp-dim">${esc(ex.dim || "拓展方向")}</span>
                        <div class="deep-dive-exp-body">
                          <span>${linkifyBatchText(ex.idea || "", lookup)}</span>
                          ${ex.basis ? `<span class="deep-dive-exp-basis">参考依据：${linkifyBatchText(ex.basis, lookup)}</span>` : ""}
                        </div>
                      </div>`
                    )
                    .join("")}</div>`
                : ""
            }
          </div>`;
        })
        .join("");
      return `
        <div class="trend-panel-head-row">
          <div class="batch-subpanel-title"><span class="logic-k-bar"></span><span>分大类总结与拓展方向（20~50 条不杂乱）</span></div>
          <div class="hook-dim-tabs" role="tablist" aria-label="大类切换">${tabsHtml}</div>
        </div>
        ${panesHtml}`;
    };

    // 3. Bottom Row Left: Effective Optimizations (Reusable Intros + Iteration Tactics)
    const opts = Array.isArray(tr.effective_optimizations) ? tr.effective_optimizations : [];
    const optsHtml = opts.length
      ? opts
          .map((op) => {
            const refItems = resolveBatchItemsFromIds(op.design_ids || op.material_ids || [], lookup, op.how_to || "");
            return `
            <div class="trend-hook-card">
              <div class="trend-hook-head">
                <span class="opt-tag-pill">${esc(op.tag || "有效优化")}</span>
                <span style="flex:1;">${esc(op.title || "")}</span>
              </div>
              ${refItems.length ? renderVisualMaterialChips(refItems, false, 4) : ""}
              ${op.how_to ? `<div class="trend-hook-meta" style="color:var(--ink-1);">${linkifyBatchText(op.how_to, lookup)}</div>` : ""}
            </div>`;
          })
          .join("")
      : `<div class="muted-small">点击「刷新趋势洞察」提炼本批高频复用片头与二创优化方式。</div>`;

    // 4. Bottom Row Right: Top Voiceovers + Overall Pacing Note
    const topVoiceovers = Array.isArray(tr.top_voiceovers) ? tr.top_voiceovers : [];
    const nonVoItems = resolveBatchItemsFromIds(
      tr.non_voiceover_material_ids || [],
      lookup,
      tr.non_voiceover_note || ""
    );
    const voCardsHtml = topVoiceovers.length
      ? topVoiceovers
          .map((v) => {
            const refItems = resolveBatchItemsFromIds(
              v.design_ids || v.material_ids || [],
              lookup,
              `${v.quote || ""} ${v.why_good || ""}`
            );
            return `
            <div class="trend-hook-card">
              <div class="trend-hook-head"><span>${esc(v.title || "精选好口播")}</span></div>
              ${v.quote ? `<div class="vo-quote-box">${esc(v.quote)}</div>` : ""}
              ${refItems.length ? renderVisualMaterialChips(refItems, false, 3) : ""}
              ${v.why_good ? `<div class="hook-kv-row"><span class="hook-kv-lbl is-vo">亮点</span><span>${linkifyBatchText(v.why_good, lookup)}</span></div>` : ""}
              ${v.reusable_angle ? `<div class="hook-kv-row"><span class="hook-kv-lbl is-tip">复用</span><span>${linkifyBatchText(v.reusable_angle, lookup)}</span></div>` : ""}
            </div>`;
          })
          .join("")
      : `<div class="muted-small">本批暂无突出可复用的口播金句。</div>`;

    const nonVoBoxHtml =
      tr.non_voiceover_note || nonVoItems.length
        ? `<div class="non-vo-note-box">
            <div><strong>无口播纯画面素材：</strong>${linkifyBatchText(tr.non_voiceover_note || "靠纯实机画面与音效推进。", lookup)}</div>
            ${nonVoItems.length ? renderVisualMaterialChips(nonVoItems, false, 4) : ""}
          </div>`
        : "";

    const pacingNoteHtml = tr.pacing_metrics_note
      ? `<div class="pacing-note-strip"><strong>整体节奏概览：</strong>${linkifyBatchText(tr.pacing_metrics_note, lookup)}</div>`
      : "";

    const riskRefItems = resolveBatchItemsFromIds(
      tr.risk_material_ids || [],
      lookup,
      tr.risk_and_fatigue_alert || ""
    );

    trendBody.innerHTML = `
      ${tr.executive_verdict ? `<div class="batch-verdict-box">${linkifyBatchText(tr.executive_verdict, lookup)}</div>` : ""}
      <div class="batch-trend-cols">
        <div class="batch-subpanel">
          <div class="batch-subpanel-title"><span class="logic-k-bar"></span><span>一、达标素材方向占比（下期产出排期参考）</span></div>
          ${distHtml || `<div class="muted-small">暂无方向占比数据</div>`}
        </div>
        <div class="batch-subpanel">
          ${renderDeepDiveRightPanel()}
        </div>
      </div>
      <div class="batch-trend-cols">
        <div class="batch-subpanel">
          <div class="batch-subpanel-title"><span class="logic-k-bar"></span><span>三、有效优化手段（复用片头 & 二创改法）</span></div>
          ${optsHtml}
        </div>
        <div class="batch-subpanel">
          <div class="batch-subpanel-title"><span class="logic-k-bar"></span><span>四、精选好口播 & 整体节奏</span></div>
          ${pacingNoteHtml}
          ${voCardsHtml}
          ${nonVoBoxHtml}
        </div>
      </div>
      ${
        tr.risk_and_fatigue_alert
          ? `<div class="batch-risk-banner">
              <div><strong>衰退与同质化预警：</strong>${linkifyBatchText(tr.risk_and_fatigue_alert, lookup)}</div>
              ${riskRefItems.length ? renderVisualMaterialChips(riskRefItems, false, 5) : ""}
            </div>`
          : ""
      }
    `;

    // Bind "+ 其余 N 条" expand toggles for large 20-50 item collections
    trendBody.querySelectorAll("[data-expand-chips]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const gid = btn.dataset.expandChips;
        const extras = trendBody.querySelectorAll(`[data-extra-group="${gid}"]`);
        const expanding = btn.dataset.expanded !== "1";
        extras.forEach((el) => el.classList.toggle("hidden", !expanding));
        btn.dataset.expanded = expanding ? "1" : "0";
        btn.textContent = expanding ? "收起" : `+ 其余 ${btn.dataset.moreCnt} 条`;
      });
    });

    // Bind direction tabs inside Right Panel
    trendBody.querySelectorAll("[data-hook-tab]").forEach((tabBtn) => {
      tabBtn.addEventListener("click", () => {
        const target = tabBtn.dataset.hookTab;
        hideBatchMatHoverPop();
        trendBody.querySelectorAll("[data-hook-tab]").forEach((b) => {
          const active = b.dataset.hookTab === target;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-selected", String(active));
        });
        trendBody.querySelectorAll("[data-hook-pane]").forEach((pane) => {
          pane.classList.toggle("hidden", pane.dataset.hookPane !== target);
        });
      });
    });

    // Bind click -> Draggable Quick-Inspect Floating Window (NO page navigation!) + hover preview
    trendBody.querySelectorAll("[data-jump-rec]").forEach((el) => {
      const recId = el.dataset.jumpRec;
      const hIdx = Number(el.dataset.hoverIdx || 0);
      const info = lookup.ordered[hIdx - 1] || null;
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        hideBatchMatHoverPop();
        if (recId) {
          const completedItems = (batch.items || []).filter((it) => it.status === "completed" && it.record_id && !it.missing_record);
          openQuickInspectWin(recId, {
            batch,
            items: completedItems,
            weeklyMap: (tr && tr.material_weekly_briefs) || {},
          });
        }
      });
      if (info) {
        el.addEventListener("mouseenter", () => showBatchMatHoverPop(el, info));
        el.addEventListener("mouseleave", hideBatchMatHoverPop);
        el.addEventListener("focus", () => showBatchMatHoverPop(el, info));
        el.addEventListener("blur", hideBatchMatHoverPop);
      }
    });

    // Restore previously active deep-dive tab if still present on same batch
    if (prevActiveHookTab) {
      const prevBtn = trendBody.querySelector(`[data-hook-tab="${prevActiveHookTab}"]`);
      if (prevBtn) prevBtn.click();
    }
  } else {
    trendTagEl.textContent =
      batch.completed_count >= 1
        ? "点击右上角「生成好素材趋势洞察」即可横向提炼本批规律"
        : "等待本合集素材完成拆解…";
    trendEngEl.classList.add("hidden");
    trendBody.innerHTML = batch.trend_error
      ? `<div class="test-result-box test-err" style="margin:0;">趋势生成提示：${esc(batch.trend_error)}</div>`
      : `<div class="muted-small">${
          batch.completed_count >= 2
            ? "所有素材跑完后会自动触发趋势洞察，也可随时手动点击右上角按钮立即生成。"
            : "建议本合集至少包含 2 条以上已完成素材，以获得更有参考价值的横向趋势研判。"
        }</div>`;
  }
  if (shouldRenderTrend) {
    trendBody.dataset.trendSig = trendSig;
    trendBody.dataset.batchId = batch.id || "";
  }

  // Render Unified UA Performance x AI Tags Dashboard (when Excel/CSV is imported)
  if (state.batchPerfBatchId !== batch.id) {
    state.batchPerfBatchId = batch.id || "";
    state.batchPerfMode = "ex_whale";
    state.batchPerfSort = "default";
    state.batchPerfFilter = "all";
  }
  renderBatchPerfDashboard(batch);

  // Render Collection Material Cards Matrix
  renderBatchItemsMatrix(batch);
}

function safeMediaPlayUrl(rawUrl) {
  const s = String(rawUrl || "").trim();
  if (!s) return "";
  if (s.startsWith("/media/")) return s;
  try {
    const u = new URL(s);
    if (u.protocol === "https:") return u.href;
  } catch {}
  return "";
}

function fmtYuan(val) {
  const n = Number(val || 0);
  if (n >= 10000) return `¥${(n / 10000).toFixed(2)}万`;
  return `¥${Math.round(n).toLocaleString("zh-CN")}`;
}

function roiPillClass(roi, isWhale = false) {
  if (isWhale) return "is-neutral";
  const r = Number(roi || 0);
  if (r >= 30) return "is-good";
  if (r >= 20) return "is-potential";
  if (r < 15) return "is-bad";
  return "is-neutral";
}

function closePerfVideoModal() {
  const modal = $("perfVideoModal");
  if (!modal) return;
  modal.classList.add("hidden");
  const vid = $("perfModalVideo");
  if (vid) {
    try {
      vid.pause();
      vid.removeAttribute("src");
      vid.load();
    } catch {}
  }
}

function openPerfVideoModal(vObj) {
  const modal = $("perfVideoModal");
  if (!modal || !vObj) return;
  const did = String(vObj.design_id || "").trim();
  const playUrl = safeMediaPlayUrl(vObj.local_video_url) || safeMediaPlayUrl(vObj.video_url);
  const rawExternal = safeMediaPlayUrl(vObj.video_url) || playUrl;

  const idPill = $("perfVideoIdPill");
  if (idPill) idPill.textContent = did ? `设计ID ${did}` : "原片预览";

  const tagPill = $("perfVideoTagPill");
  if (tagPill) {
    if (vObj.business_tag) {
      tagPill.textContent = vObj.business_tag;
      tagPill.classList.remove("hidden");
    } else {
      tagPill.classList.add("hidden");
    }
  }

  const whalePill = $("perfVideoWhalePill");
  if (whalePill) {
    if (vObj.is_whale) {
      whalePill.textContent = "撞大R / 极小样本预警";
      whalePill.classList.remove("hidden");
    } else {
      whalePill.classList.add("hidden");
    }
  }

  const titleEl = $("perfVideoModalTitle");
  if (titleEl) titleEl.textContent = vObj.name || vObj.short_name || did || "原片预览";

  const vid = $("perfModalVideo");
  const emptyEl = $("perfModalVideoEmpty");
  if (vid && emptyEl) {
    if (playUrl) {
      vid.classList.remove("hidden");
      emptyEl.classList.add("hidden");
      vid.src = playUrl;
      vid.poster = vObj.thumb_url || "";
      vid.load();
      vid.play().catch(() => {});
    } else {
      vid.classList.add("hidden");
      emptyEl.classList.remove("hidden");
      try { vid.pause(); } catch {}
    }
  }

  const mGrid = $("perfVmMetricsGrid");
  if (mGrid) {
    const boxes = [
      { k: "媒体消耗", v: fmtYuan(vObj.spend) },
      { k: "期内付费金额", v: fmtYuan(vObj.pay_amt) },
      { k: "期内回本率", v: `${Number(vObj.roi_pct || 0).toFixed(1)}%` },
      { k: "期内付费人数 / 率", v: `${Number(vObj.payers || 0)} 人 (${Number(vObj.pay_rate_pct || 0).toFixed(1)}%)` },
      { k: "去重创角数 / ARPU", v: `${Number(vObj.roles || 0)} 角 · ¥${Math.round(Number(vObj.arpu || 0))}` },
      { k: "次日留存 / 3日留存", v: `${Number(vObj.ret1_pct || 0).toFixed(1)}% / ${Number(vObj.ret3_pct || 0).toFixed(1)}%` },
    ];
    mGrid.innerHTML = boxes
      .map(
        (b) => `
        <div class="perf-vm-metric-box">
          <div class="perf-vm-metric-k">${esc(b.k)}</div>
          <div class="perf-vm-metric-v mono-num">${esc(b.v)}</div>
        </div>`
      )
      .join("");
  }

  const whaleNote = $("perfVmWhaleNote");
  if (whaleNote) {
    if (vObj.is_whale && vObj.outlier_reason) {
      whaleNote.textContent = `大R / 极小样本提醒：${vObj.outlier_reason}。请结合创角样本与留存判断，避免直接把单条高回本当作普适爆款模板。`;
      whaleNote.classList.remove("hidden");
    } else {
      whaleNote.classList.add("hidden");
    }
  }

  const sumBox = $("perfVmSummaryBox");
  if (sumBox) {
    if (vObj.plot_summary || vObj.flow_preview) {
      $("perfVmPlotText").textContent = vObj.plot_summary || "";
      $("perfVmFlowText").textContent = vObj.flow_preview ? `镜头节奏：${vObj.flow_preview}` : "";
      sumBox.classList.remove("hidden");
    } else {
      sumBox.classList.add("hidden");
    }
  }

  const toFloatBtn = $("perfVmToFloatBtn");
  if (toFloatBtn) {
    if (vObj.record_id) {
      toFloatBtn.classList.remove("hidden");
      toFloatBtn.onclick = () => {
        closePerfVideoModal();
        const b = state.currentBatch || null;
        const completedItems = b
          ? (b.items || []).filter((it) => it.status === "completed" && it.record_id && !it.missing_record)
          : [];
        openQuickInspectWin(vObj.record_id, {
          batch: b,
          items: completedItems,
          weeklyMap: (b && b.trend_report && b.trend_report.material_weekly_briefs) || {},
          perfMetrics: vObj,
        });
      };
    } else {
      toFloatBtn.classList.add("hidden");
      toFloatBtn.onclick = null;
    }
  }

  const openRepBtn = $("perfVmOpenReportBtn");
  if (openRepBtn) {
    if (vObj.record_id) {
      openRepBtn.classList.remove("hidden");
      openRepBtn.onclick = () => {
        closePerfVideoModal();
        if (state.currentBatch) {
          openRecordFromBatch(state.currentBatch, vObj.record_id);
        } else {
          location.hash = `#history=${encodeURIComponent(vObj.record_id)}`;
        }
      };
    } else {
      openRepBtn.classList.add("hidden");
      openRepBtn.onclick = null;
    }
  }

  const rawLink = $("perfVmOpenRawLink");
  if (rawLink) {
    if (rawExternal) {
      rawLink.href = rawExternal;
      rawLink.classList.remove("hidden");
    } else {
      rawLink.classList.add("hidden");
    }
  }

  modal.classList.remove("hidden");
}

function renderPerfVideoChipHtml(v, keyPrefix) {
  const key = `${keyPrefix}_${v.design_id}`;
  state.perfVideoMap[key] = v;
  const thumbHtml = v.thumb_url
    ? `<img class="perf-vid-chip-thumb" src="${esc(v.thumb_url)}" alt="" loading="lazy" />`
    : `<span class="perf-vid-chip-play" aria-hidden="true">${svgIcon("play", 10)}</span>`;
  const roiCls = roiPillClass(v.roi_pct, Boolean(v.is_whale));
  return `
    <button type="button" class="perf-vid-chip" data-perf-vid-key="${esc(key)}" title="${esc(v.name || v.design_id)} · 点击同屏播放原片">
      ${thumbHtml}
      <strong class="perf-vid-chip-id mono-num">${esc(v.design_id)}</strong>
      <span class="perf-vid-chip-name">${esc(v.short_name || "")}</span>
      <span class="perf-vid-chip-roi ${roiCls} mono-num">${Number(v.roi_pct || 0).toFixed(0)}%</span>
    </button>`;
}

function renderPerfHighlightSegmentsHtml(segments) {
  if (!Array.isArray(segments)) return "";
  return segments
    .map((seg) => {
      const txt = esc(seg && seg.t != null ? seg.t : "");
      if (!txt) return "";
      const tone = seg.tone === "good" || seg.tone === "bad" || seg.tone === "brand" ? ` is-${seg.tone}` : "";
      if (seg.b) {
        return `<strong class="perf-hl-strong${tone}">${txt}</strong>`;
      }
      return txt;
    })
    .join("");
}

function renderBatchPerfDashboard(batch) {
  const sec = $("batchPerfSection");
  const importBtn = $("importBatchMetricsBtn");
  if (!sec) return;

  const dash = batch && batch.perf_dashboard;
  if (!dash || !dash.views) {
    sec.classList.add("hidden");
    if (importBtn) importBtn.textContent = "导入投放数据";
    return;
  }

  if (importBtn) importBtn.textContent = "更新投放数据";
  sec.classList.remove("hidden");
  state.perfVideoMap = {};

  const mode = state.batchPerfMode === "raw" ? "raw" : "ex_whale";
  $("perfModeExWhaleBtn")?.classList.toggle("is-active", mode === "ex_whale");
  $("perfModeExWhaleBtn")?.setAttribute("aria-selected", String(mode === "ex_whale"));
  $("perfModeRawBtn")?.classList.toggle("is-active", mode === "raw");
  $("perfModeRawBtn")?.setAttribute("aria-selected", String(mode === "raw"));

  const metaPill = $("batchPerfMetaPill");
  if (metaPill) {
    const aiCov = dash.ai_watched_count
      ? ` · AI实看 ${dash.ai_watched_count} 条（覆盖 ${dash.ai_watched_spend_pct}% 消耗）`
      : "";
    metaPill.textContent = `共 ${dash.total_rows} 条 · 命中本合集 ${dash.matched_items_count}/${dash.batch_total_count}${aiCov}`;
    metaPill.title = dash.filename || "";
  }

  const view = dash.views[mode] || dash.views.ex_whale;
  const kpi = view.kpi || {};

  const kpiRow = $("batchPerfKpiRow");
  if (kpiRow) {
    const whaleSub =
      dash.whale_count > 0
        ? `含 ${dash.whale_count} 条大R/小样本（扛 ${dash.whale_pay_share_pct}% 充值）`
        : "未发现极端单大R异常项";
    const hasRet3 = dash.has_ret3 !== false || Number(kpi.ret3_pct || 0) > 0;
    const ret3SubTxt = hasRet3 ? `${esc(kpi.ret3_pct)}%` : "-";
    const roleCostSubTxt = Number(kpi.role_cost || 0) > 0 ? `¥${esc(kpi.role_cost)}` : "-";
    kpiRow.innerHTML = `
      <div class="batch-kpi-box">
        <div class="batch-kpi-label">${mode === "ex_whale" ? "真实有效消耗" : "全量总消耗"}</div>
        <div class="batch-kpi-val mono-num">${esc(fmtYuan(kpi.spend))}</div>
        <div class="batch-kpi-sub mono-num">共 ${esc(kpi.count)} 条 · 创角均价 ${roleCostSubTxt}</div>
      </div>
      <div class="batch-kpi-box">
        <div class="batch-kpi-label">${mode === "ex_whale" ? "真实期内回本率" : "表观全量回本率"}</div>
        <div class="batch-kpi-val mono-num" style="color:var(--brand);">${esc(kpi.roi_pct)}%</div>
        <div class="batch-kpi-sub">${mode === "ex_whale" ? `全量表观 ${esc(dash.raw_roi_pct)}% · 真实充值 ${esc(fmtYuan(kpi.pay_amt))}` : esc(whaleSub)}</div>
      </div>
      <div class="batch-kpi-box">
        <div class="batch-kpi-label">付费率 / 去重创角</div>
        <div class="batch-kpi-val mono-num">${esc(kpi.pay_rate_pct)}%</div>
        <div class="batch-kpi-sub mono-num">${esc(Number(kpi.roles || 0).toLocaleString("zh-CN"))} 创角 · ${esc(kpi.payers)} 人付费</div>
      </div>
      <div class="batch-kpi-box">
        <div class="batch-kpi-label">真实 ARPU / 留存</div>
        <div class="batch-kpi-val mono-num">¥${esc(Math.round(Number(kpi.arpu || 0)))}</div>
        <div class="batch-kpi-sub mono-num">次留 ${esc(kpi.ret1_pct)}% · 3留 ${ret3SubTxt}</div>
      </div>`;
  }

  const hlBox = $("batchPerfHighlights");
  if (hlBox) {
    const cards = Array.isArray(view.highlight_cards) ? view.highlight_cards : [];
    const bullets = Array.isArray(view.highlights) ? view.highlights : [];
    if (cards.length) {
      hlBox.innerHTML = `
        <div class="perf-highlights-head">
          <span class="perf-highlights-title">一分钟核心结论</span>
          <span class="perf-highlights-sub">${mode === "ex_whale" ? "已剔除单大R与极小样本" : "当前为未剔除大R全量口径"}</span>
        </div>
        <div class="perf-highlights-grid">
          ${cards
            .map(
              (c) => `
            <div class="perf-hl-card is-${esc(c.level || "info")}">
              <span class="perf-hl-badge is-${esc(c.level || "info")}">${esc(c.tag || "重点")}</span>
              <span class="perf-hl-text">${renderPerfHighlightSegmentsHtml(c.segments)}</span>
            </div>`
            )
            .join("")}
        </div>`;
      hlBox.classList.remove("hidden");
    } else if (bullets.length) {
      hlBox.innerHTML = `<div class="perf-highlights-title">一分钟核心结论（${mode === "ex_whale" ? "已剔除单大R/极小样本" : "全量口径"}）</div>
         <ul class="perf-highlights-list">${bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>`;
      hlBox.classList.remove("hidden");
    } else {
      hlBox.innerHTML = "";
      hlBox.classList.add("hidden");
    }
  }

  const tableWrap = $("batchPerfTableWrap");
  if (tableWrap) {
    const cats = Array.isArray(view.categories) ? view.categories : [];
    const hasRet3Table = dash.has_ret3 !== false || cats.some((x) => Number(x.ret3_pct || 0) > 0);
    tableWrap.innerHTML = `
      <table class="perf-table">
        <thead>
          <tr>
            <th class="perf-col-cat">AI 素材类型</th>
            <th class="perf-col-num">消耗占比</th>
            <th class="perf-col-num">付费 / ARPU</th>
            <th class="perf-col-num">次留 / 3留</th>
            <th class="perf-col-roi">${mode === "ex_whale" ? "真实回本" : "全量回本"}</th>
            <th class="perf-col-verdict">结论建议</th>
            <th class="perf-col-reps">代表原片（点击同屏播放）</th>
          </tr>
        </thead>
        <tbody>
          ${cats
            .map((c) => {
              const repsHtml = (c.rep_videos || [])
                .map((rv) => renderPerfVideoChipHtml({ ...rv, business_tag: c.category }, `cat_${c.category}`))
                .join("");
              const vLvl = esc(c.verdict_level || "neutral");
              const vTag = c.verdict_tag || "";
              const vShort = c.verdict_short || c.verdict_text || "";
              const verdictHtml = vTag
                ? `<div class="perf-verdict-cell">
                     <span class="perf-verdict-tag is-${vLvl}">${esc(vTag)}</span>
                     <span class="perf-verdict-sub">${esc(vShort)}</span>
                   </div>`
                : `<span class="perf-verdict-sub">${esc(vShort)}</span>`;
              return `
              <tr>
                <td class="perf-col-cat">
                  <button type="button" class="perf-cat-link" data-perf-filter-cat="${esc(c.category)}" title="点击筛选下方该类别素材卡片">${esc(c.category)}</button>
                  <div class="perf-cell-sub mono-num">${esc(c.count)} 条</div>
                </td>
                <td class="perf-col-num mono-num">
                  <div class="perf-cell-main">${esc(c.spend_share_pct)}%</div>
                  <div class="perf-cell-sub">${esc(fmtYuan(c.spend))}</div>
                </td>
                <td class="perf-col-num mono-num">
                  <div class="perf-cell-main">${esc(c.pay_rate_pct)}%</div>
                  <div class="perf-cell-sub">${esc(c.roles)}角 · ¥${esc(Math.round(c.arpu || 0))}</div>
                </td>
                <td class="perf-col-num mono-num">
                  <div class="perf-cell-main">${esc(c.ret1_pct)}%</div>
                  <div class="perf-cell-sub">3留 ${hasRet3Table ? `${esc(c.ret3_pct)}%` : "-"}</div>
                </td>
                <td class="perf-col-roi">
                  <span class="perf-roi-pill is-${vLvl} mono-num">${esc(c.roi_pct)}%</span>
                </td>
                <td class="perf-col-verdict">${verdictHtml}</td>
                <td class="perf-col-reps"><div class="perf-rep-chips">${repsHtml || `<span class="muted-small">-</span>`}</div></td>
              </tr>`;
            })
            .join("")}
        </tbody>
      </table>`;
  }

  const alertsGrid = $("batchPerfAlertsGrid");
  if (alertsGrid) {
    const whales = Array.isArray(dash.whale_alerts) ? dash.whale_alerts : [];
    const pitfalls = Array.isArray(dash.pitfall_alerts) ? dash.pitfall_alerts : [];
    const renderAlertList = (rows, prefix, kind) => {
      const limit = 4;
      const itemsHtml = rows
        .slice(0, 8)
        .map((item, idx) => {
          const reasonHtml =
            kind === "whale"
              ? `<strong>${esc(item.outlier_reason)}</strong> · 消耗 ${esc(fmtYuan(item.spend))} · 次留 ${esc(item.ret1_pct)}%`
              : `消耗 <strong>${esc(fmtYuan(item.spend))}</strong> · 付费 ${esc(item.pay_rate_pct)}% · 次留 ${esc(item.ret1_pct)}%`;
          return `
            <div class="perf-alert-row ${idx >= limit ? "is-extra hidden" : ""}" data-alert-extra="${prefix}">
              ${renderPerfVideoChipHtml(item, prefix)}
              <span class="perf-alert-reason mono-num">${reasonHtml}</span>
            </div>`;
        })
        .join("");
      const moreCnt = Math.min(rows.length, 8) - limit;
      const moreBtn =
        moreCnt > 0
          ? `<button type="button" class="perf-alert-more-btn" data-expand-alert="${prefix}" data-more-cnt="${moreCnt}">展开其余 ${moreCnt} 条</button>`
          : "";
      return itemsHtml + moreBtn;
    };

    const whaleHtml = whales.length
      ? `<div class="perf-alert-panel is-whale">
           <div class="perf-alert-title">撞大R / 极小样本假高回本预警（勿直接当爆款模板）</div>
           <div class="perf-alert-list">${renderAlertList(whales, "whale", "whale")}</div>
         </div>`
      : "";
    const pitHtml = pitfalls.length
      ? `<div class="perf-alert-panel is-pitfall">
           <div class="perf-alert-title">高消耗低回本避坑清单（消耗 ≥ ¥1,500 且 回本 &lt; 18%）</div>
           <div class="perf-alert-list">${renderAlertList(pitfalls, "pit", "pit")}</div>
         </div>`
      : "";
    alertsGrid.innerHTML = whaleHtml + pitHtml;
    alertsGrid.classList.toggle("hidden", !whaleHtml && !pitHtml);

    alertsGrid.querySelectorAll("[data-expand-alert]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.expandAlert;
        const expanded = btn.dataset.expanded === "1";
        alertsGrid.querySelectorAll(`[data-alert-extra="${key}"].is-extra`).forEach((el) => {
          el.classList.toggle("hidden", expanded);
        });
        btn.dataset.expanded = expanded ? "0" : "1";
        btn.textContent = expanded ? `展开其余 ${btn.dataset.moreCnt} 条` : "收起";
      });
    });
  }

  sec.querySelectorAll(".perf-vid-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const vObj = state.perfVideoMap[btn.dataset.perfVidKey];
      if (vObj) openPerfVideoModal(vObj);
    });
  });

  sec.querySelectorAll(".perf-cat-link").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cat = btn.dataset.perfFilterCat || "all";
      state.batchPerfFilter = state.batchPerfFilter === cat ? "all" : cat;
      renderBatchItemsMatrix(state.currentBatch);
      $("batchPerfFilterBar")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });
}

function renderBatchItemsMatrix(batch) {
  if (!batch) return;
  const grid = $("batchItemsGrid");
  const filterBar = $("batchPerfFilterBar");
  const tr = batch.trend_report;
  const rawItems = (batch.items || []).map((it, origIdx) => ({ ...it, __origIdx: origIdx }));
  const hasPerf = Boolean(batch.perf_dashboard);
  const userTagCounts = new Map();
  let hasNotesCount = 0;
  for (const it of rawItems) {
    const ann = getCachedAnnotations(it.record_id) || it.annotations || null;
    const tList = (ann && Array.isArray(ann.tags)) ? ann.tags : [];
    const cCnt = Number((ann && ann.comment_count) || 0);
    if (tList.length > 0 || cCnt > 0) hasNotesCount++;
    for (const t of tList) {
      if (t && t.tag) userTagCounts.set(t.tag, (userTagCounts.get(t.tag) || 0) + 1);
    }
  }
  const hasAnyUserNotes = hasNotesCount > 0;

  // Render Sort & Filter Bar when performance data OR team tags/comments exist
  if (filterBar) {
    if (!hasPerf && !hasAnyUserNotes) {
      filterBar.classList.add("hidden");
      filterBar.innerHTML = "";
    } else {
      const tagCounts = new Map();
      let whaleCnt = 0;
      for (const it of rawItems) {
        const pm = it.perf_metrics;
        if (pm) {
          if (pm.business_tag) tagCounts.set(pm.business_tag, (tagCounts.get(pm.business_tag) || 0) + 1);
          if (pm.is_whale) whaleCnt++;
        }
      }
      const sortOpts = [
        { k: "default", l: "默认顺序" },
        { k: "spend", l: "按消耗降序" },
        { k: "pay_amt", l: "按付费降序" },
        { k: "roi", l: "按回本降序" },
        { k: "ret1", l: "按次留降序" },
        { k: "pay_rate", l: "按付费率降序" },
      ];
      const filterChips = [
        { k: "all", l: `全部 (${rawItems.length})` },
        ...Array.from(tagCounts.entries())
          .sort((a, b) => b[1] - a[1])
          .map(([t, c]) => ({ k: t, l: `${t} (${c})` })),
      ];
      if (whaleCnt > 0) filterChips.push({ k: "__whale__", l: `仅看撞大R预警 (${whaleCnt})`, isWhale: true });

      const userTagChips = [
        { k: "all", l: "全部想法" },
        { k: "__has_notes__", l: `已标/有评论 (${hasNotesCount})` },
        ...Array.from(userTagCounts.entries())
          .sort((a, b) => b[1] - a[1])
          .map(([t, c]) => ({ k: t, l: `#${t} (${c})` })),
      ];

      filterBar.innerHTML = `
        ${
          hasPerf
            ? `<div class="perf-filter-group">
                 <span class="perf-filter-label">素材分类：</span>
                 ${filterChips
                   .map(
                     (fc) =>
                       `<button type="button" class="perf-chip-btn ${fc.isWhale ? "is-whale-chip" : ""} ${state.batchPerfFilter === fc.k ? "is-active" : ""}" data-pf-cat="${esc(fc.k)}">${esc(fc.l)}</button>`
                   )
                   .join("")}
               </div>
               <div class="perf-filter-group">
                 <span class="perf-filter-label">排序：</span>
                 ${sortOpts
                   .map(
                     (so) =>
                       `<button type="button" class="perf-chip-btn ${state.batchPerfSort === so.k ? "is-active" : ""}" data-pf-sort="${esc(so.k)}">${esc(so.l)}</button>`
                   )
                   .join("")}
               </div>`
            : ""
        }
        ${
          hasAnyUserNotes
            ? `<div class="perf-filter-group">
                 <span class="perf-filter-label">团队标签：</span>
                 ${userTagChips
                   .map(
                     (uc) =>
                       `<button type="button" class="perf-chip-btn ${state.batchUserTagFilter === uc.k ? "is-active" : ""}" data-pf-utag="${esc(uc.k)}">${esc(uc.l)}</button>`
                   )
                   .join("")}
               </div>`
            : ""
        }`;
      filterBar.classList.remove("hidden");

      filterBar.querySelectorAll("[data-pf-cat]").forEach((b) => {
        b.addEventListener("click", () => {
          state.batchPerfFilter = b.dataset.pfCat || "all";
          renderBatchItemsMatrix(state.currentBatch);
        });
      });
      filterBar.querySelectorAll("[data-pf-sort]").forEach((b) => {
        b.addEventListener("click", () => {
          state.batchPerfSort = b.dataset.pfSort || "default";
          renderBatchItemsMatrix(state.currentBatch);
        });
      });
      filterBar.querySelectorAll("[data-pf-utag]").forEach((b) => {
        b.addEventListener("click", () => {
          state.batchUserTagFilter = b.dataset.pfUtag || "all";
          renderBatchItemsMatrix(state.currentBatch);
        });
      });
    }
  }

  let items = rawItems;
  if (hasPerf && state.batchPerfFilter && state.batchPerfFilter !== "all") {
    if (state.batchPerfFilter === "__whale__") {
      items = items.filter((it) => Boolean(it.perf_metrics && it.perf_metrics.is_whale));
    } else {
      items = items.filter((it) => it.perf_metrics && it.perf_metrics.business_tag === state.batchPerfFilter);
    }
  }
  if (state.batchUserTagFilter && state.batchUserTagFilter !== "all") {
    items = items.filter((it) => {
      const ann = getCachedAnnotations(it.record_id) || it.annotations || null;
      const tList = (ann && Array.isArray(ann.tags)) ? ann.tags : [];
      const cCnt = Number((ann && ann.comment_count) || 0);
      if (state.batchUserTagFilter === "__has_notes__") {
        return tList.length > 0 || cCnt > 0;
      }
      return tList.some((t) => t && t.tag === state.batchUserTagFilter);
    });
  }
  if (hasPerf && state.batchPerfSort !== "default") {
    const keyMap = { spend: "spend", pay_amt: "pay_amt", roi: "roi_pct", ret1: "ret1_pct", pay_rate: "pay_rate_pct" };
    const field = keyMap[state.batchPerfSort];
    if (field) {
      items = [...items].sort((a, b) => {
        const va = a.perf_metrics ? Number(a.perf_metrics[field] || 0) : -1;
        const vb = b.perf_metrics ? Number(b.perf_metrics[field] || 0) : -1;
        return vb - va;
      });
    }
  }

  const weeklyMap = (tr && tr.material_weekly_briefs) || {};
  $("batchItemsHint").textContent = hasPerf
    ? `当前显示 ${items.length}/${rawItems.length} 条 · 点「播原片」同屏即播，点卡片进入逐帧讲片`
    : `共 ${rawItems.length} 条素材 · 点击卡片进入单条讲片，点「复制简述」直接复制该条周报剧情节奏`;

  grid.innerHTML = items
    .map((it) => {
      const idx = it.__origIdx;
      const isDone = it.status === "completed" && it.record_id && !it.missing_record;
      const isFailed = it.status === "failed";
      const isRunning = it.status === "queued" || it.status === "processing" || it.status === "pending_ext";
      const statusCls = isDone
        ? it.cached_hit
          ? "is-cached"
          : ""
        : isFailed
        ? "is-failed"
        : "is-running";
      const statusLbl = isDone
        ? it.cached_hit
          ? "缓存秒调"
          : "已完成"
        : isFailed
        ? "未成功"
        : it.status === "pending_ext"
        ? "伴侣拉片中"
        : `并发中 ${it.percent || 5}%`;
      const matStr = it.material_id || it.raw_query || "";
      const desStr = it.design_id && String(it.design_id) !== String(matStr) ? ` · 设计ID: ${it.design_id}` : "";
      const durStr = it.duration ? `${it.duration}s` : "";
      const weeklyLine =
        weeklyMap[String(it.record_id || "")] ||
        weeklyMap[String(it.material_id || "")] ||
        weeklyMap[String(it.design_id || "")] ||
        it.flow_preview ||
        it.hook_preview ||
        "点击进入完整拉片拆解";
      const pm = it.perf_metrics || null;
      const canPlayDirect = Boolean(safeMediaPlayUrl(it.local_video_url) || (pm && safeMediaPlayUrl(pm.video_url)));
      const perfKey = `card_${it.item_id}`;
      if (canPlayDirect) {
        state.perfVideoMap[perfKey] = {
          design_id: it.design_id || it.raw_query || "",
          name: it.title || it.raw_query || "",
          short_name: it.title || "",
          business_tag: (pm && pm.business_tag) || "",
          spend: (pm && pm.spend) || 0,
          pay_amt: (pm && pm.pay_amt) || 0,
          roles: (pm && pm.roles) || 0,
          role_cost: (pm && pm.role_cost) || 0,
          payers: (pm && pm.payers) || 0,
          pay_rate_pct: (pm && pm.pay_rate_pct) || 0,
          arpu: (pm && pm.arpu) || 0,
          ret1_pct: (pm && pm.ret1_pct) || 0,
          ret3_pct: (pm && pm.ret3_pct) || 0,
          roi_pct: (pm && pm.roi_pct) || 0,
          is_whale: Boolean(pm && pm.is_whale),
          outlier_reason: (pm && pm.outlier_reason) || "",
          record_id: it.record_id || "",
          thumb_url: it.thumb_url || "",
          local_video_url: it.local_video_url || "",
          video_url: (pm && pm.video_url) || "",
          plot_summary: it.plot_summary || weeklyLine || "",
          flow_preview: it.flow_preview || "",
        };
      }
      const perfStripHtml = pm
        ? `<div class="card-perf-strip">
             <div class="card-perf-row mono-num">
               <span>消耗 <strong>${esc(fmtYuan(pm.spend))}</strong> · 付费 <strong>${esc(fmtYuan(pm.pay_amt))}</strong></span>
               <span class="perf-roi-pill ${roiPillClass(pm.roi_pct, pm.is_whale)}">回本 ${esc(Number(pm.roi_pct || 0).toFixed(1))}%</span>
             </div>
             <div class="card-perf-row">
               <span class="muted-small mono-num">${esc(pm.payers || 0)}人付费 (${esc(Number(pm.pay_rate_pct || 0).toFixed(1))}%) · 次留 ${esc(Number(pm.ret1_pct || 0).toFixed(1))}% · ARPU ¥${esc(Math.round(pm.arpu || 0))}</span>
               <span style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">
                 ${pm.is_whale ? `<span class="card-perf-whale" title="${esc(pm.outlier_reason)}">撞大R预警</span>` : ""}
                 ${pm.business_tag ? `<span class="card-perf-tag">${esc(pm.business_tag)}</span>` : ""}
               </span>
             </div>
           </div>`
        : "";
      const notesBarHtml = isDone ? renderCardNotesBarHtml(it.record_id, it.annotations) : "";

      return `
      <div class="batch-item-card ${isDone ? "is-clickable" : ""}" data-record-id="${esc(it.record_id || "")}" data-item-id="${esc(it.item_id)}">
        <div class="batch-item-thumb-wrap">
          ${it.thumb_url ? `<img src="${esc(it.thumb_url)}" alt="" loading="lazy" />` : svgIcon("video", 26)}
          <div class="batch-item-badges">
            <span class="batch-status-pill mono-num">#${String(idx + 1).padStart(2, "0")}</span>
            <span class="batch-status-pill ${statusCls}">${esc(statusLbl)}</span>
          </div>
        </div>
        <div class="batch-item-body">
          <div class="batch-item-title" title="${esc(it.title || it.raw_query)}">${esc(it.title || it.raw_query)}</div>
          <div class="batch-item-meta mono-num">${esc(matStr)}${esc(desStr)}${durStr ? ` · ${esc(durStr)}` : ""}</div>
          ${perfStripHtml}
          ${
            isDone
              ? `<div class="batch-item-hook">${esc(weeklyLine)}</div>`
              : isFailed
              ? `<div class="batch-item-hook" style="color:var(--danger);">${esc(it.error || "诊断失败")}</div>`
              : `<div class="batch-item-hook" style="color:var(--brand);">${esc(it.stage || "后台处理中…")}</div>`
          }
          ${notesBarHtml}
          <div class="batch-item-foot">
            <span>${esc(it.audio_mode || (isDone ? "点击讲片" : isRunning ? "后台排队/分析中" : "可重试或移除"))}</span>
            <div class="batch-item-foot-actions">
              ${canPlayDirect ? `<button type="button" class="mini-btn batch-play-direct-btn" data-perf-vid-key="${esc(perfKey)}" title="在本页弹窗直接播放原片">播原片</button>` : ""}
              ${isDone ? `<button type="button" class="mini-btn batch-quick-win-btn" data-quick-rec-id="${esc(it.record_id)}" title="弹出可拖拽对比小窗，支持同时多开多个视频对比">对比小窗</button>` : ""}
              ${isDone ? `<button type="button" class="mini-btn batch-copy-brief-btn" data-copy-idx="${idx}" title="复制该条 3 列周报行">复制行</button>` : ""}
              ${isFailed && batch.can_edit ? `<button type="button" class="mini-btn batch-retry-item-btn" data-retry-item-id="${esc(it.item_id)}" title="重新拉取并分析该素材">重试</button>` : ""}
              ${batch.can_edit ? `<button type="button" class="mini-btn batch-remove-item-btn" data-remove-item-id="${esc(it.item_id)}" title="从此合集移除（不删历史记录）">移出</button>` : ""}
            </div>
          </div>
        </div>
      </div>`;
    })
    .join("");

  grid.querySelectorAll(".batch-item-card.is-clickable").forEach((card) => {
    card.addEventListener("click", (e) => {
      if (e.target.closest("button") || e.target.closest(".card-notes-bar")) return;
      openRecordFromBatch(batch, card.dataset.recordId);
    });
  });

  bindCardNotesBars(grid);

  grid.querySelectorAll(".batch-play-direct-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const vObj = state.perfVideoMap[btn.dataset.perfVidKey];
      if (vObj) openPerfVideoModal(vObj);
    });
  });

  bindBatchCardButtons(grid, batch, weeklyMap);
}

const metricsModalState = {
  tab: "paste", // "paste" | "file"
  pastedRows: null, // Array<Array<string>> from HTML table clipboard (handles multiline Feishu cells cleanly)
  pastedText: "",
  selectedFile: null,
  previewData: null, // { default_sheet, batch_items_count, sheets: [...] }
  selectedSheet: "",
  selectedBlockIds: new Set(),
  previewSeq: 0,
  pasteDebounceTimer: null,
  justPasted: false,
};

function extractRowsFromClipboardHtml(html) {
  if (!html || !/<table[\s>]/i.test(html)) return null;
  try {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const table = doc.querySelector("table");
    if (!table) return null;
    const trList = Array.from(table.rows || []);
    if (!trList.length) return null;
    const grid = [];
    const occupied = [];
    for (let rIdx = 0; rIdx < trList.length; rIdx++) {
      const tr = trList[rIdx];
      const cellList = Array.from(tr.cells || []);
      if (!grid[rIdx]) grid[rIdx] = [];
      if (!occupied[rIdx]) occupied[rIdx] = [];
      let col = 0;
      for (let cIdx = 0; cIdx < cellList.length; cIdx++) {
        while (occupied[rIdx][col]) col++;
        const cell = cellList[cIdx];
        const txt = String(cell.textContent || "").replace(/\r\n/g, "\n").trim();
        const rawRowSpan = parseInt(cell.getAttribute("rowspan") || "1", 10);
        const rawColSpan = parseInt(cell.getAttribute("colspan") || "1", 10);
        const maxRemainRows = Math.max(1, trList.length - rIdx);
        const rowSpan = Number.isFinite(rawRowSpan)
          ? Math.max(1, Math.min(200, maxRemainRows, rawRowSpan === 0 ? maxRemainRows : rawRowSpan))
          : 1;
        const colSpan = Number.isFinite(rawColSpan) ? Math.max(1, Math.min(20, rawColSpan)) : 1;
        const cellTag = String(cell.tagName || "").toUpperCase();
        const rowParentTag = String((tr.parentElement && tr.parentElement.tagName) || "").toUpperCase();
        const shouldPropagateVertical =
          rowSpan > 1 &&
          Boolean(
            cellTag === "TH" ||
              rowParentTag === "THEAD" ||
              (txt && txt.length <= 40 && !/^[\d.,%¥￥+\-\s]+$/.test(txt))
          );
        for (let dr = 0; dr < rowSpan; dr++) {
          const targetR = rIdx + dr;
          if (!grid[targetR]) grid[targetR] = [];
          if (!occupied[targetR]) occupied[targetR] = [];
          for (let dc = 0; dc < colSpan; dc++) {
            const targetC = col + dc;
            occupied[targetR][targetC] = true;
            if (grid[targetR][targetC] === undefined) {
              grid[targetR][targetC] = dc === 0 && (dr === 0 || shouldPropagateVertical) ? txt : "";
            }
          }
        }
        col += colSpan;
      }
    }
    const rows = [];
    for (let r = 0; r < trList.length; r++) {
      const row = grid[r] || [];
      const out = [];
      for (let c = 0; c < row.length; c++) {
        out.push(row[c] == null ? "" : String(row[c]));
      }
      if (out.length) rows.push(out);
    }
    return rows.length >= 2 ? rows : null;
  } catch {
    return null;
  }
}

function resetMetricsPreviewUI() {
  metricsModalState.previewData = null;
  metricsModalState.selectedSheet = "";
  metricsModalState.selectedBlockIds.clear();
  $("metricsPreviewArea")?.classList.add("hidden");
  $("metricsPreviewErr")?.classList.add("hidden");
  $("metricsSheetSelectRow")?.classList.add("hidden");
  if ($("metricsBlockChecklist")) $("metricsBlockChecklist").innerHTML = "";
  if ($("submitMetricsImportBtn")) {
    $("submitMetricsImportBtn").disabled = true;
    $("submitMetricsImportBtn").textContent = "确认导入并生成看板";
  }
}

function setMetricsImportTab(tab) {
  const next = tab === "file" ? "file" : "paste";
  metricsModalState.tab = next;
  $("metricsTabPasteBtn")?.classList.toggle("is-active", next === "paste");
  $("metricsTabFileBtn")?.classList.toggle("is-active", next === "file");
  $("metricsPastePane")?.classList.toggle("hidden", next !== "paste");
  $("metricsFilePane")?.classList.toggle("hidden", next !== "file");
  resetMetricsPreviewUI();
  if (next === "paste") {
    if (metricsModalState.pastedRows || (metricsModalState.pastedText || "").trim()) {
      runMetricsImportPreview();
    } else {
      setTimeout(() => $("metricsPasteTextarea")?.focus(), 30);
    }
  } else if (metricsModalState.selectedFile) {
    runMetricsImportPreview();
  }
}

function openMetricsImportModal() {
  if (!state.currentBatch?.id || !state.currentBatch?.can_edit) return;
  clearTimeout(metricsModalState.pasteDebounceTimer);
  metricsModalState.pastedRows = null;
  metricsModalState.pastedText = "";
  metricsModalState.selectedFile = null;
  if ($("metricsPasteTextarea")) $("metricsPasteTextarea").value = "";
  if ($("metricsSourceLabelInput")) $("metricsSourceLabelInput").value = "";
  if ($("metricsFilePickedSub")) $("metricsFilePickedSub").textContent = "最大支持 15 MB，自动识别全部工作表与多子表区块";
  if ($("batchMetricsFileInput")) $("batchMetricsFileInput").value = "";
  $("clearMetricsPasteBtn")?.classList.add("hidden");
  resetMetricsPreviewUI();
  setMetricsImportTab("paste");
  $("metricsImportModal")?.classList.remove("hidden");
  setTimeout(() => $("metricsPasteTextarea")?.focus(), 40);
}

function closeMetricsImportModal() {
  clearTimeout(metricsModalState.pasteDebounceTimer);
  $("metricsImportModal")?.classList.add("hidden");
}

function renderMetricsBlocksForSheet(sheetObj) {
  const listEl = $("metricsBlockChecklist");
  const statPill = $("metricsPreviewStatPill");
  if (!listEl || !sheetObj) return;

  const blocks = sheetObj.blocks || [];
  // Smart default: if multiple blocks and some overlap current batch items, pre-select the highest-overlap block(s); else select all
  metricsModalState.selectedBlockIds.clear();
  if (blocks.length > 1) {
    const maxMatch = Math.max(...blocks.map((b) => Number(b.matched_batch_count || 0)));
    if (maxMatch > 0) {
      blocks.forEach((b) => {
        if (Number(b.matched_batch_count || 0) === maxMatch) {
          metricsModalState.selectedBlockIds.add(b.block_id);
        }
      });
    } else {
      blocks.forEach((b) => metricsModalState.selectedBlockIds.add(b.block_id));
    }
  } else if (blocks.length === 1) {
    metricsModalState.selectedBlockIds.add(blocks[0].block_id);
  }

  const updateSummaryAndBtn = () => {
    const chosen = blocks.filter((b) => metricsModalState.selectedBlockIds.has(b.block_id));
    const sumRows = chosen.reduce((s, b) => s + Number(b.row_count || 0), 0);
    const sumMatch = chosen.reduce((s, b) => s + Number(b.matched_batch_count || 0), 0);
    if (statPill) {
      statPill.textContent =
        chosen.length > 0
          ? `已选 ${chosen.length}/${blocks.length} 区块 · ${sumRows} 条素材${sumMatch > 0 ? `（命中本合集 ${sumMatch} 条）` : ""}`
          : "请至少勾选 1 个数据区块";
    }
    if ($("submitMetricsImportBtn")) {
      $("submitMetricsImportBtn").disabled = chosen.length === 0;
    }
  };

  listEl.innerHTML = blocks
    .map((b) => {
      const checked = metricsModalState.selectedBlockIds.has(b.block_id);
      const spendFmt =
        b.total_spend >= 10000
          ? `¥${(b.total_spend / 10000).toFixed(2)}万`
          : `¥${Math.round(b.total_spend || 0).toLocaleString()}`;
      const matchBadge =
        b.matched_batch_count > 0
          ? `<span class="tag tag-ok mono-num">命中本合集 ${b.matched_batch_count} 条</span>`
          : `<span class="tag tag-neutral mono-num">未重合本合集ID</span>`;
      return `
      <label class="metrics-block-card ${checked ? "is-selected" : ""}" data-metrics-blk-card="${esc(b.block_id)}">
        <input type="checkbox" data-metrics-blk-chk="${esc(b.block_id)}" ${checked ? "checked" : ""} />
        <div class="metrics-block-info">
          <div class="metrics-block-top">
            <span class="metrics-block-name">${esc(b.label)} <span class="muted-small mono-num">（第 ${b.header_row_num} 行表头）</span></span>
            <div class="metrics-block-stats">
              <span class="tag tag-brand mono-num">${b.row_count} 条</span>
              <span class="tag tag-neutral mono-num">消耗 ${esc(spendFmt)}</span>
              ${matchBadge}
            </div>
          </div>
          <div class="metrics-block-cols">识别列：${esc((b.matched_columns || []).join(" · "))}</div>
        </div>
      </label>`;
    })
    .join("");

  listEl.querySelectorAll("[data-metrics-blk-chk]").forEach((chk) => {
    chk.addEventListener("change", () => {
      const bid = chk.dataset.metricsBlkChk;
      if (chk.checked) metricsModalState.selectedBlockIds.add(bid);
      else metricsModalState.selectedBlockIds.delete(bid);
      chk.closest(".metrics-block-card")?.classList.toggle("is-selected", chk.checked);
      updateSummaryAndBtn();
    });
  });

  updateSummaryAndBtn();
}

async function runMetricsImportPreview() {
  const batch = state.currentBatch;
  if (!batch || !batch.id) return;
  const seq = ++metricsModalState.previewSeq;
  const errEl = $("metricsPreviewErr");
  const areaEl = $("metricsPreviewArea");
  errEl?.classList.add("hidden");

  try {
    let res;
    if (metricsModalState.tab === "paste") {
      const txt = ($("metricsPasteTextarea")?.value || "").trim();
      metricsModalState.pastedText = txt;
      if (!metricsModalState.pastedRows && !txt) {
        resetMetricsPreviewUI();
        return;
      }
      res = await fetch(`/api/batches/${encodeURIComponent(batch.id)}/metrics/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pasted_rows: metricsModalState.pastedRows,
          pasted_text: metricsModalState.pastedRows ? "" : txt,
        }),
      });
    } else {
      const f = metricsModalState.selectedFile;
      if (!f) {
        resetMetricsPreviewUI();
        return;
      }
      const fd = new FormData();
      fd.append("file", f, f.name);
      res = await fetch(`/api/batches/${encodeURIComponent(batch.id)}/metrics/preview`, {
        method: "POST",
        headers: DELETE_AUTH_HEADERS,
        body: fd,
      });
    }
    if (seq !== metricsModalState.previewSeq) return;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `解析预览失败 (HTTP ${res.status})`);

    metricsModalState.previewData = data;
    const sheets = data.sheets || [];
    const defSheet = data.default_sheet || (sheets[0] && sheets[0].sheet_name) || "";
    metricsModalState.selectedSheet = defSheet;

    const sheetRow = $("metricsSheetSelectRow");
    const sheetSel = $("metricsSheetSelect");
    if (sheets.length > 1 && sheetRow && sheetSel) {
      sheetSel.innerHTML = sheets
        .map((s) => {
          const hitTxt = s.max_matched_batch_count > 0 ? ` · 命中本合集 ${s.max_matched_batch_count} 条` : "";
          return `<option value="${esc(s.sheet_name)}" ${s.sheet_name === defSheet ? "selected" : ""}>${esc(s.sheet_name)}（${s.total_rows} 条 / ${s.block_count} 个区块${hitTxt}）</option>`;
        })
        .join("");
      sheetRow.classList.remove("hidden");
    } else {
      sheetRow?.classList.add("hidden");
    }

    const activeSheet = sheets.find((s) => s.sheet_name === defSheet) || sheets[0];
    if (activeSheet) {
      renderMetricsBlocksForSheet(activeSheet);
      areaEl?.classList.remove("hidden");
    }
  } catch (err) {
    if (seq !== metricsModalState.previewSeq) return;
    resetMetricsPreviewUI();
    if (errEl) {
      errEl.textContent = err.message || "无法解析表格数据，请确认连同表头行一起复制或上传标准 .xlsx/.csv 文件。";
      errEl.classList.remove("hidden");
    }
  }
}

async function submitMetricsImport() {
  const batch = state.currentBatch;
  if (!batch || !batch.id) return;
  const blockIds = Array.from(metricsModalState.selectedBlockIds);
  if (!blockIds.length) {
    showToast("请至少勾选 1 个数据区块");
    return;
  }
  const btn = $("submitMetricsImportBtn");
  const prevTxt = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "解析对齐中…";
  }
  const sourceLabel = ($("metricsSourceLabelInput")?.value || "").trim();
  try {
    let res;
    if (metricsModalState.tab === "paste") {
      res = await fetch(`/api/batches/${encodeURIComponent(batch.id)}/metrics/import`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pasted_rows: metricsModalState.pastedRows,
          pasted_text: metricsModalState.pastedRows ? "" : metricsModalState.pastedText,
          sheet_name: metricsModalState.selectedSheet || "",
          block_ids: blockIds,
          source_label: sourceLabel,
        }),
      });
    } else {
      const f = metricsModalState.selectedFile;
      if (!f) throw new Error("请先选择表格文件");
      const fd = new FormData();
      fd.append("file", f, f.name);
      if (metricsModalState.selectedSheet) fd.append("sheet_name", metricsModalState.selectedSheet);
      fd.append("block_ids", JSON.stringify(blockIds));
      if (sourceLabel) fd.append("source_label", sourceLabel);
      res = await fetch(`/api/batches/${encodeURIComponent(batch.id)}/metrics/import`, {
        method: "POST",
        headers: DELETE_AUTH_HEADERS,
        body: fd,
      });
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `导入失败 (HTTP ${res.status})`);
    closeMetricsImportModal();
    if (data.batch) {
      state.currentBatch = data.batch;
      state.batchPerfMode = "ex_whale";
      state.batchPerfSort = "spend";
      state.batchPerfFilter = "all";
      renderBatchView(data.batch);
      $("batchPerfSection")?.scrollIntoView({ behavior: "smooth", block: "start" });
      const d = data.batch.perf_dashboard;
      showToast(
        d
          ? `已导入「${d.filename}」：共 ${d.total_rows} 条，自动命中本合集 ${d.matched_items_count}/${d.batch_total_count} 条并识别 ${d.whale_count} 条大R预警`
          : "投放数据导入成功"
      );
    }
  } catch (err) {
    showToast(`导入投放数据失败：${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = metricsModalState.selectedBlockIds.size === 0;
      btn.textContent = prevTxt || "确认导入并生成看板";
    }
  }
}

async function clearBatchMetrics(batchId) {
  if (!batchId) return;
  if (!confirm("确认清除当前合集已导入的投放数据表？（不影响已拆解的视频记录）")) return;
  try {
    const res = await fetch(`/api/batches/${encodeURIComponent(batchId)}/metrics`, {
      method: "DELETE",
      headers: DELETE_AUTH_HEADERS,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `清除失败 (HTTP ${res.status})`);
    if (data.batch) {
      state.currentBatch = data.batch;
      state.batchPerfSort = "default";
      state.batchPerfFilter = "all";
      renderBatchView(data.batch);
      showToast("已清除本合集的投放数据表");
    }
  } catch (err) {
    showToast(err.message);
  }
}

function bindBatchCardButtons(grid, batch, weeklyMap) {
  const items = batch.items || [];

  grid.querySelectorAll(".batch-quick-win-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const completedItems = items.filter((it) => it.status === "completed" && it.record_id && !it.missing_record);
      openQuickInspectWin(btn.dataset.quickRecId, {
        batch,
        items: completedItems,
        weeklyMap,
      });
    });
  });

  grid.querySelectorAll(".batch-copy-brief-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const it = items[Number(btn.dataset.copyIdx)];
      if (!it) return;
      copyText(formatSingleWeeklyBriefLine(it, weeklyMap), "已复制该条素材周报剧情节奏简述");
    });
  });

  grid.querySelectorAll(".batch-retry-item-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      retryBatchFailedItems(batch.id, [btn.dataset.retryItemId]);
    });
  });

  grid.querySelectorAll(".batch-remove-item-btn").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const itemId = btn.dataset.removeItemId;
      try {
        const r = await fetch(`/api/batches/${encodeURIComponent(batch.id)}/items/${encodeURIComponent(itemId)}`, {
          method: "DELETE",
          headers: DELETE_AUTH_HEADERS,
        });
        if (r.ok) {
          showToast("已从当前合集移出该条目");
          openBatchView(batch.id, false);
          loadHomeBatches();
        } else {
          const d = await r.json().catch(() => ({}));
          showToast(d.detail || `移出失败 (HTTP ${r.status})`);
        }
      } catch (err) {
        showToast("移出失败：" + err.message);
      }
    });
  });
}

async function retryBatchFailedItems(batchId, itemIds = []) {
  if (!batchId) return;
  const extSupportsZeus = isExtZeusReady();
  const curItems = state.currentBatch?.id === batchId ? state.currentBatch.items || [] : [];
  const batchSource = normalizeAssetSource(state.currentBatch?.asset_source || "auto");
  const effectiveClientHasExt = extSupportsZeus;
  const failedTargets = curItems.filter(
    (it) => it.status === "failed" && (!itemIds.length || itemIds.includes(it.item_id))
  );
  const pendingTargets = itemIds.length ? [] : curItems.filter((it) => it.status === "pending_ext");
  const allTargets = failedTargets.length ? failedTargets : pendingTargets;
  const allNeedBackend = allTargets.length > 0 && allTargets.every((it) => !isDouyinText(it.raw_query || ""));
  const hostReady =
    batchSource === "zeus"
      ? state.zeusHostLoggedIn
      : batchSource === "mkt"
      ? state.mktHostLoggedIn
      : state.mktHostLoggedIn || state.zeusHostLoggedIn;
  if (allNeedBackend && !effectiveClientHasExt && !hostReady) {
    showToast("当前页未连上双后台伴侣 v1.2.6，请先升级/刷新扩展并刷新本页使顶栏变绿后再点重试");
    $("extStatusBtn")?.click();
    return;
  }

  try {
    if (batchSource === "mkt" || batchSource === "zeus") {
      __extAuthPausedMap.delete(batchSource);
    } else {
      __extAuthPausedMap.clear();
    }
    await resetExtensionAuthCircuit(batchSource);

    // If there are NO failed items and only stranded pending_ext items, resume pumping directly without calling /retry-failed (which returns 400 when failed_count === 0)
    if (failedTargets.length === 0 && pendingTargets.length > 0) {
      markBatchInitiatedInThisTab(batchId);
      let freshBatch = state.currentBatch;
      try {
        const dr = await fetch(`/api/batches/${encodeURIComponent(batchId)}`);
        if (dr.ok) {
          const dd = await dr.json();
          if (dd && dd.batch) freshBatch = dd.batch;
        }
      } catch {
        // fallback to currentBatch
      }
      if (freshBatch) {
        if (freshBatch.overall_status === "running" || freshBatch.trend_status === "generating") {
          __watchedBatchIds.add(freshBatch.id);
          ensureBatchWatcherLoop();
        }
        renderBatchView(freshBatch);
        if (freshBatch.pending_ext_count > 0) {
          pumpBatchExtensionItems(freshBatch);
        }
        showToast(`已在当前页接管并继续拉取 ${freshBatch.pending_ext_count || pendingTargets.length} 条待处理素材…`);
      }
      return;
    }

    const res = await fetch(`/api/batches/${encodeURIComponent(batchId)}/retry-failed`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item_ids: itemIds,
        asset_source: batchSource,
        client_has_ext: effectiveClientHasExt,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "重试失败");
    const batch = data.batch;
    markBatchInitiatedInThisTab(batch.id);
    if (batch.overall_status === "running" || batch.trend_status === "generating") {
      __watchedBatchIds.add(batch.id);
      ensureBatchWatcherLoop();
    }
    loadHomeBatches();
    renderBatchView(batch);
    if (batch.pending_ext_count > 0) {
      if (batchSource === "mkt" || batchSource === "zeus") {
        __extAuthPausedMap.delete(batchSource);
      } else {
        __extAuthPausedMap.clear();
      }
      await resetExtensionAuthCircuit(batchSource);
      pumpBatchExtensionItems(batch);
    }
    showToast(`已重新启动 ${data.retried_count} 条未成功素材，正在后台并发处理…`);
  } catch (err) {
    showToast("重试失败：" + err.message);
  }
}

async function openRecordFromBatch(batch, recordId) {
  if (!recordId || !batch) return;
  stopJobTimers();
  const navSeq = ++__viewNavSeq;
  const completedIds = (batch.items || [])
    .filter((it) => it.status === "completed" && it.record_id && !it.missing_record)
    .map((it) => it.record_id);
  const uniqueIds = Array.from(new Set(completedIds));
  const idx = uniqueIds.indexOf(recordId);
  state.activeBatchContext = {
    batchId: batch.id,
    batchName: batch.name || "素材复盘合集",
    batchRef: batch,
    recordIds: uniqueIds,
    currentIdx: idx >= 0 ? idx : 0,
  };
  try {
    const r = await fetch(`/api/history/${encodeURIComponent(recordId)}`);
    if (navSeq !== __viewNavSeq) return;
    if (!r.ok) throw new Error("未找到该素材历史报告");
    const rec = await r.json();
    if (navSeq !== __viewNavSeq) return;
    renderReport(rec);
  } catch (err) {
    if (navSeq === __viewNavSeq) showToast(err.message);
  }
}

function syncReportBatchPresenterBar(record) {
  const bar = $("reportBatchNavBar");
  if (!bar) return;
  const ctx = state.activeBatchContext;
  if (!ctx || !record || !ctx.recordIds.includes(record.id)) {
    bar.classList.add("hidden");
    return;
  }
  const idx = ctx.recordIds.indexOf(record.id);
  ctx.currentIdx = idx;
  $("reportBatchNameText").textContent = `分享会合集：${ctx.batchName}`;
  $("reportBatchPosPill").textContent = `第 ${idx + 1} / ${ctx.recordIds.length} 条`;
  $("batchPrevItemBtn").disabled = idx <= 0;
  $("batchNextItemBtn").disabled = idx >= ctx.recordIds.length - 1;
  bar.classList.remove("hidden");
}

function cleanCellText(v) {
  let s = String(v ?? "")
    .replace(/[\r\n\t]+/g, " ")
    .replace(/"/g, "”")
    .replace(/\s+/g, " ")
    .trim();
  if (/^[=+\-@]/.test(s)) {
    s = "'" + s;
  }
  return s;
}

function cleanMaterialTitleForTable(rawTitle, fallback = "") {
  const s = String(rawTitle || fallback || "").trim();
  const stripped = stripLeadingMaterialIds(s);
  return cleanCellText(stripped || s);
}

function formatSingleWeeklyBriefLine(it, weeklyMap = {}) {
  const recId = String(it.record_id || it.id || "").trim();
  const did = String(it.design_id || "").trim();
  const mid = String(it.material_id || "").trim();
  const colId = cleanCellText(did || mid || it.raw_query || "");
  const colName = cleanMaterialTitleForTable(it.title || "", colId);
  const colLogic = cleanCellText(
    weeklyMap[recId] ||
      weeklyMap[mid] ||
      weeklyMap[did] ||
      it.plot_summary ||
      it.flow_preview ||
      it.hook_preview ||
      ""
  );
  // Tab-separated 3 columns: 设计ID | 素材名 | 素材节奏逻辑 (pastes cleanly into 3 columns in Feishu Sheets & Excel!)
  return `${colId}\t${colName}\t${colLogic}`;
}

function buildBatchWeeklyBriefText(batch) {
  const tr = batch.trend_report || {};
  const weeklyMap = tr.material_weekly_briefs || {};
  const rows = ["设计ID\t素材名\t素材节奏逻辑"];
  (batch.items || []).forEach((it) => {
    if (it.status !== "completed") return;
    rows.push(formatSingleWeeklyBriefLine(it, weeklyMap));
  });
  return rows.join("\n");
}

function buildLibraryWeeklyBriefText(assets) {
  const rows = ["设计ID\t素材名\t素材节奏逻辑"];
  assets.forEach((a) => {
    rows.push(formatSingleWeeklyBriefLine(a, {}));
  });
  return rows.join("\n");
}

/* ============================================================
 * Full-Page Permanent Asset Library & Archive Organizer
 * ============================================================ */
const libState = {
  data: null,
  activeTab: "assets", // "assets" | "batches"
  search: "",
  starOnly: false,
  category: "",
  month: "",
  audio: "",
  orient: "",
  groupBy: "category", // "category" | "month" | "flat"
  visibleAssetLimit: LIB_ASSETS_PAGE_SIZE,
  batchSearch: "",
  batchCategory: "",
  batchMonth: "",
};
let __libAssetSearchTimer = null;
let __libBatchSearchTimer = null;

function formatMonthLabel(ym) {
  if (!ym || !/^\d{4}-\d{2}$/.test(ym)) return "未归档月份";
  const [y, m] = ym.split("-");
  return `${y} 年 ${Number(m)} 月`;
}

function setLibraryTab(tabName) {
  libState.activeTab = tabName === "batches" ? "batches" : "assets";
  document.querySelectorAll(".library-tab").forEach((btn) => {
    const active = btn.dataset.libTab === libState.activeTab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  $("libAssetsPane")?.classList.toggle("hidden", libState.activeTab !== "assets");
  $("libBatchesPane")?.classList.toggle("hidden", libState.activeTab !== "batches");
  if (libState.data) {
    if (libState.activeTab === "assets") renderLibraryAssets();
    else renderLibraryBatches();
  }
}

async function openLibraryView(defaultTab = "assets", updateHash = true) {
  if (!state.batchEnabled) {
    showToast("当前环境已关闭好素材资产库功能");
    return;
  }
  stopJobTimers();
  const navSeq = ++__viewNavSeq;
  closeAllActionMenus();
  hideBatchMatHoverPop();
  resetFloatingVideo({ pause: true, clearSrc: false });
  $("loadingSection")?.classList.add("hidden");
  $("jobErrorCard")?.classList.add("hidden");
  $("reportSection")?.classList.add("hidden");
  $("batchViewSection")?.classList.add("hidden");
  setWorkspaceMode("report");
  $("libraryViewSection")?.classList.remove("hidden");
  libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
  setLibraryTab(defaultTab);

  if (updateHash) {
    try {
      const h = defaultTab === "batches" ? "#library=batches" : "#library";
      history.replaceState(null, "", h);
    } catch {
      // ignore
    }
  }

  try {
    const sc = state.libScope || "all";
    const ownerParam = sc === "admin_all" && state.libAuditOwnerId ? `&owner_user_id=${encodeURIComponent(state.libAuditOwnerId)}` : "";
    syncAdminAuditControls();
    const r = await fetch(`/api/library?scope=${encodeURIComponent(sc)}${ownerParam}`);
    if (navSeq !== __viewNavSeq) return;
    if (!r.ok) throw new Error("加载好素材资产库失败");
    const data = await r.json();
    if (navSeq !== __viewNavSeq) return;
    if (Array.isArray(data.admin_users)) {
      state.adminUsers = data.admin_users;
      populateAdminOwnerSelects();
      syncAdminAuditControls();
    }
    libState.data = data;
    hydrateLibraryFiltersAndSummary();
    renderLibraryAssets();
    renderLibraryBatches();
  } catch (err) {
    if (navSeq === __viewNavSeq) showToast(err.message);
  }
}

function hydrateLibraryFiltersAndSummary() {
  const d = libState.data;
  if (!d) return;
  const sum = d.summary || {};
  $("libSummaryPill").textContent = `已永久留存 ${sum.total_assets || 0} 条素材 · ${sum.total_batches || 0} 个复盘合集 · 星标 ${sum.starred_count || 0} 条`;
  $("libTabAssetsCount").textContent = String(sum.total_assets || 0);
  $("libTabBatchesCount").textContent = String(sum.total_batches || 0);

  // Month options
  const months = sum.months || [];
  const fillMonths = (selId, currentVal) => {
    const sel = $(selId);
    if (!sel) return;
    sel.innerHTML =
      `<option value="">全部月份</option>` +
      months.map((m) => `<option value="${esc(m)}">${esc(formatMonthLabel(m))}</option>`).join("");
    sel.value = months.includes(currentVal) ? currentVal : "";
  };
  fillMonths("libMonthSelect", libState.month);
  fillMonths("libBatchMonthSelect", libState.batchMonth);

  // Asset Category Pills
  const catBox = $("libCatPills");
  if (catBox) {
    const cats = sum.categories || [];
    const total = sum.total_assets || 0;
    catBox.innerHTML =
      `<button type="button" class="lib-cat-pill ${libState.category === "" ? "is-active" : ""}" data-lib-cat="">全部 <span class="mono-num">${total}</span></button>` +
      cats
        .map(
          (c) =>
            `<button type="button" class="lib-cat-pill ${libState.category === c.name ? "is-active" : ""}" data-lib-cat="${esc(c.name)}">${esc(c.name)} <span class="mono-num">${c.count}</span></button>`
        )
        .join("");
    catBox.querySelectorAll("[data-lib-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        libState.category = btn.dataset.libCat || "";
        libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
        catBox.querySelectorAll("[data-lib-cat]").forEach((b) =>
          b.classList.toggle("is-active", (b.dataset.libCat || "") === libState.category)
        );
        renderLibraryAssets();
      });
    });
  }

  // Batch Category Pills
  const bCatBox = $("libBatchCatPills");
  if (bCatBox) {
    const bCats = sum.all_batch_categories || ["周会复盘", "月度复盘", "爆量好素材", "竞品拆解", "热点参考", "专题归档"];
    bCatBox.innerHTML =
      `<button type="button" class="lib-cat-pill ${libState.batchCategory === "" ? "is-active" : ""}" data-lib-bcat="">全部分类</button>` +
      bCats
        .map(
          (c) =>
            `<button type="button" class="lib-cat-pill ${libState.batchCategory === c ? "is-active" : ""}" data-lib-bcat="${esc(c)}">${esc(c)}</button>`
        )
        .join("");
    bCatBox.querySelectorAll("[data-lib-bcat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        libState.batchCategory = btn.dataset.libBcat || "";
        bCatBox.querySelectorAll("[data-lib-bcat]").forEach((b) =>
          b.classList.toggle("is-active", (b.dataset.libBcat || "") === libState.batchCategory)
        );
        renderLibraryBatches();
      });
    });
  }
}

function getFilteredLibraryAssets() {
  const list = (libState.data && libState.data.assets) || [];
  const kw = libState.search.trim().toLowerCase();
  return list.filter((a) => {
    if (libState.starOnly && !a.starred) return false;
    if (libState.category && a.archive_category !== libState.category) return false;
    if (libState.month && a.month !== libState.month) return false;
    if (libState.audio === "vo" && a.is_non_vo) return false;
    if (libState.audio === "non_vo" && !a.is_non_vo) return false;
    if (libState.orient && a.orientation !== libState.orient) return false;
    if (kw) {
      const ann = getCachedAnnotations(a.id) || a.annotations || null;
      const uTags = (ann && Array.isArray(ann.tags) ? ann.tags.map((t) => t.tag).join(" ") : "");
      const uComment = (ann && ann.latest_comment && ann.latest_comment.content) || "";
      const hay = `${a.title} ${a.material_id} ${a.design_id} ${a.hook_preview} ${a.flow_preview} ${(a.tags || []).join(" ")} ${uTags} ${uComment} ${(a.batches || []).map((b) => b.name).join(" ")}`.toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });
}

async function patchAssetOrganize(recordId, patch) {
  try {
    const r = await fetch(`/api/history/${encodeURIComponent(recordId)}/organize`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "更新归档信息失败");
    invalidateQuickRecordCache(recordId);
    if (state.currentRecord && state.currentRecord.id === recordId) {
      state.currentRecord.starred = d.starred;
      state.currentRecord.archive_category = d.archive_category;
      if ($("reportStarBtn") && $("reportStarText")) {
        $("reportStarBtn").classList.toggle("is-starred", Boolean(d.starred));
        $("reportStarText").textContent = d.starred ? "已标好素材" : "标为好素材";
      }
      if ($("reportCategorySelect") && d.archive_category) {
        $("reportCategorySelect").value = d.archive_category;
      }
    }
    if (libState.data && Array.isArray(libState.data.assets)) {
      const target = libState.data.assets.find((x) => x.id === recordId);
      if (target) {
        target.starred = d.starred;
        target.archive_category = d.archive_category;
      }
      // Refresh counts cleanly
      const catCounts = {};
      let sCnt = 0;
      libState.data.assets.forEach((a) => {
        if (a.starred) sCnt++;
        catCounts[a.archive_category] = (catCounts[a.archive_category] || 0) + 1;
      });
      libState.data.summary.starred_count = sCnt;
      const allCats = libState.data.summary.all_asset_categories || [];
      libState.data.summary.categories = allCats.filter((c) => catCounts[c]).map((c) => ({ name: c, count: catCounts[c] }));
      hydrateLibraryFiltersAndSummary();
      renderLibraryAssets();
    }
    return d;
  } catch (err) {
    showToast(err.message);
    return null;
  }
}

function renderLibraryAssets() {
  const container = $("libAssetsContainer");
  if (!container || !libState.data) return;
  const filtered = getFilteredLibraryAssets();
  const matchEl = $("libMatchCountText");
  if (matchEl) matchEl.textContent = `当前筛选 ${filtered.length} 条素材`;
  const buildBtn = $("libBuildBatchFromFilterBtn");
  if (buildBtn) buildBtn.disabled = filtered.length === 0;

  if (!filtered.length) {
    container.innerHTML = `<div class="lib-group-section" style="text-align:center;padding:36px 20px;color:var(--ink-3);">当前筛选条件下暂无素材，可清空筛选条件或前往首页批量导入新素材。</div>`;
    return;
  }

  const allCats = (libState.data.summary && libState.data.summary.all_asset_categories) || CANONICAL_ASSET_CATEGORIES;
  const visibleItems = filtered.slice(0, libState.visibleAssetLimit || LIB_ASSETS_PAGE_SIZE);
  const hasMore = filtered.length > visibleItems.length;

  const renderCard = (a) => {
    const idMeta = [
      a.material_id ? `视频ID ${a.material_id}` : "",
      a.design_id && a.design_id !== a.material_id ? `设计ID ${a.design_id}` : "",
      a.duration ? `${a.duration}s` : "",
      a.orientation || "",
    ]
      .filter(Boolean)
      .join(" · ");
    const batchPills = (a.batches || [])
      .slice(0, 2)
      .map(
        (b) =>
          `<button type="button" class="lib-batch-ref-pill" data-open-batch-id="${esc(b.id)}" title="进入合集「${esc(b.name)}」">合集：${esc(b.name)}</button>`
      )
      .join("");
    const catOpts = allCats
      .map((c) => `<option value="${esc(c)}" ${a.archive_category === c ? "selected" : ""}>${esc(c)}</option>`)
      .join("");
    if (a.annotations) seedAnnotationsCacheIfMissing(a.id, a.annotations);
    const pm = a.perf_metrics || null;
    const libPerfHtml = pm
      ? `<div class="card-perf-strip">
           <div class="card-perf-row mono-num">
             <span>消耗 <strong>${esc(fmtYuan(pm.spend))}</strong> · 付费 <strong>${esc(fmtYuan(pm.pay_amt))}</strong></span>
             <span class="perf-roi-pill ${roiPillClass(pm.roi_pct, pm.is_whale)}">回本 ${esc(Number(pm.roi_pct || 0).toFixed(1))}%</span>
           </div>
           <div class="card-perf-row">
             <span class="muted-small mono-num">${esc(pm.payers || 0)}人付费 (${esc(Number(pm.pay_rate_pct || 0).toFixed(1))}%) · 次留 ${esc(Number(pm.ret1_pct || 0).toFixed(1))}%</span>
             ${pm.is_whale ? `<span class="card-perf-whale" title="${esc(pm.outlier_reason)}">撞大R</span>` : ""}
           </div>
         </div>`
      : "";
    const libNotesHtml = renderCardNotesBarHtml(a.id, a.annotations);

    return `
    <div class="lib-asset-card ${a.starred ? "is-starred" : ""}" data-open-rec-id="${esc(a.id)}">
      <div class="batch-item-thumb-wrap">
        ${a.thumb_url ? `<img src="${esc(a.thumb_url)}" alt="" loading="lazy" />` : svgIcon("video", 24)}
        <div class="batch-item-badges">
          ${
            a.can_edit
              ? `<button type="button" class="lib-star-badge-btn ${a.starred ? "is-starred" : ""}" data-star-rec-id="${esc(a.id)}" data-cur-star="${a.starred ? "1" : "0"}" title="标为团队星标好素材"><span>${a.starred ? "★ 标杆好素材" : "☆ 标星"}</span></button>`
              : a.starred
              ? `<span class="batch-status-pill is-cached">★ 标杆好素材</span>`
              : `<span class="batch-status-pill">${esc(a.visibility_label || "共享")}</span>`
          }
          <span class="batch-status-pill mono-num">${esc(a.duration ? `${a.duration}s` : "")}${a.orientation ? ` ${esc(a.orientation)}` : ""}</span>
        </div>
      </div>
      <div class="batch-item-body">
        <div class="batch-item-title" title="${esc(a.title)}">${esc(a.title)}</div>
        <div class="batch-item-meta mono-num">${esc(idMeta)}${a.owner_name ? ` · ${esc(a.owner_name)}` : ""}</div>
        ${libPerfHtml}
        ${batchPills ? `<div class="lib-asset-batches">${batchPills}</div>` : ""}
        <div class="batch-item-hook">${esc(a.hook_preview || a.flow_preview || "点击查看完整分镜拆解")}</div>
        ${libNotesHtml}
        <div class="batch-item-foot">
          ${
            a.can_edit
              ? `<select class="inline-cat-select lib-card-cat-sel" data-cat-rec-id="${esc(a.id)}" aria-label="归档分类" title="调整该素材归档分类">${catOpts}</select>`
              : `<span class="tag tag-neutral">${esc(a.archive_category || "已归档")}</span>`
          }
          <div class="batch-item-foot-actions">
            <button type="button" class="mini-btn lib-quick-win-btn" data-lib-quick-id="${esc(a.id)}" title="弹出可拖拽对比小窗，支持同时多开对比观看">对比小窗</button>
            <button type="button" class="mini-btn lib-copy-brief-btn" data-lib-copy-id="${esc(a.id)}" title="复制该条 3 列周报行">复制行</button>
          </div>
        </div>
      </div>
    </div>`;
  };

  let groups = [];
  if (libState.groupBy === "flat") {
    groups = [{ title: "全部匹配素材", items: visibleItems }];
  } else if (libState.groupBy === "month") {
    const map = new Map();
    visibleItems.forEach((a) => {
      const k = a.month || "未归档";
      if (!map.has(k)) map.set(k, []);
      map.get(k).push(a);
    });
    groups = Array.from(map.entries()).map(([k, items]) => ({ title: formatMonthLabel(k), items }));
  } else {
    // Group cleanly by category in canonical order (爆量标杆 first!)
    const map = new Map();
    allCats.forEach((c) => map.set(c, []));
    visibleItems.forEach((a) => {
      const c = inferFallbackAssetCategory(a);
      if (!map.has(c)) map.set(c, []);
      map.get(c).push(a);
    });
    groups = Array.from(map.entries())
      .filter(([, items]) => items.length > 0)
      .map(([k, items]) => ({ title: k, items }));
  }

  const loadMoreHtml = hasMore
    ? `<div class="lib-load-more-wrap">
        <button id="libLoadMoreBtn" type="button" class="action-btn lib-load-more-btn">
          加载更多（已显示 ${visibleItems.length} / ${filtered.length} 条）
        </button>
      </div>`
    : "";

  container.innerHTML =
    groups
      .map(
        (g) => `
      <div class="lib-group-section">
        <div class="lib-group-head">
          <div class="lib-group-title-wrap">
            <span class="logic-k-bar"></span>
            <span class="lib-group-title">${esc(g.title)}</span>
            <span class="tag tag-neutral mono-num">${g.items.length} 条</span>
          </div>
        </div>
        <div class="lib-assets-grid">${g.items.map(renderCard).join("")}</div>
      </div>`
      )
      .join("") + loadMoreHtml;

  $("libLoadMoreBtn")?.addEventListener("click", () => {
    libState.visibleAssetLimit = (libState.visibleAssetLimit || LIB_ASSETS_PAGE_SIZE) + LIB_ASSETS_PAGE_SIZE;
    renderLibraryAssets();
  });

  container.querySelectorAll("[data-open-rec-id]").forEach((card) => {
    card.addEventListener("click", async (e) => {
      if (e.target.closest("button") || e.target.closest("select") || e.target.closest(".card-notes-bar")) return;
      const rid = card.dataset.openRecId;
      const navSeq = ++__viewNavSeq;
      state.activeBatchContext = null;
      try {
        const r = await fetch(`/api/history/${encodeURIComponent(rid)}`);
        if (!r.ok || navSeq !== __viewNavSeq) return;
        const rec = await r.json();
        if (navSeq !== __viewNavSeq) return;
        renderReport(rec);
      } catch {
        // ignore
      }
    });
  });

  container.querySelectorAll("[data-open-batch-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openBatchView(btn.dataset.openBatchId);
    });
  });

  container.querySelectorAll("[data-star-rec-id]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const nextStar = btn.dataset.curStar !== "1";
      const res = await patchAssetOrganize(btn.dataset.starRecId, { starred: nextStar });
      if (res) showToast(nextStar ? "已标为团队星标好素材" : "已取消星标");
    });
  });

  container.querySelectorAll(".lib-card-cat-sel").forEach((sel) => {
    sel.addEventListener("click", (e) => e.stopPropagation());
    sel.addEventListener("change", async (e) => {
      e.stopPropagation();
      const res = await patchAssetOrganize(sel.dataset.catRecId, { archive_category: sel.value });
      if (res) showToast(`已归入「${sel.value}」分类`);
    });
  });

  container.querySelectorAll(".lib-quick-win-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const fakeItems = filtered.map((a) => ({
        record_id: a.id,
        design_id: a.design_id,
        material_id: a.material_id,
        title: a.title,
        plot_summary: a.plot_summary,
        flow_preview: a.flow_preview,
        hook_preview: a.hook_preview,
        perf_metrics: a.perf_metrics || null,
        annotations: a.annotations || null,
      }));
      const targetItem = fakeItems.find((x) => x.record_id === btn.dataset.libQuickId);
      openQuickInspectWin(btn.dataset.libQuickId, {
        batch: null,
        items: fakeItems,
        weeklyMap: {},
        perfMetrics: (targetItem && targetItem.perf_metrics) || null,
      });
    });
  });

  bindCardNotesBars(container);

  container.querySelectorAll(".lib-copy-brief-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const hit = filtered.find((x) => x.id === btn.dataset.libCopyId);
      if (hit) copyText(formatSingleWeeklyBriefLine(hit, {}), "已复制该条素材周报剧情节奏简述");
    });
  });
}

function renderLibraryBatches() {
  const container = $("libBatchesContainer");
  if (!container || !libState.data) return;
  const list = libState.data.batches || [];
  const kw = libState.batchSearch.trim().toLowerCase();
  const filtered = list.filter((b) => {
    if (libState.batchCategory && (b.category || "周会复盘") !== libState.batchCategory) return false;
    if (libState.batchMonth && b.month !== libState.batchMonth) return false;
    if (kw) {
      const hay = `${b.name} ${b.note} ${b.dominant_trend_tag} ${b.category}`.toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });

  if (!filtered.length) {
    container.innerHTML = `<div class="lib-group-section" style="text-align:center;padding:36px 20px;color:var(--ink-3);">暂无匹配的复盘合集，点击右上角「+ 新建批量复盘合集」开始归档。</div>`;
    return;
  }

  const libBatchById = new Map();
  filtered.forEach((b) => libBatchById.set(b.id, b));

  const renderBatchCard = (b) => {
    const thumbs = (b.thumbs || []).slice(0, 4);
    const thumbCells = [];
    for (let i = 0; i < 4; i++) {
      if (thumbs[i]) thumbCells.push(`<img src="${esc(thumbs[i])}" alt="" loading="lazy" />`);
      else thumbCells.push(`<div class="batch-home-thumb-ph">${svgIcon("video", 14)}</div>`);
    }
    const statusCls = b.overall_status === "running" ? "tag-brand" : b.overall_status === "completed" ? "tag-ok" : "tag-warn";
    const statusTxt = `${b.completed_count}/${b.total_count} 条`;
    const visCls = b.visibility === "private" ? "is-private" : b.visibility === "team" ? "is-team" : "is-public";
    const visLbl = b.visibility_label || "全组公开";
    const visPillHtml = b.can_edit
      ? `<button type="button" class="vis-pill ${visCls} is-editable" data-lib-vis-batch="${esc(b.id)}" title="点击修改可见权限（仅自己 / 组内分享 / 全组公开）"><span>${esc(visLbl)}</span><svg class="vis-pill-caret" width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 6.5L8 10l3.5-3.5"/></svg></button>`
      : `<span class="vis-pill ${visCls}">${esc(visLbl)}</span>`;
    return `
    <div class="batch-home-card" data-lib-open-batch="${esc(b.id)}" role="button" tabindex="0">
      <div class="batch-home-top">
        <div class="batch-home-name" title="${esc(b.name)}">${esc(b.name)}</div>
        <div class="batch-home-status-row">
          <span class="tag ${statusCls} mono-num">${esc(statusTxt)}</span>
          ${
            b.can_edit
              ? `<div class="batch-card-inline-btns">
                  <button type="button" class="batch-card-rename-btn" data-lib-vis-batch="${esc(b.id)}" title="调整可见权限">改权限</button>
                  <button type="button" class="batch-card-rename-btn" data-lib-rename-batch="${esc(b.id)}" data-lib-rename-name="${esc(b.name)}" title="重命名该复盘合集">重命名</button>
                </div>`
              : ""
          }
        </div>
      </div>
      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
        ${visPillHtml}
        <span class="tag tag-neutral">${esc(b.category || "周会复盘")}</span>
        ${b.pinned ? `<span class="tag tag-warn">已置顶</span>` : ""}
        <span class="muted-small mono-num" style="margin-left:auto;">${esc((b.created_at || "").slice(0, 10))}</span>
      </div>
      <div class="batch-home-thumbs">${thumbCells.join("")}</div>
      ${
        b.dominant_trend_tag
          ? `<div class="batch-home-trend" title="${esc(b.dominant_trend_tag)}">趋势：${esc(b.dominant_trend_tag)}</div>`
          : `<div class="muted-small">点击进入合集趋势总览</div>`
      }
      <div class="batch-home-meta">
        <span>缓存直调 ${b.cached_count} 条</span>
        <div class="lib-batch-card-actions">
          ${b.can_edit ? `<button type="button" class="mini-btn" data-lib-pin-batch="${esc(b.id)}" data-cur-pin="${b.pinned ? "1" : "0"}">${b.pinned ? "取消置顶" : "置顶"}</button>` : ""}
          <button type="button" class="mini-btn" data-lib-link-batch="${esc(b.id)}">复制链接</button>
        </div>
      </div>
    </div>`;
  };

  const pinned = filtered.filter((b) => b.pinned);
  const normal = filtered.filter((b) => !b.pinned);
  const groups = [];
  if (pinned.length) groups.push({ title: "置顶重点合集", items: pinned });
  const mMap = new Map();
  normal.forEach((b) => {
    const k = b.month || "未归档";
    if (!mMap.has(k)) mMap.set(k, []);
    mMap.get(k).push(b);
  });
  mMap.forEach((items, k) => groups.push({ title: formatMonthLabel(k), items }));

  container.innerHTML = groups
    .map(
      (g) => `
      <div class="lib-group-section">
        <div class="lib-group-head">
          <div class="lib-group-title-wrap">
            <span class="logic-k-bar"></span>
            <span class="lib-group-title">${esc(g.title)}</span>
            <span class="tag tag-neutral mono-num">${g.items.length} 个合集</span>
          </div>
        </div>
        <div class="lib-batches-grid">${g.items.map(renderBatchCard).join("")}</div>
      </div>`
    )
    .join("");

  container.querySelectorAll("[data-lib-open-batch]").forEach((card) => {
    card.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      openBatchView(card.dataset.libOpenBatch);
    });
  });

  container.querySelectorAll("[data-lib-vis-batch]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const target = libBatchById.get(btn.dataset.libVisBatch);
      if (target) openVisibilityModal("batch", target);
    });
  });

  container.querySelectorAll("[data-lib-rename-batch]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      promptRenameBatch(btn.dataset.libRenameBatch, btn.dataset.libRenameName || "");
    });
  });

  container.querySelectorAll("[data-lib-link-batch]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const link = `${location.origin}/#batch=${encodeURIComponent(btn.dataset.libLinkBatch)}`;
      copyText(link, "已复制该复盘合集网页直达链接，发群里即可直接打开");
    });
  });

  container.querySelectorAll("[data-lib-pin-batch]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const bid = btn.dataset.libPinBatch;
      const nextPin = btn.dataset.curPin !== "1";
      const r = await fetch(`/api/batches/${encodeURIComponent(bid)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned: nextPin }),
      });
      if (r.ok) {
        if (state.currentBatch && state.currentBatch.id === bid) {
          state.currentBatch.pinned = nextPin;
          if ($("pinBatchBtn")) {
            $("pinBatchBtn").classList.toggle("is-pinned", nextPin);
            $("pinBatchBtn").textContent = nextPin ? "已置顶" : "置顶";
          }
        }
        loadHomeBatches();
        showToast(nextPin ? "已置顶该合集" : "已取消置顶");
        openLibraryView("batches", false);
      }
    });
  });
}

async function createBatchFromFilteredLibrary() {
  const filtered = getFilteredLibraryAssets();
  if (!filtered.length) return;
  let picked = filtered;
  let capHint = "";
  if (filtered.length > MAX_LIBRARY_BATCH_ITEMS) {
    // Prioritize starred assets first, then newest order, capped cleanly at 50
    picked = [...filtered]
      .sort((a, b) => Number(Boolean(b.starred)) - Number(Boolean(a.starred)))
      .slice(0, MAX_LIBRARY_BATCH_ITEMS);
    capHint = `（当前筛选共 ${filtered.length} 条，为保证趋势洞察质量，已按星标与时间优先截取前 ${MAX_LIBRARY_BATCH_ITEMS} 条）`;
    showToast(`当前筛选 ${filtered.length} 条超过上限，将截取前 ${MAX_LIBRARY_BATCH_ITEMS} 条建组`);
  }
  const defaultTitle = [
    libState.month ? formatMonthLabel(libState.month).replace(/\s+/g, "") : "",
    libState.starOnly ? "星标好素材" : libState.category || "筛选好素材",
    "趋势复盘",
  ]
    .filter(Boolean)
    .join("-");
  const name = window.prompt(
    `将当前 ${picked.length} 条素材建为趋势合集${capHint}，请输入合集名称（最多 80 字）：`,
    defaultTitle
  );
  if (!name || !name.trim()) return;
  try {
    const r = await fetch("/api/batches", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: name.trim().slice(0, 80),
        category: libState.starOnly ? "爆量好素材" : "周会复盘",
        record_ids: picked.map((a) => a.id),
        raw_inputs: "",
      }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "建组失败");
    loadHomeBatches();
    openBatchView(d.batch.id);
    showToast(`已将 ${picked.length} 条好素材建组，正在生成趋势洞察…`);
  } catch (err) {
    showToast(err.message);
  }
}

/* ============================================================
 * Draggable Quick-Inspect Floating Mini Window
 * ============================================================ */
const __quickRecordCache = new Map();

function setQuickRecordCache(id, rec) {
  if (!id || !rec) return;
  if (__quickRecordCache.has(id)) {
    __quickRecordCache.delete(id);
  }
  __quickRecordCache.set(id, rec);
  while (__quickRecordCache.size > QUICK_CACHE_MAX) {
    const oldestKey = __quickRecordCache.keys().next().value;
    if (oldestKey === undefined) break;
    __quickRecordCache.delete(oldestKey);
  }
}

function invalidateQuickRecordCache(id = "") {
  if (!id) {
    __quickRecordCache.clear();
    if (typeof __annotationsCache !== "undefined") __annotationsCache.clear();
    if (typeof __openCardNotesDrawers !== "undefined") __openCardNotesDrawers.clear();
  } else {
    __quickRecordCache.delete(id);
  }
}

/* ============================================================
 * Shared Performance Metrics Helpers + Team Annotations (Tags & Comments)
 * + Multi-Window Draggable & Resizable Video Compare Manager
 * ============================================================ */
const PRESET_MATERIAL_TAGS = [
  { tag: "可复用钩子", color: "blue" },
  { tag: "前3秒吸睛", color: "blue" },
  { tag: "口播很强", color: "purple" },
  { tag: "转化好", color: "green" },
  { tag: "高消耗跑量", color: "green" },
  { tag: "适合翻拍", color: "teal" },
  { tag: "可换前贴", color: "teal" },
  { tag: "画面优质", color: "blue" },
  { tag: "痛点精准", color: "purple" },
  { tag: "待优化", color: "orange" },
  { tag: "大R慎参考", color: "red" },
];

const __annotationsCache = new Map(); // recordId -> { tags, comments, comment_count, latest_comment, recent_comments, loadedFull }
const __openCardNotesDrawers = new Set(); // recordIds currently expanded in batch/library cards

function fmtCompactYuan(val) {
  const n = Number(val || 0);
  if (n >= 10000) return `¥${(n / 10000).toFixed(1)}万`;
  if (n >= 1000) return `¥${(n / 1000).toFixed(1)}k`;
  return `¥${Math.round(n)}`;
}

function formatTimecodeMMSS(sec) {
  const s = Math.max(0, Math.floor(Number(sec || 0)));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function resolvePerfMetricsForRecord(recordId, rec = null, batch = null, explicitPm = null) {
  if (explicitPm && typeof explicitPm === "object" && !explicitPm.is_fallback_metrics) return explicitPm;
  const targetBatch = batch || (state.activeBatchContext && state.activeBatchContext.batch) || null;
  if (targetBatch && targetBatch.perf_dashboard && Array.isArray(targetBatch.items)) {
    const hit = targetBatch.items.find(
      (it) =>
        (recordId && it.record_id === recordId) ||
        (rec && rec.design_id && String(it.design_id || "") === String(rec.design_id))
    );
    if (hit && hit.perf_metrics && !hit.perf_metrics.is_fallback_metrics) return hit.perf_metrics;
  }
  return null;
}

function renderQiPerfBoxHtml(pm, { canImport = false } = {}) {
  if (!pm) {
    return `
      <div class="qi-perf-empty">
        <span>暂无投放消耗与付费数据</span>
        ${canImport ? `<button type="button" class="mini-btn qi-go-import-btn">导入投放数据</button>` : ""}
      </div>`;
  }
  const roiNum = Number(pm.roi_pct || 0);
  const roiCls = pm.is_whale ? "is-whale" : roiNum >= 30 ? "is-good" : roiNum < 15 ? "is-bad" : "is-brand";
  const srcText = pm.is_fallback_metrics && pm.metrics_source_batch
    ? `关联自「${pm.metrics_source_batch}」`
    : pm.metrics_source_file || (pm.business_tag ? `分类：${pm.business_tag}` : "投放消耗与付费");
  const subItems = [
    `ARPU ¥${Math.round(Number(pm.arpu || 0))}`,
    Number(pm.roles || 0) > 0
      ? `创角 ${Number(pm.roles || 0)}${Number(pm.role_cost || 0) > 0 ? ` (¥${Number(pm.role_cost).toFixed(1)})` : ""}`
      : "",
    `次留 ${Number(pm.ret1_pct || 0).toFixed(1)}%`,
    Number(pm.ret3_pct || 0) > 0 ? `3留 ${Number(pm.ret3_pct || 0).toFixed(1)}%` : "",
  ].filter(Boolean);
  return `
    <div class="qi-perf-box">
      <div class="qi-perf-head">
        <span>投放消耗与付费数据</span>
        <span class="qi-perf-src" title="${esc(srcText)}">${esc(srcText)}</span>
      </div>
      <div class="qi-perf-grid mono-num">
        <div class="qi-perf-cell">
          <span class="qi-perf-k">消耗</span>
          <span class="qi-perf-v">${esc(fmtYuan(pm.spend))}</span>
        </div>
        <div class="qi-perf-cell">
          <span class="qi-perf-k">付费金额</span>
          <span class="qi-perf-v">${esc(fmtYuan(pm.pay_amt))}</span>
        </div>
        <div class="qi-perf-cell">
          <span class="qi-perf-k">回本率</span>
          <span class="qi-perf-v ${roiCls}">${esc(roiNum.toFixed(1))}%</span>
        </div>
        <div class="qi-perf-cell">
          <span class="qi-perf-k">付费人数/率</span>
          <span class="qi-perf-v">${esc(Number(pm.payers || 0))}人·${esc(Number(pm.pay_rate_pct || 0).toFixed(1))}%</span>
        </div>
      </div>
      <div class="qi-perf-subline mono-num">
        <span>${esc(subItems.join(" · "))}</span>
      </div>
      ${
        pm.is_whale && pm.outlier_reason
          ? `<div class="qi-perf-whale">撞大R预警：${esc(pm.outlier_reason)}</div>`
          : ""
      }
    </div>`;
}

function renderReportPerfStrip(record) {
  const strip = $("reportPerfStrip");
  if (!strip) return;
  const ctxBatch = (state.activeBatchContext && state.activeBatchContext.batch) || null;
  const pm = resolvePerfMetricsForRecord(record && record.id, record, ctxBatch);
  if (!pm) {
    strip.innerHTML = "";
    strip.classList.add("hidden");
    return;
  }
  const roiNum = Number(pm.roi_pct || 0);
  const roiCls = pm.is_whale ? "" : roiNum >= 30 ? "is-good" : roiNum < 15 ? "is-bad" : "is-brand";
  const srcLabel = pm.is_fallback_metrics && pm.metrics_source_batch
    ? `数据来源：关联自「${pm.metrics_source_batch}」`
    : pm.metrics_source_file
    ? `数据来源：${pm.metrics_source_file}`
    : "本合集已导入投放数据";
  strip.innerHTML = `
    <span class="report-perf-pill mono-num"><span>消耗</span><strong>${esc(fmtYuan(pm.spend))}</strong></span>
    <span class="report-perf-pill mono-num"><span>付费充值</span><strong>${esc(fmtYuan(pm.pay_amt))}</strong></span>
    <span class="report-perf-pill ${roiCls} mono-num"><span>回本率</span><strong>${esc(roiNum.toFixed(1))}%</strong></span>
    <span class="report-perf-pill mono-num"><span>付费人数/率</span><strong>${esc(Number(pm.payers || 0))}人 (${esc(Number(pm.pay_rate_pct || 0).toFixed(1))}%)</strong></span>
    <span class="report-perf-pill mono-num"><span>ARPU</span><strong>¥${esc(Math.round(Number(pm.arpu || 0)))}</strong></span>
    ${Number(pm.roles || 0) > 0 ? `<span class="report-perf-pill mono-num"><span>创角</span><strong>${esc(Number(pm.roles || 0))}${Number(pm.role_cost || 0) > 0 ? ` (¥${Number(pm.role_cost).toFixed(1)})` : ""}</strong></span>` : ""}
    <span class="report-perf-pill mono-num"><span>次留</span><strong>${esc(Number(pm.ret1_pct || 0).toFixed(1))}%</strong>${Number(pm.ret3_pct || 0) > 0 ? ` · 3留 ${esc(Number(pm.ret3_pct || 0).toFixed(1))}%` : ""}</span>
    ${pm.is_whale ? `<span class="report-perf-pill is-whale" title="${esc(pm.outlier_reason || "")}">撞大R预警</span>` : ""}
    <span class="report-perf-src-tag" title="${esc(srcLabel)}">${esc(srcLabel)}</span>`;
  strip.classList.remove("hidden");
}

function seedAnnotationsCacheIfMissing(recordId, ann) {
  if (!recordId || !ann || typeof ann !== "object") return;
  const existing = __annotationsCache.get(recordId);
  if (existing && existing.loadedFull) return;
  __annotationsCache.set(recordId, {
    tags: Array.isArray(ann.tags) ? ann.tags : [],
    comments: Array.isArray(ann.comments) ? ann.comments : Array.isArray(ann.recent_comments) ? ann.recent_comments : [],
    comment_count: Number(ann.comment_count || (Array.isArray(ann.comments) ? ann.comments.length : 0)),
    latest_comment: ann.latest_comment || (Array.isArray(ann.comments) && ann.comments[0]) || null,
    loadedFull: Array.isArray(ann.comments),
  });
}

function getCachedAnnotations(recordId) {
  if (!recordId) return null;
  return __annotationsCache.get(recordId) || null;
}

function syncAnnotationsCache(recordId, data) {
  if (!recordId || !data) return;
  const normalized = {
    tags: Array.isArray(data.tags) ? data.tags : [],
    comments: Array.isArray(data.comments) ? data.comments : [],
    comment_count: Number(data.comment_count != null ? data.comment_count : (Array.isArray(data.comments) ? data.comments.length : 0)),
    latest_comment: data.latest_comment || (Array.isArray(data.comments) && data.comments[0]) || null,
    recent_comments: Array.isArray(data.comments) ? data.comments.slice(0, 3) : [],
    loadedFull: true,
  };
  __annotationsCache.set(recordId, normalized);

  // Sync into cached record, currentRecord, currentBatch, and library data
  const cachedRec = __quickRecordCache.get(recordId);
  if (cachedRec) cachedRec.annotations = normalized;
  if (state.currentRecord && state.currentRecord.id === recordId) {
    state.currentRecord.annotations = normalized;
  }
  if (state.currentBatch && Array.isArray(state.currentBatch.items)) {
    state.currentBatch.items.forEach((it) => {
      if (it.record_id === recordId) it.annotations = normalized;
    });
  }
  if (libState.data && Array.isArray(libState.data.assets)) {
    libState.data.assets.forEach((a) => {
      if (a.id === recordId) a.annotations = normalized;
    });
  }

  // Live-refresh every mounted card notes bar for this recordId
  const safeEscRecId =
    typeof CSS !== "undefined" && typeof CSS.escape === "function"
      ? CSS.escape(recordId)
      : String(recordId).replace(/"/g, '\\"');
  document.querySelectorAll(`.card-notes-bar[data-notes-rec-id="${safeEscRecId}"]`).forEach((barEl) => {
    const wasOpen = __openCardNotesDrawers.has(recordId);
    const parent = barEl.parentElement;
    if (!parent) return;
    const temp = document.createElement("div");
    temp.innerHTML = renderCardNotesBarHtml(recordId, normalized);
    const nextBar = temp.firstElementChild;
    if (nextBar) {
      barEl.replaceWith(nextBar);
      bindSingleCardNotesBar(nextBar);
      if (wasOpen) {
        const drawer = nextBar.querySelector(".card-notes-drawer");
        if (drawer) {
          drawer.classList.remove("hidden");
          renderNotesWidgetInto(drawer, recordId, { compact: true });
        }
      }
    }
  });

  // Live-refresh any open floating compare windows for this recordId
  qiWinMgr.windows.forEach((w) => {
    if (w.recordId === recordId) {
      const box = w.el.querySelector(".qi-notes-mount");
      if (box) {
        renderNotesWidgetInto(box, recordId, {
          compact: true,
          getVideoEl: () => w.el.querySelector(".qi-video"),
        });
      }
    }
  });

  // Live-refresh single report notes panel
  if (state.currentRecord && state.currentRecord.id === recordId && !$("reportSection")?.classList.contains("hidden")) {
    renderReportNotesPanel(state.currentRecord);
  }
}

async function fetchRecordAnnotations(recordId, force = false) {
  if (!recordId) return null;
  const cached = __annotationsCache.get(recordId);
  if (cached && cached.loadedFull && !force) return cached;
  try {
    const r = await fetch(`/api/records/${encodeURIComponent(recordId)}/annotations`);
    if (!r.ok) return cached || { tags: [], comments: [], comment_count: 0, latest_comment: null, loadedFull: true };
    const d = await r.json();
    syncAnnotationsCache(recordId, d);
    return __annotationsCache.get(recordId);
  } catch {
    return cached || { tags: [], comments: [], comment_count: 0, latest_comment: null, loadedFull: true };
  }
}

async function addMaterialTagApi(recordId, tag, color = "blue") {
  const clean = String(tag || "").trim();
  if (!recordId || !clean) return null;
  try {
    const r = await fetch(`/api/records/${encodeURIComponent(recordId)}/tags`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tag: clean, color }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "添加标签失败");
    syncAnnotationsCache(recordId, d);
    showToast(`已添加标签「${clean}」`);
    return d;
  } catch (err) {
    showToast(err.message);
    return null;
  }
}

async function deleteMaterialTagApi(recordId, tagId) {
  if (!recordId || !tagId) return null;
  try {
    const r = await fetch(`/api/records/${encodeURIComponent(recordId)}/tags/${encodeURIComponent(tagId)}`, {
      method: "DELETE",
      headers: DELETE_AUTH_HEADERS,
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "删除标签失败");
    syncAnnotationsCache(recordId, d);
    return d;
  } catch (err) {
    showToast(err.message);
    return null;
  }
}

async function addMaterialCommentApi(recordId, content, { timecodeSec = null, tags = [] } = {}) {
  const clean = String(content || "").trim();
  if (!recordId || !clean) return null;
  try {
    const body = { content: clean, tags };
    if (timecodeSec != null && Number.isFinite(Number(timecodeSec))) {
      body.timecode_sec = Number(timecodeSec);
    }
    const r = await fetch(`/api/records/${encodeURIComponent(recordId)}/comments`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "发布评论失败");
    syncAnnotationsCache(recordId, d);
    showToast("已保存团队评论");
    return d;
  } catch (err) {
    showToast(err.message);
    return null;
  }
}

async function deleteMaterialCommentApi(recordId, commentId) {
  if (!recordId || !commentId) return null;
  try {
    const r = await fetch(`/api/records/${encodeURIComponent(recordId)}/comments/${encodeURIComponent(commentId)}`, {
      method: "DELETE",
      headers: DELETE_AUTH_HEADERS,
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "删除评论失败");
    syncAnnotationsCache(recordId, d);
    showToast("已删除评论");
    return d;
  } catch (err) {
    showToast(err.message);
    return null;
  }
}

function renderCardNotesBarHtml(recordId, fallbackAnn = null) {
  if (!recordId) return "";
  const ann = getCachedAnnotations(recordId) || fallbackAnn || { tags: [], comment_count: 0, latest_comment: null };
  const tags = Array.isArray(ann.tags) ? ann.tags : [];
  const cnt = Number(ann.comment_count || 0);
  const latest = ann.latest_comment || null;
  const tagsHtml = tags
    .slice(0, 5)
    .map(
      (t) => `<span class="mat-tag-pill is-${esc(t.color || "blue")}" title="${t.created_by_name ? esc(`由 ${t.created_by_name} 标记`) : ""}">
        <span>#${esc(t.tag)}</span>
        ${t.can_delete ? `<button type="button" class="mat-tag-del" data-del-tag-id="${esc(t.id)}" title="移除标签">×</button>` : ""}
      </span>`
    )
    .join("");
  const triggerLabel = cnt > 0 ? `评论 ${cnt} · +标签` : tags.length > 0 ? `+ 标签/评论` : `+ 评论/标签`;
  const isOpen = __openCardNotesDrawers.has(recordId);
  return `
    <div class="card-notes-bar" data-notes-rec-id="${esc(recordId)}">
      <div class="card-notes-top">
        <div class="card-notes-tags">${tagsHtml || `<span class="muted-small" style="font-size:11px;">暂无标签/评论</span>`}</div>
        <button type="button" class="card-notes-trigger" data-toggle-notes-drawer="${esc(recordId)}">${esc(triggerLabel)}</button>
      </div>
      ${
        latest
          ? `<div class="card-latest-comment" title="${esc(latest.content)}">
               <strong>${esc(latest.user_name || "同事")}</strong>${latest.timecode_sec != null ? `<span class="mono-num" style="color:var(--brand);margin-right:3px;">@${esc(formatTimecodeMMSS(latest.timecode_sec))}</span>` : ""}${esc(latest.content)}
             </div>`
          : ""
      }
      <div class="card-notes-drawer ${isOpen ? "" : "hidden"}" data-notes-drawer="${esc(recordId)}"></div>
    </div>`;
}

function bindSingleCardNotesBar(barEl) {
  if (!barEl) return;
  const recId = barEl.dataset.notesRecId;
  if (!recId) return;
  barEl.addEventListener("click", (e) => e.stopPropagation());

  barEl.querySelectorAll("[data-del-tag-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteMaterialTagApi(recId, btn.dataset.delTagId);
    });
  });

  const toggleBtn = barEl.querySelector("[data-toggle-notes-drawer]");
  const drawer = barEl.querySelector(".card-notes-drawer");
  if (toggleBtn && drawer) {
    if (__openCardNotesDrawers.has(recId)) {
      drawer.classList.remove("hidden");
      renderNotesWidgetInto(drawer, recId, { compact: true });
    }
    toggleBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const willOpen = drawer.classList.contains("hidden");
      if (willOpen) {
        __openCardNotesDrawers.add(recId);
        drawer.classList.remove("hidden");
        drawer.innerHTML = `<div class="muted-small">加载评论与标签…</div>`;
        await fetchRecordAnnotations(recId, false);
        renderNotesWidgetInto(drawer, recId, { compact: true });
      } else {
        __openCardNotesDrawers.delete(recId);
        drawer.classList.add("hidden");
      }
    });
  }
}

function bindCardNotesBars(rootEl) {
  if (!rootEl) return;
  rootEl.querySelectorAll(".card-notes-bar").forEach(bindSingleCardNotesBar);
}

function renderNotesWidgetInto(container, recordId, opts = {}) {
  if (!container || !recordId) return;
  const ann = getCachedAnnotations(recordId) || { tags: [], comments: [], comment_count: 0 };
  const tags = Array.isArray(ann.tags) ? ann.tags : [];
  const comments = Array.isArray(ann.comments) ? ann.comments : [];
  const activeTagSet = new Set(tags.map((t) => t.tag));
  const getVideoEl = typeof opts.getVideoEl === "function" ? opts.getVideoEl : null;

  const currentTagsHtml = tags.length
    ? `<div style="display:flex;flex-wrap:wrap;gap:4px;">${tags
        .map(
          (t) => `<span class="mat-tag-pill is-${esc(t.color || "blue")}" title="${t.created_by_name ? esc(`由 ${t.created_by_name} 标记于 ${t.created_at || ""}`) : ""}">
            <span>#${esc(t.tag)}</span>
            ${t.can_delete ? `<button type="button" class="mat-tag-del" data-nw-del-tag="${esc(t.id)}" title="移除标签">×</button>` : ""}
          </span>`
        )
        .join("")}</div>`
    : "";

  const presetHtml = PRESET_MATERIAL_TAGS.map((p) => {
    const active = activeTagSet.has(p.tag);
    return `<button type="button" class="note-preset-btn ${active ? "is-active" : ""}" data-nw-preset-tag="${esc(p.tag)}" data-nw-preset-color="${esc(p.color)}" title="${active ? "已打标" : "点击快捷打标"}">${active ? "✓ " : "+ "}${esc(p.tag)}</button>`;
  }).join("");

  const commentsHtml = comments.length
    ? comments
        .map((c) => {
          const teamTxt = c.user_team_label ? ` · ${c.user_team_label}` : "";
          const tsShort = String(c.created_at || "").slice(5, 16);
          const tcBtn =
            c.timecode_sec != null
              ? `<button type="button" class="note-tc-btn mono-num" data-nw-seek="${esc(c.timecode_sec)}" title="点击跳转到 ${esc(formatTimecodeMMSS(c.timecode_sec))}">@${esc(formatTimecodeMMSS(c.timecode_sec))}</button>`
              : "";
          return `
            <div class="note-comment-item">
              <div class="note-comment-head">
                <span><span class="note-comment-author">${esc(c.user_name || "同事")}</span>${esc(teamTxt)} · <span class="mono-num">${esc(tsShort)}</span></span>
                ${c.can_delete ? `<button type="button" class="note-del-btn" data-nw-del-cmt="${esc(c.id)}" title="删除评论">删除</button>` : ""}
              </div>
              <div class="note-comment-body">${tcBtn}${esc(c.content)}</div>
            </div>`;
        })
        .join("")
    : `<div class="muted-small" style="font-size:11.5px;">还没有人记录想法，点击上方快捷标签或写下第一条点评吧～</div>`;

  container.innerHTML = `
    ${currentTagsHtml}
    <div class="notes-preset-row">${presetHtml}</div>
    <div class="notes-tag-input-row">
      <input type="text" class="notes-tag-input" maxlength="24" placeholder="自定义标签（回车添加，如：仙侠Demo情怀、反转钩子）…" />
      <button type="button" class="mini-btn nw-add-tag-btn">加标签</button>
    </div>
    <div class="notes-comment-form">
      <textarea class="notes-comment-textarea" maxlength="1000" placeholder="记录你的分析想法、可复用点或修改建议（Ctrl/Cmd+Enter 快速保存）…"></textarea>
      <div class="notes-comment-actions">
        ${
          getVideoEl
            ? `<label class="notes-tc-pill" title="勾选后自动记录当前视频播放秒数，点击可跳秒回放"><input type="checkbox" class="nw-tc-check" checked /><span>附带当前时间点</span></label>`
            : `<span class="muted-small" style="font-size:11px;">团队可见 · 自动留存</span>`
        }
        <button type="button" class="mini-btn nw-submit-cmt-btn" style="background:var(--brand);color:#fff;border-color:var(--brand);">保存想法</button>
      </div>
    </div>
    <div class="notes-comments-list">${commentsHtml}</div>`;

  // Bind preset tag toggles
  container.querySelectorAll("[data-nw-preset-tag]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const tagName = btn.dataset.nwPresetTag;
      const color = btn.dataset.nwPresetColor || "blue";
      const existing = tags.find((t) => t.tag === tagName);
      if (existing) {
        if (existing.can_delete) await deleteMaterialTagApi(recordId, existing.id);
      } else {
        await addMaterialTagApi(recordId, tagName, color);
      }
    });
  });

  // Bind delete tag buttons
  container.querySelectorAll("[data-nw-del-tag]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteMaterialTagApi(recordId, btn.dataset.nwDelTag);
    });
  });

  // Bind custom tag input
  const tagInput = container.querySelector(".notes-tag-input");
  const addTagBtn = container.querySelector(".nw-add-tag-btn");
  const submitTag = async () => {
    const val = (tagInput && tagInput.value || "").trim();
    if (!val) return;
    if (addTagBtn) addTagBtn.disabled = true;
    const ok = await addMaterialTagApi(recordId, val, "blue");
    if (ok && tagInput) tagInput.value = "";
    if (addTagBtn) addTagBtn.disabled = false;
  };
  addTagBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    submitTag();
  });
  tagInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      e.stopPropagation();
      submitTag();
    }
  });

  // Bind comment submission
  const cmtTa = container.querySelector(".notes-comment-textarea");
  const cmtBtn = container.querySelector(".nw-submit-cmt-btn");
  const tcCheck = container.querySelector(".nw-tc-check");
  const submitComment = async () => {
    const txt = (cmtTa && cmtTa.value || "").trim();
    if (!txt) {
      showToast("请先输入评论想法");
      return;
    }
    let tcSec = null;
    if (getVideoEl && tcCheck && tcCheck.checked) {
      const v = getVideoEl();
      if (v && !v.classList.contains("hidden") && Number.isFinite(v.currentTime) && v.currentTime > 0.2) {
        tcSec = Math.round(v.currentTime * 10) / 10;
      }
    }
    if (cmtBtn) cmtBtn.disabled = true;
    const ok = await addMaterialCommentApi(recordId, txt, { timecodeSec: tcSec });
    if (ok && cmtTa) cmtTa.value = "";
    if (cmtBtn) cmtBtn.disabled = false;
  };
  cmtBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    submitComment();
  });
  cmtTa?.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      e.stopPropagation();
      submitComment();
    }
  });

  // Bind comment delete & timecode seek
  container.querySelectorAll("[data-nw-del-cmt]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteMaterialCommentApi(recordId, btn.dataset.nwDelCmt);
    });
  });
  container.querySelectorAll("[data-nw-seek]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const sec = Number(btn.dataset.nwSeek || 0);
      if (typeof opts.onSeek === "function") {
        opts.onSeek(sec);
      } else if (getVideoEl) {
        const v = getVideoEl();
        if (v && !v.classList.contains("hidden")) {
          v.currentTime = sec;
          v.play().catch(() => {});
        }
      }
    });
  });
}

function renderReportNotesPanel(record) {
  const panel = $("reportNotesPanel");
  if (!panel) return;
  if (!record || !record.id || record.source_label === "拉片示范") {
    panel.classList.add("hidden");
    panel.innerHTML = "";
    return;
  }
  if (record.annotations) {
    seedAnnotationsCacheIfMissing(record.id, record.annotations);
  }
  const ann = getCachedAnnotations(record.id) || { tags: [], comments: [], comment_count: 0 };
  panel.classList.remove("hidden");
  panel.innerHTML = `
    <div class="report-notes-head">
      <span class="report-notes-title">团队评论与灵感标签</span>
      <span class="tag tag-neutral mono-num">${(ann.tags || []).length} 标签 · ${Number(ann.comment_count || 0)} 评论</span>
    </div>
    <div id="reportNotesMount"></div>`;
  const mount = $("reportNotesMount");
  if (mount) {
    renderNotesWidgetInto(mount, record.id, {
      getVideoEl: () => $("videoPlayer"),
      onSeek: (sec) => {
        const vp = $("videoPlayer");
        if (vp) {
          vp.currentTime = sec;
          vp.play().catch(() => {});
        }
      },
    });
  }
  if (!ann.loadedFull) {
    fetchRecordAnnotations(record.id, false);
  }
}

/* ============================================================
 * Multi-Window Draggable & Resizable Quick-Inspect Compare Manager
 * ============================================================ */
const QI_MAX_WINDOWS = 6;
const qiWinMgr = {
  windows: new Map(), // winId -> winObj
  topZ: 85,
  pinnedTopZ: 160,
  seq: 0,
  focusedWinId: "",
  controlsBound: false,
};

// Keep backward-compatible shim object for any callers reading qiState
const qiState = {
  get recordId() {
    const fw = qiWinMgr.windows.get(qiWinMgr.focusedWinId);
    return fw ? fw.recordId : "";
  },
  get batch() {
    const fw = qiWinMgr.windows.get(qiWinMgr.focusedWinId);
    return fw ? fw.batch : null;
  },
};

function updateQiCompareDock() {
  const dock = $("qiCompareDock");
  if (!dock) return;
  const count = qiWinMgr.windows.size;
  let pinnedCnt = 0;
  qiWinMgr.windows.forEach((w) => {
    if (w.pinned) pinnedCnt++;
  });
  dock.classList.toggle("hidden", count === 0);
  const cntEl = $("qiDockCount");
  if (cntEl) {
    cntEl.textContent = pinnedCnt > 0 ? `对比小窗 ${count}/${QI_MAX_WINDOWS} · 已置顶 ${pinnedCnt}` : `对比小窗 ${count}/${QI_MAX_WINDOWS}`;
  }
  const pinAllBtn = $("qiDockPinAllBtn");
  if (pinAllBtn) {
    const allPinned = count > 0 && pinnedCnt === count;
    pinAllBtn.textContent = allPinned ? "取消全置顶" : "全部置顶";
    pinAllBtn.classList.toggle("is-pinned-active", allPinned);
  }
  const tileBtn = $("qiDockTileBtn");
  if (tileBtn) tileBtn.textContent = count >= 2 ? `并排对比 (${count})` : "居中整理";
}

function clampWindowRect(left, top, width, height) {
  const topbarH = document.querySelector(".topbar")?.offsetHeight || 54;
  const minTop = Math.max(58, topbarH + 6);
  const w = Math.max(320, Math.min(window.innerWidth - 16, width || 420));
  const maxL = Math.max(8, window.innerWidth - w - 8);
  const maxT = Math.max(minTop, window.innerHeight - Math.min(height || 480, 180));
  return {
    left: Math.max(8, Math.min(maxL, left)),
    top: Math.max(minTop, Math.min(maxT, top)),
    width: w,
  };
}

function focusQuickInspectWin(winId, pulse = false) {
  const w = qiWinMgr.windows.get(winId);
  if (!w) return;
  if (w.pinned) {
    qiWinMgr.pinnedTopZ = Math.min(244, qiWinMgr.pinnedTopZ + 1);
    if (qiWinMgr.pinnedTopZ >= 244) {
      let z = 160;
      Array.from(qiWinMgr.windows.values())
        .filter((x) => x.pinned && x.id !== winId)
        .sort((a, b) => a.zIndex - b.zIndex)
        .forEach((x) => {
          x.zIndex = ++z;
          x.el.style.zIndex = String(x.zIndex);
        });
      qiWinMgr.pinnedTopZ = ++z;
    }
    w.zIndex = qiWinMgr.pinnedTopZ;
  } else {
    qiWinMgr.topZ = Math.min(114, qiWinMgr.topZ + 1);
    if (qiWinMgr.topZ >= 114) {
      let z = 85;
      Array.from(qiWinMgr.windows.values())
        .filter((x) => !x.pinned && x.id !== winId)
        .sort((a, b) => a.zIndex - b.zIndex)
        .forEach((x) => {
          x.zIndex = ++z;
          x.el.style.zIndex = String(x.zIndex);
        });
      qiWinMgr.topZ = ++z;
    }
    w.zIndex = qiWinMgr.topZ;
  }
  w.el.style.zIndex = String(w.zIndex);
  qiWinMgr.focusedWinId = winId;
  qiWinMgr.windows.forEach((other, id) => {
    other.el.classList.toggle("is-focused", id === winId);
  });
  if (pulse) {
    w.el.classList.remove("is-pulse");
    void w.el.offsetWidth;
    w.el.classList.add("is-pulse");
  }
}

function setQuickInspectPin(winId, pinned, { silent = false } = {}) {
  const w = qiWinMgr.windows.get(winId);
  if (!w) return;
  w.pinned = Boolean(pinned);
  w.el.classList.toggle("is-pinned", w.pinned);
  const pinBtn = w.el.querySelector(".qi-pin-btn");
  if (pinBtn) {
    pinBtn.classList.toggle("is-pinned", w.pinned);
    pinBtn.setAttribute("aria-pressed", String(w.pinned));
    pinBtn.title = w.pinned
      ? "已强制置顶（退出或切换合集不会消失，始终显示在最上层；点击取消置顶）"
      : "点击强制置顶（跨合集对比时不消失，始终在最上层）";
    const lbl = pinBtn.querySelector(".qi-pin-lbl");
    if (lbl) lbl.textContent = w.pinned ? "已置顶" : "置顶";
  }
  const pinHint = w.el.querySelector(".qi-batch-pin-hint");
  if (pinHint) {
    pinHint.classList.toggle("hidden", !w.pinned);
  }
  focusQuickInspectWin(winId, false);
  updateQiCompareDock();
  if (!silent) {
    showToast(w.pinned ? "已强制置顶：退出或切换其他合集时该对比小窗会持续保留" : "已取消置顶");
  }
}

function togglePinAllQuickInspectWindows() {
  const list = Array.from(qiWinMgr.windows.values());
  if (!list.length) return;
  const allPinned = list.every((w) => w.pinned);
  const nextPin = !allPinned;
  list.forEach((w) => setQuickInspectPin(w.id, nextPin, { silent: true }));
  showToast(nextPin ? `已将全部 ${list.length} 个小窗强制置顶（可跨合集对比）` : "已取消全部小窗置顶");
}

function stopWinVideoEl(vid) {
  if (!vid) return;
  try {
    vid.pause();
    vid.removeAttribute("src");
    vid.dataset.srcUrl = "";
    vid.poster = "";
    vid.load();
  } catch {
    // ignore
  }
}

function closeSingleQuickInspectWin(winId) {
  const w = qiWinMgr.windows.get(winId);
  if (!w) return;
  stopWinVideoEl(w.el.querySelector(".qi-video"));
  w.el.remove();
  qiWinMgr.windows.delete(winId);
  if (qiWinMgr.focusedWinId === winId) {
    let bestId = "";
    let bestZ = -1;
    qiWinMgr.windows.forEach((other, id) => {
      if (other.zIndex > bestZ) {
        bestZ = other.zIndex;
        bestId = id;
      }
    });
    qiWinMgr.focusedWinId = bestId;
    if (bestId) focusQuickInspectWin(bestId, false);
  }
  updateQiCompareDock();
}

function closeQuickInspectWin(opts = {}) {
  if (opts && opts.winId) {
    closeSingleQuickInspectWin(opts.winId);
    return;
  }
  if (opts && opts.recordId) {
    Array.from(qiWinMgr.windows.values()).forEach((w) => {
      if (w.recordId === opts.recordId) closeSingleQuickInspectWin(w.id);
    });
    return;
  }
  const keepPinned = Boolean(opts && opts.keepPinned);
  Array.from(qiWinMgr.windows.values()).forEach((w) => {
    if (keepPinned && w.pinned) return;
    closeSingleQuickInspectWin(w.id);
  });
}

function tileQuickInspectWindows() {
  const list = Array.from(qiWinMgr.windows.values());
  const n = list.length;
  if (!n) return;
  const topbarH = document.querySelector(".topbar")?.offsetHeight || 54;
  const pad = 12;
  const dockReserve = 62;
  const availW = Math.max(340, window.innerWidth - pad * 2);
  const availH = Math.max(360, window.innerHeight - topbarH - pad * 2 - dockReserve);
  const cols = n === 1 ? 1 : n <= 3 ? n : Math.ceil(n / 2);
  const rows = Math.ceil(n / cols);
  const cellW = Math.max(320, Math.floor((availW - pad * (cols - 1)) / cols));
  const cellH = Math.max(340, Math.floor((availH - pad * (rows - 1)) / rows));

  list.forEach((w, idx) => {
    w.collapsed = false;
    w.el.classList.remove("is-collapsed");
    const colBtn = w.el.querySelector(".qi-collapse-btn");
    if (colBtn) colBtn.textContent = "收起";
    const r = Math.floor(idx / cols);
    const c = idx % cols;
    const targetW = n === 1 ? Math.min(460, availW) : cellW;
    const left = n === 1 ? Math.round((window.innerWidth - targetW) / 2) : pad + c * (cellW + pad);
    const top = topbarH + pad + r * (cellH + pad);
    w.left = left;
    w.top = top;
    w.width = targetW;
    w.el.style.left = `${left}px`;
    w.el.style.top = `${top}px`;
    w.el.style.width = `${targetW}px`;
    w.el.style.height = `${cellH}px`;
    w.el.style.maxHeight = `${cellH}px`;
  });
  showToast(n >= 2 ? `已将 ${n} 个视频小窗并排平铺对比` : "已整理小窗位置");
}

function playAllQuickInspectVideos() {
  let played = 0;
  qiWinMgr.windows.forEach((w) => {
    const v = w.el.querySelector(".qi-video");
    if (v && !v.classList.contains("hidden") && v.src) {
      if (v.ended) v.currentTime = 0;
      v.play().catch(() => {});
      played++;
    }
  });
  if (played) showToast(`已同步播放 ${played} 个视频小窗`);
}

function pauseAllQuickInspectVideos() {
  qiWinMgr.windows.forEach((w) => {
    const v = w.el.querySelector(".qi-video");
    if (v) {
      try { v.pause(); } catch {}
    }
  });
}

function muteAllQuickInspectVideos() {
  let anyUnmuted = false;
  qiWinMgr.windows.forEach((w) => {
    if (!w.muted) anyUnmuted = true;
  });
  const nextMute = anyUnmuted;
  qiWinMgr.windows.forEach((w) => {
    w.muted = nextMute;
    const v = w.el.querySelector(".qi-video");
    if (v) v.muted = nextMute;
    const btn = w.el.querySelector(".qi-mute-btn");
    if (btn) {
      btn.classList.toggle("is-muted", nextMute);
      btn.textContent = nextMute ? "已静" : "声音";
    }
  });
  showToast(nextMute ? "已全部静音（可单独点某个小窗恢复声音）" : "已恢复全部小窗声音");
}

function computeNextCascadePos(width = 420, height = 590) {
  const topbarH = document.querySelector(".topbar")?.offsetHeight || 54;
  const count = qiWinMgr.windows.size;
  if (count === 0) {
    return clampWindowRect(window.innerWidth - width - 22, Math.max(topbarH + 14, window.innerHeight - height - 62), width, height);
  }
  // Place side-by-side going left first, then cascade cleanly
  const stepX = Math.min(width + 14, Math.floor((window.innerWidth - 40) / 3));
  const baseRight = window.innerWidth - width - 22;
  const slot = count % 3;
  const rowOffset = Math.floor(count / 3) * 34;
  const rawLeft = baseRight - slot * stepX;
  const rawTop = Math.max(topbarH + 14, window.innerHeight - height - 62) - rowOffset;
  return clampWindowRect(rawLeft, rawTop, width, height);
}

function initQuickInspectControls() {
  if (qiWinMgr.controlsBound) return;
  qiWinMgr.controlsBound = true;

  $("qiDockPinAllBtn")?.addEventListener("click", togglePinAllQuickInspectWindows);
  $("qiDockTileBtn")?.addEventListener("click", tileQuickInspectWindows);
  $("qiDockPlayAllBtn")?.addEventListener("click", playAllQuickInspectVideos);
  $("qiDockPauseAllBtn")?.addEventListener("click", pauseAllQuickInspectVideos);
  $("qiDockMuteAllBtn")?.addEventListener("click", muteAllQuickInspectVideos);
  $("qiDockCloseAllBtn")?.addEventListener("click", () => closeQuickInspectWin({ all: true }));

  window.addEventListener("resize", () => {
    qiWinMgr.windows.forEach((w) => {
      const clamped = clampWindowRect(w.left, w.top, w.el.offsetWidth || w.width, w.el.offsetHeight || 520);
      w.left = clamped.left;
      w.top = clamped.top;
      w.el.style.left = `${Math.round(clamped.left)}px`;
      w.el.style.top = `${Math.round(clamped.top)}px`;
    });
  });

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && qiWinMgr.windows.size > 0) {
      // Avoid closing if user is typing in an input/textarea or a modal is open
      const tag = (e.target && e.target.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (!$("perfVideoModal")?.classList.contains("hidden")) return;
      if (!$("metricsImportModal")?.classList.contains("hidden")) return;
      const focused = qiWinMgr.windows.get(qiWinMgr.focusedWinId);
      if (focused && !focused.pinned) {
        closeSingleQuickInspectWin(focused.id);
      } else {
        // Only close the topmost unpinned window on Esc; pinned windows require explicit × click
        const unpinned = Array.from(qiWinMgr.windows.values())
          .filter((w) => !w.pinned)
          .sort((a, b) => b.zIndex - a.zIndex);
        if (unpinned.length) closeSingleQuickInspectWin(unpinned[0].id);
      }
    }
  });
}

async function loadRecordIntoQuickWin(w, recordId, ctx = {}) {
  if (!w || !recordId) return;
  const loadToken = ++w.loadToken;
  w.recordId = recordId;
  if (ctx.batch !== undefined) w.batch = ctx.batch;
  if (Array.isArray(ctx.items)) w.items = ctx.items;
  if (ctx.weeklyMap) w.weeklyMap = ctx.weeklyMap;
  if (ctx.perfMetrics !== undefined) w.explicitPerf = ctx.perfMetrics;
  w.curIdx = w.items.findIndex((it) => it.record_id === recordId);

  const prevBtn = w.el.querySelector(".qi-prev-btn");
  const nextBtn = w.el.querySelector(".qi-next-btn");
  if (prevBtn) prevBtn.disabled = w.curIdx <= 0;
  if (nextBtn) nextBtn.disabled = w.curIdx < 0 || w.curIdx >= w.items.length - 1;

  const vid = w.el.querySelector(".qi-video");
  const img = w.el.querySelector(".qi-img");
  const emptyBox = w.el.querySelector(".qi-media-empty");
  const titleEl = w.el.querySelector(".qi-title");
  const badgeEl = w.el.querySelector(".qi-id-pill");
  const metaEl = w.el.querySelector(".qi-meta-row");
  const perfMount = w.el.querySelector(".qi-perf-mount");
  const plotEl = w.el.querySelector(".qi-summary-v");
  const voBox = w.el.querySelector(".qi-vo-box");
  const voTxt = w.el.querySelector(".qi-vo-v");
  const segsWrap = w.el.querySelector(".qi-segs-wrap");
  const segList = w.el.querySelector(".qi-segs-list");
  const notesMount = w.el.querySelector(".qi-notes-mount");

  stopWinVideoEl(vid);
  img?.classList.add("hidden");
  emptyBox?.classList.add("hidden");

  let rec = __quickRecordCache.get(recordId);
  if (!rec) {
    if (titleEl) titleEl.textContent = "正在加载素材详情…";
    if (plotEl) plotEl.textContent = "加载中…";
    try {
      const r = await fetch(`/api/history/${encodeURIComponent(recordId)}`);
      if (!r.ok) throw new Error("未找到素材记录");
      rec = await r.json();
      setQuickRecordCache(recordId, rec);
    } catch (err) {
      if (w.loadToken === loadToken) {
        if (plotEl) plotEl.textContent = err.message;
        vid?.classList.add("hidden");
        img?.classList.add("hidden");
        emptyBox?.classList.remove("hidden");
      }
      return;
    }
  }
  if (w.loadToken !== loadToken || !qiWinMgr.windows.has(w.id)) return;

  if (rec.annotations) {
    seedAnnotationsCacheIfMissing(recordId, rec.annotations);
  }

  const rep = rec.report || {};
  const media = rec.media_info || {};
  const core = rep.core_logic || {};
  const tr = rec.transcript_info || {};
  const frames = media.frames || [];
  const segs = rep.segments || [];

  const did = String(rec.design_id || "").trim();
  const mid = String(rec.material_id || "").trim();
  const primaryId = did || mid || rec.id;
  let displayIdx = w.curIdx >= 0 ? w.curIdx + 1 : 0;
  if (w.batch && Array.isArray(w.batch.items)) {
    const rawIdx = w.batch.items.findIndex((it) => it.record_id === recordId);
    if (rawIdx >= 0) displayIdx = rawIdx + 1;
  }
  const idxTag = displayIdx > 0 ? `#${String(displayIdx).padStart(2, "0")} · ` : "";
  if (badgeEl) badgeEl.textContent = `${idxTag}${primaryId}`;
  if (titleEl) titleEl.textContent = cleanMaterialTitleForTable(rec.title || "", primaryId);

  const metaParts = [
    did ? `设计ID ${did}` : "",
    mid && mid !== did ? `视频ID ${mid}` : "",
    media.duration ? `${media.duration}s` : "",
    media.orientation || "",
    rep.audio_mode || "",
  ].filter(Boolean);
  if (metaEl) metaEl.textContent = metaParts.join(" · ");

  // Show source batch bar so cross-batch comparison clearly labels each channel/collection
  const batchBar = w.el.querySelector(".qi-batch-source-bar");
  const batchNameEl = w.el.querySelector(".qi-batch-source-name");
  const batchPinHint = w.el.querySelector(".qi-batch-pin-hint");
  if (batchBar && batchNameEl) {
    if (w.batch && w.batch.name) {
      batchNameEl.textContent = `来源合集：${w.batch.name}`;
      batchNameEl.title = w.batch.name;
      batchBar.classList.remove("hidden");
      if (batchPinHint) batchPinHint.classList.toggle("hidden", !w.pinned);
    } else {
      batchBar.classList.add("hidden");
    }
  }

  // Feature 1: Render Spend & Pay Performance Metrics directly inside the floating window!
  const resolvedPm = resolvePerfMetricsForRecord(recordId, rec, w.batch, w.explicitPerf);
  if (resolvedPm && !w.explicitPerf) w.explicitPerf = resolvedPm;
  if (perfMount) {
    const canImport = Boolean(w.batch && w.batch.can_edit !== false && state.currentBatch && state.currentBatch.id === w.batch.id);
    perfMount.innerHTML = renderQiPerfBoxHtml(resolvedPm, { canImport });
    perfMount.querySelector(".qi-go-import-btn")?.addEventListener("click", () => {
      openMetricsImportModal();
    });
  }

  // Playable mini video
  const safeQiVidUrl = safeMediaPlayUrl(media.video_url) || safeMediaPlayUrl(resolvedPm && resolvedPm.video_url);
  if (safeQiVidUrl && vid) {
    emptyBox?.classList.add("hidden");
    img?.classList.add("hidden");
    vid.classList.remove("hidden");
    vid.muted = Boolean(w.muted);
    vid.poster = frames[0] ? frames[0].url : "";
    vid.dataset.srcUrl = safeQiVidUrl;
    vid.src = safeQiVidUrl;
    vid.load();
  } else if (frames[0] && frames[0].url && img) {
    stopWinVideoEl(vid);
    emptyBox?.classList.add("hidden");
    vid?.classList.add("hidden");
    img.src = frames[0].url;
    img.classList.remove("hidden");
  } else {
    stopWinVideoEl(vid);
    vid?.classList.add("hidden");
    img?.classList.add("hidden");
    img?.removeAttribute("src");
    emptyBox?.classList.remove("hidden");
  }

  // Brief plot summary
  const briefLine =
    (w.weeklyMap && (w.weeklyMap[recordId] || w.weeklyMap[mid] || w.weeklyMap[did])) ||
    core.overall_flow ||
    rep.video_synopsis ||
    (rep.flow_chain || []).join(" → ") ||
    "见下方分镜节点";
  if (plotEl) plotEl.textContent = briefLine;

  // Opening voiceover
  const voLines = (tr.segments || []).slice(0, 2).map((s) => s.text).filter(Boolean).join(" ");
  if (voLines && voBox && voTxt) {
    voTxt.textContent = voLines.slice(0, 80);
    voBox.classList.remove("hidden");
  } else {
    voBox?.classList.add("hidden");
  }

  // Clickable segment beats
  if (segs.length && segsWrap && segList) {
    segsWrap.classList.remove("hidden");
    segList.innerHTML = segs
      .map((s) => {
        const st = Number(s.start_sec) || 0;
        const tLabel = String(s.time_range || "").split(/\s*[-–—~至]\s*/)[0].trim() || `${st.toFixed(1)}s`;
        return `<button type="button" class="qi-seg-btn" data-qi-ts="${st}" title="点击跳转并播放该段">
          <span class="qi-seg-ts mono-num">${esc(tLabel)}</span>
          <span>${esc(s.headline || s.logic_role || "")}</span>
        </button>`;
      })
      .join("");
    segList.querySelectorAll("[data-qi-ts]").forEach((b) => {
      b.addEventListener("click", () => {
        const t = Number(b.dataset.qiTs) || 0;
        if (vid && !vid.classList.contains("hidden")) {
          vid.currentTime = t;
          vid.play().catch(() => {});
        }
      });
    });
  } else {
    segsWrap?.classList.add("hidden");
  }

  // Feature 3: Mount Team Comments & Tags right inside the floating window!
  if (notesMount) {
    renderNotesWidgetInto(notesMount, recordId, {
      compact: true,
      getVideoEl: () => vid,
    });
    const cachedAnn = getCachedAnnotations(recordId);
    if (!cachedAnn || !cachedAnn.loadedFull) {
      fetchRecordAnnotations(recordId, false);
    }
  }
}

async function openQuickInspectWin(recordId, ctx = {}) {
  if (!recordId) return;
  const layer = $("quickInspectLayer");
  if (!layer) return;
  hideBatchMatHoverPop();

  // If this exact (recordId + source batch) is already open, focus & uncollapse it.
  // Opening the SAME video from a DIFFERENT batch opens a second window so users can compare its spend/pay across channels!
  const targetBatchId = String((ctx.batch && ctx.batch.id) || "");
  if (!ctx.forceNew) {
    for (const w of qiWinMgr.windows.values()) {
      const winBatchId = String((w.batch && w.batch.id) || "");
      if (w.recordId === recordId && winBatchId === targetBatchId) {
        if (w.collapsed) {
          w.collapsed = false;
          w.el.classList.remove("is-collapsed");
          const colBtn = w.el.querySelector(".qi-collapse-btn");
          if (colBtn) colBtn.textContent = "收起";
        }
        focusQuickInspectWin(w.id, true);
        return;
      }
    }
  }

  if (qiWinMgr.windows.size >= QI_MAX_WINDOWS) {
    showToast(`最多同时打开 ${QI_MAX_WINDOWS} 个视频对比小窗，请先关闭不需要的窗口`);
    return;
  }

  const winId = `qiw_${++qiWinMgr.seq}`;
  const initWidth = 420;
  const initPos = computeNextCascadePos(initWidth, 600);
  const el = document.createElement("div");
  el.className = "quick-inspect-win";
  el.dataset.winId = winId;
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-label", "视频对比小窗");
  el.style.left = `${Math.round(initPos.left)}px`;
  el.style.top = `${Math.round(initPos.top)}px`;
  el.style.width = `${initPos.width}px`;

  el.innerHTML = `
    <div class="qi-head" title="按住此处可自由拖拽小窗到屏幕任意位置">
      <div class="qi-head-left">
        <span class="qi-grip" aria-hidden="true">
          <svg width="10" height="14" viewBox="0 0 10 14" fill="currentColor"><circle cx="3" cy="3" r="1"/><circle cx="7" cy="3" r="1"/><circle cx="3" cy="7" r="1"/><circle cx="7" cy="7" r="1"/><circle cx="3" cy="11" r="1"/><circle cx="7" cy="11" r="1"/></svg>
        </span>
        <span class="qi-id-pill mono-num">加载中</span>
        <span class="qi-title">加载中…</span>
      </div>
      <div class="qi-head-actions">
        <button type="button" class="qi-pin-btn" aria-pressed="false" title="点击强制置顶（跨合集对比时不消失，始终显示在最上层）">
          <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 2.5l4 4-1.5 1.5-1-.5-2.5 2.5.5 2-1.5 1.5-2.5-2.5L2 14l3-3L2.5 8.5 4 7l2 .5L8.5 5l-.5-1L9.5 2.5z"/></svg>
          <span class="qi-pin-lbl">置顶</span>
        </button>
        <button type="button" class="qi-hdr-icon-btn qi-mute-btn" title="静音 / 恢复声音">声音</button>
        <button type="button" class="qi-hdr-icon-btn qi-collapse-btn" title="折叠 / 展开小窗">收起</button>
        <button type="button" class="qi-hdr-btn qi-open-full-btn" title="进入完整双栏深度拆解页">完整拆解</button>
        <button type="button" class="qi-close-btn" aria-label="关闭小窗" title="关闭（Esc）">
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M4 4l8 8M12 4l-8 8"/></svg>
        </button>
      </div>
    </div>
    <div class="qi-media-box">
      <video class="qi-video" controls playsinline preload="metadata"></video>
      <img class="qi-img hidden" alt="素材画面" />
      <div class="qi-media-empty hidden">暂无视频/关键帧预览</div>
    </div>
    <div class="qi-body">
      <div class="qi-batch-source-bar hidden">
        <span class="qi-batch-source-name"></span>
        <span class="qi-batch-pin-hint hidden">已置顶</span>
      </div>
      <div class="qi-meta-row mono-num"></div>
      <div class="qi-perf-mount"></div>
      <div class="qi-summary-box">
        <div class="qi-summary-k">这条素材讲什么</div>
        <div class="qi-summary-v">加载中…</div>
      </div>
      <div class="qi-vo-box hidden">
        <span class="qi-vo-k">开场口播</span>
        <span class="qi-vo-v"></span>
      </div>
      <div class="qi-segs-wrap">
        <div class="qi-segs-title">剧情分镜节点（点击直接跳秒回放）</div>
        <div class="qi-segs-list"></div>
      </div>
      <div class="qi-notes-box">
        <div class="qi-notes-head">
          <span>团队评论与灵感标签</span>
          <span class="muted-small" style="font-weight:400;">直接留存，全组同步</span>
        </div>
        <div class="qi-notes-mount"></div>
      </div>
    </div>
    <div class="qi-foot">
      <div class="qi-foot-nav">
        <button type="button" class="mini-btn qi-prev-btn">上一条</button>
        <button type="button" class="mini-btn qi-next-btn">下一条</button>
        <button type="button" class="mini-btn qi-spawn-next-btn" title="新开一个小窗加载下一条素材并排对比">+对比下条</button>
      </div>
      <button type="button" class="mini-btn qi-copy-row-btn">复制周报行</button>
    </div>
    <div class="qi-resize-handle" title="拖拽调整小窗大小"></div>`;

  layer.appendChild(el);
  const w = {
    id: winId,
    recordId,
    el,
    batch: ctx.batch || null,
    items: Array.isArray(ctx.items) ? ctx.items : [],
    weeklyMap: ctx.weeklyMap || {},
    explicitPerf: ctx.perfMetrics || resolvePerfMetricsForRecord(recordId, null, ctx.batch || null, null),
    curIdx: -1,
    zIndex: qiWinMgr.topZ,
    pinned: Boolean(ctx.pinned),
    collapsed: false,
    muted: qiWinMgr.windows.size > 0, // Auto-mute 2nd+ windows so audio never clashes by default!
    left: initPos.left,
    top: initPos.top,
    width: initPos.width,
    loadToken: 0,
  };
  qiWinMgr.windows.set(winId, w);
  focusQuickInspectWin(winId, false);
  updateQiCompareDock();

  // Reflect initial mute state
  const muteBtn = el.querySelector(".qi-mute-btn");
  if (muteBtn && w.muted) {
    muteBtn.classList.add("is-muted");
    muteBtn.textContent = "已静";
  }

  // Click anywhere on window brings to front
  el.addEventListener("pointerdown", () => focusQuickInspectWin(winId, false));

  // Dragging logic on header bar
  const bar = el.querySelector(".qi-head");
  let dragging = false;
  let dragOx = 0;
  let dragOy = 0;
  bar?.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    dragging = true;
    const rect = el.getBoundingClientRect();
    dragOx = e.clientX - rect.left;
    dragOy = e.clientY - rect.top;
    el.classList.add("is-dragging");
    try { bar.setPointerCapture(e.pointerId); } catch {}
  });
  bar?.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const pos = clampWindowRect(e.clientX - dragOx, e.clientY - dragOy, el.offsetWidth || w.width, el.offsetHeight || 520);
    w.left = pos.left;
    w.top = pos.top;
    el.style.left = `${Math.round(pos.left)}px`;
    el.style.top = `${Math.round(pos.top)}px`;
  });
  const endDrag = () => {
    if (!dragging) return;
    dragging = false;
    el.classList.remove("is-dragging");
  };
  bar?.addEventListener("pointerup", endDrag);
  bar?.addEventListener("pointercancel", endDrag);

  // Corner resize logic
  const resizeHandle = el.querySelector(".qi-resize-handle");
  let resizing = false;
  let startX = 0;
  let startY = 0;
  let startW = 0;
  let startH = 0;
  resizeHandle?.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    resizing = true;
    const rect = el.getBoundingClientRect();
    startX = e.clientX;
    startY = e.clientY;
    startW = rect.width;
    startH = rect.height;
    el.classList.add("is-dragging");
    try { resizeHandle.setPointerCapture(e.pointerId); } catch {}
  });
  resizeHandle?.addEventListener("pointermove", (e) => {
    if (!resizing) return;
    const nextW = Math.max(320, Math.min(window.innerWidth - w.left - 8, startW + (e.clientX - startX)));
    const nextH = Math.max(320, Math.min(window.innerHeight - w.top - 12, startH + (e.clientY - startY)));
    w.width = nextW;
    el.style.width = `${Math.round(nextW)}px`;
    el.style.height = `${Math.round(nextH)}px`;
    el.style.maxHeight = `${Math.round(nextH)}px`;
  });
  const endResize = () => {
    if (!resizing) return;
    resizing = false;
    el.classList.remove("is-dragging");
  };
  resizeHandle?.addEventListener("pointerup", endResize);
  resizeHandle?.addEventListener("pointercancel", endResize);

  // Header action buttons
  const pinBtn = el.querySelector(".qi-pin-btn");
  pinBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    setQuickInspectPin(winId, !w.pinned);
  });
  if (w.pinned) {
    setQuickInspectPin(winId, true, { silent: true });
  }

  muteBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    w.muted = !w.muted;
    const v = el.querySelector(".qi-video");
    if (v) v.muted = w.muted;
    muteBtn.classList.toggle("is-muted", w.muted);
    muteBtn.textContent = w.muted ? "已静" : "声音";
  });

  const colBtn = el.querySelector(".qi-collapse-btn");
  colBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    w.collapsed = !w.collapsed;
    el.classList.toggle("is-collapsed", w.collapsed);
    colBtn.textContent = w.collapsed ? "展开" : "收起";
  });

  el.querySelector(".qi-close-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeSingleQuickInspectWin(winId);
  });

  el.querySelector(".qi-open-full-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    const rid = w.recordId;
    const b = w.batch;
    if (!rid) return;
    if (b) {
      openRecordFromBatch(b, rid);
    } else {
      const navSeq = ++__viewNavSeq;
      state.activeBatchContext = null;
      fetch(`/api/history/${encodeURIComponent(rid)}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((rec) => {
          if (rec && navSeq === __viewNavSeq) renderReport(rec);
        })
        .catch(() => {});
    }
  });

  // Prev / Next in-place navigation
  el.querySelector(".qi-prev-btn")?.addEventListener("click", () => {
    if (w.curIdx > 0) {
      const prev = w.items[w.curIdx - 1];
      if (prev && prev.record_id) {
        loadRecordIntoQuickWin(w, prev.record_id, { perfMetrics: prev.perf_metrics || null });
      }
    }
  });
  el.querySelector(".qi-next-btn")?.addEventListener("click", () => {
    if (w.curIdx >= 0 && w.curIdx < w.items.length - 1) {
      const next = w.items[w.curIdx + 1];
      if (next && next.record_id) {
        loadRecordIntoQuickWin(w, next.record_id, { perfMetrics: next.perf_metrics || null });
      }
    }
  });

  // Spawn next unopened material into a new side-by-side compare window
  const spawnBtn = el.querySelector(".qi-spawn-next-btn");
  if (spawnBtn) {
    spawnBtn.classList.toggle("hidden", w.items.length < 2);
    spawnBtn.addEventListener("click", () => {
      const openedIds = new Set(Array.from(qiWinMgr.windows.values()).map((x) => x.recordId));
      let candidate = null;
      for (let i = Math.max(0, w.curIdx + 1); i < w.items.length; i++) {
        if (w.items[i] && w.items[i].record_id && !openedIds.has(w.items[i].record_id)) {
          candidate = w.items[i];
          break;
        }
      }
      if (!candidate) {
        candidate = w.items.find((it) => it && it.record_id && !openedIds.has(it.record_id));
      }
      if (!candidate) {
        showToast("当前列表里的素材都已打开对比了");
        return;
      }
      openQuickInspectWin(candidate.record_id, {
        batch: w.batch,
        items: w.items,
        weeklyMap: w.weeklyMap,
        perfMetrics: candidate.perf_metrics || null,
      });
    });
  }

  // Copy 3-column weekly row
  el.querySelector(".qi-copy-row-btn")?.addEventListener("click", () => {
    const item = w.items[w.curIdx];
    const cached = __quickRecordCache.get(w.recordId);
    const target = item || (cached ? {
      record_id: cached.id,
      design_id: cached.design_id,
      material_id: cached.material_id,
      title: cached.title,
      plot_summary: ((cached.report || {}).core_logic || {}).overall_flow || "",
      flow_preview: ((cached.report || {}).flow_chain || []).join(" → "),
    } : null);
    if (target) {
      copyText(formatSingleWeeklyBriefLine(target, w.weeklyMap), "已复制该条 3 列周报行（设计ID / 素材名 / 素材节奏逻辑）");
    }
  });

  await loadRecordIntoQuickWin(w, recordId, ctx);
}

/* ============================================================
 * Multi-User Auth, Visibility Switcher & Admin Team/Storage UI
 * ============================================================ */
let __authModalTab = "login";
let __pendingLoadFromHash = null;

function renderTeamCheckboxes(container, selectedCodes = []) {
  if (!container) return;
  const sel = new Set(Array.isArray(selectedCodes) ? selectedCodes : []);
  if (!sel.size && state.currentUser?.team_group) {
    sel.add(state.currentUser.team_group);
  }
  const teams = Array.isArray(state.teams) && state.teams.length ? state.teams : [];
  container.innerHTML =
    `<span class="muted-small" style="margin-right:2px;">勾选可见小组：</span>` +
    teams
      .map(
        (t) => `
      <label class="vis-team-check-pill">
        <input type="checkbox" value="${esc(t.code)}" ${sel.has(t.code) ? "checked" : ""} />
        <span>${esc(t.label)}</span>
      </label>`
      )
      .join("");
}

function getCheckedTeamsFromContainer(container) {
  if (!container) return [];
  return Array.from(container.querySelectorAll('input[type="checkbox"]:checked'))
    .map((el) => String(el.value || "").trim())
    .filter(Boolean);
}

function setBatchCreateVisibility(mode) {
  const m = mode === "public" || mode === "team" ? mode : "private";
  state.batchCreateVis = m;
  document.querySelectorAll("[data-batch-vis]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.batchVis === m);
  });
  const teamBox = $("batchVisTeamChecks");
  if (teamBox) {
    if (m === "team") {
      renderTeamCheckboxes(teamBox, [state.currentUser?.team_group || "creative"]);
      teamBox.classList.remove("hidden");
    } else {
      teamBox.classList.add("hidden");
    }
  }
}

function openVisibilityModal(kind, entity) {
  if (!entity || !entity.id || entity.can_edit === false) return;
  state.visModalTarget = { kind: kind === "record" ? "record" : "batch", entity };
  const m = entity.visibility === "public" || entity.visibility === "team" ? entity.visibility : "private";
  state.visModalMode = m;
  if ($("batchVisModalTitle")) {
    const labelName = String(entity.name || entity.title || "").trim();
    const shortName = labelName ? ` · ${labelName.length > 22 ? labelName.slice(0, 22) + "…" : labelName}` : "";
    $("batchVisModalTitle").textContent = (kind === "record" ? "调整单条素材可见范围" : "调整合集可见范围") + shortName;
  }
  document.querySelectorAll("[data-vis-modal]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.visModal === m);
  });
  const teamBox = $("visModalTeamChecks");
  if (teamBox) {
    renderTeamCheckboxes(
      teamBox,
      entity.visible_teams && entity.visible_teams.length
        ? entity.visible_teams
        : [entity.owner_team || state.currentUser?.team_group || "creative"]
    );
    teamBox.classList.toggle("hidden", m !== "team");
  }
  $("batchVisModal")?.classList.remove("hidden");
}

function openBatchVisModal(batch) {
  openVisibilityModal("batch", batch);
}

function setVisModalMode(mode) {
  const m = mode === "public" || mode === "team" ? mode : "private";
  state.visModalMode = m;
  document.querySelectorAll("[data-vis-modal]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.visModal === m);
  });
  $("visModalTeamChecks")?.classList.toggle("hidden", m !== "team");
}

async function saveBatchVisibilitySettings() {
  const target = state.visModalTarget || (state.currentBatch?.id ? { kind: "batch", entity: state.currentBatch } : null);
  if (!target || !target.entity?.id) return;
  const vis = state.visModalMode || "private";
  const teams = vis === "team" ? getCheckedTeamsFromContainer($("visModalTeamChecks")) : [];
  if (vis === "team" && !teams.length) {
    showToast("组内分享请至少勾选 1 个可见小组");
    return;
  }
  const btn = $("saveBatchVisModalBtn");
  if (btn) btn.disabled = true;
  try {
    const endpoint =
      target.kind === "record"
        ? `/api/history/${encodeURIComponent(target.entity.id)}/organize`
        : `/api/batches/${encodeURIComponent(target.entity.id)}`;
    const r = await fetch(endpoint, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ visibility: vis, visible_teams: teams }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "保存权限失败");
    if (target.kind === "record") {
      $("batchVisModal")?.classList.add("hidden");
      if (state.currentRecord?.id === target.entity.id) {
        state.currentRecord.visibility = d.visibility;
        state.currentRecord.visible_teams = d.visible_teams || [];
        state.currentRecord.visibility_label = d.visibility_label;
        if (d.owner_user_id !== undefined) state.currentRecord.owner_user_id = d.owner_user_id;
        if (d.owner_name !== undefined) state.currentRecord.owner_name = d.owner_name;
        if (d.owner_team !== undefined) state.currentRecord.owner_team = d.owner_team;
        if (d.owner_team_label !== undefined) state.currentRecord.owner_team_label = d.owner_team_label;
        if (!$("reportSection")?.classList.contains("hidden")) {
          renderReport(state.currentRecord);
        }
      }
      loadHomeRecentHistory();
      if (!$("libraryViewSection")?.classList.contains("hidden")) {
        openLibraryView(libState.activeTab || "assets", false);
      }
    } else {
      $("batchVisModal")?.classList.add("hidden");
      if (state.currentBatch?.id === target.entity.id) {
        state.currentBatch.visibility = d.visibility;
        state.currentBatch.visible_teams = d.visible_teams || [];
        state.currentBatch.visibility_label = d.visibility_label;
        if (d.owner_user_id !== undefined) state.currentBatch.owner_user_id = d.owner_user_id;
        if (d.owner_name !== undefined) state.currentBatch.owner_name = d.owner_name;
        if (d.owner_team !== undefined) state.currentBatch.owner_team = d.owner_team;
        if (d.owner_team_label !== undefined) state.currentBatch.owner_team_label = d.owner_team_label;
        if (!$("batchViewSection")?.classList.contains("hidden")) {
          renderBatchView(state.currentBatch);
        }
      }
      loadHomeBatches();
      if (!$("libraryViewSection")?.classList.contains("hidden")) {
        openLibraryView(libState.activeTab || "batches", false);
      }
      if (!$("batchesDrawer")?.classList.contains("hidden")) {
        openBatchesDrawer();
      }
    }
    showToast(`已更新为「${d.visibility_label}」`);
  } catch (err) {
    showToast("更新失败：" + err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function showAuthGateModal(tab = "login") {
  __authModalTab = tab === "register" ? "register" : "login";
  const isReg = __authModalTab === "register";
  const needBootstrap = isReg && !state.hasAdmin && Boolean(state.requiresBootstrapToken);
  const showInvite = isReg && Boolean(state.hasAdmin);
  $("authTabLoginBtn")?.classList.toggle("is-active", !isReg);
  $("authTabRegBtn")?.classList.toggle("is-active", isReg);
  $("authTeamRow")?.classList.toggle("hidden", !isReg);
  $("authFirstAdminHint")?.classList.toggle("hidden", !(isReg && !state.hasAdmin));
  $("authBootstrapRow")?.classList.toggle("hidden", !needBootstrap);
  $("authInviteRow")?.classList.toggle("hidden", !showInvite);
  if ($("authSubmitBtn")) {
    $("authSubmitBtn").textContent = isReg
      ? !state.hasAdmin
        ? "创建管理员账号并进入"
        : "提交注册"
      : "登录工作台";
  }
  if ($("authPasswordInput")) {
    $("authPasswordInput").autocomplete = isReg ? "new-password" : "current-password";
  }
  $("authFormInfo")?.classList.add("hidden");
  $("authFormErr")?.classList.add("hidden");
  $("authGateModal")?.classList.remove("hidden");
  setTimeout(() => $("authUsernameInput")?.focus(), 40);
}

function populateAdminOwnerSelects() {
  const users = Array.isArray(state.adminUsers) ? state.adminUsers : [];
  const buildOpts = (curVal) => {
    const opts = [`<option value="">全部成员（全员巡检）</option>`];
    users.forEach((u) => {
      const lbl = `${u.display_name || u.username} · ${u.team_label || u.team_group || ""} (${u.records_count || 0}条 / ${u.batches_count || 0}合集)`;
      opts.push(`<option value="${esc(u.id)}"${curVal === u.id ? " selected" : ""}>${esc(lbl)}</option>`);
    });
    opts.push(`<option value="__legacy__"${curVal === "__legacy__" ? " selected" : ""}>历史共享库</option>`);
    return opts.join("");
  };
  const pairs = [
    ["homeAdminOwnerSelect", state.homeAuditOwnerId || ""],
    ["libAdminOwnerSelect", state.libAuditOwnerId || ""],
    ["histAdminOwnerSelect", state.histAuditOwnerId || ""],
  ];
  pairs.forEach(([id, val]) => {
    const el = $(id);
    if (!el) return;
    el.innerHTML = buildOpts(val);
    el.value = val;
  });
}

function syncAdminAuditControls() {
  const isAdm = Boolean(state.currentUser && state.isAdmin);
  document.querySelectorAll(".admin-only-ctrl").forEach((el) => {
    el.classList.toggle("hidden", !isAdm);
  });
  if (!isAdm) {
    if (state.homeBatchScope === "admin_all") state.homeBatchScope = "all";
    if (state.libScope === "admin_all") state.libScope = "all";
    if (state.historyScope === "admin_all") state.historyScope = "all";
  }
  const showHomeSel = isAdm && state.homeBatchScope === "admin_all";
  const showLibSel = isAdm && state.libScope === "admin_all";
  const showHistSel = isAdm && state.historyScope === "admin_all";
  $("homeAdminOwnerSelect")?.classList.toggle("hidden", !showHomeSel);
  $("libAdminOwnerSelect")?.classList.toggle("hidden", !showLibSel);
  $("histAdminOwnerSelect")?.classList.toggle("hidden", !showHistSel);

  const banner = $("libAdminAuditBanner");
  const bannerTxt = $("libAdminAuditText");
  if (banner) {
    banner.classList.toggle("hidden", !showLibSel);
    if (showLibSel && bannerTxt) {
      const targetId = state.libAuditOwnerId || "";
      const targetUser = (state.adminUsers || []).find((u) => u.id === targetId);
      const who = targetUser
        ? `「${targetUser.display_name || targetUser.username}（${targetUser.team_label || ""}）」`
        : targetId === "__legacy__"
        ? "「历史共享库」"
        : "全员";
      bannerTxt.textContent = `管理员巡检视角：正在查看${who}的全部素材与合集（含私密项，仅排查只读；点右侧退出即恢复日常干净列表）`;
    }
  }
}

function enterAdminInspectForUser(userId, displayName, batchesCount) {
  if (!state.isAdmin) return;
  $("accountModal")?.classList.add("hidden");
  state.libScope = "admin_all";
  state.libAuditOwnerId = userId || "";
  document.querySelectorAll("[data-lib-scope]").forEach((b) => {
    b.classList.toggle("is-active", b.dataset.libScope === "admin_all");
  });
  populateAdminOwnerSelects();
  syncAdminAuditControls();
  const targetTab = Number(batchesCount || 0) > 0 ? "batches" : "assets";
  openLibraryView(targetTab, true);
  if (displayName) {
    showToast(`已切换至管理员巡检视角：正在查看「${displayName}」的素材与合集`);
  }
}

function applyAuthUiState() {
  const u = state.currentUser;
  const chip = $("userProfileBtn");
  const setBtn = $("settingsBtn");
  if (u) {
    $("authGateModal")?.classList.add("hidden");
    if (chip) {
      chip.classList.remove("hidden");
      if ($("userProfileAvatar")) $("userProfileAvatar").textContent = String(u.display_name || u.username || "我").slice(0, 1);
      if ($("userProfileName")) $("userProfileName").textContent = u.display_name || u.username;
      if ($("userProfileTeam")) $("userProfileTeam").textContent = u.role === "admin" ? `${u.team_label} · 管理员` : u.team_label;
    }
    if (setBtn) setBtn.classList.toggle("hidden", !state.isAdmin);
    populateAdminOwnerSelects();
    syncAdminAuditControls();
    ensureExtToken();
  } else {
    chip?.classList.add("hidden");
    setBtn?.classList.add("hidden");
    state.adminUsers = [];
    state.homeAuditOwnerId = "";
    state.libAuditOwnerId = "";
    state.histAuditOwnerId = "";
    syncAdminAuditControls();
    state.extToken = "";
    state.extTokenExp = 0;
    showAuthGateModal(state.hasAnyUser ? "login" : "register");
  }
}

async function handleAuthFormSubmit(e) {
  e.preventDefault();
  const username = ($("authUsernameInput")?.value || "").trim();
  const password = $("authPasswordInput")?.value || "";
  const team_group = $("authTeamSelect")?.value || "creative";
  const invite_code = ($("authInviteCodeInput")?.value || "").trim();
  const bootstrap_token = ($("authBootstrapTokenInput")?.value || "").trim();
  const errEl = $("authFormErr");
  const infoEl = $("authFormInfo");
  const btn = $("authSubmitBtn");
  if (errEl) errEl.classList.add("hidden");
  if (infoEl) infoEl.classList.add("hidden");
  if (btn) btn.disabled = true;
  try {
    const endpoint = __authModalTab === "register" ? "/api/auth/register" : "/api/auth/login";
    const body =
      __authModalTab === "register"
        ? { username, team_group, password, invite_code, bootstrap_token }
        : { username, password };
    const r = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "登录/注册失败");
    if ($("authPasswordInput")) $("authPasswordInput").value = "";
    if ($("authBootstrapTokenInput")) $("authBootstrapTokenInput").value = "";
    if (d.pending_approval) {
      if (infoEl) {
        infoEl.textContent =
          d.message || "账号已提交注册，请联系管理员审批启用后登录。";
        infoEl.classList.remove("hidden");
      }
      showToast("注册申请已提交，等待管理员审批启用");
      return;
    }
    await loadMeta();
    loadHomeBatches();
    loadHomeRecentHistory();
    if (typeof __pendingLoadFromHash === "function") {
      __pendingLoadFromHash();
    }
    showToast(`欢迎回来，${d.user.display_name}（${d.user.team_label}）`);
  } catch (err) {
    if (errEl) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function openAccountModal(defaultTab = "profile") {
  if (!state.currentUser) {
    showAuthGateModal("login");
    return;
  }
  const u = state.currentUser;
  if ($("accProfileSummary")) {
    $("accProfileSummary").innerHTML = `
      <div>
        <div style="font-size:15px;font-weight:700;color:var(--ink-1);">${esc(u.display_name)} <span class="tag tag-brand" style="margin-left:6px;">${esc(u.team_label)}</span> ${u.role === "admin" ? `<span class="tag tag-ok">管理员</span>` : ""}</div>
        <div class="muted-small" style="margin-top:4px;">登录账号：${esc(u.username)} · 上次登录：${esc(u.last_login_at || "刚刚")}</div>
      </div>`;
  }
  $("accTabAdminBtn")?.classList.toggle("hidden", !state.isAdmin);
  switchAccountModalTab(defaultTab === "admin" && state.isAdmin ? "admin" : "profile");
  $("accountModal")?.classList.remove("hidden");
}

function switchAccountModalTab(tab) {
  const isAdminTab = tab === "admin" && state.isAdmin;
  $("accTabProfileBtn")?.classList.toggle("is-active", !isAdminTab);
  $("accTabAdminBtn")?.classList.toggle("is-active", isAdminTab);
  $("accProfilePane")?.classList.toggle("hidden", isAdminTab);
  $("accAdminPane")?.classList.toggle("hidden", !isAdminTab);
  if (isAdminTab) {
    loadAdminDashboardData();
  }
}

async function loadAdminDashboardData() {
  if (!state.isAdmin) return;
  try {
    const [uRes, sRes] = await Promise.all([fetch("/api/admin/users"), fetch("/api/admin/storage")]);
    if (sRes.ok) {
      const sd = await sRes.json();
      renderAdminStorageStats(sd.storage);
    }
    if (uRes.ok) {
      const ud = await uRes.json();
      renderAdminInviteCodes(ud.invite_codes || {});
      renderAdminUsersTable(ud.users || []);
    }
  } catch (err) {
    showToast("加载管理数据失败：" + err.message);
  }
}

function renderAdminInviteCodes(codesMap) {
  const wrap = $("adminInviteCodesWrap");
  if (!wrap) return;
  const teams = Array.isArray(state.teams) && state.teams.length ? state.teams : [];
  wrap.innerHTML = teams
    .map((t) => {
      const code = String((codesMap && codesMap[t.code]) || "");
      return `
      <div class="admin-invite-card">
        <div>
          <div class="admin-invite-team">${esc(t.label)}</div>
          <div class="admin-invite-code mono-num">${esc(code || "-")}</div>
        </div>
        <div class="admin-invite-actions">
          <button type="button" class="mini-btn" data-copy-invite="${esc(code)}" data-copy-team="${esc(t.label)}">复制</button>
          <button type="button" class="mini-btn" data-rotate-invite="${esc(t.code)}" data-rotate-team="${esc(t.label)}">重置</button>
        </div>
      </div>`;
    })
    .join("");
  wrap.querySelectorAll("[data-copy-invite]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const c = btn.dataset.copyInvite || "";
      if (c) copyText(c, `已复制「${btn.dataset.copyTeam}」邀请码：${c}`);
    });
  });
  wrap.querySelectorAll("[data-rotate-invite]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const r = await fetch("/api/admin/invite-codes/rotate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ team_group: btn.dataset.rotateInvite }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.detail || "重置失败");
        renderAdminInviteCodes(d.invite_codes || {});
        showToast(`已生成「${btn.dataset.rotateTeam}」新邀请码：${d.code}`);
      } catch (err) {
        showToast(err.message);
      } finally {
        btn.disabled = false;
      }
    });
  });
}

function renderAdminStorageStats(st) {
  const box = $("adminStorageGrid");
  if (!box || !st) return;
  box.innerHTML = `
    <div class="admin-stat-box"><div class="admin-stat-k">主机磁盘空余</div><div class="admin-stat-v mono-num">${esc(st.disk_free_gb)} GB</div></div>
    <div class="admin-stat-box"><div class="admin-stat-k">SQLite 留存记录 / 合集</div><div class="admin-stat-v mono-num">${esc(st.records_count)} 条 / ${esc(st.batches_count)} 组</div></div>
    <div class="admin-stat-box"><div class="admin-stat-k">活跃成员数</div><div class="admin-stat-v mono-num">${esc(st.active_users_count)} 人</div></div>
    <div class="admin-stat-box"><div class="admin-stat-k">MP4 原片缓存</div><div class="admin-stat-v mono-num">${esc(st.uploads_mb)} MB (${esc(st.uploads_files_count)} 个)</div></div>
    <div class="admin-stat-box"><div class="admin-stat-k">关键帧永久库</div><div class="admin-stat-v mono-num">${esc(st.frames_mb)} MB</div></div>
    <div class="admin-stat-box"><div class="admin-stat-k">数据库体积 (WAL)</div><div class="admin-stat-v mono-num">${esc(st.db_mb)} MB</div></div>`;
}

function renderAdminUsersTable(users) {
  const wrap = $("adminUsersTableWrap");
  state.adminUsers = users;
  populateAdminOwnerSelects();
  if ($("adminUsersCountTag")) $("adminUsersCountTag").textContent = `${users.length} 人`;
  if (!wrap) return;
  if (!users.length) {
    wrap.innerHTML = `<div class="muted-small" style="padding:14px;">暂无成员</div>`;
    return;
  }
  const teamOpts = (selected) =>
    (state.teams || [])
      .map((t) => `<option value="${esc(t.code)}" ${t.code === selected ? "selected" : ""}>${esc(t.label)}</option>`)
      .join("");
  wrap.innerHTML = `
    <table class="admin-users-table">
      <thead>
        <tr>
          <th>姓名 / 账号</th>
          <th>所属小组</th>
          <th>角色</th>
          <th>数据量</th>
          <th>状态 / 操作</th>
        </tr>
      </thead>
      <tbody>
        ${users
          .map(
            (u) => `
          <tr>
            <td><strong>${esc(u.display_name)}</strong>${u.is_active ? "" : ` <span class="tag tag-warn">待审批</span>`}<div class="muted-small">${esc(u.username)}</div></td>
            <td><select class="admin-inline-select" data-adm-team="${esc(u.id)}">${teamOpts(u.team_group)}</select></td>
            <td>
              <select class="admin-inline-select" data-adm-role="${esc(u.id)}" ${u.id === state.currentUser?.id ? "disabled" : ""}>
                <option value="member" ${u.role !== "admin" ? "selected" : ""}>组员</option>
                <option value="admin" ${u.role === "admin" ? "selected" : ""}>管理员</option>
              </select>
            </td>
            <td class="mono-num">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <span>${esc(u.records_count || 0)} 条 / ${esc(u.batches_count || 0)} 合集</span>
                ${
                  (u.records_count || 0) > 0 || (u.batches_count || 0) > 0
                    ? `<button type="button" class="mini-btn" data-adm-inspect="${esc(u.id)}" data-adm-inspect-name="${esc(u.display_name)}" data-adm-batches="${esc(u.batches_count || 0)}" title="以管理员巡检视角查看该成员的全部素材与合集（含私密项）">看 TA 素材</button>`
                    : ""
                }
              </div>
            </td>
            <td>
              <div style="display:flex;gap:6px;align-items:center;">
                <button type="button" class="mini-btn" data-adm-reset="${esc(u.id)}" data-adm-name="${esc(u.display_name)}">重置密码</button>
                ${
                  u.id !== state.currentUser?.id
                    ? `<button type="button" class="mini-btn" data-adm-toggle="${esc(u.id)}" data-adm-active="${u.is_active ? "1" : "0"}">${u.is_active ? "停用" : "批准启用"}</button>`
                    : `<span class="tag tag-ok">当前账号</span>`
                }
              </div>
            </td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>`;

  const patchUser = async (uid, payload, msg) => {
    const r = await fetch(`/api/admin/users/${encodeURIComponent(uid)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      showToast(d.detail || "操作失败");
      loadAdminDashboardData();
      return;
    }
    showToast(msg || "已更新成员信息");
    loadAdminDashboardData();
  };

  wrap.querySelectorAll("[data-adm-team]").forEach((sel) => {
    sel.addEventListener("change", () => patchUser(sel.dataset.admTeam, { team_group: sel.value }, "已调整所属小组"));
  });
  wrap.querySelectorAll("[data-adm-role]").forEach((sel) => {
    sel.addEventListener("change", () => patchUser(sel.dataset.admRole, { role: sel.value }, "已更新成员角色"));
  });
  wrap.querySelectorAll("[data-adm-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextActive = btn.dataset.admActive !== "1";
      patchUser(btn.dataset.admToggle, { is_active: nextActive }, nextActive ? "已重新启用该账号" : "已停用该账号");
    });
  });
  wrap.querySelectorAll("[data-adm-inspect]").forEach((btn) => {
    btn.addEventListener("click", () => {
      enterAdminInspectForUser(btn.dataset.admInspect, btn.dataset.admInspectName, btn.dataset.admBatches);
    });
  });
  wrap.querySelectorAll("[data-adm-reset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const np = prompt(`请输入「${btn.dataset.admName}」的新密码（至少 6 位）：`);
      if (!np) return;
      if (np.length < 6) {
        showToast("密码至少需要 6 位");
        return;
      }
      patchUser(btn.dataset.admReset, { reset_password: np }, `已重置「${btn.dataset.admName}」的密码`);
    });
  });
}

/* ============================================================
 * Bootstrap & Event Binding
 * ============================================================ */
window.addEventListener("scroll", hideBatchMatHoverPop, { passive: true });
window.addEventListener("DOMContentLoaded", () => {
  initThemeToggle();
  initActionDropdowns();
  const syncAssetSourceFromSelect = () => {
    const val = ($("assetSourceSelect")?.value || "").trim().toLowerCase();
    state.assetSource = val === "mkt" || val === "zeus" ? val : "";
  };
  syncAssetSourceFromSelect();
  window.addEventListener("pageshow", () => {
    syncAssetSourceFromSelect();
    syncContentModeHint();
  });
  loadMeta().then(() => {
    if (state.currentUser) {
      loadHomeBatches();
      loadHomeRecentHistory();
    }
  });
  initFloatingVideoControls();
  initQuickInspectControls();

  // Auth Gate, Account, Admin & Visibility Modal bindings
  $("authTabLoginBtn")?.addEventListener("click", () => showAuthGateModal("login"));
  $("authTabRegBtn")?.addEventListener("click", () => showAuthGateModal("register"));
  $("authForm")?.addEventListener("submit", handleAuthFormSubmit);
  $("userProfileBtn")?.addEventListener("click", () => openAccountModal("profile"));
  $("closeAccountModalBtn")?.addEventListener("click", () => $("accountModal")?.classList.add("hidden"));
  $("accountModal")?.addEventListener("click", (e) => {
    if (e.target === $("accountModal")) $("accountModal").classList.add("hidden");
  });
  $("accTabProfileBtn")?.addEventListener("click", () => switchAccountModalTab("profile"));
  $("accTabAdminBtn")?.addEventListener("click", () => switchAccountModalTab("admin"));
  $("changePwdForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const old_password = $("oldPwdInput")?.value || "";
    const new_password = $("newPwdInput")?.value || "";
    const r = await fetch("/api/auth/change-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ old_password, new_password }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      showToast(d.detail || "修改密码失败");
      return;
    }
    if ($("oldPwdInput")) $("oldPwdInput").value = "";
    if ($("newPwdInput")) $("newPwdInput").value = "";
    // P2-1: Password change bumps server token_version; immediately refresh & re-sync ext_token!
    state.extToken = "";
    state.extTokenExp = 0;
    ensureExtToken();
    showToast("密码已更新，伴侣凭证已自动刷新");
  });
  $("logoutBtn")?.addEventListener("click", async () => {
    await fetch("/api/auth/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    }).catch(() => {});
    // P2-3/P2-5: Complete client-side session/cache/timer/video/DOM/nav-seq/extension-token wipe on logout!
    __viewNavSeq++;
    window.postMessage({ type: "XJ_EXT_CLEAR_TOKEN" }, window.location.origin);
    stopJobTimers();
    if (__batchWatchTimer) {
      clearInterval(__batchWatchTimer);
      __batchWatchTimer = null;
    }
    if (typeof __libAssetSearchTimer !== "undefined" && __libAssetSearchTimer) {
      clearTimeout(__libAssetSearchTimer);
      __libAssetSearchTimer = null;
    }
    __watchedBatchIds.clear();
    clearInitiatedBatchIdsInThisTab();
    __notifiedBatchKeys.clear();
    __batchDoneBannerTargetId = null;
    __extGlobalQueue.length = 0;
    __extFetchingItemKeys.clear();
    __extAuthPausedMap.clear();
    for (const [, req] of pendingExtRequests.entries()) {
      try {
        req.resolve({ ok: false, error: "已退出登录，扩展拉片请求已取消" });
      } catch {
        // ignore
      }
    }
    pendingExtRequests.clear();
    for (const [, cb] of pendingExtAuthResets.entries()) {
      try {
        cb(false);
      } catch {
        // ignore
      }
    }
    pendingExtAuthResets.clear();
    pendingExtOpenPageReqs.clear();
    __quickRecordCache.clear();
    clearSelectedFile();
    if ($("queryInput")) $("queryInput").value = "";
    state.assetSource = "";
    if ($("assetSourceSelect")) {
      $("assetSourceSelect").value = "";
      $("assetSourceSelect").classList.remove("is-invalid");
    }
    resetFloatingVideo({ pause: true, clearSrc: true });
    closeQuickInspectWin();
    closePerfVideoModal();
    closeBatchCreateModal();
    closeMetricsImportModal();
    metricsModalState.pastedRows = null;
    metricsModalState.pastedText = "";
    metricsModalState.selectedFile = null;
    resetMetricsPreviewUI();
    if ($("metricsPasteTextarea")) $("metricsPasteTextarea").value = "";
    if ($("metricsSourceLabelInput")) $("metricsSourceLabelInput").value = "";
    if ($("batchMetricsFileInput")) $("batchMetricsFileInput").value = "";
    closeAllActionMenus();
    libState.data = null;
    state.perfVideoMap = {};
    state.lastFailedJobId = null;
    state.currentUser = null;
    state.isAdmin = false;
    state.currentBatch = null;
    state.currentRecord = null;
    state.activeBatchContext = null;
    state.extToken = "";
    state.extTokenExp = 0;
    try {
      history.replaceState(null, "", location.pathname + location.search);
    } catch {
      // ignore
    }
    [
      "accountModal",
      "batchVisModal",
      "settingsModal",
      "extModal",
      "importGeminiModal",
      "historyDrawer",
      "batchesDrawer",
      "batchDoneBanner",
      "batchViewSection",
      "reportSection",
      "libraryViewSection",
      "homeBatchesSection",
      "homeRecentSection",
      "jobErrorCard",
      "loadingSection",
    ].forEach((id) => $(id)?.classList.add("hidden"));
    [
      "homeBatchesGrid",
      "homeRecentGrid",
      "historyList",
      "batchesDrawerList",
      "batchItemsGrid",
      "batchTrendBody",
      "batchPerfTableWrap",
      "batchPerfAlertsGrid",
      "segmentsBody",
      "adminUsersTableWrap",
      "adminInviteCodesWrap",
    ].forEach((id) => {
      if ($(id)) $(id).innerHTML = "";
    });
    setWorkspaceMode("home");
    syncContentModeHint();
    applyAuthUiState();
    showToast("已安全退出并清空本地缓存");
  });
  $("runStorageCleanupBtn")?.addEventListener("click", async () => {
    const btn = $("runStorageCleanupBtn");
    if (btn) btn.disabled = true;
    try {
      const r = await fetch("/api/admin/storage/cleanup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ retention_days: 30, dry_run: false }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "清理失败");
      renderAdminStorageStats(d.storage);
      const res = d.result || {};
      showToast(`清理完成：释放 ${res.purged_files || 0} 个过期 MP4（共 ${res.freed_mb || 0} MB），所有报告与关键帧均已保留`);
    } catch (err) {
      showToast(err.message);
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  // Visibility selectors on Batch Create, Batch Detail, Single Report, Home, Library & History
  document.querySelectorAll("[data-batch-vis]").forEach((btn) => {
    btn.addEventListener("click", () => setBatchCreateVisibility(btn.dataset.batchVis));
  });
  $("batchVisSettingsBtn")?.addEventListener("click", () => openVisibilityModal("batch", state.currentBatch));
  $("reportVisSettingsBtn")?.addEventListener("click", () => openVisibilityModal("record", state.currentRecord));
  document.querySelectorAll("[data-vis-modal]").forEach((btn) => {
    btn.addEventListener("click", () => setVisModalMode(btn.dataset.visModal));
  });
  $("closeBatchVisModalBtn")?.addEventListener("click", () => $("batchVisModal")?.classList.add("hidden"));
  $("cancelBatchVisModalBtn")?.addEventListener("click", () => $("batchVisModal")?.classList.add("hidden"));
  $("saveBatchVisModalBtn")?.addEventListener("click", saveBatchVisibilitySettings);

  document.querySelectorAll("[data-home-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.homeBatchScope = btn.dataset.homeScope || "all";
      if (state.homeBatchScope !== "admin_all") state.homeAuditOwnerId = "";
      document.querySelectorAll("[data-home-scope]").forEach((b) => b.classList.toggle("is-active", b === btn));
      populateAdminOwnerSelects();
      syncAdminAuditControls();
      loadHomeBatches();
    });
  });
  $("homeAdminOwnerSelect")?.addEventListener("change", (e) => {
    state.homeAuditOwnerId = e.target.value || "";
    loadHomeBatches();
  });
  document.querySelectorAll("[data-lib-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.libScope = btn.dataset.libScope || "all";
      if (state.libScope !== "admin_all") state.libAuditOwnerId = "";
      document.querySelectorAll("[data-lib-scope]").forEach((b) => b.classList.toggle("is-active", b === btn));
      populateAdminOwnerSelects();
      syncAdminAuditControls();
      openLibraryView(libState.activeTab || "assets", false);
    });
  });
  $("libAdminOwnerSelect")?.addEventListener("change", (e) => {
    state.libAuditOwnerId = e.target.value || "";
    syncAdminAuditControls();
    openLibraryView(libState.activeTab || "assets", false);
  });
  $("libExitAdminAuditBtn")?.addEventListener("click", () => {
    state.libScope = "all";
    state.libAuditOwnerId = "";
    document.querySelectorAll("[data-lib-scope]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.libScope === "all");
    });
    syncAdminAuditControls();
    openLibraryView(libState.activeTab || "assets", false);
  });
  document.querySelectorAll("[data-hist-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.historyScope = btn.dataset.histScope || "all";
      if (state.historyScope !== "admin_all") state.histAuditOwnerId = "";
      document.querySelectorAll("[data-hist-scope]").forEach((b) => b.classList.toggle("is-active", b === btn));
      populateAdminOwnerSelects();
      syncAdminAuditControls();
      openHistoryDrawer($("historySearchInput")?.value || "");
    });
  });
  $("histAdminOwnerSelect")?.addEventListener("change", (e) => {
    state.histAuditOwnerId = e.target.value || "";
    openHistoryDrawer($("historySearchInput")?.value || "");
  });

  $("homeViewAllHistoryBtn")?.addEventListener("click", () => openHistoryDrawer(""));
  $("homeOpenLibraryBtn")?.addEventListener("click", () => openLibraryView("assets"));
  $("openBatchCreateBtn")?.addEventListener("click", () => openBatchCreateModal(null));
  $("homeNewBatchBtn")?.addEventListener("click", () => openBatchCreateModal(null));
  $("homeViewAllBatchesBtn")?.addEventListener("click", () => openLibraryView("batches"));
  $("batchesBtn")?.addEventListener("click", () => openLibraryView("assets"));

  // Asset Library View bindings
  $("libBackHomeBtn")?.addEventListener("click", () => $("brandHome")?.click());
  $("libNewBatchBtn")?.addEventListener("click", () => openBatchCreateModal(null));
  document.querySelectorAll(".library-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const t = btn.dataset.libTab || "assets";
      setLibraryTab(t);
      try {
        history.replaceState(null, "", t === "batches" ? "#library=batches" : "#library");
      } catch {
        // ignore
      }
    });
  });
  $("libAssetSearch")?.addEventListener("input", (e) => {
    const val = e.target.value || "";
    clearTimeout(__libAssetSearchTimer);
    __libAssetSearchTimer = setTimeout(() => {
      libState.search = val;
      libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
      renderLibraryAssets();
    }, 200);
  });
  $("libStarOnlyBtn")?.addEventListener("click", () => {
    libState.starOnly = !libState.starOnly;
    libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
    $("libStarOnlyBtn").classList.toggle("is-active", libState.starOnly);
    $("libStarOnlyBtn").setAttribute("aria-pressed", String(libState.starOnly));
    renderLibraryAssets();
  });
  $("libMonthSelect")?.addEventListener("change", (e) => {
    libState.month = e.target.value || "";
    libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
    renderLibraryAssets();
  });
  $("libAudioSelect")?.addEventListener("change", (e) => {
    libState.audio = e.target.value || "";
    libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
    renderLibraryAssets();
  });
  $("libOrientSelect")?.addEventListener("change", (e) => {
    libState.orient = e.target.value || "";
    libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
    renderLibraryAssets();
  });
  $("libGroupSelect")?.addEventListener("change", (e) => {
    libState.groupBy = e.target.value || "category";
    libState.visibleAssetLimit = LIB_ASSETS_PAGE_SIZE;
    renderLibraryAssets();
  });
  $("libCopyWeeklyBriefBtn")?.addEventListener("click", () => {
    const filtered = getFilteredLibraryAssets();
    if (!filtered.length) return;
    copyText(buildLibraryWeeklyBriefText(filtered), `已复制 ${filtered.length} 条 3 列表格（设计ID / 素材名 / 素材节奏逻辑），贴飞书表格自动分列`);
  });
  $("libBuildBatchFromFilterBtn")?.addEventListener("click", createBatchFromFilteredLibrary);
  $("libBatchSearch")?.addEventListener("input", (e) => {
    const val = e.target.value || "";
    clearTimeout(__libBatchSearchTimer);
    __libBatchSearchTimer = setTimeout(() => {
      libState.batchSearch = val;
      renderLibraryBatches();
    }, 200);
  });
  $("libBatchMonthSelect")?.addEventListener("change", (e) => {
    libState.batchMonth = e.target.value || "";
    renderLibraryBatches();
  });

  // Single Report Star & Category quick controls
  $("reportStarBtn")?.addEventListener("click", async () => {
    const rec = state.currentRecord;
    if (!rec || !rec.id) return;
    const nextStar = !Boolean(rec.starred);
    const res = await patchAssetOrganize(rec.id, { starred: nextStar });
    if (res) {
      $("reportStarBtn").classList.toggle("is-starred", res.starred);
      $("reportStarText").textContent = res.starred ? "已标好素材" : "标为好素材";
      showToast(res.starred ? "已标为团队星标好素材，可在好素材库快速筛选" : "已取消好素材星标");
    }
  });
  $("reportCategorySelect")?.addEventListener("change", async (e) => {
    const rec = state.currentRecord;
    if (!rec || !rec.id) return;
    const res = await patchAssetOrganize(rec.id, { archive_category: e.target.value });
    if (res) showToast(`已将该素材归入「${res.archive_category}」`);
  });

  $("closeBatchesDrawerBtn")?.addEventListener("click", () => $("batchesDrawer")?.classList.add("hidden"));
  $("batchesDrawer")?.addEventListener("click", (e) => {
    if (e.target === $("batchesDrawer")) $("batchesDrawer").classList.add("hidden");
  });
  $("drawerNewBatchBtn")?.addEventListener("click", () => {
    $("batchesDrawer")?.classList.add("hidden");
    openBatchCreateModal(null);
  });

  $("closeBatchModalBtn")?.addEventListener("click", closeBatchCreateModal);
  $("cancelBatchModalBtn")?.addEventListener("click", closeBatchCreateModal);
  $("batchCreateModal")?.addEventListener("click", (e) => {
    if (e.target === $("batchCreateModal")) closeBatchCreateModal();
  });
  $("batchRawTextarea")?.addEventListener("input", () => {
    clearTimeout(__precheckTimer);
    const parsed = parseBatchInputPreview($("batchRawTextarea").value);
    $("batchParsedCount").textContent = `已识别 ${parsed.length} 条`;
    __precheckTimer = setTimeout(runBatchPrecheckPreview, 240);
  });
  $("batchModeSelect")?.addEventListener("change", (e) => {
    e.target.classList.remove("is-invalid");
    if (($("batchRawTextarea")?.value || "").trim()) runBatchPrecheckPreview();
  });
  $("batchSourceSelect")?.addEventListener("change", (e) => {
    e.target.dataset.userTouched = "1";
    e.target.classList.remove("is-invalid");
    if (($("batchRawTextarea")?.value || "").trim()) runBatchPrecheckPreview();
  });
  $("assetSourceSelect")?.addEventListener("change", (e) => {
    const val = (e.target.value || "").trim().toLowerCase();
    state.assetSource = val === "mkt" || val === "zeus" ? val : "";
    e.target.classList.remove("is-invalid");
    syncContentModeHint();
  });
  ["batchProdInput", "batchScopeInput", "batchOwnerInput"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    const onFieldUpdate = () => {
      el.classList.remove("is-invalid");
      syncStructuredBatchName();
      if (id === "batchProdInput") {
        openBatchProdMenu(false);
      }
    };
    el.addEventListener("input", onFieldUpdate);
    el.addEventListener("change", onFieldUpdate);
    if (id === "batchProdInput") {
      el.addEventListener("focus", () => openBatchProdMenu(true));
      el.addEventListener("click", () => openBatchProdMenu(true));
      el.addEventListener("blur", () => {
        setTimeout(() => closeBatchProdMenu(), 120);
      });
    }
    el.addEventListener("keydown", (e) => {
      if (id === "batchProdInput") {
        const menu = $("batchProdMenu");
        const isOpen = menu && !menu.classList.contains("hidden");
        const items = isOpen ? Array.from(menu.querySelectorAll(".prod-combo-item")) : [];
        if (e.key === "ArrowDown") {
          e.preventDefault();
          if (!isOpen) {
            openBatchProdMenu(true);
            return;
          }
          if (items.length) {
            __prodComboActiveIdx = (__prodComboActiveIdx + 1) % items.length;
            items.forEach((b, i) => b.classList.toggle("is-active", i === __prodComboActiveIdx));
            items[__prodComboActiveIdx]?.scrollIntoView({ block: "nearest" });
          }
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          if (isOpen && items.length) {
            __prodComboActiveIdx = (__prodComboActiveIdx - 1 + items.length) % items.length;
            items.forEach((b, i) => b.classList.toggle("is-active", i === __prodComboActiveIdx));
            items[__prodComboActiveIdx]?.scrollIntoView({ block: "nearest" });
          }
          return;
        }
        if (e.key === "Escape" && isOpen) {
          e.preventDefault();
          closeBatchProdMenu();
          return;
        }
        if (e.key === "Enter") {
          e.preventDefault();
          if (isOpen && __prodComboActiveIdx >= 0 && items[__prodComboActiveIdx]) {
            selectBatchProdOption(items[__prodComboActiveIdx].dataset.prodVal || "");
          } else {
            closeBatchProdMenu();
          }
          $("batchScopeInput")?.focus();
          return;
        }
        return;
      }
      if (e.key !== "Enter") return;
      e.preventDefault();
      if (id === "batchScopeInput") {
        if (!cleanBatchNameSegment($("batchOwnerInput")?.value)) {
          $("batchOwnerInput")?.focus();
        } else {
          $("batchRawTextarea")?.focus();
        }
      } else {
        $("batchRawTextarea")?.focus();
      }
    });
  });
  $("batchProdToggleBtn")?.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const menu = $("batchProdMenu");
    if (menu && !menu.classList.contains("hidden")) {
      closeBatchProdMenu();
    } else {
      $("batchProdInput")?.focus();
      openBatchProdMenu(true);
    }
  });
  $("batchProdMenu")?.addEventListener("mousedown", (e) => {
    const btn = e.target.closest(".prod-combo-item");
    if (!btn) return;
    e.preventDefault();
    selectBatchProdOption(btn.dataset.prodVal || "");
    $("batchScopeInput")?.focus();
  });
  document.addEventListener("mousedown", (e) => {
    const combo = $("batchProdCombo");
    if (combo && !combo.contains(e.target)) {
      closeBatchProdMenu();
    }
  });
  $("batchCategoryInput")?.addEventListener("change", (e) => {
    e.target.dataset.userTouched = "1";
  });
  $("submitBatchModalBtn")?.addEventListener("click", submitBatchModal);

  $("batchBackLibraryBtn")?.addEventListener("click", () => openLibraryView("batches"));
  $("batchBackHomeBtn")?.addEventListener("click", () => $("brandHome")?.click());
  $("batchCategorySelect")?.addEventListener("change", async (e) => {
    if (!state.currentBatch?.id) return;
    const cat = e.target.value;
    try {
      const r = await fetch(`/api/batches/${encodeURIComponent(state.currentBatch.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: cat }),
      });
      if (r.ok) {
        state.currentBatch.category = cat;
        loadHomeBatches();
        showToast(`合集已归档至「${cat}」`);
      }
    } catch {
      // ignore
    }
  });
  $("pinBatchBtn")?.addEventListener("click", async () => {
    if (!state.currentBatch?.id) return;
    const nextPin = !Boolean(state.currentBatch.pinned);
    try {
      const r = await fetch(`/api/batches/${encodeURIComponent(state.currentBatch.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned: nextPin }),
      });
      if (r.ok) {
        state.currentBatch.pinned = nextPin;
        $("pinBatchBtn").classList.toggle("is-pinned", nextPin);
        $("pinBatchBtn").textContent = nextPin ? "已置顶" : "置顶";
        loadHomeBatches();
        showToast(nextPin ? "已置顶到好素材库顶部" : "已取消置顶");
      }
    } catch {
      // ignore
    }
  });
  $("copyWeeklyBriefBtn")?.addEventListener("click", () => {
    if (!state.currentBatch) return;
    copyText(buildBatchWeeklyBriefText(state.currentBatch), "已按 3 列制表符复制（设计ID / 素材名 / 素材节奏逻辑），直接粘贴飞书表格/Excel 自动分 3 列");
  });
  $("copyBatchLinkBtn")?.addEventListener("click", () => {
    if (!state.currentBatch?.id) return;
    const url = `${location.origin}/#batch=${encodeURIComponent(state.currentBatch.id)}`;
    copyText(url, "已复制本合集网页直达链接，发飞书群即可随时回看");
  });
  $("retryBatchFailedBtn")?.addEventListener("click", () => {
    if (state.currentBatch?.id) retryBatchFailedItems(state.currentBatch.id, []);
  });
  $("batchViewRetryAfterExtBtn")?.addEventListener("click", () => {
    if (state.currentBatch?.id) retryBatchFailedItems(state.currentBatch.id, []);
  });
  $("batchViewOpenExtBtn")?.addEventListener("click", () => $("extStatusBtn")?.click());
  $("batchModalOpenExtBtn")?.addEventListener("click", () => $("extStatusBtn")?.click());
  $("appendBatchBtn")?.addEventListener("click", () => {
    if (state.currentBatch?.id) openBatchCreateModal(state.currentBatch.id);
  });
  $("refreshBatchTrendBtn")?.addEventListener("click", async () => {
    if (!state.currentBatch?.id) return;
    const bid = state.currentBatch.id;
    try {
      const r = await fetch(`/api/batches/${encodeURIComponent(bid)}/trend`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force: true }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "触发趋势分析失败");
      renderBatchView(d.batch);
      __watchedBatchIds.add(bid);
      ensureBatchWatcherLoop();
      showToast("正在聚合分析本批好素材趋势，约 5~10 秒完成…");
    } catch (err) {
      showToast(err.message);
    }
  });
  $("renameBatchBtn")?.addEventListener("click", () => {
    if (!state.currentBatch?.id) return;
    promptRenameBatch(state.currentBatch.id, state.currentBatch.name || "");
  });
  $("deleteBatchBtn")?.addEventListener("click", async () => {
    const btn = $("deleteBatchBtn");
    if (!state.currentBatch?.id || !btn) return;
    if (btn.dataset.confirming !== "1") {
      btn.dataset.confirming = "1";
      btn.textContent = "确认删除合集";
      clearTimeout(btn.__t);
      btn.__t = setTimeout(() => {
        btn.dataset.confirming = "0";
        btn.textContent = "删除合集";
      }, 3000);
      return;
    }
    clearTimeout(btn.__t);
    btn.dataset.confirming = "0";
    btn.textContent = "删除合集";
    try {
      const r = await fetch(`/api/batches/${encodeURIComponent(state.currentBatch.id)}`, {
        method: "DELETE",
        headers: DELETE_AUTH_HEADERS,
      });
      if (r.ok) {
        unmarkBatchInitiatedInThisTab(state.currentBatch.id);
        showToast("已删除该合集分组（单条历史报告已保留）");
        state.currentBatch = null;
        state.activeBatchContext = null;
        $("brandHome")?.click();
      } else {
        const d = await r.json().catch(() => ({}));
        showToast(d.detail || `删除合集失败 (HTTP ${r.status})`);
      }
    } catch (err) {
      showToast("删除合集失败：" + err.message);
    }
  });

  $("backToBatchBtn")?.addEventListener("click", () => {
    if (state.activeBatchContext?.batchId) openBatchView(state.activeBatchContext.batchId);
  });
  $("batchPrevItemBtn")?.addEventListener("click", () => {
    const ctx = state.activeBatchContext;
    if (!ctx || ctx.currentIdx <= 0) return;
    const prevId = ctx.recordIds[ctx.currentIdx - 1];
    const targetBatch = ctx.batchRef || (state.currentBatch?.id === ctx.batchId ? state.currentBatch : null);
    if (prevId && targetBatch) openRecordFromBatch(targetBatch, prevId);
  });
  $("batchNextItemBtn")?.addEventListener("click", () => {
    const ctx = state.activeBatchContext;
    if (!ctx || ctx.currentIdx >= ctx.recordIds.length - 1) return;
    const nextId = ctx.recordIds[ctx.currentIdx + 1];
    const targetBatch = ctx.batchRef || (state.currentBatch?.id === ctx.batchId ? state.currentBatch : null);
    if (nextId && targetBatch) openRecordFromBatch(targetBatch, nextId);
  });
  $("batchDoneOpenBtn")?.addEventListener("click", () => {
    $("batchDoneBanner")?.classList.add("hidden");
    if (__batchDoneBannerTargetId) openBatchView(__batchDoneBannerTargetId);
  });
  $("batchDoneCloseBtn")?.addEventListener("click", () => $("batchDoneBanner")?.classList.add("hidden"));

  document.querySelectorAll("#contentModeBar .mode-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setContentMode(btn.dataset.mode));
  });
  $("compactModeSelect")?.addEventListener("change", (e) => setContentMode(e.target.value));
  $("queryInput")?.addEventListener("input", syncContentModeHint);
  syncContentModeHint();

  $("fileInput").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) setSelectedFile(e.target.files[0]);
  });
  $("clearFileBtn").addEventListener("click", clearSelectedFile);

  $("analyzeForm").addEventListener("submit", (e) => {
    e.preventDefault();
    runAnalyze();
  });

  $("sampleChips").querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      clearSelectedFile();
      if (btn.dataset.demo) runAnalyze({ demoMode: btn.dataset.demo });
    });
  });

  document.querySelectorAll("#reportTabsBar .arco-tab").forEach((tabBtn) => {
    tabBtn.addEventListener("click", () => setActiveReportTab(tabBtn.dataset.tab));
  });

  const resetHome = () => {
    ++__viewNavSeq;
    closeAllActionMenus();
    stopJobTimers();
    pipState.hasVideo = false;
    pipState.parsedSegments = [];
    pipState.transcriptItems = [];
    pipState.frameItems = [];
    pipState.playableItems = [];
    resetFloatingVideo({ pause: true, clearSrc: true });
    $("loadingSection").classList.add("hidden");
    $("jobErrorCard").classList.add("hidden");
    $("reportSection").classList.add("hidden");
    $("batchViewSection")?.classList.add("hidden");
    $("libraryViewSection")?.classList.add("hidden");
    closeQuickInspectWin({ keepPinned: true });
    state.activeBatchContext = null;
    setWorkspaceMode("home");
    loadHomeBatches();
    loadHomeRecentHistory();
    $("queryInput").value = "";
    clearSelectedFile();
    syncContentModeHint();
    if (location.hash) {
      try {
        history.replaceState(null, "", location.pathname + location.search);
      } catch {
        // ignore
      }
    }
    $("queryInput").focus();
  };
  $("brandHome").addEventListener("click", resetHome);
  $("brandHome").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.code === "Space") {
      e.preventDefault();
      e.stopPropagation();
      resetHome();
    }
  });
  $("newSearchBtn").addEventListener("click", resetHome);

  $("retryJobBtn").addEventListener("click", retryFailedJob);
  $("errorOpenSettingsBtn").addEventListener("click", openSettingsModal);
  $("reanalyzeOllamaBtn").addEventListener("click", () => reanalyzeCurrentWithOllama());
  $("switchModeReanalyzeBtn")?.addEventListener("click", () => {
    if (!state.currentRecord) return;
    const nextMode = isRecordDouyinMode(state.currentRecord) ? "buying_ad" : "douyin_viral";
    reanalyzeCurrentWithOllama(nextMode);
  });
  $("toggleSegDetailBtn")?.addEventListener("click", () => {
    const body = $("segmentsBody");
    const btn = $("toggleSegDetailBtn");
    if (!body || !btn) return;
    const isNowCompact = body.classList.toggle("is-compact");
    btn.textContent = isNowCompact ? "展开完整细节" : "收起为精简讲片";
    btn.setAttribute("aria-pressed", String(!isNowCompact));
  });

  $("toggleAllFramesBtn").addEventListener("click", () => {
    if (!state.currentRecord) return;
    state.showAllFrames = !state.showAllFrames;
    renderFilmstripGrid(state.currentRecord);
  });

  $("copySummaryBtn").addEventListener("click", () => {
    if (state.currentRecord) {
      const msg = isRecordDouyinMode(state.currentRecord)
        ? "已复制抖音前 10s、热评梗点与起量心理拆解"
        : "已复制全片结构与买量拆解";
      copyText(buildCleanCopyText(state.currentRecord), msg);
    }
  });
  $("copyPromptBtn").addEventListener("click", copyProPromptForCurrent);
  $("copyProPromptBtn").addEventListener("click", copyProPromptForCurrent);
  $("revealMp4Btn").addEventListener("click", revealCurrentMp4);
  $("openImportGeminiBtn").addEventListener("click", openImportGeminiModal);
  $("inlineImportGeminiBtn").addEventListener("click", openImportGeminiModal);
  $("closeImportModalBtn").addEventListener("click", () => $("importGeminiModal").classList.add("hidden"));
  $("cancelImportModalBtn").addEventListener("click", () => $("importGeminiModal").classList.add("hidden"));
  $("confirmImportGeminiBtn").addEventListener("click", confirmImportGemini);

  $("modeSmartDualRadio")?.addEventListener("change", () => {
    if ($("modeSmartDualRadio").checked) $("ollamaEnabledInput").checked = false;
  });
  $("modeGeminiApiRadio")?.addEventListener("change", () => {
    if ($("modeGeminiApiRadio").checked) $("ollamaEnabledInput").checked = false;
  });
  $("modeCodexApiRadio").addEventListener("change", () => {
    if ($("modeCodexApiRadio").checked) $("ollamaEnabledInput").checked = false;
  });
  $("testGeminiBtn")?.addEventListener("click", testGeminiConnection);
  $("modeRemoteOllamaRadio").addEventListener("change", () => {
    if ($("modeRemoteOllamaRadio").checked) {
      $("ollamaSettingsDetails").open = true;
      $("ollamaEnabledInput").checked = true;
    }
  });
  $("modeGeminiWebRadio").addEventListener("change", () => {
    if ($("modeGeminiWebRadio").checked) $("ollamaEnabledInput").checked = false;
  });
  $("codexUseLocalInput").addEventListener("change", syncCodexManualVisibility);
  $("testCodexBtn").addEventListener("click", testCodexConnection);

  $("extStatusBtn").addEventListener("click", () => {
    const isLocalHost = location.hostname === "127.0.0.1" || location.hostname === "localhost";
    $("hostMktLoginBox")?.classList.toggle("hidden", !isLocalHost);
    $("openExtFolderBtn")?.classList.toggle("hidden", !isLocalHost);
    $("copyExtPathBtn")?.classList.toggle("hidden", !isLocalHost);
    $("extPathBox")?.classList.toggle("hidden", !isLocalHost);
    updateExtPill();
    $("extModal").classList.remove("hidden");
  });
  $("openChromeExtPageBtn")?.addEventListener("click", openChromeExtensionsPage);
  $("openChromeExtInlineBtn")?.addEventListener("click", openChromeExtensionsPage);
  $("hostMktLoginBtn")?.addEventListener("click", async () => {
    try {
      const r = await fetch("/api/mkt/login", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "无法打开 MKT 登录窗");
      $("extModal").classList.add("hidden");
      showToast(d.message || "已弹出 MKT 登录窗口，点「企业 SSO 一键登录」后全组即可免插件使用");
      setTimeout(loadMeta, 5000);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("hostZeusLoginBtn")?.addEventListener("click", async () => {
    try {
      const r = await fetch("/api/zeus/login", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "无法打开宙斯登录窗");
      $("extModal").classList.add("hidden");
      showToast(d.message || "已弹出宙斯后台登录窗口（zeus.example.com），完成登录后全组即可免插件使用");
      setTimeout(loadMeta, 5000);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("closeExtModalBtn").addEventListener("click", () => $("extModal").classList.add("hidden"));
  $("doneExtModalBtn").addEventListener("click", () => $("extModal").classList.add("hidden"));
  $("openExtFolderBtn").addEventListener("click", async () => {
    const r = await fetch("/api/open-extension-folder", { method: "POST" });
    if (r.ok) showToast("已在文件管理器打开 chrome_extension 目录");
  });
  $("copyExtPathBtn").addEventListener("click", () => {
    if (state.extensionPath) copyText(state.extensionPath, "已复制扩展目录路径");
  });

  $("settingsBtn").addEventListener("click", openSettingsModal);
  $("ollamaStatusBtn").addEventListener("click", openSettingsModal);
  $("closeSettingsBtn").addEventListener("click", () => $("settingsModal").classList.add("hidden"));
  $("cancelSettingsBtn").addEventListener("click", () => $("settingsModal").classList.add("hidden"));
  $("testOllamaBtn").addEventListener("click", testOllamaConnection);
  $("saveSettingsBtn").addEventListener("click", saveSettings);

  $("historyBtn").addEventListener("click", () => openHistoryDrawer(""));
  $("importBatchMetricsBtn")?.addEventListener("click", openMetricsImportModal);
  $("reimportBatchMetricsBtn")?.addEventListener("click", openMetricsImportModal);
  $("closeMetricsImportBtn")?.addEventListener("click", closeMetricsImportModal);
  $("cancelMetricsImportBtn")?.addEventListener("click", closeMetricsImportModal);
  $("metricsImportModal")?.addEventListener("click", (e) => {
    if (e.target === $("metricsImportModal")) closeMetricsImportModal();
  });
  document.querySelectorAll("[data-metrics-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setMetricsImportTab(btn.dataset.metricsTab));
  });
  $("metricsPasteTextarea")?.addEventListener("paste", (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    const plain = e.clipboardData?.getData("text/plain") || "";
    if (!html && !plain) {
      // Non-text paste (e.g., image / empty clipboard): never stick justPasted or wipe current state
      metricsModalState.justPasted = false;
      return;
    }
    const ta = $("metricsPasteTextarea");
    const curVal = ta ? String(ta.value || "") : "";
    const selStart = ta && typeof ta.selectionStart === "number" ? ta.selectionStart : 0;
    const selEnd = ta && typeof ta.selectionEnd === "number" ? ta.selectionEnd : curVal.length;
    const replacesAll = curVal.trim() === "" || (selStart === 0 && selEnd >= curVal.length);
    const htmlRows = replacesAll ? extractRowsFromClipboardHtml(html) : null;
    if (replacesAll && htmlRows) {
      metricsModalState.pastedRows = htmlRows;
      // Populate sanitized TSV fallback into textarea so minor user edits keep multiline cells row-aligned
      if (ta) {
        e.preventDefault();
        const tsvText = htmlRows
          .map((r) => r.map((c) => String(c || "").replace(/[\r\n\t]+/g, " ").trim()).join("\t"))
          .join("\n");
        ta.value = tsvText;
        metricsModalState.pastedText = tsvText;
      }
    } else {
      // Appending a second block or partial/plain paste: parse full textarea text
      metricsModalState.pastedRows = null;
    }
    metricsModalState.justPasted = true;
    setTimeout(() => {
      metricsModalState.justPasted = false;
    }, 0);
    $("clearMetricsPasteBtn")?.classList.remove("hidden");
    clearTimeout(metricsModalState.pasteDebounceTimer);
    metricsModalState.pasteDebounceTimer = setTimeout(runMetricsImportPreview, 60);
  });
  $("metricsPasteTextarea")?.addEventListener("input", () => {
    if (metricsModalState.justPasted) {
      metricsModalState.justPasted = false;
      return;
    }
    metricsModalState.pastedRows = null;
    const val = ($("metricsPasteTextarea")?.value || "").trim();
    if (!val) {
      metricsModalState.pastedText = "";
      $("clearMetricsPasteBtn")?.classList.add("hidden");
      resetMetricsPreviewUI();
      return;
    }
    $("clearMetricsPasteBtn")?.classList.remove("hidden");
    clearTimeout(metricsModalState.pasteDebounceTimer);
    metricsModalState.pasteDebounceTimer = setTimeout(runMetricsImportPreview, 260);
  });
  $("clearMetricsPasteBtn")?.addEventListener("click", () => {
    metricsModalState.pastedRows = null;
    metricsModalState.pastedText = "";
    if ($("metricsPasteTextarea")) $("metricsPasteTextarea").value = "";
    $("clearMetricsPasteBtn")?.classList.add("hidden");
    resetMetricsPreviewUI();
    $("metricsPasteTextarea")?.focus();
  });
  $("metricsFileDropzone")?.addEventListener("click", () => $("batchMetricsFileInput")?.click());
  $("metricsFileDropzone")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.code === "Space") {
      e.preventDefault();
      $("batchMetricsFileInput")?.click();
    }
  });
  $("metricsFileDropzone")?.addEventListener("dragover", (e) => {
    e.preventDefault();
    $("metricsFileDropzone")?.classList.add("is-dragover");
  });
  $("metricsFileDropzone")?.addEventListener("dragleave", () => {
    $("metricsFileDropzone")?.classList.remove("is-dragover");
  });
  $("metricsFileDropzone")?.addEventListener("drop", (e) => {
    e.preventDefault();
    $("metricsFileDropzone")?.classList.remove("is-dragover");
    const f = e.dataTransfer?.files?.[0];
    if (f) {
      metricsModalState.selectedFile = f;
      if ($("metricsFilePickedSub")) $("metricsFilePickedSub").textContent = `已选择：${f.name}（${(f.size / 1024).toFixed(1)} KB）`;
      runMetricsImportPreview();
    }
  });
  $("batchMetricsFileInput")?.addEventListener("change", (e) => {
    const f = e.target.files && e.target.files[0];
    if (f) {
      metricsModalState.selectedFile = f;
      if ($("metricsFilePickedSub")) $("metricsFilePickedSub").textContent = `已选择：${f.name}（${(f.size / 1024).toFixed(1)} KB）`;
      runMetricsImportPreview();
    }
  });
  $("metricsSheetSelect")?.addEventListener("change", (e) => {
    const sname = e.target.value;
    metricsModalState.selectedSheet = sname;
    const sheets = metricsModalState.previewData?.sheets || [];
    const targetSheet = sheets.find((s) => s.sheet_name === sname);
    if (targetSheet) renderMetricsBlocksForSheet(targetSheet);
  });
  $("submitMetricsImportBtn")?.addEventListener("click", submitMetricsImport);
  $("clearBatchMetricsBtn")?.addEventListener("click", () => {
    if (state.currentBatch?.id) clearBatchMetrics(state.currentBatch.id);
  });
  $("perfModeExWhaleBtn")?.addEventListener("click", () => {
    state.batchPerfMode = "ex_whale";
    if (state.currentBatch) renderBatchPerfDashboard(state.currentBatch);
  });
  $("perfModeRawBtn")?.addEventListener("click", () => {
    state.batchPerfMode = "raw";
    if (state.currentBatch) renderBatchPerfDashboard(state.currentBatch);
  });
  $("closePerfVideoModalBtn")?.addEventListener("click", closePerfVideoModal);
  $("perfVideoModal")?.addEventListener("click", (e) => {
    if (e.target === $("perfVideoModal")) closePerfVideoModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("metricsImportModal")?.classList.contains("hidden")) {
      closeMetricsImportModal();
      return;
    }
    if (e.key === "Escape" && !$("perfVideoModal")?.classList.contains("hidden")) {
      closePerfVideoModal();
    }
  });
  $("closeHistoryBtn").addEventListener("click", () => $("historyDrawer").classList.add("hidden"));
  $("historyDrawer").addEventListener("click", (e) => {
    if (e.target === $("historyDrawer")) $("historyDrawer").classList.add("hidden");
  });
  $("historySearchInput").addEventListener("input", (e) => {
    clearTimeout(__historySearchTimer);
    const val = e.target.value;
    __historySearchTimer = setTimeout(() => openHistoryDrawer(val), 160);
  });

  async function loadFromHash() {
    await __metaReadyPromise;
    if (!state.currentUser) {
      __pendingLoadFromHash = loadFromHash;
      return;
    }
    __pendingLoadFromHash = null;
    if (location.hash === "#library" || location.hash === "#library=assets") {
      if (!state.batchEnabled) {
        showToast("当前环境已关闭好素材资产库功能");
        try { history.replaceState(null, "", location.pathname + location.search); } catch {}
        return;
      }
      openLibraryView("assets", false);
      return;
    }
    if (location.hash === "#library=batches") {
      if (!state.batchEnabled) {
        showToast("当前环境已关闭好素材资产库功能");
        try { history.replaceState(null, "", location.pathname + location.search); } catch {}
        return;
      }
      openLibraryView("batches", false);
      return;
    }
    const mb = location.hash.match(/^#batch=([^&]+)/);
    if (mb) {
      if (!state.batchEnabled) {
        showToast("当前环境已关闭批量合集功能");
        try { history.replaceState(null, "", location.pathname + location.search); } catch {}
        return;
      }
      openBatchView(decodeURIComponent(mb[1]), false);
      return;
    }
    const m = location.hash.match(/^#history=([^&]+)/);
    if (m) {
      const navSeq = ++__viewNavSeq;
      state.activeBatchContext = null;
      const r = await fetch(`/api/history/${encodeURIComponent(decodeURIComponent(m[1]))}`);
      if (!r.ok || navSeq !== __viewNavSeq) return;
      const rec = await r.json();
      if (navSeq !== __viewNavSeq) return;
      renderReport(rec);
    }
  }
  window.addEventListener("hashchange", loadFromHash);
  loadFromHash();

  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth++;
    $("dragOverlay").classList.remove("hidden");
  });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("dragleave", (e) => {
    e.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) $("dragOverlay").classList.add("hidden");
  });
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    $("dragOverlay").classList.add("hidden");
    const files = e.dataTransfer?.files;
    if (files && files[0]) {
      setSelectedFile(files[0]);
      runAnalyze();
    }
  });
});
