// Run with node --test tests/com_terminal_sessions.cjs
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

const source = fs.readFileSync(path.join(__dirname, "../bundled_apps/com/static/app.js"), "utf8");
function section(start, end) {
  const i = source.indexOf(start), j = source.indexOf(end, i + 1);
  assert.ok(i >= 0 && j > i);
  return source.slice(i, j);
}

function workspace() {
  const pending = [];
  const ctx = vm.createContext({
    state: {currentSession: "A", activeTerminal: "term0", workspaceView: "expanded",
            snapshotByName: {term0: "old output"}},
    els: {termOutput: {dataset: {}, textContent: "old output"}},
    window: {clearTimeout() {}, setTimeout() {return 1;}},
    json(url, options) {
      return new Promise(resolve => pending.push({url, options, resolve}));
    },
  });
  vm.runInContext([
    section("function paintSnapshots()", "async function refreshSnapshot()"),
    section("let termKeyQueue", "function handleTermKeydown("),
    section("function snapshotText(", "function ensureEmptyState("),
  ].join("\n"), ctx);
  return {ctx, pending};
}

test("late snapshot and key replies do not reach a new session with the same terminal", async () => {
  const {ctx, pending} = workspace();
  const first = ctx.fetchSnapshot("term0");
  ctx.queueTermKeys("x");
  const sent = ctx.flushTermKeys();
  assert.match(pending[0].url, /session=A/);
  assert.equal(JSON.parse(pending[1].options.body).session, "A");
  ctx.queueTermKeys("queued");
  ctx.setCurrentSession("B");
  assert.equal(ctx.els.termOutput.textContent, "");
  ctx.state.activeTerminal = "term0";
  ctx.state.workspaceView = "expanded";
  await ctx.flushTermKeys();
  assert.equal(pending.length, 2);
  const next = ctx.fetchSnapshot("term0");
  pending[2].resolve({output: ""});
  await next;
  pending[1].resolve({output: "old keystrokes"});
  pending[0].resolve({output: "old snapshot"});
  await Promise.all([first, sent]);
  ctx.paintSnapshots();
  assert.equal(ctx.els.termOutput.textContent, "(no recent output)");
});

test("an empty response clears cached text and supersedes older requests", async () => {
  const {ctx, pending} = workspace();
  const old = ctx.fetchSnapshot("term0");
  const fresh = ctx.fetchSnapshot("term0");
  pending[1].resolve({output: ""});
  await fresh;
  pending[0].resolve({output: "stale"});
  await old;
  assert.equal(ctx.state.snapshotByName.term0, "(no recent output)");
});
