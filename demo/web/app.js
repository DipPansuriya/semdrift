"use strict";
const $ = id => document.getElementById(id);
let state, view = 1, scenario = "benign", busy = false;
const results = {};
const names = {semdrift: "SemDrift", strict: "Strict OpenAPI", permissive: "Permissive OpenAPI"};
const node = (tag, text, cls) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
};
const badge = (text, kind = "quiet") => node("span", text, `badge ${kind}`);
const fixed = (value, places = 3) => Number(value).toFixed(places);
const scientific = value => Number(value).toExponential(3);

function error(message) { $("error").textContent = message; $("error").hidden = false; }
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}
function setView(number) {
  view = Math.max(1, Math.min(5, number));
  document.querySelectorAll(".view").forEach(el => { el.hidden = el.id !== `view-${view}`; });
  document.querySelectorAll("[data-view]").forEach(el => {
    const active = Number(el.dataset.view) === view;
    el.classList.toggle("active", active);
    if (active) el.setAttribute("aria-current", "step"); else el.removeAttribute("aria-current");
  });
  $("progress").textContent = `View ${view} of 5`;
}
function schemaBadges(container, data) {
  container.replaceChildren(...Object.entries(data).map(([name, row]) =>
    badge(`${names[name]}: ${row.accepted === row.total ? "PASS" : "REJECT"} (${row.accepted}/${row.total})`,
      row.accepted === row.total ? "good" : "bad")));
}
function table(headers, rows) {
  const el = node("table"), head = node("thead"), tr = node("tr"), body = node("tbody");
  headers.forEach(value => tr.append(node("th", value))); head.append(tr);
  rows.forEach(values => {
    const row = node("tr");
    values.forEach(value => {
      const cell = node("td");
      cell.append(value instanceof Node ? value : document.createTextNode(String(value)));
      row.append(cell);
    });
    body.append(row);
  });
  el.append(head, body); return el;
}
function renderState(data) {
  $("mode").textContent = data.anonymous ? "ANONYMOUS CUT" : "PUBLIC CUT";
  $("version").textContent = data.engine_version;
  const a = data.architecture;
  $("baseline-payload").textContent = JSON.stringify(a.baseline, null, 2);
  $("candidate-payload").textContent = JSON.stringify(a.candidate, null, 2);
  for (const [id, status] of [["baseline-http", a.baseline_status], ["candidate-http", a.candidate_status]]) {
    $(id).textContent = `${status} ${status === 200 ? "OK" : ""}`;
    $(id).className = `badge ${status === 200 ? "good" : "bad"}`;
  }
  $("baseline-prediction").textContent = a.baseline_prediction;
  $("prediction").textContent = a.prediction;
  schemaBadges($("schema-badges"), a.schemas);
  const b = data.benchmark;
  $("metric-cards").replaceChildren(...b.overall.map(row => {
    const card = node("article", undefined, "panel metric-card");
    card.append(node("div", names[row.detector], "metric-label"), node("strong", fixed(row.f1)),
      node("p", `F1 / ${row.exposed_positives} exposed faults + ${row.negative_trials} benign controls`, "caption"));
    return card;
  }));
  $("strata").replaceChildren(...b.strata.map(row => {
    const labels = {clear: "Clear faults", subtle: "Subtle faults", observability_bound: "Observability-bound"};
    const line = node("div", undefined, "stratum");
    line.append(node("span", labels[row.group]), node("strong", `${row.tp}/${row.exposed_positives}`));
    return line;
  }));
  $("complementarity").replaceChildren(table(["Recorded fault", "Strict", "SemDrift"],
    b.complementarity.map(row => [row.fault, ...["strict", "semdrift"].map(detector =>
      badge(row[detector].alert === "True" ? "Caught" : "Missed",
        row[detector].alert === "True" ? "good" : "quiet"))])));
  $("complementarity").append(node("p", "SD-DIST-009: sparse out-of-range risk = 1.5", "caption"));
  $("fpr").textContent = `${b.fpr.false_alarms}/${b.fpr.trials} observed alerts`;
  $("wilson").textContent = `95% Wilson CI: ${fixed(100 * Number(b.fpr.wilson_95_low), 2)} - ${fixed(100 * Number(b.fpr.wilson_95_high), 2)}%; not population FPR = 0.`;
  $("latency").textContent = `${fixed(b.latency.median_run_paired_delta_p50_ms, 2)} ms p50 / ${fixed(b.latency.median_run_paired_delta_p95_ms, 2)} ms p95`;
  const repro = data.reproducibility;
  $("install").textContent = repro.install; $("workflow").textContent = repro.workflow;
  $("artifact-links").replaceChildren();
  for (const [label, value] of [["Source", repro.github], ["Software DOI", repro.doi]]) {
    const line = node("div"); line.append(document.createTextNode(`${label}: `));
    if (!data.anonymous) {
      const link = node("a", value); link.href = value; link.target = "_blank"; link.rel = "noopener noreferrer";
      line.append(link);
    } else line.append(node("code", value));
    $("artifact-links").append(line);
  }
}
function svgElement(tag, attributes = {}, text) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.entries(attributes).forEach(([key, value]) => el.setAttribute(key, value));
  if (text !== undefined) el.textContent = text;
  return el;
}
function chart(result) {
  const svg = svgElement("svg", {viewBox: "0 0 700 230", role: "img"});
  if (result.scenario === "conditional") {
    svg.setAttribute("aria-label", "Mean risk score by status, baseline versus candidate");
    $("chart-title").textContent = "Mean risk score | status";
    result.groups.forEach((g, index) => {
      const y = 30 + index * 78;
      svg.append(svgElement("text", {x: 0, y: y + 15}, g.status));
      [["baseline", g.baseline_mean], ["candidate", g.candidate_mean]].forEach(([kind, mean], i) => {
        if (mean === null) return;
        svg.append(svgElement("rect", {x: 155, y: y + i * 24, width: mean * 390, height: 17, class: `${kind}-bar`}));
        svg.append(svgElement("text", {x: 165 + mean * 390, y: y + i * 24 + 14}, fixed(mean)));
      });
    });
    for (const tick of [0, .5, 1]) svg.append(svgElement("text", {x: 155 + tick * 390, y: 213}, tick));
    $("group-counts").textContent = result.groups.map(g =>
      `${g.status}: ${g.baseline_count} baseline / ${g.candidate_count} candidate`).join("   |   ");
  } else {
    svg.setAttribute("aria-label", "Subtotal histogram using shared bin edges and actual capture counts");
    $("chart-title").textContent = "Captured subtotal distributions";
    const h = result.histogram, max = Math.max(...h.baseline, ...h.candidate, 1);
    const width = 620 / h.baseline.length;
    svg.append(svgElement("line", {x1: 45, y1: 185, x2: 665, y2: 185, class: "axis"}));
    ["baseline", "candidate"].forEach((kind, group) => h[kind].forEach((count, i) => {
      const height = count / max * 153;
      svg.append(svgElement("rect", {x: 45 + i * width + group * width * .42, y: 185 - height,
        width: width * .38, height, class: `${kind}-bar`}));
    }));
    svg.append(svgElement("text", {x: 4, y: 28}, max));
    svg.append(svgElement("text", {x: 15, y: 188}, "0"));
    [0, Math.floor(h.edges.length / 2), h.edges.length - 1].forEach(i => {
      svg.append(svgElement("text", {x: 45 + i / (h.edges.length - 1) * 620, y: 215,
        "text-anchor": i === h.edges.length - 1 ? "end" : "start"}, fixed(h.edges[i], 1)));
    });
    $("group-counts").textContent = "Shared linear subtotal bins; vertical axis is response count.";
  }
  $("chart").classList.remove("empty"); $("chart").replaceChildren(svg);
}
function renderResult(result) {
  const r = result.report;
  const high = r.findings.some(f => f.severity === "high");
  $("score-status").className = `result-banner ${result.exit_code === 0 ? "good" : "bad"}`;
  $("score-status").textContent = `${r.status.toUpperCase()}${high ? " (HIGH)" : ""} / Exit ${result.exit_code} / ${r.baseline_samples} baseline + ${r.candidate_samples} candidate`;
  $("commands").textContent = result.commands.map(c => `$ ${c}`).join("\n");
  const evidence = r.findings.length ? r.findings : r.checks.filter(f =>
    f.rule === "numeric_distribution" && f.paths.includes("/subtotal"));
  $("evidence").classList.remove("empty");
  $("evidence").replaceChildren(table(["Field / condition", "KS D", "Norm. W", "p_bound", "Holm p"],
    evidence.slice(0, 3).map(f => [
      f.paths.join(" | ") + (f.context ? ` [${f.context}]` : ""),
      f.statistics.ks === undefined ? "--" : fixed(f.statistics.ks),
      f.statistics.normalized_wasserstein === undefined ? "--" : fixed(f.statistics.normalized_wasserstein),
      scientific(f.p_value), scientific(f.adjusted_p_value)
    ])));
  $("evidence").append(node("p", r.findings.length
    ? `Triggered rule: ${r.findings[0].rule}` : "No rule triggered for this comparison.", "caption"));
  schemaBadges($("score-schemas"), result.schemas);
  chart(result);
  $("run-id").textContent = `Fresh engine run: ${result.run_id}`;
  $("report-download").disabled = false;
}
function decode(text) {
  const named = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#x27;": "'"};
  return text.replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&amp;|&lt;|&gt;|&quot;|&#x27;/g, match => named[match]);
}
function inline(parent, text) {
  // Only formatter-emitted emphasis/code syntax is interpreted; never raw HTML.
  const pieces = text.split(/(<code>.*?<\/code>|\*\*.*?\*\*)/g);
  pieces.forEach(piece => {
    if (piece.startsWith("<code>")) parent.append(node("code", decode(piece.slice(6, -7))));
    else if (piece.startsWith("**") && piece.endsWith("**")) parent.append(node("strong", piece.slice(2, -2)));
    else parent.append(document.createTextNode(piece));
  });
}
function markdown(text) {
  const fragment = document.createDocumentFragment(), lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    if (line.startsWith("|")) {
      const rows = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        const cells = lines[i].split("|").slice(1, -1).map(s => s.trim());
        if (!cells.every(c => /^[-:]+$/.test(c))) rows.push(cells);
        i++;
      }
      i--;
      const el = node("table");
      rows.forEach((row, index) => {
        const tr = node("tr"); row.forEach(cell => { const td = node(index ? "td" : "th"); inline(td, cell); tr.append(td); });
        el.append(tr);
      });
      fragment.append(el);
    } else {
      const el = node(line.startsWith("## ") ? "h2" : "p");
      inline(el, line.startsWith("## ") ? line.slice(3) : line);
      fragment.append(el);
    }
  }
  $("markdown").replaceChildren(fragment);
}
function renderSummary(result) {
  markdown(result.markdown);
  $("job-badge").textContent = `EXIT ${result.exit_code} / ${result.exit_code ? "FAIL" : "PASS"}`;
  $("job-badge").className = `badge ${result.exit_code ? "bad" : "good"}`;
  $("summary-download").disabled = false;
}
function clearResult() {
  $("score-status").className = "result-banner neutral";
  $("score-status").textContent = "Not run yet. Each click executes a fresh CLI comparison.";
  $("commands").textContent = "No CLI output for this selection yet.";
  $("evidence").replaceChildren(node("p", "No scoring result yet.", "caption"));
  $("chart").replaceChildren(node("p", "No chart until scoring completes.", "caption"));
  $("score-schemas").replaceChildren(); $("group-counts").textContent = "";
  $("run-id").textContent = "No completed engine run for this selection.";
  $("report-download").disabled = true;
}
async function run(selected) {
  if (busy) return;
  busy = true; $("error").hidden = true; delete results[selected];
  if (selected === "unit") {
    $("markdown").replaceChildren(node("p", "Running the installed engine..."));
    $("summary-download").disabled = true;
    $("job-badge").textContent = "RUNNING"; $("job-badge").className = "badge quiet";
  }
  document.querySelectorAll(".run-button, [data-scenario]").forEach(b => { b.disabled = true; });
  if (selected === scenario) {
    clearResult();
    $("score-status").textContent = "Running real fit + score. No result asserted yet.";
  }
  $("run-button").textContent = "Fitting + scoring...";
  try {
    const result = await api("/api/score", {scenario: selected});
    results[selected] = result;
    if (selected === scenario) renderResult(result);
    if (selected === "unit") renderSummary(result);
  } catch (e) {
    error(e.message);
    if (selected === scenario) $("score-status").textContent = "Engine run failed. No successful decision.";
    if (selected === "unit") {
      $("markdown").replaceChildren(node("p", "Execution failed; no summary generated."));
      $("job-badge").textContent = "ERROR";
    }
  } finally {
    busy = false; $("run-button").textContent = "Run fit + score";
    document.querySelectorAll(".run-button, [data-scenario]").forEach(b => { b.disabled = false; });
  }
}
function download(filename, text, type) {
  const url = URL.createObjectURL(new Blob([text], {type})), a = node("a");
  a.href = url; a.download = filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
document.querySelectorAll("[data-view]").forEach(b => b.addEventListener("click", () => setView(Number(b.dataset.view))));
document.querySelectorAll("[data-scenario]").forEach(b => b.addEventListener("click", () => {
  scenario = b.dataset.scenario;
  document.querySelectorAll("[data-scenario]").forEach(tab => tab.classList.toggle("selected", tab === b));
  if (results[scenario]) renderResult(results[scenario]); else clearResult();
}));
document.addEventListener("keydown", event => {
  if ($("live-dialog").open || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
  if (/^[1-5]$/.test(event.key)) setView(Number(event.key));
  else if (event.key === "ArrowRight") setView(view + 1);
  else if (event.key === "ArrowLeft") setView(view - 1);
});
$("run-button").addEventListener("click", () => run(scenario));
$("summary-run").addEventListener("click", () => run("unit"));
$("report-download").addEventListener("click", () => {
  if (results[scenario]) download("report.json", JSON.stringify(results[scenario].report, null, 2), "application/json");
});
$("summary-download").addEventListener("click", () => {
  if (results.unit) download("summary.md", results.unit.markdown, "text/markdown");
});
$("live-button").addEventListener("click", async () => {
  $("live-button").disabled = true;
  try {
    const result = await api("/api/live", {});
    $("live-status").textContent = result.message;
    if (result.available) { $("live-payload").textContent = JSON.stringify(result.payload, null, 2); $("live-dialog").showModal(); }
  } catch (e) { error(e.message); }
  finally { $("live-button").disabled = false; }
});
$("close-live").addEventListener("click", () => $("live-dialog").close());
document.querySelectorAll("[data-copy]").forEach(button => button.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($(button.dataset.copy).textContent);
    $("copy-status").textContent = "Copied.";
  } catch { $("copy-status").textContent = "Clipboard unavailable; select and copy the displayed text."; }
}));
api("/api/state").then(data => { state = data; renderState(data); }).catch(e => error(e.message));
