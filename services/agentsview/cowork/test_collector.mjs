import {test} from "node:test";
import assert from "node:assert/strict";
import {collect, personalOrg, textTurn} from "./extension/collector.mjs";

const org = {uuid: "00000000-0000-4000-9000-000000000001", capabilities: ["claude_max", "chat"]};
const session = {environment_kind: "anthropic_cloud", id: "cse_123", title: "Example",
  updated_at: "2026-05-01T12:05:05Z", created_at: "2026-05-01T12:00:00Z"};
const turn = {type: "user", uuid: "event1", message: {role: "user", content: "hello"}};
const nop = async () => {};

test("require a single personal plan, without selecting a team", () => {
  assert.equal(personalOrg([{capabilities: ["chat", "claude_team"]}, org]), org.uuid);
  assert.throws(() => personalOrg([org, org]), /scope_required/);
  assert.throws(() => personalOrg([{...org, capabilities: ["chat"]}]), /scope_required/);
});

test("process only visible user/assistant text", () => {
  const item = textTurn({...turn, message: {content: [
    {type: "text", text: "<system-reminder>secret</system-reminder>Hello"},
    {type: "tool_result", content: "secret"},
    {type: "thinking", thinking: "secret"},
  ]}});
  assert.equal(item.text, "Hello");
  assert.equal(textTurn({...turn, isMeta: true}), null);
  assert.equal(textTurn({...turn, type: "system"}), null);
});

async function run(pages, options = {match: true}) {
  const messages = [], requests = [];
  await collect(async msg => {messages.push(msg); return options;}, async path => {
    requests.push(path);
    return pages.shift();
  }, nop);
  return {messages, requests, status: messages.at(-1)};
}

test("pagination, no CLI or unrelated metadata, alert capped lists", async () => {
  const {messages, requests, status} = await run([[org],
    {data: [{...session, environment_kind: "bridge"}, {...session, external_metadata:"secret"}],
      next_cursor:"x"},
    {data:[turn], has_more:true, last_id:"page / 1"},
    {data:[{...turn, type:"system"}], has_more:false},
  ], {match:true, changed:true});
  assert.equal(status.state, "incomplete");
  assert.equal(status.limited, true);
  assert.equal(status.listed, 2);
  assert.equal(status.changed, 1);
  assert.equal(status.checked, 1);
  assert.match(requests.at(-1), /after_id=page%20%2F%201$/);
  assert(!JSON.stringify(messages).includes("secret"));
});

test("watch resume token does not imply a second list page", async () => {
  const {status} = await run([[org], {data:[session], resume_token:"watch", next_cursor:null}],
    {match:true, skip:true});
  assert.equal(status.state, "ok");
  assert.equal(status.listed, 1);
  assert.equal(status.limited, false);
  const full = await run([[org], {data:Array(100).fill({environment_kind:"bridge"})}]);
  assert.equal(full.status.limited, true);
});

test("bad pages never finish or replace existing transcripts", async () => {
  const page = {data: [turn], has_more:true, last_id:"same"};
  const {messages, status} = await run([[org], {data:[session]}, page, page]);
  assert(!messages.some(m => m.op === "finish"));
  assert.equal(status.errors, 1);
});

test("unauthenticated, changed account, unchanged session", async () => {
  assert.equal((await run([[]])).status.state, "auth_required");
  assert.equal((await run([[org]], {match:false})).status.state, "scope_required");
  const {requests, status} = await run([[org], {data:[session]}], {match:true, skip:true});
  assert.equal(requests.length, 2);
  assert.equal(status.state,"ok");
});

test("authentication and rate limits stop the run", async () => {
  const original = globalThis.fetch;
  try {
    for (const [status, expected] of [[401,"auth_required"], [403,"auth_required"], [429,"rate_limited"]]) {
      globalThis.fetch = async () => ({status});
      const messages = [];
      await collect(async m => messages.push(m));
      assert.equal(messages.at(-1).state, expected);
    }
  } finally {globalThis.fetch = original;}
});
