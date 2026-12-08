// Bridge content script for verified local/LAN workbench pages (explicit port 8765 or 8766 + xj-workbench meta tag)
(function () {
  const host = location.hostname;
  const port = location.port;
  const isPrivateOrLocal =
    host === "127.0.0.1" ||
    host === "localhost" ||
    /^10(?:\.\d{1,3}){3}$/.test(host) ||
    /^192\.168(?:\.\d{1,3}){2}$/.test(host) ||
    /^172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}$/.test(host);

  // Strictly require http + private/local IP + explicit port 8765 or 8766 (no port-80 empty-string bypass!)
  if (location.protocol !== "http:" || !isPrivateOrLocal || (port !== "8765" && port !== "8766")) {
    return;
  }

  const EXT_VERSION = "1.2.2";
  const serverOrigin = location.origin;
  let activated = false;

  function hasWorkbenchMeta() {
    const meta = document.querySelector('meta[name="xj-workbench"]');
    return Boolean(meta && String(meta.getAttribute("content") || "").trim() === "1");
  }

  function announce() {
    if (!hasWorkbenchMeta()) return;
    window.postMessage({ type: "XJ_EXT_READY", version: EXT_VERSION }, serverOrigin);
  }

  function activateIfVerified() {
    if (activated) return true;
    if (!hasWorkbenchMeta()) return false;
    activated = true;
    document.documentElement.dataset.xjExtVersion = EXT_VERSION;

    announce();

    window.addEventListener("message", (event) => {
      if (event.source !== window || event.origin !== serverOrigin || !event.data) return;
      if (!hasWorkbenchMeta()) return;

      if (event.data.type === "XJ_EXT_PING") {
        announce();
        return;
      }

      if (event.data.type === "XJ_FETCH_AND_ANALYZE" || event.data.type === "XJ_MKT_SEARCH_AND_ANALYZE") {
        const isSearch = event.data.type === "XJ_MKT_SEARCH_AND_ANALYZE";
        const { requestId, url, searchQuery, formFields } = event.data;
        try {
          chrome.runtime.sendMessage(
            isSearch
              ? { type: "MKT_SEARCH_AND_ANALYZE", requestId, searchQuery, formFields, serverOrigin }
              : { type: "FETCH_AND_ANALYZE", requestId, url, formFields, serverOrigin },
            (response) => {
              if (chrome.runtime.lastError) {
                window.postMessage(
                  {
                    type: "XJ_FETCH_RESULT",
                    requestId,
                    ok: false,
                    error: "扩展通信失败：" + chrome.runtime.lastError.message,
                  },
                  serverOrigin
                );
                return;
              }
              window.postMessage(
                {
                  type: "XJ_FETCH_RESULT",
                  requestId,
                  ...(response || { ok: false, error: "扩展未返回结果" }),
                },
                serverOrigin
              );
            }
          );
        } catch (err) {
          window.postMessage(
            {
              type: "XJ_FETCH_RESULT",
              requestId,
              ok: false,
              error: "扩展调用异常：" + String(err),
            },
            serverOrigin
          );
        }
      }
    });

    // Forward incremental progress updates from background worker to web page
    chrome.runtime.onMessage.addListener((msg) => {
      if (msg && msg.type === "XJ_PROGRESS" && hasWorkbenchMeta()) {
        window.postMessage(msg, serverOrigin);
      }
    });

    return true;
  }

  if (!activateIfVerified()) {
    window.addEventListener("DOMContentLoaded", activateIfVerified, { once: true });
  }
})();
