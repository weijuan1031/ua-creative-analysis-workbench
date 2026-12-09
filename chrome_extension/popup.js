const captureBtn = document.getElementById("captureBtn");
const openAppBtn = document.getElementById("openAppBtn");
const bindCurrentBtn = document.getElementById("bindCurrentBtn");
const resetOriginBtn = document.getElementById("resetOriginBtn");
const downloadZipBtn = document.getElementById("downloadZipBtn");
const openExtensionsBtn = document.getElementById("openExtensionsBtn");
const updateStatusBadgeEl = document.getElementById("updateStatusBadge");
const extVerSubEl = document.getElementById("extVerSub");
const tabTitleEl = document.getElementById("tabTitle");
const mediaBadgeEl = document.getElementById("mediaBadge");
const boundOriginLabelEl = document.getElementById("boundOriginLabel");
const boundOriginValEl = document.getElementById("boundOriginVal");
const statusMsgEl = document.getElementById("statusMsg");

const LOCAL_EXT_VER =
  (typeof chrome !== "undefined" &&
    chrome.runtime &&
    typeof chrome.runtime.getManifest === "function" &&
    chrome.runtime.getManifest().version) ||
  "1.2.7";

let currentTabId = null;
let currentTabOrigin = "";
let activeBoundOrigin = "http://192.168.1.100:8765";

function isVersionAtLeast(ver, minVer) {
  const a = String(ver || "0").split(".").map((n) => parseInt(n, 10) || 0);
  const b = String(minVer || "0").split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const x = a[i] || 0;
    const y = b[i] || 0;
    if (x > y) return true;
    if (x < y) return false;
  }
  return true;
}

async function checkServerLatestVersion(origin) {
  if (!updateStatusBadgeEl || !origin) return;
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 3000);
    const resp = await fetch(`${origin.replace(/\/$/, "")}/api/meta`, { signal: ctrl.signal });
    clearTimeout(timer);
    if (!resp.ok) return;
    const data = await resp.json();
    const latest = String(
      (data && (data.recommended_extension_version || data.min_extension_version)) || LOCAL_EXT_VER
    ).trim();
    if (!isVersionAtLeast(LOCAL_EXT_VER, latest)) {
      updateStatusBadgeEl.textContent = `有新版 v${latest} 可更新`;
      updateStatusBadgeEl.className = "badge badge-warn";
    } else {
      updateStatusBadgeEl.textContent = `已是最新 v${LOCAL_EXT_VER}`;
      updateStatusBadgeEl.className = "badge";
    }
  } catch {
    updateStatusBadgeEl.textContent = `当前 v${LOCAL_EXT_VER}`;
    updateStatusBadgeEl.className = "badge";
  }
}

function detectSupportedSite(urlStr) {
  try {
    const u = new URL(urlStr || "");
    const h = u.hostname.toLowerCase();
    if (u.protocol === "https:" && h === "zeus.example.com") return "zeus";
    if (h === "mkt.example.com" || h.endsWith(".mkt.example.com")) return "mkt";
    if (h === "douyin.com" || h.endsWith(".douyin.com") || h === "iesdouyin.com" || h.endsWith(".iesdouyin.com")) {
      return "douyin";
    }
    return "";
  } catch {
    return "";
  }
}

