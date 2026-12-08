// Background Service Worker for 创意买量拉片工作台 · 浏览器伴侣 (v1.2.2)
// Uses your OWN already-logged-in Chrome session (MKT / Douyin) — zero re-login, zero lock conflicts.

const EXT_VERSION = "1.2.2";
const DEFAULT_WORKBENCH_ORIGIN = "http://192.168.1.100:8765";
const MAX_BYTES = 140 * 1024 * 1024; // 140 MB hard video cap
const MAX_HTML_BYTES = 5 * 1024 * 1024; // 5 MB HTML cap

// Strictly allow http + loopback/RFC1918 private IPv4 + explicit workbench port 8765 or 8766
const SAFE_WORKBENCH_ORIGIN_RE =
  /^http:\/\/(?:127\.0\.0\.1|localhost|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}):(?:8765|8766)$/;
const LOOPBACK_WORKBENCH_ORIGIN_RE = /^http:\/\/(?:127\.0\.0\.1|localhost):(?:8765|8766)$/;

let LOCAL_SERVER = DEFAULT_WORKBENCH_ORIGIN;
let BOUND_SERVER_ORIGIN = "";
const verifiedOriginCache = new Map(); // origin -> { ok, ts }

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
    return { ok: false, error: `安全拦截：来源 ${actualOrigin} 不是受信任的本地/局域网工作台端口（仅允许 :8765 / :8766）。` };
  }

  const verified = await verifyWorkbenchOrigin(actualOrigin);
  if (!verified) {
    return { ok: false, error: `安全拦截：${actualOrigin} 未通过工作台 /api/meta 身份校验，已拒绝扩展调用。` };
  }

  const bound = await loadBoundOriginFromStorage();
  if (!bound) {
    // First-time bind when no origin is bound yet and /api/meta verified cleanly
    await saveBoundOriginToStorage(actualOrigin);
    return { ok: true, serverOrigin: actualOrigin };
  }

  if (actualOrigin === bound) {
    return { ok: true, serverOrigin: actualOrigin };
  }

  // Allow local developer loopback (:8765/:8766) without overwriting the persisted LAN server origin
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
      (/\.mp4(\?|$)/i.test(u) && !ctype.includes("text/html"));

    if (isVideoStream) {
      if (clen > 0 && clen < 20000 && !isStrictMktUrl(u)) return;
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
    throw new SizeLimitError("页面 HTML 体积异常过大，已中断读取。");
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
    const resp = await fetch(videoUrl, { credentials: "include", redirect: "follow" });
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
  const fd = new FormData();
  fd.append("file", blob, filename || "video.mp4");
  fd.append("query", (formFields && formFields.query) || sourceUrl || "");
  if (sourceUrl) fd.append("source_url", sourceUrl);
  if (formFields && formFields.content_mode) fd.append("content_mode", formFields.content_mode);
  if (formFields && formFields.batch_id) fd.append("batch_id", formFields.batch_id);
  if (formFields && formFields.batch_item_id) fd.append("batch_item_id", formFields.batch_item_id);

  await loadBoundOriginFromStorage();
  const targetServer =
    formFields && formFields._verifiedServerOrigin && isSafeWorkbenchOrigin(formFields._verifiedServerOrigin)
      ? formFields._verifiedServerOrigin
      : LOCAL_SERVER;
  const endpoint = asyncMode ? `${targetServer}/api/analyze/start` : `${targetServer}/api/analyze`;
  let resp;
  try {
    resp = await fetch(endpoint, {
      method: "POST",
      body: fd,
    });
  } catch {
    throw new Error(`无法连接创意买量拉片工作台 (${targetServer})，请确认公司内网畅通且主机服务正在运行。`);
  }
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.detail || `本地分析接口返回 HTTP ${resp.status}`);
  }
  return data;
}

