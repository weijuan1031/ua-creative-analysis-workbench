// Background Service Worker for 创意买量拉片工作台 · 浏览器伴侣 (v1.2.7)
// Supports MKT (mkt.example.com), Zeus (zeus.example.com), and Douyin using your own Chrome session.

const EXT_VERSION =
  (typeof chrome !== "undefined" &&
    chrome.runtime &&
    typeof chrome.runtime.getManifest === "function" &&
    chrome.runtime.getManifest().version) ||
  "1.2.7";
const DEFAULT_WORKBENCH_ORIGIN = "http://192.168.1.100:8765";
const TRUSTED_DEFAULT_HOSTS = new Set(["127.0.0.1", "localhost", "192.168.1.100"]);
const MAX_BYTES = 140 * 1024 * 1024; // 140 MB hard video cap
const MAX_HTML_BYTES = 5 * 1024 * 1024; // 5 MB HTML/JSON cap
const MKT_LOGIN_URL = "https://mkt.example.com/welcome";
const ZEUS_LOGIN_URL = "https://zeus.example.com/#/login";
const ZEUS_LIST_API = "https://zeus.example.com/api/design/list";
const LOGIN_TAB_COOLDOWN_MS = 60000;
const BATCH_AUTH_FAIL_FAST_MS = 15000;

// Strictly allow http + loopback/RFC1918 private IPv4 + explicit workbench port 8765 or 8766
const SAFE_WORKBENCH_ORIGIN_RE =
  /^http:\/\/(?:127\.0\.0\.1|localhost|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}):(?:8765|8766)$/;
const LOOPBACK_WORKBENCH_ORIGIN_RE = /^http:\/\/(?:127\.0\.0\.1|localhost):(?:8765|8766)$/;

let LOCAL_SERVER = DEFAULT_WORKBENCH_ORIGIN;
let BOUND_SERVER_ORIGIN = "";
const verifiedOriginCache = new Map(); // origin -> { ok, ts }
const extTokenMemoryCache = new Map(); // origin -> { token, savedAt }

async function saveExtTokenForOrigin(origin, token) {
  const cleanOrigin = String(origin || "").trim();
  const cleanTok = String(token || "").trim();
  if (!isSafeWorkbenchOrigin(cleanOrigin) || !cleanTok) return;
  const entry = { token: cleanTok, savedAt: Date.now() };
  extTokenMemoryCache.set(cleanOrigin, entry);
  try {
    if (chrome.storage && chrome.storage.session) {
      await chrome.storage.session.set({ [`xjExtTok:${cleanOrigin}`]: entry });
    }
  } catch {
    // ignore
  }
}

async function clearExtTokenForOrigin(origin) {
  const cleanOrigin = String(origin || "").trim();
  if (!cleanOrigin) return;
  extTokenMemoryCache.delete(cleanOrigin);
  try {
    if (chrome.storage && chrome.storage.session) {
      await chrome.storage.session.remove([`xjExtTok:${cleanOrigin}`]);
    }
  } catch {
    // ignore
  }
}

async function getExtTokenForOrigin(origin) {
  const cleanOrigin = String(origin || "").trim();
  if (!cleanOrigin) return "";
  const mem = extTokenMemoryCache.get(cleanOrigin);
  if (mem && mem.token && Date.now() - mem.savedAt < 110 * 60 * 1000) {
    return mem.token;
  }
  try {
    if (chrome.storage && chrome.storage.session) {
      const key = `xjExtTok:${cleanOrigin}`;
      const res = await chrome.storage.session.get([key]);
      const entry = res && res[key];
      if (entry && entry.token && Date.now() - Number(entry.savedAt || 0) < 110 * 60 * 1000) {
        extTokenMemoryCache.set(cleanOrigin, entry);
        return String(entry.token);
      }
    }
  } catch {
    // ignore
  }
  return "";
}

function sanitizeAssetSource(raw) {
  const s = String(raw || "").trim().toLowerCase();
  return s === "zeus" || s === "mkt" || s === "auto" ? s : "auto";
}

function isSafeWorkbenchOrigin(origin) {
  return Boolean(origin && SAFE_WORKBENCH_ORIGIN_RE.test(String(origin).trim()));
}

function isLoopbackWorkbenchOrigin(origin) {
  return Boolean(origin && LOOPBACK_WORKBENCH_ORIGIN_RE.test(String(origin).trim()));
}

function isStrictMktUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (u.protocol !== "https:" && u.protocol !== "http:") return false;
    const h = u.hostname.toLowerCase().replace(/\.$/, "");
    return h === "mkt.example.com" || h.endsWith(".mkt.example.com");
  } catch {
    return false;
  }
}

function isStrictMktVideoListUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (u.protocol !== "https:" && u.protocol !== "http:") return false;
    const h = u.hostname.toLowerCase().replace(/\.$/, "");
    return h === "mkt.example.com" && u.pathname.toLowerCase().startsWith("/file/video_list");
  } catch {
    return false;
  }
}

function isStrictZeusUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (u.protocol !== "https:") return false;
    const h = u.hostname.toLowerCase().replace(/\.$/, "");
    return h === "zeus.example.com";
  } catch {
    return false;
  }
}

function isStrictZeusCdnUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (u.protocol !== "https:") return false;
    const h = u.hostname.toLowerCase().replace(/\.$/, "");
    return h === "cdn.example.com";
  } catch {
    return false;
  }
}

function isStrictDouyinUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (u.protocol !== "https:" && u.protocol !== "http:") return false;
    const h = u.hostname.toLowerCase().replace(/\.$/, "");
    return (
      h === "douyin.com" ||
      h.endsWith(".douyin.com") ||
      h === "iesdouyin.com" ||
      h.endsWith(".iesdouyin.com")
    );
  } catch {
    return false;
  }
}

function isPrivateIpLiteral(hostname) {
  const h = String(hostname || "").toLowerCase().replace(/^\[|\]$/g, "");
  if (!h) return true;
  if (h === "localhost" || h === "::1" || h === "0.0.0.0") return true;
  if (/^127(?:\.\d{1,3}){3}$/.test(h)) return true;
  if (/^10(?:\.\d{1,3}){3}$/.test(h)) return true;
  if (/^192\.168(?:\.\d{1,3}){2}$/.test(h)) return true;
  if (/^172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}$/.test(h)) return true;
  if (/^169\.254(?:\.\d{1,3}){2}$/.test(h)) return true;
  return false;
}

function isSafeExternalDownloadUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (u.protocol !== "https:" && u.protocol !== "http:") return false;
    if (isPrivateIpLiteral(u.hostname)) return false;
    return true;
  } catch {
    return false;
  }
}

function hasZeusPrefix(rawInput) {
  return /^(?:zeus|宙斯)\s*[:：]/i.test(String(rawInput || "").trim());
}

function extractZeusIdFromInput(rawInput) {
  let s = String(rawInput || "").trim();
  if (!s) return "";
  if (hasZeusPrefix(s)) {
    s = s.replace(/^(?:zeus|宙斯)\s*[:：]\s*/i, "").trim();
  }
  if (isStrictZeusUrl(s)) {
    try {
      const u = new URL(s);
      const qCombined = `${u.search || ""}&${(u.hash || "").includes("?") ? u.hash.slice(u.hash.indexOf("?") + 1) : ""}`;
      const mParam = qCombined.match(/(?:^|[?&])(?:id|idStr|designId|materialId|materialIdStr)=(\d{4,12})(?:&|$)/i);
      if (mParam) return mParam[1];
      const mPath = `${u.pathname}${u.hash}`.match(/\/(\d{4,12})(?:[/?#]|$)/);
      if (mPath) return mPath[1];
    } catch {
      // ignore
    }
    return "";
  }
  const pureDigits = s.match(/^(\d{4,12})$/);
  if (pureDigits) return pureDigits[1];
  const leadingDigits = s.match(/^(\d{4,12})[-_\s]/);
  if (leadingDigits) return leadingDigits[1];
  return "";
}

function isLikelyZeusVideoUrl(rawUrl) {
  if (!isStrictZeusCdnUrl(rawUrl)) return false;
  try {
    const u = new URL(String(rawUrl || "").trim());
    const p = (u.pathname || "").toLowerCase();
    if (/\.(?:jpg|jpeg|png|webp|gif|svg|bmp|html|htm|js|css|json)$/i.test(p)) return false;
    return /\.(?:mp4|mov|webm|mkv|m4v)$/i.test(p) || p.includes("/material/");
  } catch {
    return false;
  }
}

function pickZeusVideoFromRecord(record, queryId = "") {
  if (!record || typeof record !== "object") return null;
  const designId = String(record.id != null ? record.id : "").trim();
  const rawNames = [];
  if (Array.isArray(record.gameNames)) {
    for (const g of record.gameNames) {
      const s = String(g || "").trim();
      if (s && !rawNames.includes(s)) rawNames.push(s);
    }
  } else if (record.gameNames) {
    const s = String(record.gameNames).trim();
    if (s) rawNames.push(s);
  }
  const projName = String(record.projectName || "").trim();
  if (projName && !rawNames.includes(projName)) rawNames.push(projName);
  const gameNames = rawNames;
  const materials = Array.isArray(record.materials) ? record.materials : [];
  const videoMats = materials.filter(
    (m) => m && typeof m === "object" && (m.type == null || Number(m.type) === 1) && isLikelyZeusVideoUrl(m.url)
  );
  const qStr = String(queryId || "").trim();

  videoMats.sort((a, b) => {
    const aExact = qStr && String(a.id || "") === qStr ? 100 : 0;
    const bExact = qStr && String(b.id || "") === qStr ? 100 : 0;
    const aNoWm = Number(a.watermark || 0) === 0 && !/-watermark/i.test(String(a.url || "")) ? 50 : 0;
    const bNoWm = Number(b.watermark || 0) === 0 && !/-watermark/i.test(String(b.url || "")) ? 50 : 0;
    const aSize = Number(a.size || 0);
    const bSize = Number(b.size || 0);
    if (bExact + bNoWm !== aExact + aNoWm) return bExact + bNoWm - (aExact + aNoWm);
    return bSize - aSize;
  });

  const bestMat = videoMats[0] || null;
  // If user specifically queried a materialId in a multi-video design, prefer that matched material's video
  if (qStr && qStr !== designId && videoMats.length > 1 && bestMat && String(bestMat.id || "") === qStr && bestMat.url) {
    return {
      videoUrl: String(bestMat.url).trim(),
      designId: designId || String(bestMat.designId || "").trim(),
      materialId: String(bestMat.id).trim(),
      title: String(record.name || bestMat.name || "").trim(),
      gameNames,
    };
  }
  // Priority 1: record.url (watermark-free original MP4 when valid cdn.example.com video URL)
  if (isLikelyZeusVideoUrl(record.url)) {
    return {
      videoUrl: String(record.url).trim(),
      designId,
      materialId: bestMat && bestMat.id != null ? String(bestMat.id).trim() : "",
      title: String(record.name || (bestMat && bestMat.name) || "").trim(),
      gameNames,
    };
  }
  // Priority 2: best video from record.materials[] (type==1, watermark==0 preferred)
  if (bestMat && bestMat.url) {
    return {
      videoUrl: String(bestMat.url).trim(),
      designId: designId || String(bestMat.designId || "").trim(),
      materialId: bestMat.id != null ? String(bestMat.id).trim() : "",
      title: String(record.name || bestMat.name || "").trim(),
      gameNames,
    };
  }
  return null;
}

class SizeLimitError extends Error {
  constructor(message) {
    super(message);
    this.name = "SizeLimitError";
    this.isSizeLimit = true;
  }
}

function loadBoundOriginFromStorage() {
  return new Promise((resolve) => {
    try {
      if (!chrome.storage || !chrome.storage.local) {
        resolve("");
        return;
      }
      chrome.storage.local.get(["xjServerOrigin"], (res) => {
        const stored = res && typeof res.xjServerOrigin === "string" ? res.xjServerOrigin.trim() : "";
        if (stored && isSafeWorkbenchOrigin(stored)) {
          BOUND_SERVER_ORIGIN = stored;
          LOCAL_SERVER = stored;
          resolve(stored);
        } else {
          BOUND_SERVER_ORIGIN = "";
          LOCAL_SERVER = DEFAULT_WORKBENCH_ORIGIN;
          resolve("");
        }
      });
    } catch {
      resolve("");
    }
  });
}

function saveBoundOriginToStorage(origin) {
  return new Promise((resolve) => {
    if (!isSafeWorkbenchOrigin(origin)) {
      resolve(false);
      return;
    }
    BOUND_SERVER_ORIGIN = origin;
    LOCAL_SERVER = origin;
    try {
      chrome.storage?.local?.set({ xjServerOrigin: origin }, () => resolve(true));
    } catch {
      resolve(false);
    }
  });
}

function resetBoundOriginInStorage() {
  return new Promise((resolve) => {
    BOUND_SERVER_ORIGIN = "";
    LOCAL_SERVER = DEFAULT_WORKBENCH_ORIGIN;
    try {
      chrome.storage?.local?.remove(["xjServerOrigin"], () => resolve(true));
    } catch {
      resolve(false);
    }
  });
}

loadBoundOriginFromStorage();

async function verifyWorkbenchOrigin(origin) {
  if (!isSafeWorkbenchOrigin(origin)) return false;
  const cached = verifiedOriginCache.get(origin);
  if (cached && Date.now() - cached.ts < 5 * 60 * 1000) {
    return cached.ok;
  }
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 3500);
  try {
    const resp = await fetch(`${origin}/api/meta`, { method: "GET", signal: ctrl.signal });
    clearTimeout(timer);
    if (!resp.ok) {
      verifiedOriginCache.set(origin, { ok: false, ts: Date.now() });
      return false;
    }
    const data = await resp.json();
    const ok = Boolean(
      data &&
        typeof data === "object" &&
        typeof data.analysis_mode === "string" &&
        typeof data.lan_enabled === "boolean" &&
        typeof data.batch_enabled === "boolean" &&
        data.queue &&
        typeof data.queue === "object" &&
        typeof data.queue.max_workers === "number"
    );
    verifiedOriginCache.set(origin, { ok, ts: Date.now() });
    return ok;
  } catch {
    clearTimeout(timer);
    verifiedOriginCache.set(origin, { ok: false, ts: Date.now() });
    return false;
  }
}

async function authorizeWorkbenchSender(sender) {
  const tabUrl = sender && sender.tab && sender.tab.url ? String(sender.tab.url) : "";
  let actualOrigin = "";
  try {
    actualOrigin = new URL(tabUrl).origin;
  } catch {
    return { ok: false, error: "安全拦截：无法识别发起请求的标签页来源。" };
  }

  if (!isSafeWorkbenchOrigin(actualOrigin)) {
    return {
      ok: false,
      error: `安全拦截：来源 ${actualOrigin} 不是受信任的本地/局域网工作台端口（仅允许 :8765 / :8766）。`,
    };
  }

  const verified = await verifyWorkbenchOrigin(actualOrigin);
  if (!verified) {
    return { ok: false, error: `安全拦截：${actualOrigin} 未通过工作台 /api/meta 身份校验，已拒绝扩展调用。` };
  }

  const bound = await loadBoundOriginFromStorage();
  const actualHost = new URL(actualOrigin).hostname.toLowerCase();
  if (!bound) {
    // P2-4: Prevent rogue LAN host TOFU hijack; only auto-bind loopback or trusted company workbench host
    if (TRUSTED_DEFAULT_HOSTS.has(actualHost)) {
      await saveBoundOriginToStorage(actualOrigin);
      return { ok: true, serverOrigin: actualOrigin };
    }
    return {
      ok: false,
      error: `安全拦截：首次连接局域网主机（${actualOrigin}）需点击浏览器右上角「剑」图标手动确认「绑定当前工作台」。`,
    };
  }

  if (actualOrigin === bound) {
    return { ok: true, serverOrigin: actualOrigin };
  }

  // Allow switching between prod (:8765) and staging (:8766) on the exact same already-bound host
  try {
    if (new URL(bound).hostname.toLowerCase() === actualHost) {
      return { ok: true, serverOrigin: actualOrigin };
    }
  } catch {
    // ignore
  }

  if (isLoopbackWorkbenchOrigin(actualOrigin)) {
    return { ok: true, serverOrigin: actualOrigin };
  }

  return {
    ok: false,
    error: `安全拦截：当前网页（${actualOrigin}）与插件已绑定的工作台（${bound}）不一致。如需切换工作台，请点击浏览器右上角「剑」图标手动「绑定当前工作台」。`,
  };
}

// Passive sniffer cache: tabId -> array of recent media URLs observed playing in that tab
const tabMediaMap = new Map();
const tabUrlMap = new Map(); // tabId -> last top-level URL (without hash)

function normalizePageUrlKey(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ""));
    u.hash = "";
    return u.href;
  } catch {
    return String(rawUrl || "");
  }
}

