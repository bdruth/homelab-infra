import {collect} from "./collector.mjs";

let running = false;
async function poll() {
  if (running) return;
  running = true;
  let port;
  try {
    port = chrome.runtime.connectNative("name.cusack_ruth.cowork");
    let pending;
    port.onDisconnect.addListener(() => {
      void chrome.runtime.lastError;
      pending?.reject(new Error("receiver closed"));
    });
    port.onMessage.addListener(reply => {
      if (reply.ok) pending.resolve(reply);
      else pending.reject(new Error("receiver rejected request"));
    });
    await collect(message => new Promise((resolve, reject) => {
      pending = {resolve, reject};
      port.postMessage(message);
    }));
  } catch {
    // Missing or stale status also triggers monitoring outside the VM.
    console.warn("Cowork receiver unavailable");
  } finally {
    port?.disconnect();
    running = false;
  }
}

function start() {
  chrome.alarms.create("cowork", {periodInMinutes: 30});
  poll();
}
chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onStartup.addListener(start);
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === "cowork") poll();
});
