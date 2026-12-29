// Only the visible text of cloud conversations leaves this extension.
// No shared workspaces, CLI sessions, tool inputs/results or environment logs.
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const plans = new Set(["claude_max", "claude_pro", "claude_ultra"]);

class Stop extends Error {}

export function personalOrg(orgs) {
  if (!Array.isArray(orgs)) throw new Stop("error");
  if (!orgs.length) throw new Stop("auth_required");
  const personal = orgs.filter(({capabilities: c}) =>
    Array.isArray(c) && c.includes("chat") && c.some(x => plans.has(x)) &&
    !c.some(x => /enterprise|team|edu/i.test(x)));
  if (personal.length !== 1 || !uuid.test(personal[0].uuid)) throw new Stop("scope_required");
  return personal[0].uuid.toLowerCase();
}

export function textTurn(event) {
  if (!["assistant", "user"].includes(event.type) || event.isMeta) return null;
  const message = event.message;
  if (!message || (message.role && message.role !== event.type)) throw new Error("role");
  let content = message.content;
  if (Array.isArray(content)) {
    content = content.filter(block => block.type === "text").map(block => block.text).join("\n");
  }
  if (typeof content !== "string") throw new Error("content");
  const text = content.replace(/<system-reminder>[\s\S]*?(?:<\/system-reminder>|$)/gi, "").trim();
  if (!text) return null;
  if (!event.uuid) throw new Error("event id");
  return {id: event.uuid, role: event.type, text, timestamp: event.timestamp ?? event.created_at,
          model: event.type === "assistant" ? message.model : undefined};
}

async function get(path, org) {
  const headers = org ? {
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "ccr-byoc-2025-07-29",
    "x-organization-uuid": org,
  } : {};
  const response = await fetch("https://claude.ai" + path, {
    headers, credentials: "include", redirect: "error", cache: "no-store",
    signal: AbortSignal.timeout(25000),
  });
  if (response.status === 401 || response.status === 403) throw new Stop("auth_required");
  if (response.status === 429) throw new Stop("rate_limited");
  if (!response.ok) throw new Error("http");
  return response.json();
}

async function sessionTurns(read, org, id, send) {
  const seen = new Set();
  let query = "?limit=100";
  for (;;) {
    const page = await read("/v1/sessions/" + id + "/events" + query, org);
    if (!Array.isArray(page.data) || typeof page.has_more !== "boolean") throw new Error("page");
    const turns = page.data.map(textTurn).filter(Boolean);
    if (turns.length) await send({op: "turns", turns});
    if (!page.has_more) return;
    if (!page.last_id || seen.has(page.last_id) || seen.size >= 1000) throw new Error("cursor");
    seen.add(page.last_id);
    query = "?limit=100&after_id=" + encodeURIComponent(page.last_id);
  }
}

export async function collect(send, read = get, pause = () => new Promise(r => setTimeout(r, 2000))) {
  const counts = {listed: 0, checked: 0, changed: 0, errors: 0, limited: false};
  let state;
  try {
    await send({op: "start"});
    const org = personalOrg(await read("/api/organizations"));
    if (!(await send({op: "pin", org})).match) throw new Stop("scope_required");
    const page = await read("/v1/code/sessions?exclude_tags=-&limit=100", org);
    if (!Array.isArray(page.data)) throw new Stop("error");
    // resume_token tracks the live watch stream, even on a short final page.
    counts.listed = page.data.length;
    counts.limited = Boolean(page.next_cursor || page.has_more || counts.listed >= 100);
    for (const item of page.data) {
      if (item.environment_kind !== "anthropic_cloud") continue;
      try {
        if (!/^cse_[a-zA-Z0-9_-]{1,128}$/.test(item.id)) throw new Error("id");
        const {skip} = await send({op: "begin", id: item.id, title: item.title || "",
          created: item.created_at, updated: item.updated_at, lastEvent: item.last_event_at});
        counts.checked++;
        if (skip) continue;
        await pause();
        await sessionTurns(read, org, item.id, send);
        if ((await send({op: "finish"})).changed) counts.changed++;
      } catch (err) {
        if (err instanceof Stop) throw err;
        counts.errors++;
        if (counts.errors >= 5) throw new Stop("error");
      }
    }
    state = counts.limited || counts.errors ? "incomplete" : "ok";
  } catch (err) {
    state = err instanceof Stop ? err.message : "error";
  }
  await send({op: "status", state, ...counts});
}