function recordMediaUrl(tabId, url, contentType, contentLength) {
  if (!tabId || tabId < 0 || !url || url.startsWith("blob:") || url.startsWith("data:")) return;
  const list = tabMediaMap.get(tabId) || [];
  const existingIdx = list.findIndex((item) => item.url === url);
  const entry = {
    url,
    contentType: contentType || "",
    contentLength: Number(contentLength || 0),
    ts: Date.now(),
  };
  if (existingIdx >= 0) {
    list.splice(existingIdx, 1);
  }
  list.unshift(entry);
  tabMediaMap.set(tabId, list.slice(0, 12));
}

chrome.tabs.onRemoved.addListener((tabId) => {
  tabMediaMap.delete(tabId);
  tabUrlMap.delete(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const nextRawUrl = changeInfo.url || (changeInfo.status === "loading" && tab && tab.url) || "";
  if (!nextRawUrl) return;
  const nextKey = normalizePageUrlKey(nextRawUrl);
  const prevKey = tabUrlMap.get(tabId) || "";
  if (nextKey && nextKey !== prevKey) {
    tabMediaMap.delete(tabId);
    tabUrlMap.set(tabId, nextKey);
  }
});

chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    if (details.tabId < 0 || details.statusCode >= 400) return;
    const headers = details.responseHeaders || [];
    let ctype = "";
    let clen = 0;
    for (const h of headers) {
      const name = (h.name || "").toLowerCase();
      if (name === "content-type") ctype = (h.value || "").toLowerCase();
      if (name === "content-length") clen = parseInt(h.value || "0", 10) || 0;
    }
    const u = details.url || "";
    const isVideoStream =
      ctype.startsWith("video/") ||
      /douyinvod\.com|v\d+-web\.douyinvod|\/aweme\/v1\/play/i.test(u) ||
      isLikelyZeusVideoUrl(u) ||
      (/\.mp4(\?|$)/i.test(u) && !ctype.includes("text/html"));

    if (isVideoStream) {
      if (clen > 0 && clen < 20000 && !isStrictMktUrl(u) && !isStrictZeusCdnUrl(u)) return;
      recordMediaUrl(details.tabId, u, ctype, clen);
    }
  },
  { urls: ["<all_urls>"] },
  ["responseHeaders"]
);

function sendProgress(senderTabId, requestId, message) {
  if (!senderTabId || !requestId) return;
  chrome.tabs.sendMessage(senderTabId, { type: "XJ_PROGRESS", requestId, message }).catch(() => {});
}

function guessFilenameFromUrl(url, fallback = "video.mp4") {
  try {
    const parsed = new URL(url);
    const seg = decodeURIComponent(parsed.pathname.split("/").pop() || "");
    if (seg && /\.(mp4|mov|webm|mkv)$/i.test(seg)) return seg;
    const m = url.match(/\/video\/(\d+)/);
    if (m) return `douyin_${m[1]}.mp4`;
  } catch {
    // ignore
  }
  return fallback;
}

function extractVideoUrlFromHtml(html, baseUrl) {
  const patterns = [
    /<video[^>]+src=["']([^"']+)["']/i,
    /<source[^>]+src=["']([^"']+)["']/i,
    /(https?:\/\/[^\s"'<>]+\.mp4(?:\?[^\s"'<>]*)?)/i,
    /["'](\/[^"']+\.mp4(?:\?[^"']*)?)["']/i,
  ];
  for (const pat of patterns) {
    const m = html.match(pat);
    if (m && m[1] && !m[1].includes("/material/vshow/")) {
      try {
        const resolved = new URL(m[1], baseUrl).href;
        if (isSafeExternalDownloadUrl(resolved)) return resolved;
      } catch {
        // ignore
      }
    }
  }
  return null;
}

async function readResponseBlobWithLimit(resp, maxBytes = MAX_BYTES) {
  const clen = parseInt(resp.headers.get("content-length") || "0", 10);
  if (clen > maxBytes) {
    try {
      await resp.body?.cancel();
    } catch {}
    throw new SizeLimitError(`视频体积超过 ${Math.round(maxBytes / (1024 * 1024))}MB 上限，请压缩或本地截取后拖入工作台。`);
  }

  const ctype = (resp.headers.get("content-type") || "video/mp4").toLowerCase();
  if (resp.body && typeof resp.body.getReader === "function") {
    const reader = resp.body.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value && value.byteLength) {
          total += value.byteLength;
          if (total > maxBytes) {
            try {
              await reader.cancel();
            } catch {}
            throw new SizeLimitError(`视频体积超过 ${Math.round(maxBytes / (1024 * 1024))}MB 上限，请压缩或本地截取后拖入工作台。`);
          }
          chunks.push(value);
        }
      }
    } catch (err) {
      try {
        await reader.cancel();
      } catch {}
      throw err;
    }
    return new Blob(chunks, { type: ctype || "video/mp4" });
  }

  const blob = await resp.blob();
  if (blob.size > maxBytes) {
    throw new SizeLimitError(`视频体积超过 ${Math.round(maxBytes / (1024 * 1024))}MB 上限，请压缩或本地截取后拖入工作台。`);
  }
  return blob;
}

async function readResponseTextWithLimit(resp, maxBytes = MAX_HTML_BYTES) {
  const clen = parseInt(resp.headers.get("content-length") || "0", 10);
  if (clen > maxBytes) {
    try {
      await resp.body?.cancel();
    } catch {}
    throw new SizeLimitError("页面响应体积异常过大，已中断读取。");
  }
  if (resp.body && typeof resp.body.getReader === "function") {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8", { fatal: false });
    let total = 0;
    let out = "";
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value && value.byteLength) {
          total += value.byteLength;
          if (total > maxBytes) {
            try {
              await reader.cancel();
            } catch {}
            break;
          }
          out += decoder.decode(value, { stream: true });
        }
      }
      out += decoder.decode();
    } catch {
      try {
        await reader.cancel();
      } catch {}
    }
    return out;
  }
  const text = await resp.text();
  return text.length > maxBytes ? text.slice(0, maxBytes) : text;
}

async function inspectTabDom(tabId) {
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => {
        const srcs = [];
        document.querySelectorAll("video").forEach((v) => {
          if (v.currentSrc && !v.currentSrc.startsWith("blob:")) srcs.push(v.currentSrc);
          if (v.src && !v.src.startsWith("blob:")) srcs.push(v.src);
          v.querySelectorAll("source").forEach((s) => {
            if (s.src && !s.src.startsWith("blob:")) srcs.push(s.src);
          });
        });

        const h1 = document.querySelector("h1");
        const descMeta = document.querySelector('meta[name="description"]');
        const title =
          (h1 && h1.innerText && h1.innerText.trim()) ||
          (descMeta && descMeta.content && descMeta.content.trim()) ||
          (document.title || "").replace(/\s*-\s*抖音\s*$/, "").trim();

        const bodyText = (document.body && document.body.innerText ? document.body.innerText : "").slice(0, 1800);
        const hasCaptcha = /拖动滑块|完成拼图|安全验证|请完成下列验证/.test(bodyText);
        const h = (location.hostname || "").toLowerCase();
        const isMktHost = h === "mkt.example.com" || h.endsWith(".mkt.example.com");
        const isMktLogin =
          isMktHost && (location.pathname.includes("/welcome") || /密码登录|一键登录/.test(bodyText));

        const hashtags = [];
        const tagMatches = (title + " " + bodyText.slice(0, 500)).match(/#([^\s#]{1,30})/g) || [];
        for (const t of tagMatches) {
          const clean = t.slice(1);
          if (!hashtags.includes(clean)) hashtags.push(clean);
        }

        return {
          url: location.href,
          title,
          srcs,
          hashtags: hashtags.slice(0, 10),
          hasCaptcha,
          isMktLogin,
        };
      },
    });
    return (results && results[0] && results[0].result) || {};
  } catch (err) {
    return { error: String(err) };
  }
}