async function fetchViaBackgroundTab(targetUrl, senderTabId, requestId) {
  if (!isSafeExternalDownloadUrl(targetUrl)) {
    return { ok: false, error: "安全拦截：禁止打开非公网或非法协议页面。" };
  }
  sendProgress(senderTabId, requestId, "正在用你当前已登录的 Chrome 后台打开视频页并捕获视频流…");
  const tab = await chrome.tabs.create({ url: targetUrl, active: false });
  const tabId = tab.id;
  tabMediaMap.delete(tabId);
  tabUrlMap.set(tabId, normalizePageUrlKey(targetUrl));

  try {
    let dom = {};
    let chosenUrl = null;

    // Wait up to 9 seconds for video stream or DOM <video> src
    for (let i = 0; i < 18; i++) {
      await new Promise((r) => setTimeout(r, 500));
      dom = await inspectTabDom(tabId);

      if (dom.isMktLogin) {
        await chrome.tabs.update(tabId, { active: true });
        return {
          ok: false,
          keepTabOpen: true,
          error: "检测到你当前 Chrome 里 MKT 还没登录，已为你把 MKT 登录页切到前台——点一下「企业 SSO 一键登录」后再回来点「开始分析」即可！",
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
        error: "在该页面未捕获到直接可拉取的视频流。你可以直接在该视频页播放 1 秒后，点浏览器右上角「创意买量拉片工作台」图标一键抓取！",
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

  const vshowRe = /(?:https?:\/\/mkt\.example\.com)?\/material\/vshow\/[^"'<>\\\s)]+?\.mp4(?:\?[^"'<>\\\s)]*)?/gi;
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

  const fileDlRe = /(?:https?:\/\/mkt\.example\.com)?\/(?:file\/download|material\/vshow)[^"'<>\\\s)]+/gi;
  while ((m = fileDlRe.exec(cleanHtml)) !== null) {
    addCandidate(m[0], 65, "mkt_download_route");
  }

  let extractedTitle = "";
  const titleMatch = cleanHtml.match(/(仙侠RPG示例[^<\n\r]{4,90})/);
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

async function inspectMktListPageInHiddenTab(listUrl, preferredVideoId = "") {
  const tab = await chrome.tabs.create({ url: listUrl, active: false });
  const tabId = tab.id;
  try {
    for (let i = 0; i < 10; i++) {
      await new Promise((r) => setTimeout(r, 450));
      const res = await chrome.scripting.executeScript({
        target: { tabId },
        func: () => {
          const isLogin =
            /welcome|sso|login/i.test(location.pathname) || /密码登录|一键登录/.test(document.body?.innerText || "");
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
      const data = res && res[0] && res[0].result;
      if (!data) continue;
      if (data.isLogin) {
        await chrome.tabs.update(tabId, { active: true });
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
      const still = await chrome.tabs.get(tabId).catch(() => null);
      if (still && !still.active) await chrome.tabs.remove(tabId).catch(() => {});
    } catch {
      // ignore
    }
  }
}

async function handleMktSearchAndAnalyze({ searchQuery, formFields, senderTabId, requestId }) {
  const plan = buildMktSearchUrls(searchQuery);
  sendProgress(senderTabId, requestId, `正在共用 Chrome MKT 登录态搜索「${plan.displayHint.slice(0, 36)}」…`);

  let allCandidates = [];
  let extractedTitle = "";

  for (let i = 0; i < plan.urls.length; i++) {
    const listUrl = plan.urls[i];
    try {
      const resp = await fetch(listUrl, { credentials: "include", redirect: "follow" });
      const finalUrl = resp.url || listUrl;
      if (finalUrl.includes("/welcome") || finalUrl.includes("/sso")) {
        await chrome.tabs.create({ url: "https://mkt.example.com/welcome", active: true });
        return {
          ok: false,
          error: "你当前 Chrome 里 MKT 登录态已过期，已为你打开 MKT 登录页——点一下「企业 SSO 一键登录」后再回来点「分析」即可！",
        };
      }
      const html = await readResponseTextWithLimit(resp, MAX_HTML_BYTES);
      if (html.includes("Market广告后台") && (html.includes("密码登录") || html.includes("一键登录"))) {
        await chrome.tabs.create({ url: "https://mkt.example.com/welcome", active: true });
        return {
          ok: false,
          error: "你当前 Chrome 还没登录 MKT，已为你打开登录页，点完 企业 SSO 登录再回来点「分析」即可！",
        };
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

  if (allCandidates.length === 0 && plan.urls.length > 0) {
    sendProgress(senderTabId, requestId, "静态列表未直接返回链接，正在后台打开 MKT 搜索页读取视频地址…");
    const domRes = await inspectMktListPageInHiddenTab(plan.urls[0], plan.preferredVideoId);
    if (domRes.loginRequired) {
      return {
        ok: false,
        error: "检测到你当前 Chrome 里 MKT 未登录，已切到前台，点完 企业 SSO 登录再回来点「分析」即可！",
      };
    }
    allCandidates = domRes.candidates || [];
    if (domRes.extractedTitle && !extractedTitle) extractedTitle = domRes.extractedTitle;
  }

  if (allCandidates.length === 0) {
    return {
      ok: false,
      error: `在 MKT 视频列表中未查到「${plan.displayHint.slice(0, 40)}」对应的可下载视频（请确认该设计ID/视频ID在 MKT 有权限查看，或直接在 MKT 页播放后点右上角「剑」图标一键抓片）。`,
    };
  }

  sendProgress(senderTabId, requestId, `已在 MKT 搜到 ${allCandidates.length} 条匹配视频流，正在直拉原片并送入分析队列…`);

  const queryLabel =
    plan.designId && extractedTitle && !extractedTitle.includes(plan.designId)
      ? `${plan.preferredVideoId && plan.preferredVideoId !== plan.designId ? plan.preferredVideoId + "-" : ""}${plan.designId}-${extractedTitle}`
      : extractedTitle || searchQuery;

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
            formFields: { ...(formFields || {}), query: cand.url.includes(".mp4") ? cand.url : queryLabel },
            asyncMode: useAsync,
          });
          return useAsync ? { ok: true, job: result } : { ok: true, record: result };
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
            formFields: { ...(formFields || {}), query: innerUrl },
            asyncMode: useAsync,
          });
          return useAsync ? { ok: true, job: result } : { ok: true, record: result };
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
    formFields: { ...(formFields || {}), query: queryLabel },
    senderTabId,
    requestId,
    internalTrusted: true,
  });
}

async function handleFetchAndAnalyze({ url, formFields, senderTabId, requestId, internalTrusted = false }) {
  const cleanUrl = String(url || "").trim();
  if (!isSafeExternalDownloadUrl(cleanUrl)) {
    return { ok: false, error: "安全拦截：仅允许抓取公网 HTTP/HTTPS 视频链接。" };
  }

  if (isStrictMktVideoListUrl(cleanUrl)) {
    return await handleMktSearchAndAnalyze({ searchQuery: cleanUrl, formFields, senderTabId, requestId });
  }

  const isMkt = isStrictMktUrl(cleanUrl);
  const isDouyin = isStrictDouyinUrl(cleanUrl);

  // Page-originated bridge requests may ONLY fetch strictly validated MKT or Douyin URLs (prevent cross-site exfil!)
  if (senderTabId && !internalTrusted && !isMkt && !isDouyin) {
    return {
      ok: false,
      error: "安全拦截：网页端调用扩展仅允许抓取 MKT（*.mkt.example.com）或抖音（*.douyin.com）链接。",
    };
  }

  if (isMkt) {
    const mktFetchUrl = cleanUrl.replace(/^http:\/\//i, "https://");
    sendProgress(senderTabId, requestId, "正在共用你当前 Chrome 的 MKT 登录态直拉视频原片…");
    try {
      const resp = await fetch(mktFetchUrl, { credentials: "include", redirect: "follow" });
      const ctype = (resp.headers.get("content-type") || "").toLowerCase();
      const finalUrl = resp.url || mktFetchUrl;

      if (finalUrl.includes("/welcome") || finalUrl.includes("/sso")) {
        await chrome.tabs.create({ url: "https://mkt.example.com/welcome", active: true });
        return {
          ok: false,
          error: "你当前 Chrome 里 MKT 登录态已过期，已为你打开企业内部 MKT 登录页——点一下「企业 SSO 一键登录」后再回来点「开始分析」即可！",
        };
      }

      if (resp.ok && !ctype.includes("text/html")) {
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
            formFields,
            asyncMode: useAsync,
          });
          return useAsync ? { ok: true, job: result } : { ok: true, record: result };
        }
      }

      if (resp.ok && ctype.includes("text/html")) {
        const html = await readResponseTextWithLimit(resp, MAX_HTML_BYTES);
        if (html.includes("Market广告后台") && (html.includes("密码登录") || html.includes("一键登录"))) {
          await chrome.tabs.create({ url: "https://mkt.example.com/welcome", active: true });
          return {
            ok: false,
            error: "你当前 Chrome 还没登录 MKT，已为你打开登录页，点完 企业 SSO 登录即可直接拉片！",
          };
        }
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
            formFields,
            asyncMode: useAsync,
          });
          return useAsync ? { ok: true, job: result } : { ok: true, record: result };
        }
      }
    } catch (err) {
      if (err && err.isSizeLimit) {
        return { ok: false, error: err.message };
      }
      // Fall through to background tab capture
    }
  }

  const tabRes = await fetchViaBackgroundTab(cleanUrl, senderTabId, requestId);
  if (!tabRes.ok) {
    return { ok: false, error: tabRes.error };
  }

  const filename = guessFilenameFromUrl(cleanUrl, isDouyin ? "douyin_video.mp4" : "video.mp4");
  sendProgress(
    senderTabId,
    requestId,
    `已拿到原片（${(tabRes.blob.size / (1024 * 1024)).toFixed(1)} MB），正在进入抽帧与 AI 诊断队列…`
  );
  const useAsync = Boolean(senderTabId);
  const result = await uploadToLocalAnalyzer({
    blob: tabRes.blob,
    filename,
    sourceUrl: cleanUrl,
    extraMeta: {
      via: isDouyin ? "chrome_extension_douyin" : "chrome_extension_tab",
      title: tabRes.dom && tabRes.dom.title,
      hashtags: tabRes.dom && tabRes.dom.hashtags,
    },
    formFields,
    asyncMode: useAsync,
  });
  return useAsync ? { ok: true, job: result } : { ok: true, record: result };
}

async function handleAnalyzeActiveTab(tabId) {
  const tab = await chrome.tabs.get(tabId);
  const pageUrl = tab.url || "";
  if (!pageUrl.startsWith("http://") && !pageUrl.startsWith("https://")) {
    return { ok: false, error: "当前标签页不是网页，请切到 MKT 或抖音视频页面再点击。" };
  }
  if (isSafeWorkbenchOrigin(new URL(pageUrl).origin)) {
    return { ok: false, error: "当前标签页是工作台本身，请切换到 MKT 或抖音视频页面后再点击抓取。" };
  }

  await loadBoundOriginFromStorage();
  const dom = await inspectTabDom(tabId);
  const sniffed = tabMediaMap.get(tabId) || [];
  let chosenUrl = null;

  if (sniffed.length > 0) {
    const sorted = [...sniffed].sort((a, b) => (b.contentLength || 0) - (a.contentLength || 0));
    chosenUrl = sorted[0].url;
  } else if (dom.srcs && dom.srcs.length > 0) {
    chosenUrl = dom.srcs[0];
  } else if (isStrictMktUrl(pageUrl) && /\/material\/vshow/i.test(new URL(pageUrl).pathname)) {
    chosenUrl = pageUrl;
  }

  if (!chosenUrl) {
    return await handleFetchAndAnalyze({
      url: pageUrl,
      formFields: { query: pageUrl, _verifiedServerOrigin: LOCAL_SERVER },
      senderTabId: null,
      requestId: null,
      internalTrusted: true,
    });
  }

  const { blob } = await fetchBlobSafely(chosenUrl, tabId);
  const filename = guessFilenameFromUrl(pageUrl, "captured_video.mp4");
  const record = await uploadToLocalAnalyzer({
    blob,
    filename,
    sourceUrl: pageUrl,
    extraMeta: {
      via: "chrome_extension_active_tab",
      title: dom.title || tab.title,
      hashtags: dom.hashtags || [],
    },
    formFields: { query: pageUrl, _verifiedServerOrigin: LOCAL_SERVER },
    asyncMode: false,
  });

  const reportUrl = `${LOCAL_SERVER}/#history=${encodeURIComponent(record.id)}`;
  const existingTabs = await chrome.tabs.query({ url: [`${LOCAL_SERVER}/*`, "http://localhost:8765/*", "http://127.0.0.1:8765/*"] });
  if (existingTabs.length > 0) {
    await chrome.tabs.update(existingTabs[0].id, { url: reportUrl, active: true });
  } else {
    await chrome.tabs.create({ url: reportUrl, active: true });
  }

  return { ok: true, recordId: record.id, title: record.title };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;

  if (msg.type === "FETCH_AND_ANALYZE") {
    authorizeWorkbenchSender(sender)
      .then((auth) => {
        if (!auth.ok) return { ok: false, error: auth.error };
        return handleFetchAndAnalyze({
          url: msg.url,
          formFields: { ...(msg.formFields || {}), _verifiedServerOrigin: auth.serverOrigin },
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
        return handleMktSearchAndAnalyze({
          searchQuery: msg.searchQuery,
          formFields: { ...(msg.formFields || {}), _verifiedServerOrigin: auth.serverOrigin },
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
