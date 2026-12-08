const captureBtn = document.getElementById("captureBtn");
const openAppBtn = document.getElementById("openAppBtn");
const bindCurrentBtn = document.getElementById("bindCurrentBtn");
const resetOriginBtn = document.getElementById("resetOriginBtn");
const tabTitleEl = document.getElementById("tabTitle");
const mediaBadgeEl = document.getElementById("mediaBadge");
const boundOriginLabelEl = document.getElementById("boundOriginLabel");
const boundOriginValEl = document.getElementById("boundOriginVal");
const statusMsgEl = document.getElementById("statusMsg");

let currentTabId = null;
let currentTabOrigin = "";
let activeBoundOrigin = "http://192.168.1.100:8765";

function isStrictMktOrDouyin(urlStr) {
  try {
    const u = new URL(urlStr || "");
    const h = u.hostname.toLowerCase();
    return (
      h === "mkt.example.com" ||
      h.endsWith(".mkt.example.com") ||
      h === "douyin.com" ||
      h.endsWith(".douyin.com") ||
      h === "iesdouyin.com" ||
      h.endsWith(".iesdouyin.com")
    );
  } catch {
    return false;
  }
}

function renderOriginCard(res) {
  activeBoundOrigin = (res && res.boundOrigin) || "http://192.168.1.100:8765";
  currentTabOrigin = (res && res.currentTabOrigin) || "";
  boundOriginValEl.textContent = activeBoundOrigin;
  boundOriginLabelEl.textContent = res && res.explicitlyBound ? "已绑定工作台（防劫持锁定）" : "默认工作台（首次打开工作台将自动校验绑定）";
  const canBind = Boolean(res && res.canBindCurrentTab && currentTabOrigin && currentTabOrigin !== activeBoundOrigin);
  bindCurrentBtn.disabled = !canBind;
  bindCurrentBtn.title = canBind
    ? `将伴侣插件绑定到 ${currentTabOrigin}`
    : "切到公司工作台标签页（:8765 / :8766）即可点击切换绑定";
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab) return;
  currentTabId = tab.id;
  tabTitleEl.textContent = tab.title || tab.url || "当前标签页";

  chrome.runtime.sendMessage({ type: "GET_TAB_STATUS", tabId: tab.id }, (res) => {
    if (res) renderOriginCard(res);
    if (res && res.sniffedCount > 0) {
      mediaBadgeEl.textContent = `已捕获到 ${res.sniffedCount} 条视频流，可直接抽帧`;
    } else if (isStrictMktOrDouyin(tab.url || "")) {
      mediaBadgeEl.textContent = "已识别 MKT / 抖音页面（点下方按钮拉片）";
    } else if (res && res.canBindCurrentTab) {
      mediaBadgeEl.textContent = "当前为工作台页面（可直接输 ID 自动拉片）";
    } else {
      mediaBadgeEl.textContent = "切到 MKT 或抖音视频页即可一键抓取";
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

openAppBtn.addEventListener("click", () => {
  chrome.tabs.create({ url: `${activeBoundOrigin.replace(/\/$/, "")}/` });
});

init();
