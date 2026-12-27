// Load these definitions in the Computer Use host, not in the page or a Node CLI.
function encodeFrame(bytes) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  let out = "";
  for (let i = 0; i < bytes.length; i += 3) {
    const n = (bytes[i] << 16) | (bytes[i+1] << 8) | (bytes[i+2] || 0);
    out += alphabet[n >>> 18] + alphabet[(n >>> 12) & 63] +
      (i+1 < bytes.length ? alphabet[(n >>> 6) & 63] : "=") +
      (i+2 < bytes.length ? alphabet[n & 63] : "=");
  }
  return out;
}

async function captureCase(tab, viewport, job, adapter) {
  // Start on the job's preview in a disposable, host-owned tab.
  const url = new URL(job.preview);
  if (url.hostname !== "127.0.0.1" || url.protocol !== "http:" ||
      new URL(job.form).origin !== url.origin || await tab.url() !== job.preview)
    throw Error("Unexpected preview address");
  const frames = {}, dom = {}, states = [], actions = [];
  // Keep handoff URLs private and preserve the original call shape for ordinary jobs.
  const context = {};
  if (job.evidenceContext) {
    context.evidenceContext = Object.freeze({...job.evidenceContext});
    context.collection = Object.freeze({...job.collection});
  }
  if (job.domKnowledge) context.domKnowledge = Object.freeze({...job.domKnowledge});
  if (job.executionAdapter) context.executionAdapter = Object.freeze({...job.executionAdapter});
  const extra = Object.keys(context).length ? [Object.freeze(context)] : [];
  // Only a checked path needs per-dispatch receipts and a semantic tree at every boundary.
  const checks = job.collection?.actionChecks;
  const timed = !!((Array.isArray(checks) && checks.some(step => step?.event)) ||
    job.collection?.windows || job.collection?.visualFrames || job.collection?.runtimeSession);
  const timingGoals = new Set(job.collection?.timedCheckpoints || []);
  const timeStep = index => timed || timingGoals.has(checks[index]?.id);
  const times = [];
  const samples = [], receipts = [], triggers = new Set();
  let dispatchRun = job.collection?.runtimeSession?.runId;
  const snapshot = value => JSON.stringify(value, (_, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v);
  // Retain the complete plan before handing nested collection objects to the adapter.
  const planSnapshot = () => snapshot([job.collection, job.actions, job.viewport, job.domKnowledge, job.executionAdapter]);
  const frozen = (checks || job.domKnowledge || job.executionAdapter || job.collection?.captureSpace) && planSnapshot();
  const unchanged = () => planSnapshot() === frozen;
  const completed = (result, frame = false) => result && typeof result === "object" &&
    ((frame && !("executed" in result)) || result.executed === true) && !result.skipped && !result.skip &&
    !result.blocked && (!("ok" in result) || result.ok === true) &&
    (!("triggered" in result) || result.triggered === true) &&
    !/^(skip|skipped|blocked|error|fail|failed)$/i.test(String(result.status).trim());
  function bound(record) {
    if (Object.entries(extra[0].evidenceContext).some(([key,value]) =>
      key in record && record[key] !== value)) return false;
    if ("runId" in record) {
      if (typeof record.runId !== "string" || !record.runId.trim() ||
          (dispatchRun !== undefined && record.runId !== dispatchRun)) return false;
      dispatchRun = record.runId;
    }
    return true;
  }
  const dimensions = v => {
    const pair = Array.isArray(v) ? v : [v.width, v.height];
    if (pair.length !== 2 || !pair.every(n => Number.isSafeInteger(n) && n > 0))
      throw Error("Invalid viewport");
    return pair;
  };
  const viewportKey = v => {
    const [width, height] = dimensions(v);
    return snapshot(Array.isArray(v) ? {width, height} : v);
  };
  const screen = dimensions(job.viewport);
  const expectedViewport = viewportKey(job.viewport);
  async function sample(label) {
    const state = await adapter.read(tab, ...extra);
    if (viewportKey(state.viewport) !== expectedViewport)
      throw Error("Viewport mismatch");
    if (checks) {
      if (!completed(state, true) || !bound(state) || ("stable" in state && state.stable !== true) ||
          !state.tree || typeof state.tree !== "object" || Array.isArray(state.tree))
        throw Error("Missing action state");
      if (("dom" in state || job.job) && (typeof state.dom !== "string" || !state.dom.trim()))
        throw Error("Missing checkpoint DOM");
      samples.push({tree:snapshot(state.tree), id:state.id});
      if (timeStep(receipts.length) || timeStep(receipts.length - 1) || "at" in state) {
        if (!Number.isFinite(state.at) || state.at < 0) throw Error("Missing frame time");
        if (receipts.length && state.at <= receipts[receipts.length-1].triggerAt)
          throw Error("Invalid frame time");
      }
      times.push(state.at);
    }
    if (label) {
      const bytes = await tab.screenshot({});
      const check = await tab.screenshot({});
      if (!bytes.length || bytes.length !== check.length || !bytes.every((b,i) => b === check[i]))
        throw Error("Unstable frame");
      frames[label] = encodeFrame(bytes);
      dom[label] = state.dom;
    }
    states.push(state);
  }
  try {
    await viewport.set(Array.isArray(job.viewport) ? {width:screen[0], height:screen[1]} : job.viewport);
    await tab.move([0, 0]);
    if (checks !== undefined && (!job.evidenceContext || !Array.isArray(checks) ||
        !checks.length || checks.length !== job.actions.length || typeof adapter.guard !== "function"))
      throw Error("Missing action guard or checks");
    await sample("before");
    for (const action of job.actions) {
      const plan = checks?.[actions.length];
      if (checks) {
        const tree = states[actions.length].tree;
        const command = snapshot(plan?.command);
        if (!unchanged() || !plan?.command || snapshot(plan.command.action) !== snapshot(action) ||
            await adapter.guard(tab, plan, tree, ...extra) !== true ||
            !unchanged() || snapshot(tree) !== samples[actions.length].tree)
          throw Error("Action guard rejected dispatch");
        const receipt = await adapter.act(tab, action, ...extra, plan);
        if (!unchanged() || !completed(receipt) || typeof receipt.triggerId !== "string" ||
            ("id" in receipt && receipt.id !== plan.id) ||
            !bound(receipt) ||
            !receipt.triggerId || receipt.triggerId.trim() !== receipt.triggerId ||
            /^(TODO|\{\{)/.test(receipt.triggerId) || triggers.has(receipt.triggerId) ||
            snapshot(receipt.command) !== command)
          throw Error("Invalid dispatch receipt");
        triggers.add(receipt.triggerId);
        if ((timeStep(actions.length) || "triggerAt" in receipt) && (!Number.isFinite(receipt.triggerAt) ||
            receipt.triggerAt < 0 || receipt.triggerAt < times[actions.length]))
          throw Error("Invalid dispatch time");
        receipts.push({id:plan.id, command, triggerId:receipt.triggerId, triggerAt:receipt.triggerAt,
                       before:snapshot(receipt.before), after:snapshot(receipt.after)});
        actions.push(JSON.parse(snapshot(receipt.command.action)));
      } else {
        actions.push(await adapter.act(tab, action, ...extra));
      }
      await sample(actions.length === job.actions.length ? "after" : checks ? "step-" + actions.length : null);
    }
    if (!actions.length) { frames.after = frames.before; dom.after = dom.before; }
    if (job.evidenceContext && (job.collection.capture || job.collection.captureSpace))
      extra.push(Object.freeze({...frames}));
    const observed = await adapter.summarize(states, ...extra);
    if (frozen && !unchanged()) throw Error("Changed capture plan");
    if (job.executionAdapter && (!unchanged() || observed.executionAdapter?.receiptSha256 !== job.executionAdapter.receiptSha256))
      throw Error("Wrong execution adapter receipt");
    if (job.domKnowledge && (!unchanged() || observed.domKnowledgeSha256 !== job.domKnowledge.sha256))
      throw Error("Wrong DOM knowledge receipt");
    if (("stable" in observed && observed.stable !== true) ||
        ("job" in observed && observed.job !== job.job) || ("id" in observed && observed.id !== job.id) ||
        ("viewport" in observed && viewportKey(observed.viewport) !== expectedViewport) ||
        ("actions" in observed && snapshot(observed.actions) !== snapshot(actions)))
      throw Error("Browser summary disagrees with captured evidence");
    if (checks) {
      const trace = observed.actionEvidence;
      if (!unchanged() || !Array.isArray(trace?.frames) || !Array.isArray(trace.steps) ||
          (dispatchRun !== undefined && trace.runId !== dispatchRun) ||
          trace.frames.length !== samples.length || trace.steps.length !== receipts.length ||
          samples.some(({tree,id},i) => snapshot(trace.frames[i]?.tree) !== tree ||
            (id !== undefined && trace.frames[i].id !== id)) ||
          times.some((at,i) => at !== undefined && trace.frames[i]?.at !== at) ||
          receipts.some(({id,command,triggerId,triggerAt,before,after},i) => {
            const step = trace.steps[i];
            return !completed(step) || step.id !== id || step.triggerId !== triggerId ||
              (before !== undefined && snapshot(step.before) !== before) ||
              (after !== undefined && snapshot(step.after) !== after) ||
              (triggerAt !== undefined && step.triggerAt !== triggerAt) ||
              snapshot(step.command) !== command;
          }))
        throw Error("Action summary disagrees with samples or receipts");
    }
    return {...observed, job:job.job, id:job.id, actions, frames, dom,
            viewport:job.viewport, stable:true};
  } finally {
    await viewport.reset();
  }
}

// Inspect the local receipt form before calling this function.
async function submitCase(tab, job, payload) {
  if (await tab.url() !== job.form || payload.job !== job.job) throw Error("Mismatched handoff");
  await tab.playwright.getByLabel("Browser evidence").fill(JSON.stringify(payload));
  await tab.playwright.getByRole("button",{name:"Submit evidence"}).click();
  await tab.playwright.getByText("Evidence received",{exact:true}).waitFor({state:"visible",timeoutMs:4000});
}
