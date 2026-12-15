import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
const home = fs.mkdtempSync(path.join(os.tmpdir(), "cfs-"));
process.env.CFS_HOME = home;
process.env.PI_CODEX_WEBSOCKET = "0";
process.env.CFS_PY = "python";
const { default: extension } = await import("../cfs_mcp/adapters/omp.ts");
const hooks = {};
extension({ on: (name, fn) => (hooks[name] = fn), registerTool: () => {} });
const messages = [
  { role: "user", timestamp: 1, content: "old" },
  { role: "user", timestamp: 3, content: "new" },
];
try {
  fs.mkdirSync(home + "/volume", { mode: 0o700 });
  for (const loaded of [[[1, "INJECT"]], [], [[1, "INJECT"]]]) {
    const view = { count: 1, index: {}, cut: 2, loaded };
    const checksum = createHash("sha256")
      .update(JSON.stringify(view))
      .digest("hex");
    fs.writeFileSync(
      home + "/volume/view.json",
      JSON.stringify({ ...view, checksum }),
      { mode: 0o600 },
    );
    const { messages: m } = hooks.context({ messages });
    assert.deepEqual(
      m.map((x) => x.role),
      ["user", "assistant", "toolResult"],
    );
    assert.equal(m[0].content, "new");
    assert.equal(m[1].content[0].id, m[2].toolCallId);
    assert.equal(m[2].content[0].text.includes("INJECT"), !!loaded.length);
    const call_id = m[2].toolCallId;
    const input = [
      { type: "function_call", name: "cfs", call_id },
      { type: "function_call_output", call_id, output: m[2].content[0].text },
    ];
    hooks.before_provider_request({ payload: { input } });
    for (const payload of [
      { input, previous_response_id: "old" },
      { input, conversation: "shared" },
      { input: input.slice(1) },
      { input: [...input, ...input] },
    ]) {
      assert.throws(() => hooks.before_provider_request({ payload }));
      assert.deepEqual(payload, {});
    }
  }
  const payload = { input: messages };
  fs.appendFileSync(home + "/volume/view.json", " ");
  assert.throws(() => hooks.context({ messages }));
  assert.throws(() => hooks.before_provider_request({ payload }));
  assert.deepEqual(payload, {});
} finally {
  fs.rmSync(home, { recursive: true });
}