function renderOriginCard(res) {
  activeBoundOrigin = (res && res.boundOrigin) || "http://192.168.1.100:8765";
  currentTabOrigin = (res && res.currentTabOrigin) || "";
  if (extVerSubEl) extVerSubEl.textContent = `v${LOCAL_EXT_VER} · 支持 MKT / 宙斯双后台 · 一键更新直达扩展页`;
  boundOriginValEl.textContent = activeBoundOrigin;
  boundOriginLabelEl.textContent =
    res && res.explicitlyBound ? "已绑定工作台（防劫持锁定）" : "默认工作台（首次打开工作台将自动校验绑定）";
  const canBind = Boolean(res && res.canBindCurrentTab && currentTabOrigin && currentTabOrigin !== activeBoundOrigin);
  bindCurrentBtn.disabled = !canBind;
  bindCurrentBtn.title = canBind
    ? `将伴侣插件绑定到 ${currentTabOrigin}`
    : "切到公司工作台标签页（:8765 / :8766）即可点击切换绑定";
  checkServerLatestVersion(activeBoundOrigin);
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab) return;
  currentTabId = tab.id;
  tabTitleEl.textContent = tab.title || tab.url || "当前标签页";

  chrome.runtime.sendMessage({ type: "GET_TAB_STATUS", tabId: tab.id }, (res) => {
    if (res) renderOriginCard(res);
    const site = detectSupportedSite(tab.url || "");
    if (res && res.sniffedCount > 0) {
      mediaBadgeEl.textContent = `已捕获到 ${res.sniffedCount} 条视频流，可直接抽帧`;
    } else if (site === "zeus") {
      mediaBadgeEl.textContent = "已识别宙斯后台页面（播放视频或点下方按钮抓片）";
    } else if (site === "mkt" || site === "douyin") {
      mediaBadgeEl.textContent = "已识别 MKT / 抖音页面（点下方按钮拉片）";
    } else if (res && res.canBindCurrentTab) {
      mediaBadgeEl.textContent = "当前为工作台页面（支持 MKT / 宙斯双后台拉片）";
    } else {
      mediaBadgeEl.textContent = "切到 MKT、宙斯或抖音视频页即可一键抓取";
    }
  });
}

bindCurrentBtn.addEventListener("click", () => {
  if (!currentTabOrigin) return;
  bindCurrentBtn.disabled = true;
  statusMsgEl.className = "status";
  statusMsgEl.textContent = `正在校验并绑定工作台 ${currentTabOrigin}…`;

  chrome.runtime.sendMessage({ type: "BIND_WORKBENCH_ORIGIN", origin: currentTabOrigin }, (res) => {
    if (res && res.ok) {
      statusMsgEl.textContent = `已安全绑定工作台：${res.boundOrigin}`;
      init();
    } else {
      bindCurrentBtn.disabled = false;
      statusMsgEl.className = "status err";
      statusMsgEl.textContent = (res && res.error) || "绑定失败，请确认当前页是有效工作台。";
    }
  });
});

resetOriginBtn.addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "RESET_WORKBENCH_ORIGIN" }, (res) => {
    if (res && res.ok) {
      statusMsgEl.className = "status";
      statusMsgEl.textContent = `已重置为默认工作台：${res.boundOrigin}`;
      init();
    }
  });
});

captureBtn.addEventListener("click", () => {
  if (!currentTabId) return;
  captureBtn.disabled = true;
  statusMsgEl.className = "status";
  statusMsgEl.textContent = "正在拉取当前页面视频并送往工作台抽帧 + AI 诊断（约 3–8 秒）…";

  chrome.runtime.sendMessage({ type: "ANALYZE_ACTIVE_TAB", tabId: currentTabId }, (res) => {
    captureBtn.disabled = false;
    if (res && res.ok) {
      statusMsgEl.textContent = `分析完成：${res.title || ""}，已自动切回工作台查看报告！`;
    } else {
      statusMsgEl.className = "status err";
      statusMsgEl.textContent = (res && res.error) || "抓取失败，请确认当前页视频已开始播放或已登录。";
    }
  });
});

if (downloadZipBtn) {
  downloadZipBtn.addEventListener("click", () => {
    const zipUrl = `${activeBoundOrigin.replace(/\/$/, "")}/static/mkt_companion_ext.zip?t=${Date.now()}`;
    chrome.tabs.create({ url: zipUrl, active: false });
    statusMsgEl.className = "status";
    statusMsgEl.textContent = "已开始下载最新伴侣压缩包，解压覆盖后点右侧「打开扩展程序页」刷新即可！";
  });
}

if (openExtensionsBtn) {
  openExtensionsBtn.addEventListener("click", () => {
    chrome.runtime.sendMessage({ type: "OPEN_EXTENSIONS_PAGE" }, (res) => {
      if (res && res.ok) {
        window.close();
      } else {
        chrome.tabs.create({ url: "chrome://extensions", active: true });
        window.close();
      }
    });
  });
}

openAppBtn.addEventListener("click", () => {
  chrome.tabs.create({ url: `${activeBoundOrigin.replace(/\/$/, "")}/` });
});

init();
