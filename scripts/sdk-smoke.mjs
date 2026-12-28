// Optional independent consumer. Run from the repository root with the MCP JS SDK v1.
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const client = new Client({ name: "independent-smoke", version: "1.0.0" });
const transport = new StdioClientTransport({
  command: process.argv[2] || "python",
  args: ["-B", "-m", "ewertrace.server", "--scenario", "normal"],
});
async function call(name, args = {}) {
  const result = await client.callTool({ name, arguments: args });
  assert.equal(result.isError, false);
  assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
  return result.structuredContent;
}
try {
  await client.connect(transport);
  const { tools } = await client.listTools();
  assert.equal(tools.length, 6);
  assert.equal((await call("get_status")).busy, false);
  const { catalog, jobs } = await call("list_capture_jobs", { job_id: "context" });
  const args = {
    request_id: "1".repeat(32),
    job_id: jobs[0].job_id,
    catalog_sha256: catalog.sha256,
  };
  const { capture_id } = await call("arm_capture_job", args);
  assert.equal((await call("arm_capture_job", args)).capture_id, capture_id);
  assert.equal((await call("get_result", { capture_id })).status, "in_progress");
  assert.equal((await call("get_result", { capture_id })).status, "complete");
  const { alignment } = await call("audit_alignment", { capture_id });
  assert.equal(alignment.prior_presents, 2);
  assert.equal(alignment.preceding_poses, 2);
  console.log("SDK smoke passed: 6 tools, idempotent arm, verified pair, 2 prior presents");
} finally {
  await client.close();
}