async function fetchBlobSafely(videoUrl, fallbackTabId = null) {
  if (!isSafeExternalDownloadUrl(videoUrl)) {
    throw new Error("安全拦截：禁止抓取非公网或非法协议的视频地址。");
  }

  try {
    const resp = await fetch(videoUrl, {
      credentials: isStrictZeusCdnUrl(videoUrl) ? "omit" : "include",
      redirect: "follow",
    });
    if (resp.ok) {
      const ctype = (resp.headers.get("content-type") || "").toLowerCase();
      if (!ctype.includes("text/html")) {
        const blob = await readResponseBlobWithLimit(resp, MAX_BYTES);
        if (blob.size >= 4096) {
          return { blob, finalUrl: resp.url, contentType: ctype };
        }
      }
    }
  } catch (primaryErr) {
    // Hard size limit errors MUST abort immediately — never fall back to unbounded page Base64 transfer!
    if (primaryErr && primaryErr.isSizeLimit) {
      throw primaryErr;
    }
    if (!fallbackTabId) throw primaryErr;
  }

  // Fallback: fetch inside the authenticated page context (carries page Referer for Douyin CDN), strictly size-bounded
  if (fallbackTabId) {
    const res = await chrome.scripting.executeScript({
      target: { tabId: fallbackTabId },
      args: [videoUrl, MAX_BYTES],
      func: async (u, maxBytes) => {
        const r = await fetch(u, { credentials: "include" });
        if (!r.ok) return { ok: false, status: r.status };
        const clen = parseInt(r.headers.get("content-length") || "0", 10);
        if (clen > maxBytes) {
          try {
            await r.body?.cancel();
          } catch {}
          return { ok: false, sizeExceeded: true };
        }
        let bytes;
        if (r.body && typeof r.body.getReader === "function") {
          const reader = r.body.getReader();
          const chunks = [];
          let total = 0;
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (value && value.byteLength) {
              total += value.byteLength;
              if (total > maxBytes) {
                try {
                  await reader.cancel();
                } catch {}
                return { ok: false, sizeExceeded: true };
              }
              chunks.push(value);
            }
          }
          bytes = new Uint8Array(total);
          let off = 0;
          for (const c of chunks) {
            bytes.set(c, off);
            off += c.byteLength;
          }
        } else {
          const buf = await r.arrayBuffer();
          if (buf.byteLength > maxBytes) return { ok: false, sizeExceeded: true };
          bytes = new Uint8Array(buf);
        }
        let binary = "";
        const chunk = 0x8000;
        for (let i = 0; i < bytes.length; i += chunk) {
          binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
        }
        return {
          ok: true,
          b64: btoa(binary),
          type: r.headers.get("content-type") || "video/mp4",
        };
      },
    });
    const out = res && res[0] && res[0].result;
    if (out && out.sizeExceeded) {
      throw new SizeLimitError(`视频体积超过 ${Math.round(MAX_BYTES / (1024 * 1024))}MB 上限，请压缩或本地截取后拖入工作台。`);
    }
    if (out && out.ok && out.b64) {
      const bin = atob(out.b64);
      if (bin.length > MAX_BYTES) {
        throw new SizeLimitError(`视频体积超过 ${Math.round(MAX_BYTES / (1024 * 1024))}MB 上限，请压缩或本地截取后拖入工作台。`);
      }
      const arr = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
      const blob = new Blob([arr], { type: out.type || "video/mp4" });
      if (blob.size >= 4096) {
        return { blob, finalUrl: videoUrl, contentType: out.type || "video/mp4" };
      }
    }
  }
  throw new Error("未能成功下载该视频流（可能需先在 Chrome 登录该网站或视频受防盗链限制，也可直接保存 MP4 拖进页面）");
}

async function uploadToLocalAnalyzer({ blob, filename, sourceUrl, extraMeta, formFields, asyncMode = false }) {
  if (!blob || blob.size > MAX_BYTES) {
    throw new SizeLimitError(`视频体积超过 ${Math.round(MAX_BYTES / (1024 * 1024))}MB 上限，已拒绝上传。`);
  }
  const ff = formFields && typeof formFields === "object" ? formFields : {};
  const fd = new FormData();
  fd.append("file", blob, filename || "video.mp4");
  fd.append("query", ff.query || sourceUrl || "");
  if (sourceUrl) fd.append("source_url", sourceUrl);
  if (ff.content_mode) fd.append("content_mode", ff.content_mode);
  if (ff.batch_id) fd.append("batch_id", ff.batch_id);
  if (ff.batch_item_id) fd.append("batch_item_id", ff.batch_item_id);
  if (ff.asset_source) fd.append("asset_source", sanitizeAssetSource(ff.asset_source));
  if (ff.source_platform) fd.append("source_platform", String(ff.source_platform));
  if (ff.zeus_design_id) fd.append("zeus_design_id", String(ff.zeus_design_id));
  if (ff.zeus_material_id) fd.append("zeus_material_id", String(ff.zeus_material_id));
  if (ff.zeus_game_names) fd.append("zeus_game_names", String(ff.zeus_game_names));
  if (ff.title) fd.append("title", String(ff.title));
  if (ff.visibility) fd.append("visibility", String(ff.visibility));
  if (ff.visible_teams) fd.append("visible_teams", String(ff.visible_teams));

  await loadBoundOriginFromStorage();
  const targetServer =
    ff._verifiedServerOrigin && isSafeWorkbenchOrigin(ff._verifiedServerOrigin)
      ? ff._verifiedServerOrigin
      : LOCAL_SERVER;
  const endpoint = asyncMode ? `${targetServer}/api/analyze/start` : `${targetServer}/api/analyze`;
  const reqHeaders = {};
  let effExtToken = ff.ext_token ? String(ff.ext_token).trim() : "";
  if (effExtToken) {
    await saveExtTokenForOrigin(targetServer, effExtToken);
  } else {
    effExtToken = await getExtTokenForOrigin(targetServer);
  }
  if (effExtToken) {
    reqHeaders["X-Workbench-Token"] = effExtToken;
  }
  let resp;
  try {
    resp = await fetch(endpoint, {
      method: "POST",
      headers: reqHeaders,
      body: fd,
    });
  } catch {
    throw new Error(`无法连接创意买量拉片工作台 (${targetServer})，请确认公司内网畅通且主机服务正在运行。`);
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 401) {
      await clearExtTokenForOrigin(targetServer);
      throw new Error("工作台登录凭证未同步或已过期，请先打开并登录工作台页面，再重试抓取。");
    }
    throw new Error(data.detail || `本地分析接口返回 HTTP ${resp.status}`);
  }
  return data;
}

// ============================================================
// Zeus (https://zeus.example.com) Same-Origin In-Tab API Integration
// ============================================================
// Zeus enforces strict Spring CORS (`Access-Control-Allow-Origin: https://zeus.example.com`)
// and same-origin session cookies, so `/api/design/list` MUST execute inside a zeus.example.com tab
// via chrome.scripting.executeScript (reusing an existing Zeus tab or one shared hidden tab).
let _zeusOwnedTempTabId = null;
let _zeusTempTabTimer = null;
let _zeusTabInitPromise = null;
let _lastZeusLoginTabOpenAt = 0;
let _zeusLoginOpenPromise = null;
let _lastMktLoginTabOpenAt = 0;
let _mktLoginOpenPromise = null;
let _activeMktLoginTabId = null;
let _activeZeusLoginTabId = null;
let _activeMktLoginTabSawAuthPage = false;
let _activeZeusLoginTabSawAuthPage = false;
const _platformAuthFailedAt = { mkt: 0, zeus: 0 };
const AUTH_CIRCUIT_STORAGE_KEY = "xjAuthCircuitState";
let _authCircuitHydrated = false;
let _authCircuitHydratePromise = null;
let _mktHiddenInspectMutex = Promise.resolve();

function isValidTabId(v) {
  return typeof v === "number" && Number.isInteger(v) && v >= 0;
}

async function hydrateAuthCircuitState() {
  if (_authCircuitHydrated) return;
  if (_authCircuitHydratePromise) {
    await _authCircuitHydratePromise;
    return;
  }
  _authCircuitHydratePromise = (async () => {
    try {
      if (chrome.storage && chrome.storage.session) {
        const res = await chrome.storage.session.get([AUTH_CIRCUIT_STORAGE_KEY]);
        const saved = res && res[AUTH_CIRCUIT_STORAGE_KEY];
        if (saved && typeof saved === "object") {
          _lastMktLoginTabOpenAt = Math.max(_lastMktLoginTabOpenAt, Number(saved.lastMktLoginTabOpenAt || 0) || 0);
          _lastZeusLoginTabOpenAt = Math.max(_lastZeusLoginTabOpenAt, Number(saved.lastZeusLoginTabOpenAt || 0) || 0);
          const sf = saved.platformAuthFailedAt || {};
          _platformAuthFailedAt.mkt = Math.max(_platformAuthFailedAt.mkt, Number(sf.mkt || 0) || 0);
          _platformAuthFailedAt.zeus = Math.max(_platformAuthFailedAt.zeus, Number(sf.zeus || 0) || 0);
          if (_activeMktLoginTabId == null && isValidTabId(saved.activeMktLoginTabId)) {
            _activeMktLoginTabId = saved.activeMktLoginTabId;
            _activeMktLoginTabSawAuthPage = Boolean(saved.activeMktLoginTabSawAuthPage);
          }
          if (_activeZeusLoginTabId == null && isValidTabId(saved.activeZeusLoginTabId)) {
            _activeZeusLoginTabId = saved.activeZeusLoginTabId;
            _activeZeusLoginTabSawAuthPage = Boolean(saved.activeZeusLoginTabSawAuthPage);
          }
        }
      }
    } catch {
      // ignore storage errors
    } finally {
      _authCircuitHydrated = true;
      _authCircuitHydratePromise = null;
    }
  })();
  await _authCircuitHydratePromise;
}

async function persistAuthCircuitState() {
  try {
    if (chrome.storage && chrome.storage.session) {
      await chrome.storage.session.set({
        [AUTH_CIRCUIT_STORAGE_KEY]: {
          lastMktLoginTabOpenAt: _lastMktLoginTabOpenAt,
          lastZeusLoginTabOpenAt: _lastZeusLoginTabOpenAt,
          platformAuthFailedAt: {
            mkt: _platformAuthFailedAt.mkt,
            zeus: _platformAuthFailedAt.zeus,
          },
          activeMktLoginTabId: _activeMktLoginTabId,
          activeZeusLoginTabId: _activeZeusLoginTabId,
          activeMktLoginTabSawAuthPage: _activeMktLoginTabSawAuthPage,
          activeZeusLoginTabSawAuthPage: _activeZeusLoginTabSawAuthPage,
        },
      });
    }
  } catch {
    // ignore storage errors
  }
}

function markPlatformAuthFailed(platform) {
  const now = Date.now();
  if (platform === "mkt") {
    _platformAuthFailedAt.mkt = now;
  } else if (platform === "zeus") {
    _platformAuthFailedAt.zeus = now;
  }
  persistAuthCircuitState();
}

function markPlatformAuthOk(platform) {
  if (platform === "mkt") {
    _platformAuthFailedAt.mkt = 0;
    _lastMktLoginTabOpenAt = 0;
    _activeMktLoginTabId = null;
    _activeMktLoginTabSawAuthPage = false;
  } else if (platform === "zeus") {
    _platformAuthFailedAt.zeus = 0;
    _lastZeusLoginTabOpenAt = 0;
    _activeZeusLoginTabId = null;
    _activeZeusLoginTabSawAuthPage = false;
  }
  persistAuthCircuitState();
}

async function resetPlatformAuthCircuit(platform = "all") {
  await hydrateAuthCircuitState();
  const p = String(platform || "all").trim().toLowerCase();
  if (p === "mkt" || p === "all" || p === "auto" || !p) {
    _platformAuthFailedAt.mkt = 0;
    _lastMktLoginTabOpenAt = 0;
  }
  if (p === "zeus" || p === "all" || p === "auto" || !p) {
    _platformAuthFailedAt.zeus = 0;
    _lastZeusLoginTabOpenAt = 0;
  }
  await persistAuthCircuitState();
}

function isMktLoginOrOffDomainUrl(rawUrl) {
  const s = String(rawUrl || "").trim();
  if (!/^https?:/i.test(s)) return false;
  if (!isStrictMktUrl(s)) return true;
  try {
    const u = new URL(s);
    return /\/welcome|\/sso|\/login/i.test(`${u.pathname}${u.search}${u.hash}`);
  } catch {
    return false;
  }
}

function isZeusLoginOrOffDomainUrl(rawUrl) {
  const s = String(rawUrl || "").trim();
  if (!/^https?:/i.test(s)) return false;
  if (!isStrictZeusUrl(s)) return true;
  try {
    const u = new URL(s);
    return /\/sso|\/login/i.test(u.pathname) || /#\/login/i.test(u.hash || "");
  } catch {
    return false;
  }
}

function isAuthenticatedMktUrl(rawUrl) {
  if (!isStrictMktUrl(rawUrl)) return false;
  try {
    const u = new URL(String(rawUrl || "").trim());
    return !/\/welcome|\/sso|\/login/i.test(`${u.pathname}${u.search}${u.hash}`);
  } catch {
    return false;
  }
}

function isAuthenticatedZeusUrl(rawUrl) {
  if (!isStrictZeusUrl(rawUrl)) return false;
  try {
    const u = new URL(String(rawUrl || "").trim());
    if (/\/sso|\/login/i.test(u.pathname)) return false;
    // Require an explicit non-root, non-login hash route (e.g. #/bullet/...) so bare https://zeus.example.com/
    // before Vue redirects to #/login or external OA SSO never falsely counts as authenticated.
    return /^#\/(?!login\b)[a-z]/i.test(u.hash || "");
  } catch {
    return false;
  }
}

function isMktLoginHtml(html) {
  const head = String(html || "").slice(0, 6000);
  if (head.includes("Market广告后台") && (head.includes("密码登录") || head.includes("一键登录"))) {
    return true;
  }
  if (/密码登录|一键登录|扫码登录|统一身份认证|单点登录|OA登录/i.test(head) && !/video_list|\/material\/vshow/i.test(head)) {
    return true;
  }
  return false;
}

