"use strict";

// These captions explain the observed decisions. Only the Python agent starts jobs.
const examples = {
  recover: ["回执丢失", "三次启动请求，为什么只采集了两次？",
    "第一次调用已生效，但回执丢失。Agent 用相同的请求 R1 取回采集 C1。核验发现缺少触发前的两帧，才用新请求 R2 补采。"],
  shortfall: ["自动补采", "请求两帧，只拿到一帧，下一轮选哪档？",
    "第二轮还差一帧。Agent 把下一轮的请求下限提高到三帧，选择四帧窗口，实际取得三帧。对比「预算用尽」，看预算怎样改变结果。"],
  capture_budget: ["预算用尽", "证据不足，还能继续采集吗？",
    "和「自动补采」一样，第二轮只拿到一个历史帧。这次预算只有两次，Agent 记录缺口并停止。"],
  corrupt: ["计数冲突", "两份文件都在，为什么仍然受阻？",
    "事件记录与 GPU 清单中的绘制次数不同，当前结果无法用于对齐。Agent 保留失败原因，不扩大窗口。"],
  foreign: ["主体错配", "有姿态记录就能算作覆盖吗？",
    "样本来自其他主体。排除错配样本后，两次绘制都缺少有效的同帧姿态，Agent 在审计阶段停止。"],
  stalled: ["轮询超时", "等不到结果，该取消哪一次采集？",
    "连续三次查询都显示处理中。Agent 使用回执中的采集 ID 和一个新的停止请求，只取消自己启动的 C1。"],
  busy: ["录制器占用", "录制器正忙，Agent 会做什么？",
    "状态查询已经给出答案。Agent 保留现有任务，未发出任何启动或取消请求。"],
  normal: ["首轮通过", "无需触发前的历史帧，还要补采吗？",
    "目标改为零个历史帧。首轮两次绘制都能与同帧更早的姿态对应，Agent 提前完成任务。"],
};

const englishExamples = {
  recover: ["Lost receipt", "Why did three start requests produce only two captures?",
    "The first request succeeded but its receipt was lost. The agent reused R1 to recover capture C1. Only after finding two missing frames did it issue a new request, R2."],
  shortfall: ["Capture again", "Two frames requested, one received. Which window comes next?",
    "One frame is still missing. The agent asks for at least three frames next, chooses the four-frame window and receives three. Compare this with Budget reached."],
  capture_budget: ["Budget reached", "What happens when the evidence is still incomplete?",
    "The second capture yielded just one prior frame again. This time the budget permits only two captures. The agent records the gap and stops."],
  corrupt: ["Count mismatch", "Both files exist. Why stop?",
    "The trace and GPU manifest disagree on the number of draws. A wider window cannot repair this pair. The agent reports the mismatch."],
  foreign: ["Wrong subject", "Does any pose sample count?",
    "The samples belong to another subject. Once they are excluded, neither draw has a valid pose in the same frame. The audit stops the run."],
  stalled: ["Poll timeout", "Which capture can the agent cancel?",
    "After three pending polls, the agent uses the capture ID from its receipt and a fresh stop request. It cancels only its own capture, C1."],
  busy: ["Recorder busy", "What if the recorder is already in use?",
    "The status check is enough. The agent leaves the other task alone and sends no start or stop requests."],
  normal: ["First try", "Do we need another capture if no history is required?",
    "The goal is zero prior frames. Both draws have an earlier pose in the same frame, so the first probe meets the goal."],
};

const get = id => document.getElementById(id);
const put = (id, text) => { get(id).textContent = text; };
const pad = value => String(value).padStart(2, "0");
const cases = window.EWER_CASES;
let active = 0, step;
const text = (zh, en) => document.documentElement.lang === "en" ? en : zh;
function caption(run) {
  const key = run.reason === "capture_budget" ? run.reason : run.scenario;
  return text(examples, englishExamples)[key];
}

