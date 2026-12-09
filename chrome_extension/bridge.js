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

  const EXT_VERSION =
    (typeof chrome !== "undefined" &&
      chrome.runtime &&
      typeof chrome.runtime.getManifest === "function" &&
      chrome.runtime.getManifest().version) ||
    "1.2.7";
  const serverOrigin = location.origin;
  let activated = false;

  function sanitizeAssetSource(raw) {
    const s = String(raw || "").trim().toLowerCase();
    return s === "zeus" || s === "mkt" || s === "auto" ? s : "auto";
  }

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

      if (event.data.type === "XJ_EXT_SYNC_TOKEN") {
        const tok = String(event.data.token || "").trim();
        if (tok) {
          try {
            chrome.runtime.sendMessage({ type: "SYNC_EXT_TOKEN", token: tok, serverOrigin }, () => {
              void chrome.runtime.lastError;
            });
          } catch {
            // ignore
          }
        }
        return;
      }

      if (event.data.type === "XJ_EXT_CLEAR_TOKEN") {
        try {
          chrome.runtime.sendMessage({ type: "CLEAR_EXT_TOKEN", serverOrigin }, () => {
            void chrome.runtime.lastError;
          });
        } catch {
          // ignore
        }
        return;
      }

      if (event.data.type === "XJ_EXT_OPEN_EXTENSIONS_PAGE") {
        const { requestId } = event.data;
        try {
          chrome.runtime.sendMessage({ type: "OPEN_EXTENSIONS_PAGE", serverOrigin }, (response) => {
            void chrome.runtime.lastError;
            if (requestId) {
              window.postMessage(
                {
                  type: "XJ_EXT_OPEN_EXTENSIONS_ACK",
                  requestId,
                  ok: Boolean(response && response.ok),
                },
                serverOrigin
              );
            }
          });
        } catch {
          if (requestId) {
            window.postMessage({ type: "XJ_EXT_OPEN_EXTENSIONS_ACK", requestId, ok: false }, serverOrigin);
          }
        }
        return;
      }

      if (event.data.type === "XJ_EXT_RESET_AUTH") {
        const { requestId, platform } = event.data;
        const cleanPlat = String(platform || "all").trim().toLowerCase();
        try {
          chrome.runtime.sendMessage(
            { type: "RESET_AUTH_CIRCUIT", platform: cleanPlat, serverOrigin },
            (response) => {
              void chrome.runtime.lastError;
              if (requestId) {
                window.postMessage(
                  {
                    type: "XJ_EXT_RESET_AUTH_ACK",
                    requestId,
                    ok: Boolean(response && response.ok),
                  },
                  serverOrigin
                );
              }
            }
          );
        } catch {
          if (requestId) {
            window.postMessage({ type: "XJ_EXT_RESET_AUTH_ACK", requestId, ok: false }, serverOrigin);
          }
        }
        return;
      }

      if (
        event.data.type === "XJ_FETCH_AND_ANALYZE" ||
        event.data.type === "XJ_MKT_SEARCH_AND_ANALYZE" ||
        event.data.type === "XJ_BATCH_FETCH_ITEM"
      ) {
        const isSearch = event.data.type === "XJ_MKT_SEARCH_AND_ANALYZE";
        const { requestId, url, searchQuery, formFields, batchId } = event.data;
        const cleanFormFields = formFields && typeof formFields === "object" ? { ...formFields } : {};
        const assetSource = sanitizeAssetSource(
          event.data.assetSource || cleanFormFields.asset_source || cleanFormFields.assetSource
        );
        cleanFormFields.asset_source = assetSource;
        if (batchId && !cleanFormFields.batch_id) {
          cleanFormFields.batch_id = String(batchId);
        }

        const resetAuthCircuit = Boolean(
          event.data.resetAuthCircuit || String(cleanFormFields.reset_auth_circuit || "") === "1"
        );
        const payload = isSearch
          ? {
              type: "MKT_SEARCH_AND_ANALYZE",
              requestId,
              searchQuery,
              assetSource,
              resetAuthCircuit,
              formFields: cleanFormFields,
              serverOrigin,
            }
          : {
              type: "FETCH_AND_ANALYZE",
              requestId,
              url: url || searchQuery || "",
              searchQuery: searchQuery || "",
              assetSource,
              resetAuthCircuit,
              formFields: cleanFormFields,
              serverOrigin,
            };

        try {
          chrome.runtime.sendMessage(payload, (response) => {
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
          });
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