function isBatchAuthFailFastActive(platform, formFields) {
  if (!formFields || !formFields.batch_id) return false;
  const ts = _platformAuthFailedAt[platform] || 0;
  return ts > 0 && Date.now() - ts < BATCH_AUTH_FAIL_FAST_MS;
}

async function openOrFocusMktLoginTab() {
  await hydrateAuthCircuitState();
  if (_mktLoginOpenPromise) {
    return await _mktLoginOpenPromise;
  }
  const now = Date.now();
  if (now - _lastMktLoginTabOpenAt < LOGIN_TAB_COOLDOWN_MS) return;
  _lastMktLoginTabOpenAt = now;
  persistAuthCircuitState();
  _mktLoginOpenPromise = (async () => {
    try {
      if (_activeMktLoginTabId != null) {
        const tracked = await chrome.tabs.get(_activeMktLoginTabId).catch(() => null);
        if (tracked && tracked.id) {
          await chrome.tabs.update(tracked.id, { active: true });
          if (tracked.windowId != null) {
            chrome.windows?.update?.(tracked.windowId, { focused: true }).catch?.(() => {});
          }
          return;
        }
        _activeMktLoginTabId = null;
        persistAuthCircuitState();
      }
      const tabs = await chrome.tabs.query({
        url: ["https://mkt.example.com/*", "http://mkt.example.com/*"],
      });
      if (tabs.length > 0 && tabs[0].id) {
        const existing = tabs.find((t) => /\/welcome|\/sso/i.test(String(t.url || ""))) || tabs[0];
        _activeMktLoginTabId = existing.id;
        _activeMktLoginTabSawAuthPage = isMktLoginOrOffDomainUrl(existing.url || "");
        persistAuthCircuitState();
        await chrome.tabs.update(existing.id, { active: true });
        if (existing.windowId != null) {
          chrome.windows?.update?.(existing.windowId, { focused: true }).catch?.(() => {});
        }
        return;
      }
      const created = await chrome.tabs.create({ url: MKT_LOGIN_URL, active: true });
      if (created && created.id != null) {
        _activeMktLoginTabId = created.id;
        _activeMktLoginTabSawAuthPage = true;
        persistAuthCircuitState();
      }
    } catch {
      // ignore
    } finally {
      _mktLoginOpenPromise = null;
    }
  })();
  return await _mktLoginOpenPromise;
}

try {
  chrome.tabs.onRemoved.addListener((removedId) => {
    let changed = false;
    if (removedId === _zeusOwnedTempTabId) {
      _zeusOwnedTempTabId = null;
      if (_zeusTempTabTimer) {
        clearTimeout(_zeusTempTabTimer);
        _zeusTempTabTimer = null;
      }
    }
    if (removedId === _activeMktLoginTabId) {
      _activeMktLoginTabId = null;
      _activeMktLoginTabSawAuthPage = false;
      changed = true;
    }
    if (removedId === _activeZeusLoginTabId) {
      _activeZeusLoginTabId = null;
      _activeZeusLoginTabSawAuthPage = false;
      changed = true;
    }
    if (changed) persistAuthCircuitState();
  });

  chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
    const nextUrl = String((changeInfo && changeInfo.url) || (tab && tab.url) || "");
    if (!nextUrl || (!nextUrl.startsWith("https://") && !nextUrl.startsWith("http://"))) return;
    // Only watch our tracked login tabs, and only clear the 15s fail-fast timestamp AFTER the tab was observed
    // on a login/off-domain page and navigated back to an authenticated route. Never wipe the 60s login-tab
    // cooldown or tracked login tab ID here — only an actual verified API/HTML success (markPlatformAuthOk) does that.
    if (tabId === _activeMktLoginTabId) {
      if (isMktLoginOrOffDomainUrl(nextUrl)) {
        if (!_activeMktLoginTabSawAuthPage) {
          _activeMktLoginTabSawAuthPage = true;
          persistAuthCircuitState();
        }
      } else if (
        _activeMktLoginTabSawAuthPage &&
        isAuthenticatedMktUrl(nextUrl) &&
        (changeInfo.status === "complete" || Boolean(changeInfo.url))
      ) {
        if (_platformAuthFailedAt.mkt !== 0) {
          _platformAuthFailedAt.mkt = 0;
          persistAuthCircuitState();
        }
      }
    }
    if (tabId === _activeZeusLoginTabId) {
      if (isZeusLoginOrOffDomainUrl(nextUrl)) {
        if (!_activeZeusLoginTabSawAuthPage) {
          _activeZeusLoginTabSawAuthPage = true;
          persistAuthCircuitState();
        }
      } else if (
        _activeZeusLoginTabSawAuthPage &&
        isAuthenticatedZeusUrl(nextUrl) &&
        (changeInfo.status === "complete" || Boolean(changeInfo.url))
      ) {
        if (_platformAuthFailedAt.zeus !== 0) {
          _platformAuthFailedAt.zeus = 0;
          persistAuthCircuitState();
        }
      }
    }
  });
} catch {
  // ignore in non-extension test harness
}

function scheduleZeusTempTabCleanup() {
  if (_zeusTempTabTimer) {
    clearTimeout(_zeusTempTabTimer);
    _zeusTempTabTimer = null;
  }
  if (_zeusOwnedTempTabId == null) return;
  const targetId = _zeusOwnedTempTabId;
  _zeusTempTabTimer = setTimeout(async () => {
    _zeusTempTabTimer = null;
    if (_zeusOwnedTempTabId !== targetId) return;
    _zeusOwnedTempTabId = null;
    try {
      const still = await chrome.tabs.get(targetId).catch(() => null);
      if (still && !still.active) {
        await chrome.tabs.remove(targetId).catch(() => {});
      }
    } catch {
      // ignore
    }
  }, 25000);
}