function describe({tool, result: r, args: a}, run) {
  switch (tool) {
    case "get_status":
      return r.busy
        ? [text("已占用", "Busy"), text("录制器正忙，保持当前状态。", "Leave the occupied recorder alone."), "warn"]
        : [text("查状态", "Status"), text("录制器空闲。下一步查询可用的采集窗口。", "The recorder is free. Look up the available capture windows.")];
    case "list_capture_jobs":
      return [text("目录 ", "Page ") + (a.offset / a.limit + 1),
        text("按页读取目录并核对摘要 V1。windows 中的数字代表每一档请求的历史帧数。",
          "Check catalog digest V1 across pages. Each value in windows is the requested number of prior frames.")];
    case "arm_capture_job":
      if (r.error) return [text("回执丢失", "No receipt"),
        text("当前无法确认 R1 是否生效。原样重试可以避免重复创建任务。",
          "It is unclear whether R1 succeeded. Retry with the same arguments to avoid starting a duplicate task."), "warn"];
      if (r.replayed) return [text("取回回执", "Recovered"),
        text("对照上一步，两次请求使用同一个 R1。replayed 为 true，说明服务端返回了第一次启动的回执。",
          "Compare the previous step. Both calls carry R1. The replayed flag confirms the server returned the original receipt."), "ok"];
      return [text("启动", "Start"),
        text("选用 " + a.job_id + " 窗口。保存回执中的采集 ID，后续只查询这一项。",
          "Start the " + a.job_id + " window. Keep the capture ID from the receipt for subsequent queries.")];
    case "get_result":
      if (r.status === "in_progress") return [text("等待", "Pending"),
        text("录制器还未完成写入。每份采集最多轮询三次。", "The recorder is still writing. Each capture gets up to three polls.")];
      if (r.status === "partial") return [text("计数冲突", "Mismatch"),
        text("清单返回 count_mismatch，绘制计数不一致，终止核验。", "The manifest reports count_mismatch. The conflicting draw counts stop verification."), "warn"];
      return [text("查清单", "Manifest"),
        text("文件配对和绘制计数通过。下一步重新读取记录，检查姿态与触发时序。",
          "The files and draw counts match. Reopen both records to check the timing of poses and the trigger.")];
    case "audit_alignment": {
      if (r.preceding_poses !== r.draws) return [text("主体错配", "Wrong subject"),
        text("没有绘制能与目标主体的有效姿态对应。", "Neither draw has a valid pose from the intended subject."), "warn"];
      const gap = run.prior - r.prior_presents;
      const last = run.reason === "capture_budget" && run.calls[run.calls.length - 1].result === r;
      const msg = gap <= 0
        ? text("姿态覆盖与历史帧数都已达标。", "Pose coverage and history both meet the goal.")
        : text("姿态覆盖完整，仍缺 " + gap + " 个历史帧。", "All poses match. The history falls short by " + gap + (gap === 1 ? " frame. " : " frames. ")) +
          (last ? text("采集次数已用尽，停止。", "The capture budget is exhausted. Stop here.")
            : text("把缺口加到当前窗口的请求值上，再选满足要求的最小档位。",
              "Add the shortfall to the requested history, then select the smallest window that meets the new minimum."));
      return [text("实得 " + r.prior_presents + " 帧", r.prior_presents + " prior"), msg, gap > 0 ? "warn" : "ok"];
    }
    case "stop_capture_job":
      return [text("取消", "Cancel"),
        text("停止请求使用新的请求 ID，采集 ID 仍与启动时一致。服务端已确认停止。",
          "The stop request has a new request ID and the original capture ID. The server confirmed cancellation."), "warn"];
  }
}

function showStep(index) {
  const run = cases[active], call = run.calls[index];
  if (!call) return;
  step = index;
  get("calls").querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", i === step));
  put("tool", call.tool);
  put("position", pad(index + 1) + " / " + pad(run.calls.length));
  put("explain", describe(call, run)[1]);
  put("args", JSON.stringify(call.args, null, 2));
  put("result", JSON.stringify(call.result, null, 2));
  get("prev").disabled = !index;
  get("next").disabled = index === run.calls.length - 1;
}

function showCase(index, selectedStep) {
  active = index;
  const run = cases[index], success = run.reason === "goal_met";
  const [, question, answer] = caption(run);
  get("cases").querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", i === index));
  put("question", question);
  put("answer", answer);
  put("meta", text("目标 " + run.prior + " 个历史帧　/　最多采集 " + run.budget + " 次",
    "Goal " + run.prior + " prior frames  /  Limit " + run.budget + " captures"));
  put("outcome", success ? text("验证通过", "Verified") : text("受阻停止", "Blocked"));
  get("outcome").className = success ? "" : "blocked";
  put("counts", text(run.calls.length + " 次调用 · " + run.captures + " 份采集",
    run.calls.length + (run.calls.length === 1 ? " call" : " calls") + " · " +
    run.captures + (run.captures === 1 ? " capture" : " captures")));
  put("command", "python -m ewertrace.agent --scenario " + run.scenario + " --prior " + run.prior + " --budget " + run.budget);
  get("calls").replaceChildren();
  let track, lastRequest;
  run.calls.forEach((call, i) => {
    const start = call.tool === "arm_capture_job";
    if (!track || (start && call.args.request_id !== lastRequest)) {
      track = document.createElement("div");
      track.className = "track";
      const title = document.createElement("b");
      title.textContent = start ? call.args.job_id : text("准备", "Setup");
      track.append(title);
      get("calls").append(track);
      lastRequest = call.args.request_id;
    }
    const [label, , color] = describe(call, run);
    const button = document.createElement("button");
    button.dataset.n = pad(i + 1);
    button.textContent = label;
    button.className = color || "";
    button.title = call.tool;
    button.onclick = () => showStep(i);
    track.append(button);
  });
  showStep(selectedStep ?? focusStep(run));
}

function focusStep(run) {
  const retry = run.calls.findIndex(call => call.result.replayed);
  if (retry >= 0) return retry;
  if (run.scenario === "shortfall") {
    const short = run.calls.findIndex(call => call.result.prior_presents === 1);
    if (short >= 0) return short;
  }
  return run.calls.length - 1;
}

const labels = Array.from(document.querySelectorAll("[data-en]"), node => [node, node.textContent]);
function setLanguage(lang) {
  document.documentElement.lang = lang;
  labels.forEach(([node, zh]) => { node.textContent = text(zh, node.dataset.en); });
  get("language").lang = text("en", "zh-CN");
  put("language", text("English", "简体中文"));
  get("cases").setAttribute("aria-label", text("回放场景", "Replay scenarios"));
  get("calls").setAttribute("aria-label", text("选择一次工具调用", "Select a tool call"));
  get("cases").replaceChildren();
  cases.forEach((run, i) => {
    const button = document.createElement("button"), n = document.createElement("span");
    n.textContent = pad(i + 1);
    button.append(n, caption(run)[0]);
    button.onclick = () => showCase(i);
    get("cases").append(button);
  });
  showCase(active, step);
}
get("language").onclick = () => setLanguage(text("en", "zh-CN"));
get("prev").onclick = () => showStep(step - 1);
get("next").onclick = () => showStep(step + 1);
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "ArrowLeft") showStep(step - 1);
  if (e.key === "ArrowRight") showStep(step + 1);
});
setLanguage("zh-CN");