async function ensureZeusSameOriginTab() {
  await hydrateAuthCircuitState();

  // 1. Reuse any already-open Zeus tab (zero extra tabs!)
  try {
    const tabs = await chrome.tabs.query({ url: ["https://zeus.example.com/*"] });
    const usable = tabs.find((t) => t && t.id && !t.discarded && !/#\/login/i.test(t.url || "")) || tabs.find((t) => t && t.id && !t.discarded);
    if (usable && usable.id) {
      if (usable.id === _zeusOwnedTempTabId) scheduleZeusTempTabCleanup();
      return { tabId: usable.id, owned: usable.id === _zeusOwnedTempTabId, loginRedirect: /#\/login/i.test(usable.url || "") };
    }
  } catch {
    // ignore
  }

  // 1.5. Reuse tracked promoted Zeus login tab even if it redirected to an external OA SSO domain!
  if (_activeZeusLoginTabId != null) {
    const tracked = await chrome.tabs.get(_activeZeusLoginTabId).catch(() => null);
    if (tracked && tracked.id) {
      if (isAuthenticatedZeusUrl(tracked.url || "")) {
        // Do NOT call markPlatformAuthOk("zeus") here — wait until /api/design/list confirms code === 0!
        return { tabId: tracked.id, owned: false, loginRedirect: false };
      }
      return { tabId: tracked.id, owned: false, loginRedirect: true };
    }
    _activeZeusLoginTabId = null;
    _activeZeusLoginTabSawAuthPage = false;
    persistAuthCircuitState();
  }

  // Do not spawn extra hidden tabs while Zeus auth cooldown is still active
  if (
    _platformAuthFailedAt.zeus > 0 &&
    _lastZeusLoginTabOpenAt > 0 &&
    Date.now() - _lastZeusLoginTabOpenAt < LOGIN_TAB_COOLDOWN_MS
  ) {
    return { tabId: null, owned: false, loginRedirect: true };
  }

  // 2. Coalesce concurrent batch items into ONE shared hidden Zeus tab
  if (_zeusTabInitPromise) {
    return await _zeusTabInitPromise;
  }

  _zeusTabInitPromise = (async () => {
    let tab = null;
    try {
      tab = await chrome.tabs.create({ url: ZEUS_LOGIN_URL, active: false });
      const tid = tab.id;
      _zeusOwnedTempTabId = tid;
      scheduleZeusTempTabCleanup();

      for (let i = 0; i < 24; i++) {
        await new Promise((r) => setTimeout(r, 320));
        const cur = await chrome.tabs.get(tid).catch(() => null);
        if (!cur) return { tabId: null, owned: false, loginRedirect: true };
        const curUrl = String(cur.url || "");
        if (curUrl && !curUrl.startsWith("about:") && !curUrl.startsWith("chrome://")) {
          try {
            const h = new URL(curUrl).hostname.toLowerCase();
            if (h !== "zeus.example.com") {
              // Redirected to OA/SSO login page
              return { tabId: tid, owned: true, loginRedirect: true };
            }
          } catch {
            // ignore
          }
        }
        if (cur.status === "complete") {
          return { tabId: tid, owned: true, loginRedirect: /#\/login/i.test(curUrl) };
        }
      }
      return { tabId: tid, owned: true, loginRedirect: false };
    } catch {
      return { tabId: null, owned: false, loginRedirect: true };
    }
  })();

  try {
    return await _zeusTabInitPromise;
  } finally {
    _zeusTabInitPromise = null;
  }
}

async function zeusDesignListPostInTab(tabId, bodyPayload) {
  if (!tabId) {
    return { ok: false, authRequired: true, records: [], detail: "no_zeus_tab" };
  }
  try {
    const execRes = await chrome.scripting.executeScript({
      target: { tabId },
      args: [bodyPayload],
      func: async (payload) => {
        try {
          if (location.hostname.toLowerCase() !== "zeus.example.com") {
            return { ok: false, authRequired: true, records: [], detail: "off_zeus_host:" + location.hostname };
          }
          if (/#\/login/i.test(location.hash || "")) {
            return { ok: false, authRequired: true, records: [], detail: "on_login_route" };
          }

          // Read optional jwt & zeusdep strictly in-page (NEVER returned out of page!)
          let jwt = "";
          let deptId = "";
          try {
            jwt = String(localStorage.getItem("jwt") || "").trim();
            if (!jwt) {
              for (let i = 0; i < localStorage.length; i++) {
                const k = localStorage.key(i) || "";
                if (k.toLowerCase().endsWith("jwt")) {
                  const v = String(localStorage.getItem(k) || "").trim();
                  if (v) {
                    jwt = v;
                    break;
                  }
                }
              }
            }
            let depRaw = localStorage.getItem("zeusdep");
            if (!depRaw) {
              for (let i = 0; i < localStorage.length; i++) {
                const k = localStorage.key(i) || "";
                if (k.toLowerCase().endsWith("zeusdep")) {
                  depRaw = localStorage.getItem(k);
                  if (depRaw) break;
                }
              }
            }
            if (depRaw) {
              try {
                const depObj = JSON.parse(depRaw);
                if (depObj && depObj.id != null) deptId = String(depObj.id).trim();
              } catch {
                if (/^\d+$/.test(depRaw.trim())) deptId = depRaw.trim();
              }
            }
          } catch {
            // ignore storage errors
          }

          const headers = {
            "Content-Type": "application/json",
            "X-Requested-With": "XMLHttpRequest",
          };
          if (jwt) {
            headers["Authorization"] = /^bearer\s+/i.test(jwt) ? jwt : `Bearer ${jwt}`;
          }
          if (deptId) {
            headers["x-dept-id"] = deptId;
          }

          const resp = await fetch("/api/design/list", {
            method: "POST",
            credentials: "include",
            redirect: "manual",
            headers,
            body: JSON.stringify(payload),
          });

          if (resp.type === "opaqueredirect" || (resp.status >= 300 && resp.status < 400) || resp.status === 401) {
            return { ok: false, authRequired: true, status: resp.status, records: [], detail: "http_" + resp.status };
          }
          const ctype = (resp.headers.get("content-type") || "").toLowerCase();
          const rawText = (await resp.text()).slice(0, 600000);
          if (resp.status === 403) {
            const isLoginMsg = /登录|login|unauth|token|过期|失效/i.test(rawText);
            return {
              ok: false,
              authRequired: isLoginMsg,
              status: 403,
              error: isLoginMsg ? "" : `宙斯接口返回 HTTP 403（${rawText.slice(0, 80) || "无权限"}）`,
              records: [],
            };
          }
          if (ctype.includes("text/html")) {
            return { ok: false, authRequired: true, status: resp.status, records: [], detail: "html_response" };
          }
          let data = null;
          try {
            data = JSON.parse(rawText);
          } catch {
            return { ok: false, authRequired: true, status: resp.status, records: [], detail: "non_json" };
          }

          const code = data && data.code != null ? Number(data.code) : -1;
          const msgStr = String((data && (data.msg || data.message)) || "");
          if (code !== 0) {
            if (code === 401 || code === 403 || code === 10001 || /登录|token|auth|未授权|过期|失效/i.test(msgStr)) {
              return { ok: false, authRequired: true, status: resp.status, records: [], detail: "code_" + code };
            }
            return { ok: false, authRequired: false, error: msgStr || `宙斯接口返回错误码 ${code}`, records: [] };
          }

          const records = data && data.data && Array.isArray(data.data.records) ? data.data.records : [];
          return { ok: true, authRequired: false, records };
        } catch (err) {
          return { ok: false, authRequired: false, error: `页内请求宙斯异常：${String((err && err.message) || err)}`, records: [] };
        }
      },
    });
    return (execRes && execRes[0] && execRes[0].result) || { ok: false, authRequired: true, records: [], detail: "empty_exec_result" };
  } catch (err) {
    return {
      ok: false,
      authRequired: true,
      records: [],
      detail: `exec_err:${String((err && err.message) || err).slice(0, 80)}`,
    };
  }
}

async function openOrFocusZeusLoginTab() {
  await hydrateAuthCircuitState();
  if (_zeusLoginOpenPromise) {
    return await _zeusLoginOpenPromise;
  }
  const now = Date.now();
  if (now - _lastZeusLoginTabOpenAt < LOGIN_TAB_COOLDOWN_MS) return;
  _lastZeusLoginTabOpenAt = now;
  persistAuthCircuitState();
  _zeusLoginOpenPromise = (async () => {
    try {
      if (_zeusOwnedTempTabId != null) {
        const ownTab = await chrome.tabs.get(_zeusOwnedTempTabId).catch(() => null);
        if (ownTab && ownTab.id) {
          _zeusOwnedTempTabId = null;
          if (_zeusTempTabTimer) {
            clearTimeout(_zeusTempTabTimer);
            _zeusTempTabTimer = null;
          }
          _activeZeusLoginTabId = ownTab.id;
          _activeZeusLoginTabSawAuthPage = isZeusLoginOrOffDomainUrl(ownTab.url || "");
          persistAuthCircuitState();
          await chrome.tabs.update(ownTab.id, { active: true });
          if (ownTab.windowId != null) {
            chrome.windows?.update?.(ownTab.windowId, { focused: true }).catch?.(() => {});
          }
          return;
        }
      }
      if (_activeZeusLoginTabId != null) {
        const tracked = await chrome.tabs.get(_activeZeusLoginTabId).catch(() => null);
        if (tracked && tracked.id) {
          if (isZeusLoginOrOffDomainUrl(tracked.url || "")) {
            _activeZeusLoginTabSawAuthPage = true;
            persistAuthCircuitState();
          }
          await chrome.tabs.update(tracked.id, { active: true });
          if (tracked.windowId != null) {
            chrome.windows?.update?.(tracked.windowId, { focused: true }).catch?.(() => {});
          }
          return;
        }
        _activeZeusLoginTabId = null;
        _activeZeusLoginTabSawAuthPage = false;
        persistAuthCircuitState();
      }
      const tabs = await chrome.tabs.query({ url: ["https://zeus.example.com/*"] });
      if (tabs.length > 0 && tabs[0].id) {
        _activeZeusLoginTabId = tabs[0].id;
        _activeZeusLoginTabSawAuthPage = isZeusLoginOrOffDomainUrl(tabs[0].url || "");
        persistAuthCircuitState();
        await chrome.tabs.update(tabs[0].id, { active: true });
        if (tabs[0].windowId != null) {
          chrome.windows?.update?.(tabs[0].windowId, { focused: true }).catch?.(() => {});
        }
        return;
      }
      const created = await chrome.tabs.create({ url: ZEUS_LOGIN_URL, active: true });
      if (created && created.id != null) {
        _activeZeusLoginTabId = created.id;
        _activeZeusLoginTabSawAuthPage = true;
        persistAuthCircuitState();
      }
    } catch {
      // ignore
    } finally {
      _zeusLoginOpenPromise = null;
    }
  })();
  return await _zeusLoginOpenPromise;
}

async function searchZeusById(rawInput, { formFields, senderTabId, requestId, resetAuthCircuit = false } = {}) {
  await hydrateAuthCircuitState();
  if (resetAuthCircuit || (formFields && String(formFields.reset_auth_circuit || "") === "1")) {
    await resetPlatformAuthCircuit("zeus");
  }

  const cleanId = extractZeusIdFromInput(rawInput);
  if (!cleanId) {
    return {
      ok: false,
      notFound: true,
      error: `无法从「${String(rawInput || "").slice(0, 40)}」中提取有效的宙斯设计 ID 或素材 ID。`,
    };
  }

  if (isBatchAuthFailFastActive("zeus", formFields)) {
    return {
      ok: false,
      authRequired: true,
      authPlatform: "zeus",
      error: "宙斯登录态已失效，已自动暂停本批其余拉片（避免反复弹出登录页）；请先完成登录后点「重试未成功」",
    };
  }

  sendProgress(senderTabId, requestId, `正在通过同源宙斯会话查询 ID「${cleanId}」…`);
  const zTab = await ensureZeusSameOriginTab();
  if (!zTab.tabId || zTab.loginRedirect) {
    markPlatformAuthFailed("zeus");
    await openOrFocusZeusLoginTab();
    return {
      ok: false,
      authRequired: true,
      authPlatform: "zeus",
      error: "未能拉取宙斯原片：请先在 Chrome 打开的宙斯页面完成登录并停留素材列表页后再点「重试」",
    };
  }

  let res = await zeusDesignListPostInTab(zTab.tabId, { idStr: cleanId, current: 1, size: 10, showType: 1 });

  if (res.authRequired) {
    markPlatformAuthFailed("zeus");
    await openOrFocusZeusLoginTab();
    const diag = res.detail ? ` [${res.detail}]` : "";
    return {
      ok: false,
      authRequired: true,
      authPlatform: "zeus",
      error: `未能拉取宙斯原片：请先在 Chrome 打开的宙斯页面完成登录后再点「重试」${diag}`,
    };
  }

  if (!res.ok) {
    return { ok: false, error: res.error || "宙斯后台查询失败，请稍后重试。" };
  }
  markPlatformAuthOk("zeus");

  let records = res.records || [];
  // Fallback query by materialIdStr if design idStr returned empty
  if (records.length === 0) {
    const resMat = await zeusDesignListPostInTab(zTab.tabId, { materialIdStr: cleanId, current: 1, size: 10, showType: 1 });
    if (resMat.authRequired) {
      markPlatformAuthFailed("zeus");
      await openOrFocusZeusLoginTab();
      return {
        ok: false,
        authRequired: true,
        authPlatform: "zeus",
        error: "未能拉取宙斯原片：请先在 Chrome 打开的宙斯页面完成登录后再重试",
      };
    }
    if (resMat.ok && Array.isArray(resMat.records)) {
      records = resMat.records;
    }
  }

  if (records.length === 0) {
    return {
      ok: false,
      notFound: true,
      error: `在宙斯后台未查到「${cleanId}」对应的视频素材（请确认该设计 ID / 素材 ID 在当前账号权限范围内）。`,
    };
  }

  // Pick exact matching record first, otherwise first record with valid video
  const exactRec = records.find(
    (r) =>
      String(r && r.id) === cleanId ||
      String(r && r.oldId) === cleanId ||
      (Array.isArray(r && r.materials) && r.materials.some((m) => String(m && m.id) === cleanId))
  );
  const ordered = exactRec ? [exactRec, ...records.filter((r) => r !== exactRec)] : records;

  let chosen = null;
  for (const rec of ordered) {
    const picked = pickZeusVideoFromRecord(rec, cleanId);
    if (picked && isStrictZeusCdnUrl(picked.videoUrl)) {
      chosen = picked;
      break;
    }
  }

  if (!chosen) {
    return {
      ok: false,
      notFound: true,
      error: `宙斯记录「${cleanId}」未包含可下载的视频直链（可能为纯图设计单或尚未生成视频文件）。`,
    };
  }

  sendProgress(senderTabId, requestId, `已在宙斯查到原片「${(chosen.title || cleanId).slice(0, 28)}」，正在下载无水印 MP4…`);
  let blob;
  try {
    const dl = await fetchBlobSafely(chosen.videoUrl, zTab.tabId);
    blob = dl.blob;
  } catch (err) {
    if (err && err.isSizeLimit) {
      return { ok: false, error: err.message };
    }
    return { ok: false, error: `下载宙斯视频流失败：${String(err.message || err)}` };
  }

  const designId = chosen.designId || cleanId;
  const materialId = chosen.materialId || "";
  const safeTitle = (chosen.title || designId).replace(/[\\/:*?"<>|]/g, "_").slice(0, 72);
  const filename = guessFilenameFromUrl(chosen.videoUrl, `${designId}_${safeTitle}.mp4`);
  const zeusSourceUrl = `https://zeus.example.com/#/bullet/material/tab/listNew?id=${encodeURIComponent(designId)}`;

  sendProgress(
    senderTabId,
    requestId,
    `已拉取宙斯原片（${(blob.size / (1024 * 1024)).toFixed(1)} MB），正在进入工作台抽帧与 AI 诊断队列…`
  );

  const useAsync = Boolean(senderTabId);
  const mergedFormFields = {
    ...(formFields || {}),
    query: (formFields && formFields.query) || (chosen.title ? `${designId}-${chosen.title}` : designId),
    asset_source: "zeus",
    source_platform: "zeus",
    zeus_design_id: designId,
    zeus_material_id: materialId,
    zeus_game_names: Array.isArray(chosen.gameNames) && chosen.gameNames.length ? JSON.stringify(chosen.gameNames) : "",
    title: chosen.title || "",
  };

  const result = await uploadToLocalAnalyzer({
    blob,
    filename,
    sourceUrl: zeusSourceUrl,
    extraMeta: { via: "chrome_extension_zeus_api" },
    formFields: mergedFormFields,
    asyncMode: useAsync,
  });
  return useAsync
    ? { ok: true, job: result, resolvedPlatform: "zeus" }
    : { ok: true, record: result, resolvedPlatform: "zeus" };
}

// ============================================================
// Background Tab Capture & MKT Search Flows
// ============================================================
async function fetchViaBackgroundTab(targetUrl, senderTabId, requestId) {
  if (!isSafeExternalDownloadUrl(targetUrl)) {
    return { ok: false, error: "安全拦截：禁止打开非公网或非法协议页面。" };
  }
  const targetIsMkt = isStrictMktUrl(targetUrl);
  sendProgress(senderTabId, requestId, "正在用你当前已登录的 Chrome 后台打开视频页并捕获视频流…");
  const tab = await chrome.tabs.create({ url: targetUrl, active: false });
  const tabId = tab.id;
  tabMediaMap.delete(tabId);
  tabUrlMap.set(tabId, normalizePageUrlKey(targetUrl));

  try {
    let dom = {};
    let chosenUrl = null;

    for (let i = 0; i < 18; i++) {
      await new Promise((r) => setTimeout(r, 500));
      if (targetIsMkt) {
        const curTab = await chrome.tabs.get(tabId).catch(() => null);
        const curUrl = String((curTab && curTab.url) || "");
        if (curUrl && /^https?:/i.test(curUrl) && (!isStrictMktUrl(curUrl) || /\/welcome|\/sso|\/login/i.test(curUrl))) {
          markPlatformAuthFailed("mkt");
          await chrome.tabs.remove(tabId).catch(() => {});
          await openOrFocusMktLoginTab();
          return {
            ok: false,
            authRequired: true,
            authPlatform: "mkt",
            error: "检测到你当前 Chrome 里 MKT 还没登录，已为你聚焦 MKT 登录页——点完「企业 SSO 一键登录」后再回来点「重试」即可！",
          };
        }
      }
      dom = await inspectTabDom(tabId);

      if (dom.isMktLogin) {
        markPlatformAuthFailed("mkt");
        await chrome.tabs.remove(tabId).catch(() => {});
        await openOrFocusMktLoginTab();
        return {
          ok: false,
          authRequired: true,
          authPlatform: "mkt",
          error: "检测到你当前 Chrome 里 MKT 还没登录，已为你聚焦 MKT 登录页——点完「企业 SSO 一键登录」后再回来点「重试」即可！",
        };
      }

      if (dom.hasCaptcha) {
        await chrome.tabs.update(tabId, { active: true });
        return {
          ok: false,
          keepTabOpen: true,
          error: "抖音在当前页面触发了安全验证（本工具不绕过验证），已为你把该页面切到前台，验证完后直接点右上角插件图标即可一键分析！",
        };
      }

      const sniffed = tabMediaMap.get(tabId) || [];
      if (sniffed.length > 0) {
        const sorted = [...sniffed].sort((a, b) => (b.contentLength || 0) - (a.contentLength || 0));
        chosenUrl = sorted[0].url;
        break;
      }
      if (dom.srcs && dom.srcs.length > 0) {
        chosenUrl = dom.srcs[0];
        break;
      }
    }

    if (!chosenUrl) {
      return {
        ok: false,
        error: "在该页面未捕获到直接可拉取的视频流。你可以直接在该视频页播放 1 秒后，点浏览器右上角「剑」图标一键抓取！",
      };
    }

    sendProgress(senderTabId, requestId, "已捕获视频流，正在下载视频原片并送往工作台抽帧分析…");
    const { blob, finalUrl } = await fetchBlobSafely(chosenUrl, tabId);
    return {
      ok: true,
      blob,
      finalUrl,
      dom,
    };
  } finally {
    try {
      const stillTab = await chrome.tabs.get(tabId).catch(() => null);
      if (stillTab && !stillTab.active) {
        await chrome.tabs.remove(tabId).catch(() => {});
      }
    } catch {
      // ignore
    }
  }
}

function decodeHtmlEntities(str) {
  return (str || "")
    .replace(/&amp;/g, "&")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">");
}

function buildMktSearchUrls(rawInput) {
  const q = (rawInput || "").trim();
  const base = "https://mkt.example.com/file/video_list";
  const makeUrl = ({ name = "", id = "", video_id = "" }) =>
    `${base}?name=${encodeURIComponent(name)}&id=${encodeURIComponent(id)}&video_id=${encodeURIComponent(video_id)}&size=&duration=&strdate=&enddate=&page_count=25&is_like=`;

  if (isStrictMktVideoListUrl(q)) {
    const idMatch = q.match(/[?&]id=(\d+)/);
    const vidMatch = q.match(/[?&]video_id=(\d+)/);
    return {
      urls: [q.replace(/^http:\/\//i, "https://")],
      preferredVideoId: vidMatch ? vidMatch[1] : "",
      designId: idMatch ? idMatch[1] : "",
      displayHint: q,
    };
  }

  const pair = q.match(/^(\d{5,8})-(\d{5,8})-(.+)$/);
  if (pair) {
    const [, vid, did] = pair;
    return {
      urls: [makeUrl({ id: did }), makeUrl({ video_id: vid })],
      preferredVideoId: vid,
      designId: did,
      displayHint: q,
    };
  }

  const digits = q.match(/^(\d{5,8})$/);
  if (digits) {
    const num = digits[1];
    return {
      urls: [makeUrl({ id: num }), makeUrl({ video_id: num })],
      preferredVideoId: num,
      designId: num,
      displayHint: num,
    };
  }

  return {
    urls: [makeUrl({ name: q })],
    preferredVideoId: "",
    designId: "",
    displayHint: q,
  };
}

function extractMktLinksFromListHtml(html, baseUrl, preferredVideoId = "") {
  const cleanHtml = decodeHtmlEntities(html || "");
  const found = [];
  const seen = new Set();

  const addCandidate = (rawUrl, priority, label = "") => {
    if (!rawUrl) return;
    let abs = rawUrl.trim();
    if (!abs || abs.startsWith("javascript:") || abs.startsWith("#")) return;
    try {
      abs = new URL(abs, baseUrl).href;
    } catch {
      return;
    }
    if (!isSafeExternalDownloadUrl(abs)) return;
    if (seen.has(abs)) return;
    seen.add(abs);
    found.push({ url: abs, priority, label });
  };

  const vshowRe = /(?:https?:\/\/market\.shouyou\.xy\.com)?\/material\/vshow\/[^"'<>\\\s)]+?\.mp4(?:\?[^"'<>\\\s)]*)?/gi;
  let m;
  while ((m = vshowRe.exec(cleanHtml)) !== null) {
    addCandidate(m[0], 100, "vshow_mp4");
  }

  const mp4Re = /(?:https?:\/\/[^"'<>\\\s)]+|\/[^"'<>\\\s)]+)\.mp4(?:\?[^"'<>\\\s)]*)?/gi;
  while ((m = mp4Re.exec(cleanHtml)) !== null) {
    addCandidate(m[0], 85, "mp4");
  }

  const dlAnchorRe = /<a[^>]+href=["']([^"']+)["'][^>]*>[^<]*(?:下载|1920x|1280x|720x|1080x)[^<]*<\/a>/gi;
  while ((m = dlAnchorRe.exec(cleanHtml)) !== null) {
    const href = m[1];
    if (!/export|excel|csv|delete|del|remove|logout/i.test(href)) {
      addCandidate(href, 70, "download_or_preview_link");
    }
  }

  const fileDlRe = /(?:https?:\/\/market\.shouyou\.xy\.com)?\/(?:file\/download|material\/vshow)[^"'<>\\\s)]+/gi;
  while ((m = fileDlRe.exec(cleanHtml)) !== null) {
    addCandidate(m[0], 65, "mkt_download_route");
  }

  let extractedTitle = "";
  const titleMatch = cleanHtml.match(/(示例仙侠RPG[^<\n\r]{4,90})/);
  if (titleMatch) {
    extractedTitle = titleMatch[1].replace(/\s*\[复制\].*$/, "").trim();
  }

  found.sort((a, b) => {
    const aVid = preferredVideoId && a.url.includes(preferredVideoId) ? 50 : 0;
    const bVid = preferredVideoId && b.url.includes(preferredVideoId) ? 50 : 0;
    const aClean = /-water\d*-/i.test(a.url) ? 0 : 8;
    const bClean = /-water\d*-/i.test(b.url) ? 0 : 8;
    return b.priority + bVid + bClean - (a.priority + aVid + aClean);
  });

  return { candidates: found, extractedTitle };
}

async function inspectMktListPageInHiddenTab(listUrl, preferredVideoId = "", { isBatch = false } = {}) {
  const runInspection = async () => {
    await hydrateAuthCircuitState();
    if (isBatch && _platformAuthFailedAt.mkt > 0 && Date.now() - _platformAuthFailedAt.mkt < BATCH_AUTH_FAIL_FAST_MS) {
      return { loginRequired: true, candidates: [], extractedTitle: "" };
    }
    const tab = await chrome.tabs.create({ url: listUrl, active: false });
    const tabId = tab.id;
    try {
      for (let i = 0; i < 10; i++) {
        await new Promise((r) => setTimeout(r, 450));
        const curTab = await chrome.tabs.get(tabId).catch(() => null);
        if (!curTab) {
          return { loginRequired: false, candidates: [], extractedTitle: "" };
        }
        const curUrl = String(curTab.url || "");
        if (curUrl && /^https?:/i.test(curUrl)) {
          if (!isStrictMktUrl(curUrl) || /\/welcome|\/sso|\/login/i.test(curUrl)) {
            return { loginRequired: true, candidates: [], extractedTitle: "" };
          }
        }
        let res = null;
        try {
          res = await chrome.scripting.executeScript({
            target: { tabId },
            func: () => {
              const h = (location.hostname || "").toLowerCase();
              const isOffDomain = Boolean(h && h !== "mkt.example.com" && !h.endsWith(".mkt.example.com"));
              const bodyTxt = (document.body && document.body.innerText ? document.body.innerText : "").slice(0, 3000);
              const isLogin =
                isOffDomain ||
                /welcome|sso|login/i.test(location.pathname) ||
                /密码登录|一键登录|扫码登录|统一身份认证|单点登录|OA登录/i.test(bodyTxt);
              const html = document.documentElement ? document.documentElement.outerHTML : "";
              const attrs = [];
              document.querySelectorAll("a, button, [data-clipboard-text], [data-url], [onclick]").forEach((el) => {
                ["href", "data-clipboard-text", "data-url", "onclick"].forEach((k) => {
                  const v = el.getAttribute && el.getAttribute(k);
                  if (v && /vshow|\.mp4|download/i.test(v)) attrs.push(v);
                });
              });
              return { isLogin, html, attrsText: attrs.join("\n") };
            },
          });
        } catch {
          // executeScript can fail while redirecting to an external SSO page; loop will catch via curTab.url
          continue;
        }
        const data = res && res[0] && res[0].result;
        if (!data) continue;
        if (data.isLogin) {
          return { loginRequired: true, candidates: [], extractedTitle: "" };
        }
        const parsed = extractMktLinksFromListHtml(`${data.attrsText}\n${data.html}`, listUrl, preferredVideoId);
        if (parsed.candidates.length > 0) {
          return { loginRequired: false, ...parsed };
        }
      }
      return { loginRequired: false, candidates: [], extractedTitle: "" };
    } finally {
      try {
        await chrome.tabs.remove(tabId).catch(() => {});
      } catch {
        // ignore
      }
    }
  };

  // Single-flight serial mutex: prevents MAX_EXT_PARALLEL workers from spawning duplicate hidden MKT tabs
  const prev = _mktHiddenInspectMutex;
  let release;
  _mktHiddenInspectMutex = new Promise((resolve) => {
    release = resolve;
  });
  await prev;
  try {
    return await runInspection();
  } finally {
    release();
  }
}

async function handleMktSearchAndAnalyze({ searchQuery, assetSource, formFields, senderTabId, requestId, resetAuthCircuit = false }) {
  await hydrateAuthCircuitState();
  const rawQ = String(searchQuery || "").trim();
  const explicitSource = sanitizeAssetSource(assetSource || (formFields && formFields.asset_source));
  const effectiveSource = hasZeusPrefix(rawQ) || isStrictZeusUrl(rawQ) ? "zeus" : explicitSource;

  if (resetAuthCircuit || (formFields && String(formFields.reset_auth_circuit || "") === "1")) {
    await resetPlatformAuthCircuit(effectiveSource === "zeus" ? "zeus" : effectiveSource === "mkt" ? "mkt" : "all");
  }

  // Direct Zeus route (never touches MKT!)
  if (effectiveSource === "zeus") {
    return await searchZeusById(rawQ, { formFields, senderTabId, requestId, resetAuthCircuit });
  }

  const mktFastFailed = isBatchAuthFailFastActive("mkt", formFields);
  if (effectiveSource === "mkt" && mktFastFailed) {
    return {
      ok: false,
      authRequired: true,
      authPlatform: "mkt",
      error: "MKT 登录态已失效，已自动暂停本批其余拉片（避免反复弹出登录页）；请先完成 OA 登录后点「重试未成功」",
    };
  }

  const plan = buildMktSearchUrls(rawQ);
  sendProgress(senderTabId, requestId, `正在共用 Chrome MKT 登录态搜索「${plan.displayHint.slice(0, 36)}」…`);

  let allCandidates = [];
  let extractedTitle = "";
  let mktAuthRequired = mktFastFailed;
  let mktAuthReason = mktFastFailed
    ? "MKT 登录态已失效，已自动暂停本批其余拉片（避免反复弹出登录页）；请先完成 OA 登录后点「重试未成功」"
    : "";

  for (let i = 0; !mktAuthRequired && i < plan.urls.length; i++) {
    const listUrl = plan.urls[i];
    try {
      const resp = await fetch(listUrl, { credentials: "include", redirect: "follow" });
      const finalUrl = resp.url || listUrl;
      if (
        !isStrictMktUrl(finalUrl) ||
        finalUrl.includes("/welcome") ||
        finalUrl.includes("/sso") ||
        /\/login\b/i.test(finalUrl) ||
        resp.status === 401 ||
        resp.status === 403
      ) {
        mktAuthRequired = true;
        mktAuthReason = "你当前 Chrome 里 MKT 登录态已过期，已为你打开 MKT 登录页——点一下「企业 SSO 一键登录」后再回来点「分析」即可！";
        break;
      }
      const html = await readResponseTextWithLimit(resp, MAX_HTML_BYTES);
      if (isMktLoginHtml(html)) {
        mktAuthRequired = true;
        mktAuthReason = "你当前 Chrome 还没登录 MKT，已为你打开登录页，点完 OA 登录再回来点「分析」即可！";
        break;
      }
      const parsed = extractMktLinksFromListHtml(html, finalUrl, plan.preferredVideoId);
      if (parsed.extractedTitle && !extractedTitle) extractedTitle = parsed.extractedTitle;
      if (parsed.candidates.length > 0) {
        allCandidates = parsed.candidates;
        break;
      }
    } catch {
      // fall through to next URL or hidden tab inspection
    }
  }

  if (allCandidates.length === 0 && !mktAuthRequired && plan.urls.length > 0) {
    sendProgress(senderTabId, requestId, "静态列表未直接返回链接，正在后台打开 MKT 搜索页读取视频地址…");
    const domRes = await inspectMktListPageInHiddenTab(plan.urls[0], plan.preferredVideoId, {
      isBatch: Boolean(formFields && formFields.batch_id),
    });
    if (domRes.loginRequired) {
      mktAuthRequired = true;
      mktAuthReason = "检测到你当前 Chrome 里 MKT 未登录，点完 OA 登录再回来点「分析」即可！";
    } else {
      allCandidates = domRes.candidates || [];
      if (domRes.extractedTitle && !extractedTitle) extractedTitle = domRes.extractedTitle;
    }
  }

  if (allCandidates.length === 0) {
    if (mktAuthRequired && !mktFastFailed) {
      markPlatformAuthFailed("mkt");
    }
    // Auto mode: seamlessly fall back to Zeus when MKT missed OR MKT isn't logged in!
    if (effectiveSource === "auto" && extractZeusIdFromInput(rawQ)) {
      sendProgress(
        senderTabId,
        requestId,
        mktAuthRequired
          ? `MKT 未登录，自动切换宙斯后台检索「${plan.displayHint.slice(0, 28)}」…`
          : `MKT 未查到「${plan.displayHint.slice(0, 28)}」，自动切换宙斯后台检索…`
      );
      const zeusRes = await searchZeusById(rawQ, { formFields, senderTabId, requestId });
      if (zeusRes.ok || zeusRes.authRequired) return zeusRes;
      if (!mktAuthRequired) {
        return {
          ok: false,
          error: `在 MKT 与宙斯后台均未查到「${plan.displayHint.slice(0, 40)}」对应的可下载视频（请确认该设计 ID / 素材 ID 权限或手动切换来源）。`,
        };
      }
    }
    if (mktAuthRequired) {
      if (!mktFastFailed) markPlatformAuthFailed("mkt");
      await openOrFocusMktLoginTab();
      return {
        ok: false,
        authRequired: true,
        authPlatform: "mkt",
        error: mktAuthReason || "你当前 Chrome 还没登录 MKT，已为你打开/聚焦 MKT 登录页，点完 OA 登录再回来点「重试」即可！",
      };
    }
    return {
      ok: false,
      error: `在 MKT 视频列表中未查到「${plan.displayHint.slice(0, 40)}」对应的可下载视频（请确认该设计ID/视频ID在 MKT 有权限查看，或直接在视频页播放后点右上角「剑」图标一键抓片）。`,
    };
  }
  markPlatformAuthOk("mkt");

  sendProgress(senderTabId, requestId, `已在 MKT 搜到 ${allCandidates.length} 条匹配视频流，正在直拉原片并送入分析队列…`);

  const queryLabel =
    plan.designId && extractedTitle && !extractedTitle.includes(plan.designId)
      ? `${plan.preferredVideoId && plan.preferredVideoId !== plan.designId ? plan.preferredVideoId + "-" : ""}${plan.designId}-${extractedTitle}`
      : extractedTitle || rawQ;

  for (const cand of allCandidates.slice(0, 5)) {
    if (!isSafeExternalDownloadUrl(cand.url)) continue;
    try {
      const resp = await fetch(cand.url, { credentials: "include", redirect: "follow" });
      const ctype = (resp.headers.get("content-type") || "").toLowerCase();
      if (resp.ok && !ctype.includes("text/html")) {
        const blob = await readResponseBlobWithLimit(resp, MAX_BYTES);
        if (blob.size > 4096) {
          const filename = guessFilenameFromUrl(
            cand.url,
            `${queryLabel.replace(/[\\/:*?"<>|]/g, "_").slice(0, 72)}.mp4`
          );
          sendProgress(
            senderTabId,
            requestId,
            `已从 MKT 自动搜到并拉取原片（${(blob.size / (1024 * 1024)).toFixed(1)} MB），正在进入拉片分析队列…`
          );
          const useAsync = Boolean(senderTabId);
          const result = await uploadToLocalAnalyzer({
            blob,
            filename,
            sourceUrl: cand.url,
            extraMeta: { via: "chrome_extension_mkt_search" },
            formFields: {
              ...(formFields || {}),
              query: cand.url.includes(".mp4") ? cand.url : queryLabel,
              source_platform: "mkt",
              asset_source: effectiveSource === "mkt" ? "mkt" : "auto",
            },
            asyncMode: useAsync,
          });
          return useAsync
            ? { ok: true, job: result, resolvedPlatform: "mkt" }
            : { ok: true, record: result, resolvedPlatform: "mkt" };
        }
      }
      if (resp.ok && ctype.includes("text/html")) {
        const innerHtml = await readResponseTextWithLimit(resp, MAX_HTML_BYTES);
        const innerUrl = extractVideoUrlFromHtml(innerHtml, resp.url || cand.url);
        if (innerUrl) {
          const { blob } = await fetchBlobSafely(innerUrl);
          const filename = guessFilenameFromUrl(
            innerUrl,
            `${queryLabel.replace(/[\\/:*?"<>|]/g, "_").slice(0, 72)}.mp4`
          );
          const useAsync = Boolean(senderTabId);
          const result = await uploadToLocalAnalyzer({
            blob,
            filename,
            sourceUrl: innerUrl,
            extraMeta: { via: "chrome_extension_mkt_search_html" },
            formFields: {
              ...(formFields || {}),
              query: innerUrl,
              source_platform: "mkt",
              asset_source: effectiveSource === "mkt" ? "mkt" : "auto",
            },
            asyncMode: useAsync,
          });
          return useAsync
            ? { ok: true, job: result, resolvedPlatform: "mkt" }
            : { ok: true, record: result, resolvedPlatform: "mkt" };
        }
      }
    } catch (err) {
      if (err && err.isSizeLimit) {
        return { ok: false, error: err.message };
      }
      // try next candidate
    }
  }

  return await handleFetchAndAnalyze({
    url: allCandidates[0].url,
    assetSource: "mkt",
    formFields: { ...(formFields || {}), query: queryLabel, source_platform: "mkt" },
    senderTabId,
    requestId,
    internalTrusted: true,
  });
}

async function handleFetchAndAnalyze({
  url,
  searchQuery,
  assetSource,
  formFields,
  senderTabId,
  requestId,
  internalTrusted = false,
  resetAuthCircuit = false,
}) {
  await hydrateAuthCircuitState();
  const cleanUrl = String(url || "").trim();
  const explicitSource = sanitizeAssetSource(assetSource || (formFields && formFields.asset_source));

  if (resetAuthCircuit || (formFields && String(formFields.reset_auth_circuit || "") === "1")) {
    const resetPlat =
      hasZeusPrefix(cleanUrl) || isStrictZeusUrl(cleanUrl) || explicitSource === "zeus"
        ? "zeus"
        : isStrictMktUrl(cleanUrl) || explicitSource === "mkt"
        ? "mkt"
        : "all";
    await resetPlatformAuthCircuit(resetPlat);
  }

  // Route zeus:ID prefix or https://zeus.example.com/... URL directly to Zeus API flow!
  if (hasZeusPrefix(cleanUrl) || isStrictZeusUrl(cleanUrl)) {
    return await searchZeusById(cleanUrl, { formFields, senderTabId, requestId, resetAuthCircuit });
  }

  // If caller passed a non-URL ID/query (e.g. via XJ_BATCH_FETCH_ITEM or assetSource=zeus) -> route to search flow
  if (!/^https?:\/\//i.test(cleanUrl)) {
    const q = cleanUrl || String(searchQuery || "").trim();
    if (q) {
      return await handleMktSearchAndAnalyze({
        searchQuery: q,
        assetSource: explicitSource,
        formFields,
        senderTabId,
        requestId,
        resetAuthCircuit,
      });
    }
  }

  if (!isSafeExternalDownloadUrl(cleanUrl)) {
    return { ok: false, error: "安全拦截：仅允许抓取公网 HTTP/HTTPS 视频链接。" };
  }

  if (isStrictMktVideoListUrl(cleanUrl)) {
    return await handleMktSearchAndAnalyze({
      searchQuery: cleanUrl,
      assetSource: "mkt",
      formFields,
      senderTabId,
      requestId,
      resetAuthCircuit,
    });
  }

  const isMkt = isStrictMktUrl(cleanUrl);
  const isDouyin = isStrictDouyinUrl(cleanUrl);
  const isBatch = Boolean(formFields && formFields.batch_id);

  // Page-originated bridge requests may ONLY fetch strictly validated MKT, Zeus, or Douyin URLs
  if (senderTabId && !internalTrusted && !isMkt && !isDouyin) {
    return {
      ok: false,
      error: "安全拦截：网页端调用扩展仅允许抓取 MKT（*.mkt.example.com）、宙斯（zeus.example.com）或抖音（*.douyin.com）链接。",
    };
  }

  if (isMkt) {
    if (isBatchAuthFailFastActive("mkt", formFields)) {
      return {
        ok: false,
        authRequired: true,
        authPlatform: "mkt",
        error: "MKT 登录态已失效，已自动暂停本批其余拉片（避免反复弹出登录页）；请先完成 OA 登录后点「重试未成功」",
      };
    }
    const mktFetchUrl = cleanUrl.replace(/^http:\/\//i, "https://");
    sendProgress(senderTabId, requestId, "正在共用你当前 Chrome 的 MKT 登录态直拉视频原片…");
    let mktAuthenticatedOk = false;
    try {
      const resp = await fetch(mktFetchUrl, { credentials: "include", redirect: "follow" });
      const ctype = (resp.headers.get("content-type") || "").toLowerCase();
      const finalUrl = resp.url || mktFetchUrl;

      if (
        !isStrictMktUrl(finalUrl) ||
        finalUrl.includes("/welcome") ||
        finalUrl.includes("/sso") ||
        /\/login\b/i.test(finalUrl) ||
        resp.status === 401 ||
        resp.status === 403
      ) {
        markPlatformAuthFailed("mkt");
        await openOrFocusMktLoginTab();
        return {
          ok: false,
          authRequired: true,
          authPlatform: "mkt",
          error: "你当前 Chrome 里 MKT 登录态已过期，已为你打开/聚焦公司 MKT 登录页——点一下「企业 SSO 一键登录」后再回来点「重试」即可！",
        };
      }

      if (resp.ok && !ctype.includes("text/html")) {
        mktAuthenticatedOk = true;
        markPlatformAuthOk("mkt");
        const blob = await readResponseBlobWithLimit(resp, MAX_BYTES);
        if (blob.size > 4096) {
          sendProgress(
            senderTabId,
            requestId,
            `已拉取 MKT 原片（${(blob.size / (1024 * 1024)).toFixed(1)} MB），正在进入抽帧与 AI 诊断队列…`
          );
          const filename = guessFilenameFromUrl(cleanUrl, "mkt_video.mp4");
          const useAsync = Boolean(senderTabId);
          const result = await uploadToLocalAnalyzer({
            blob,
            filename,
            sourceUrl: cleanUrl,
            extraMeta: { via: "chrome_extension_mkt_direct" },
            formFields: { ...(formFields || {}), source_platform: "mkt" },
            asyncMode: useAsync,
          });
          return useAsync
            ? { ok: true, job: result, resolvedPlatform: "mkt" }
            : { ok: true, record: result, resolvedPlatform: "mkt" };
        }
      }

      if (resp.ok && ctype.includes("text/html")) {
        const html = await readResponseTextWithLimit(resp, MAX_HTML_BYTES);
        if (isMktLoginHtml(html)) {
          markPlatformAuthFailed("mkt");
          await openOrFocusMktLoginTab();
          return {
            ok: false,
            authRequired: true,
            authPlatform: "mkt",
            error: "你当前 Chrome 还没登录 MKT，已为你打开/聚焦登录页，点完 OA 登录即可直接拉片！",
          };
        }
        mktAuthenticatedOk = true;
        markPlatformAuthOk("mkt");
        const innerUrl = extractVideoUrlFromHtml(html, finalUrl);
        if (innerUrl) {
          sendProgress(senderTabId, requestId, "已从 MKT 预览页提取真实视频地址，正在下载原片并抽帧分析…");
          const { blob } = await fetchBlobSafely(innerUrl);
          const filename = guessFilenameFromUrl(cleanUrl, "mkt_video.mp4");
          const useAsync = Boolean(senderTabId);
          const result = await uploadToLocalAnalyzer({
            blob,
            filename,
            sourceUrl: cleanUrl,
            extraMeta: { via: "chrome_extension_mkt_html" },
            formFields: { ...(formFields || {}), source_platform: "mkt" },
            asyncMode: useAsync,
          });
          return useAsync
            ? { ok: true, job: result, resolvedPlatform: "mkt" }
            : { ok: true, record: result, resolvedPlatform: "mkt" };
        }
      }
    } catch (err) {
      if (err && err.isSizeLimit) {
        return { ok: false, error: err.message };
      }
      // During batch fetches, a cross-origin SSO redirect throws TypeError on fetch:
      // fail fast with authRequired instead of spawning per-item background tabs!
      if (isBatch) {
        markPlatformAuthFailed("mkt");
        await openOrFocusMktLoginTab();
        return {
          ok: false,
          authRequired: true,
          authPlatform: "mkt",
          error: "MKT 拉片请求被登录态或跨站跳转中断，已为你打开/聚焦 MKT 登录页——点完 OA 登录后点「重试未成功」即可！",
        };
      }
      // Fall through to background tab capture for single-video manual requests
    }

    // Never fall through to background tab capture during batch fetches when MKT did not authenticate cleanly
    if (isBatch && !mktAuthenticatedOk) {
      markPlatformAuthFailed("mkt");
      await openOrFocusMktLoginTab();
      return {
        ok: false,
        authRequired: true,
        authPlatform: "mkt",
        error: "检测到 MKT 登录态未就绪，已自动暂停批量后台抓页；请完成 OA 登录后点「重试未成功」",
      };
    }
  }

  const tabRes = await fetchViaBackgroundTab(cleanUrl, senderTabId, requestId);
  if (!tabRes.ok) {
    return {
      ok: false,
      error: tabRes.error,
      ...(tabRes.authRequired ? { authRequired: true } : {}),
      ...(tabRes.authPlatform ? { authPlatform: tabRes.authPlatform } : {}),
    };
  }

  const filename = guessFilenameFromUrl(cleanUrl, isDouyin ? "douyin_video.mp4" : "video.mp4");
  sendProgress(
    senderTabId,
    requestId,
    `已拿到原片（${(tabRes.blob.size / (1024 * 1024)).toFixed(1)} MB），正在进入抽帧与 AI 诊断队列…`
  );
  const useAsync = Boolean(senderTabId);
  const resolvedPlat = isMkt ? "mkt" : isDouyin ? "douyin" : (formFields && formFields.source_platform) || "";
  const result = await uploadToLocalAnalyzer({
    blob: tabRes.blob,
    filename,
    sourceUrl: cleanUrl,
    extraMeta: {
      via: isDouyin ? "chrome_extension_douyin" : "chrome_extension_tab",
      title: tabRes.dom && tabRes.dom.title,
      hashtags: tabRes.dom && tabRes.dom.hashtags,
    },
    formFields: { ...(formFields || {}), source_platform: isDouyin ? "douyin" : (formFields && formFields.source_platform) || "" },
    asyncMode: useAsync,
  });
  return useAsync
    ? { ok: true, job: result, resolvedPlatform: resolvedPlat }
    : { ok: true, record: result, resolvedPlatform: resolvedPlat };
}

async function handleAnalyzeActiveTab(tabId) {
  const tab = await chrome.tabs.get(tabId);
  const pageUrl = tab.url || "";
  if (!pageUrl.startsWith("http://") && !pageUrl.startsWith("https://")) {
    return { ok: false, error: "当前标签页不是网页，请切到 MKT、宙斯或抖音视频页面再点击。" };
  }
  if (isSafeWorkbenchOrigin(new URL(pageUrl).origin)) {
    return { ok: false, error: "当前标签页是工作台本身，请切换到 MKT、宙斯或抖音视频页面后再点击抓取。" };
  }

  await loadBoundOriginFromStorage();
  const isZeusTab = isStrictZeusUrl(pageUrl);
  const dom = await inspectTabDom(tabId);
  const sniffed = tabMediaMap.get(tabId) || [];
  let chosenUrl = null;

  if (sniffed.length > 0) {
    const sorted = [...sniffed].sort((a, b) => {
      const aZeus = isZeusTab && isLikelyZeusVideoUrl(a.url) ? 1 : 0;
      const bZeus = isZeusTab && isLikelyZeusVideoUrl(b.url) ? 1 : 0;
      if (bZeus !== aZeus) return bZeus - aZeus;
      return (b.contentLength || 0) - (a.contentLength || 0);
    });
    chosenUrl = sorted[0].url;
  } else if (dom.srcs && dom.srcs.length > 0) {
    chosenUrl = dom.srcs[0];
  } else if (isStrictMktUrl(pageUrl) && /\/material\/vshow/i.test(new URL(pageUrl).pathname)) {
    chosenUrl = pageUrl;
  }

  if (!chosenUrl) {
    if (isZeusTab) {
      const zeusId = extractZeusIdFromInput(pageUrl);
      if (zeusId) {
        const res = await searchZeusById(zeusId, {
          formFields: { query: pageUrl, _verifiedServerOrigin: LOCAL_SERVER },
          senderTabId: null,
          requestId: null,
        });
        if (!res.ok) return res;
        const rec = res.record;
        if (rec && rec.id) {
          const reportUrl = `${LOCAL_SERVER}/#history=${encodeURIComponent(rec.id)}`;
          const existingTabs = await chrome.tabs.query({
            url: [`${LOCAL_SERVER}/*`, "http://localhost:8765/*", "http://127.0.0.1:8765/*"],
          });
          if (existingTabs.length > 0) {
            await chrome.tabs.update(existingTabs[0].id, { url: reportUrl, active: true });
          } else {
            await chrome.tabs.create({ url: reportUrl, active: true });
          }
          return { ok: true, recordId: rec.id, title: rec.title };
        }
        return res;
      }
      return { ok: false, error: "请在宙斯页面点开视频预览播放 1 秒后再点一键抓取，或在工作台直接输入宙斯设计 ID 拉片。" };
    }
    return await handleFetchAndAnalyze({
      url: pageUrl,
      formFields: { query: pageUrl, _verifiedServerOrigin: LOCAL_SERVER },
      senderTabId: null,
      requestId: null,
      internalTrusted: true,
    });
  }

  const { blob } = await fetchBlobSafely(chosenUrl, isZeusTab ? null : tabId);
  const zeusIdFromUrl = isZeusTab ? extractZeusIdFromInput(pageUrl) : "";
  const filename = guessFilenameFromUrl(chosenUrl, guessFilenameFromUrl(pageUrl, "captured_video.mp4"));
  const uploadFormFields = {
    query: pageUrl,
    _verifiedServerOrigin: LOCAL_SERVER,
    ...(isZeusTab
      ? {
          asset_source: "zeus",
          source_platform: "zeus",
          zeus_design_id: zeusIdFromUrl,
          title: dom.title || tab.title || "",
        }
      : {}),
  };

  const record = await uploadToLocalAnalyzer({
    blob,
    filename,
    sourceUrl: pageUrl,
    extraMeta: {
      via: isZeusTab ? "chrome_extension_zeus_active_tab" : "chrome_extension_active_tab",
      title: dom.title || tab.title,
      hashtags: dom.hashtags || [],
    },
    formFields: uploadFormFields,
    asyncMode: false,
  });

  const reportUrl = `${LOCAL_SERVER}/#history=${encodeURIComponent(record.id)}`;
  const existingTabs = await chrome.tabs.query({
    url: [`${LOCAL_SERVER}/*`, "http://localhost:8765/*", "http://127.0.0.1:8765/*"],
  });
  if (existingTabs.length > 0) {
    await chrome.tabs.update(existingTabs[0].id, { url: reportUrl, active: true });
  } else {
    await chrome.tabs.create({ url: reportUrl, active: true });
  }

  return { ok: true, recordId: record.id, title: record.title };
}

async function openOrFocusChromeExtensionsPage() {
  try {
    const tabs = await chrome.tabs.query({ url: ["chrome://extensions/*"] });
    if (tabs.length > 0 && tabs[0].id) {
      await chrome.tabs.update(tabs[0].id, { active: true });
      if (tabs[0].windowId != null) {
        chrome.windows?.update?.(tabs[0].windowId, { focused: true }).catch?.(() => {});
      }
      return { ok: true, reused: true };
    }
    await chrome.tabs.create({ url: "chrome://extensions", active: true });
    return { ok: true, reused: false };
  } catch (err) {
    return { ok: false, error: String((err && err.message) || err) };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;

  if (msg.type === "OPEN_EXTENSIONS_PAGE") {
    if (sender && sender.tab) {
      authorizeWorkbenchSender(sender)
        .then(async (auth) => {
          if (!auth.ok) return { ok: false, error: auth.error };
          return await openOrFocusChromeExtensionsPage();
        })
        .then((res) => sendResponse(res))
        .catch((err) => sendResponse({ ok: false, error: String((err && err.message) || err) }));
    } else {
      openOrFocusChromeExtensionsPage()
        .then((res) => sendResponse(res))
        .catch((err) => sendResponse({ ok: false, error: String((err && err.message) || err) }));
    }
    return true;
  }

  if (msg.type === "SYNC_EXT_TOKEN") {
    authorizeWorkbenchSender(sender)
      .then(async (auth) => {
        if (!auth.ok) return { ok: false };
        await saveExtTokenForOrigin(auth.serverOrigin, msg.token);
        return { ok: true };
      })
      .then((res) => sendResponse(res))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }

  if (msg.type === "CLEAR_EXT_TOKEN") {
    const tabUrl = sender && sender.tab && sender.tab.url ? String(sender.tab.url) : "";
    let orig = "";
    try {
      orig = new URL(tabUrl).origin;
    } catch {
      orig = "";
    }
    clearExtTokenForOrigin(orig)
      .then(() => sendResponse({ ok: true }))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }

  if (msg.type === "RESET_AUTH_CIRCUIT") {
    authorizeWorkbenchSender(sender)
      .then(async (auth) => {
        if (!auth.ok) return { ok: false };
        await resetPlatformAuthCircuit(msg.platform || "all");
        return { ok: true };
      })
      .then((res) => sendResponse(res))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }

  if (msg.type === "FETCH_AND_ANALYZE") {
    authorizeWorkbenchSender(sender)
      .then((auth) => {
        if (!auth.ok) return { ok: false, error: auth.error };
        const cleanSource = sanitizeAssetSource(msg.assetSource || (msg.formFields && msg.formFields.asset_source));
        return handleFetchAndAnalyze({
          url: msg.url,
          searchQuery: msg.searchQuery,
          assetSource: cleanSource,
          resetAuthCircuit: Boolean(msg.resetAuthCircuit),
          formFields: { ...(msg.formFields || {}), asset_source: cleanSource, _verifiedServerOrigin: auth.serverOrigin },
          senderTabId: sender.tab ? sender.tab.id : null,
          requestId: msg.requestId,
        });
      })
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err.message || err) }));
    return true;
  }

  if (msg.type === "MKT_SEARCH_AND_ANALYZE") {
    authorizeWorkbenchSender(sender)
      .then((auth) => {
        if (!auth.ok) return { ok: false, error: auth.error };
        const cleanSource = sanitizeAssetSource(msg.assetSource || (msg.formFields && msg.formFields.asset_source));
        return handleMktSearchAndAnalyze({
          searchQuery: msg.searchQuery,
          assetSource: cleanSource,
          resetAuthCircuit: Boolean(msg.resetAuthCircuit),
          formFields: { ...(msg.formFields || {}), asset_source: cleanSource, _verifiedServerOrigin: auth.serverOrigin },
          senderTabId: sender.tab ? sender.tab.id : null,
          requestId: msg.requestId,
        });
      })
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err.message || err) }));
    return true;
  }

  // Popup-only actions (strictly reject calls from content-script web tabs!)
  if (msg.type === "ANALYZE_ACTIVE_TAB") {
    if (sender && sender.tab) {
      sendResponse({ ok: false, error: "安全拦截：该操作仅允许在插件弹窗中触发。" });
      return false;
    }
    handleAnalyzeActiveTab(msg.tabId)
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err.message || err) }));
    return true;
  }

  if (msg.type === "BIND_WORKBENCH_ORIGIN") {
    if (sender && sender.tab) {
      sendResponse({ ok: false, error: "安全拦截：仅允许通过插件弹窗手动绑定工作台。" });
      return false;
    }
    const candidate = String(msg.origin || "").trim();
    verifyWorkbenchOrigin(candidate)
      .then(async (ok) => {
        if (!ok) {
          return { ok: false, error: `校验失败：${candidate} 不是有效的创意买量拉片工作台（/api/meta 未通过）。` };
        }
        await saveBoundOriginToStorage(candidate);
        return { ok: true, boundOrigin: candidate };
      })
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err.message || err) }));
    return true;
  }

  if (msg.type === "RESET_WORKBENCH_ORIGIN") {
    if (sender && sender.tab) {
      sendResponse({ ok: false, error: "安全拦截：仅允许通过插件弹窗重置工作台。" });
      return false;
    }
    resetBoundOriginInStorage()
      .then(() => sendResponse({ ok: true, boundOrigin: DEFAULT_WORKBENCH_ORIGIN }))
      .catch((err) => sendResponse({ ok: false, error: String(err.message || err) }));
    return true;
  }

  if (msg.type === "GET_TAB_STATUS") {
    if (sender && sender.tab) {
      sendResponse({ ok: false, error: "Forbidden" });
      return false;
    }
    loadBoundOriginFromStorage().then(async (bound) => {
      const sniffed = tabMediaMap.get(msg.tabId) || [];
      let tabOrigin = "";
      let canBindCurrentTab = false;
      try {
        const tab = await chrome.tabs.get(msg.tabId);
        if (tab && tab.url && tab.url.startsWith("http://")) {
          tabOrigin = new URL(tab.url).origin;
          canBindCurrentTab = isSafeWorkbenchOrigin(tabOrigin);
        }
      } catch {
        // ignore
      }
      sendResponse({
        version: EXT_VERSION,
        sniffedCount: sniffed.length,
        latestUrl: sniffed[0] ? sniffed[0].url : null,
        boundOrigin: bound || DEFAULT_WORKBENCH_ORIGIN,
        explicitlyBound: Boolean(bound),
        defaultOrigin: DEFAULT_WORKBENCH_ORIGIN,
        currentTabOrigin: tabOrigin,
        canBindCurrentTab,
      });
    });
    return true;
  }
});
