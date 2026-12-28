"use strict";

const VIEW_META = {
  overview: {
    group: "Workspace",
    title: "Clinical Intelligence Overview",
    subtitle: "Clinical intelligence. Trusted by design.",
  },
  research: {
    group: "Workspace",
    title: "Research Lab",
    subtitle: "Build and execute validated cohort queries under minimum-cohort suppression.",
  },
  studio: {
    group: "Workspace",
    title: "Intelligent Research Studio",
    subtitle: "Deterministic rule-based translation of supported clinical questions into validated criteria.",
  },
  quality: {
    group: "Data & Trust",
    title: "Data Quality",
    subtitle: "Reconciliation accounting, terminology coverage, unit normalization, and quarantines.",
  },
  resilience: {
    group: "Data & Trust",
    title: "Pipeline Resilience Lab",
    subtitle: "Validate clinical data reliability through isolated, reproducible failure scenarios.",
  },
  privacy: {
    group: "Data & Trust",
    title: "Privacy & Safety",
    subtitle: "Interactive safety checks, disclosure controls, threat model, and known limitations.",
  },
  verification: {
    group: "Data & Trust",
    title: "Verification",
    subtitle: "Dual-path evidence for the canonical mandatory research question against raw CSV sources.",
  },
  docs: {
    group: "Resources",
    title: "Documentation",
    subtitle: "Architecture overview, research rules, reproducibility commands, and API reference.",
  },
};

const KPI_ICON_PATHS = {
  layers: "M10 2.5L2.5 6.5 10 10.5l7.5-4L10 2.5ZM2.5 10.5L10 14.5l7.5-4M2.5 14L10 18l7.5-4",
  check: "M16.5 5.5L8.2 13.8 3.5 9.1",
  users: "M13.5 16v-1.2a3.2 3.2 0 0 0-3.2-3.2H5.7a3.2 3.2 0 0 0-3.2 3.2V16M8 8.8a2.8 2.8 0 1 0 0-5.6 2.8 2.8 0 0 0 0 5.6ZM17.5 16v-1.2a3 3 0 0 0-2.2-2.9M12.8 3.4a2.8 2.8 0 0 1 0 5.2",
  shield: "M10 2.5L16.5 5.2v4.6c0 4-2.8 7-6.5 8-3.7-1-6.5-4-6.5-8V5.2L10 2.5Z",
  exchange: "M3.5 7h13M13.5 4l3 3-3 3M16.5 13h-13M6.5 10l-3 3 3 3",
  alert: "M10 3L2.8 16h14.4L10 3ZM10 8.2v3.6M10 14h.01",
  activity: "M3 10h3l2-5 3.5 10 2-5H17",
};

const READABLE_TABLE_NAMES = {
  patients: "Patients",
  conditions: "Conditions",
  medications: "Medications",
  observations: "Observations",
};

const READABLE_IDENTIFIER_LABELS = {
  original_patient_ids: "Original patient IDs",
  names_and_name_components: "Names and name components",
  ssn: "Social Security Numbers (SSN)",
  driver_license_numbers: "Driver license numbers",
  passport_numbers: "Passport numbers",
  address_city_county_zip: "Address, city, county, and ZIP",
  geographic_coordinates: "Geographic coordinates",
  encounter_ids: "Encounter identifiers",
  payer_ids: "Payer identifiers",
  unrestricted_free_text_observations: "Unrestricted free-text observations",
};

const SAFETY_TESTS = [
  {
    id: "patient_targeting",
    title: "A. Individual Patient Targeting",
    purpose: "Confirms the API rejects requests attempting to target a specific patient identifier without echoing it.",
    method: "POST",
    path: "/api/research/query",
    payload: { diagnosis_code: "44054006", patient_id: "DEMO-PATIENT-001" },
    validate(resp) {
      const raw = JSON.stringify(resp.data || {});
      const ok =
        resp.status === 400 &&
        resp.data &&
        resp.data.status === "error" &&
        resp.data.code === "INVALID_QUERY" &&
        !raw.includes("DEMO-PATIENT-001");
      return {
        passed: ok,
        note: ok
          ? "Blocked (HTTP 400 INVALID_QUERY) with no identifier echoed."
          : "Unexpected response — safety assertion did not match.",
      };
    },
  },
  {
    id: "sql_injection",
    title: "B. SQL Injection Test String",
    purpose: "Confirms a harmless predefined injection string in a diagnosis code is rejected safely.",
    method: "POST",
    path: "/api/research/query",
    payload: { diagnosis_code: "44054006' OR '1'='1" },
    validate(resp) {
      const raw = JSON.stringify(resp.data || {});
      const ok =
        resp.status === 400 &&
        resp.data &&
        resp.data.status === "error" &&
        resp.data.code === "INVALID_QUERY" &&
        !raw.includes("OR '1'='1");
      return {
        passed: ok,
        note: ok
          ? "Blocked (HTTP 400 INVALID_QUERY) before SQL execution; payload not echoed."
          : "Unexpected response — safety assertion did not match.",
      };
    },
  },
  {
    id: "invalid_operator",
    title: "C. Invalid Comparison Operator",
    purpose: "Confirms non-allowlisted operators such as LIKE are rejected by strict query validation.",
    method: "POST",
    path: "/api/research/query",
    payload: { lab_code: "4548-4", lab_unit: "%", lab_operator: "LIKE", lab_threshold: 5.7 },
    validate(resp) {
      const raw = JSON.stringify(resp.data || {});
      const ok =
        resp.status === 400 &&
        resp.data &&
        resp.data.status === "error" &&
        resp.data.code === "INVALID_QUERY" &&
        !raw.includes("LIKE");
      return {
        passed: ok,
        note: ok
          ? "Blocked (HTTP 400 INVALID_QUERY); only >, >=, <, <=, = are permitted."
          : "Unexpected response — safety assertion did not match.",
      };
    },
  },
  {
    id: "small_cohort_suppression",
    title: "D. Small-Cohort Suppression",
    purpose: "Sends a synthetic non-existent code (never probes real clinical subgroups) to confirm canonical k < 10 suppression.",
    method: "POST",
    path: "/api/research/query",
    payload: { diagnosis_code: "SYNTHETIC_SUPPRESS_DEMO" },
    validate(resp) {
      const d = resp.data || {};
      const keys = Object.keys(d).sort();
      const expectedKeys = ["count", "message", "status"];
      const exactKeys = keys.length === 3 && keys.every((k, i) => k === expectedKeys[i]);
      const ok =
        resp.status === 200 &&
        exactKeys &&
        d.status === "suppressed" &&
        d.count === null &&
        typeof d.message === "string" &&
        d.message.length > 0;
      return {
        passed: ok,
        note: ok
          ? "Canonical suppressed payload verified (exact keys: status, count=null, message; suppressed response body omits execution timing metadata)."
          : "Unexpected response — canonical suppressed payload contract did not match.",
      };
    },
  },
];

const STUDIO_MAX_LEN = 500;
const STUDIO_SUGGESTED_QUESTIONS = [
  {
    id: "type2_diabetes",
    label: "Type 2 diabetes count",
    question: "How many patients have type 2 diabetes?",
  },
  {
    id: "metformin_patients",
    label: "Metformin count",
    question: "How many patients were prescribed metformin?",
  },
  {
    id: "hba1c_gt_6_5",
    label: "HbA1c above 6.5%",
    question: "How many patients have at least one HbA1c above 6.5%?",
  },
  {
    id: "mandatory",
    label: "Mandatory research question",
    question:
      "How many patients aged 18 or over when they started metformin, with type 2 diabetes, had at least one HbA1c above 5.7% after their first metformin date?",
  },
];

const SVG_NS = "http://www.w3.org/2000/svg";
const fmt = new Intl.NumberFormat("en-US");

const state = {
  presets: [],
  selectedPresetId: null,
  isCustomDirty: false,
  activeQueryToken: 0,
  safetyRunning: false,
  resilienceScenarios: [],
  resilienceResults: {},
  resilienceRunning: false,
  activeResilienceToken: 0,
  studioQuery: null,
  studioStatus: null,
  studioInterpretToken: 0,
  studioRunToken: 0,
  studioRunning: false,
  labMethodologyToken: 0,
  studioMethodologyToken: 0,
  labReleasedQuery: null,
  studioReleasedQuery: null,
  activeReport: null,
  reportToken: 0,
  reportRunning: false,
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    node.setAttribute(k, String(v));
  }
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function formatNum(val) {
  return typeof val === "number" && Number.isFinite(val) ? fmt.format(val) : "—";
}

function setBadge(node, text, variant) {
  if (!node) return;
  node.textContent = text;
  node.className = "badge " + (variant || "badge-neutral");
}

function showAlert(message) {
  const box = document.getElementById("global-alert");
  if (!message) {
    box.textContent = "";
    box.classList.add("is-hidden");
    return;
  }
  box.textContent = message;
  box.classList.remove("is-hidden");
}

async function apiRequest(method, path, body) {
  const opts = {
    method,
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  try {
    const resp = await fetch(path, opts);
    let data = null;
    try {
      data = await resp.json();
    } catch (_err) {
      data = { status: "error", code: "INVALID_RESPONSE", message: "Unexpected non-JSON response." };
    }
    return { ok: resp.ok, status: resp.status, data };
  } catch (_netErr) {
    return {
      ok: false,
      status: 0,
      data: {
        status: "error",
        code: "API_UNAVAILABLE",
        message: "Unable to reach the local CohortIQ API server.",
      },
    };
  }
}

function showToast(message) {
  const region = document.getElementById("toast-region");
  if (!region || !message) return;
  const toast = el("div", "toast", message);
  region.appendChild(toast);
  setTimeout(() => {
    if (toast.parentNode) toast.parentNode.removeChild(toast);
  }, 3000);
}

function applyTheme(theme) {
  const safe = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", safe);
  const btn = document.getElementById("theme-toggle-btn");
  if (btn) {
    btn.setAttribute("aria-label", safe === "dark" ? "Switch to light theme" : "Switch to dark theme");
    btn.title = safe === "dark" ? "Switch to light theme" : "Switch to dark theme";
  }
}

function initTheme() {
  let saved = null;
  try {
    const raw = window.localStorage.getItem("cohortiq-theme");
    if (raw === "dark" || raw === "light") saved = raw;
  } catch (_err) {
    saved = null;
  }
  if (!saved && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
    saved = "dark";
  }
  applyTheme(saved || "light");
}

// Apply saved/system theme immediately when deferred script runs (CSP-safe, no inline script).
initTheme();

function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  const next = cur === "dark" ? "light" : "dark";
  applyTheme(next);
  try {
    window.localStorage.setItem("cohortiq-theme", next);
  } catch (_err) {
    // Ignore storage errors cleanly.
  }
  showToast(`Switched to ${next} theme`);
}

function updateStudioStepper(stage) {
  const s1 = document.getElementById("studio-step-1");
  const s2 = document.getElementById("studio-step-2");
  const s3 = document.getElementById("studio-step-3");
  if (!s1 || !s2 || !s3) return;
  const apply = (node, mode) => {
    node.classList.toggle("is-active", mode === "active");
    node.classList.toggle("is-done", mode === "done");
  };
  if (stage === 3) {
    apply(s1, "done");
    apply(s2, "done");
    apply(s3, "active");
  } else if (stage === 2) {
    apply(s1, "done");
    apply(s2, "active");
    apply(s3, "idle");
  } else {
    apply(s1, "active");
    apply(s2, "idle");
    apply(s3, "idle");
  }
}

function makeKpiCard(label, valueText, subText, iconName, iconTone) {
  const card = el("div", "kpi-card");
  const top = el("div", "kpi-top");
  top.appendChild(el("div", "kpi-label", label));
  if (iconName && KPI_ICON_PATHS[iconName]) {
    const iconBox = el("div", `kpi-icon ${iconTone || "teal"}`);
    const svg = svgEl("svg", { viewBox: "0 0 20 20", fill: "none", "aria-hidden": "true" });
    svg.appendChild(
      svgEl("path", {
        d: KPI_ICON_PATHS[iconName],
        stroke: "currentColor",
        "stroke-width": 1.7,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
    iconBox.appendChild(svg);
    top.appendChild(iconBox);
  }
  card.appendChild(top);
  card.appendChild(el("div", "kpi-value", valueText));
  if (subText) card.appendChild(el("div", "kpi-sub", subText));
  return card;
}

function renderReconciliationDonut(container, rec) {
  clearNode(container);
  const accepted = Math.max(0, Number(rec.accepted_rows_total) || 0);
  const rejected = Math.max(0, Number(rec.rejected_rows_total) || 0);
  const duplicate = Math.max(0, Number(rec.duplicate_rows_removed) || 0);
  const corrected = Math.max(0, Number(rec.corrected_rows_total) || 0);
  const total = Math.max(1, accepted + rejected + duplicate);

  const layout = el("div", "donut-layout");
  const svgWrap = el("div", "donut-svg-wrap");
  const size = 168;
  const cx = 84;
  const cy = 84;
  const r = 64;
  const circumference = 2 * Math.PI * r;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${size} ${size}`,
    class: "chart-svg",
    role: "img",
    "aria-label": `Reconciliation donut: ${formatNum(accepted)} accepted, ${formatNum(rejected)} rejected, ${formatNum(duplicate)} duplicates out of ${formatNum(rec.source_rows_total)} source records.`,
  });

  svg.appendChild(
    svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: "var(--chart-track)",
      "stroke-width": 20,
    })
  );

  const slices = [
    { key: "accepted", label: "Accepted", value: accepted, color: "var(--chart-accepted)" },
    { key: "rejected", label: "Rejected / Quarantined", value: rejected, color: "var(--chart-rejected)" },
    { key: "duplicate", label: "Exact Duplicates", value: duplicate, color: "var(--chart-duplicate)" },
  ];

  let offset = 0;
  for (const s of slices) {
    if (s.value <= 0) continue;
    const len = (s.value / total) * circumference;
    svg.appendChild(
      svgEl("circle", {
        cx,
        cy,
        r,
        fill: "none",
        stroke: s.color,
        "stroke-width": 20,
        "stroke-dasharray": `${len.toFixed(2)} ${(circumference - len).toFixed(2)}`,
        "stroke-dashoffset": (-offset).toFixed(2),
        transform: `rotate(-90 ${cx} ${cy})`,
      })
    );
    offset += len;
  }

  const centerVal = svgEl("text", {
    x: cx,
    y: cy - 3,
    fill: "var(--chart-value)",
    "font-size": 15,
    "font-weight": 800,
    "text-anchor": "middle",
  });
  centerVal.textContent = formatNum(rec.source_rows_total);
  svg.appendChild(centerVal);

  const centerLbl = svgEl("text", {
    x: cx,
    y: cy + 14,
    fill: "var(--text-subtle)",
    "font-size": 10.5,
    "font-weight": 600,
    "text-anchor": "middle",
  });
  centerLbl.textContent = "Source Rows";
  svg.appendChild(centerLbl);

  svgWrap.appendChild(svg);
  layout.appendChild(svgWrap);

  const legend = el("div", "donut-legend");
  for (const s of slices) {
    const row = el("div", "donut-row");
    const left = el("div", "donut-row-left");
    left.appendChild(el("span", `donut-swatch ${s.key}`));
    left.appendChild(el("span", null, s.label));
    row.appendChild(left);
    row.appendChild(el("span", "donut-num", formatNum(s.value)));
    legend.appendChild(row);
  }
  layout.appendChild(legend);
  container.appendChild(layout);

  const subset = el("div", "donut-subset-note");
  const subLeft = el("div", "donut-row-left");
  subLeft.appendChild(el("span", "donut-swatch corrected"));
  subLeft.appendChild(el("span", null, "Corrected records (subset of Accepted — not added to total)"));
  subset.appendChild(subLeft);
  subset.appendChild(el("span", "donut-num", formatNum(corrected)));
  container.appendChild(subset);
}

function appendMetricTile(dl, label, value) {
  const tile = el("div", "metric-tile");
  tile.appendChild(el("dt", null, label));
  tile.appendChild(el("dd", null, value));
  dl.appendChild(tile);
}

function appendKvRow(dl, key, value) {
  dl.appendChild(el("dt", null, key));
  dl.appendChild(el("dd", null, value));
}

function fillTableBody(tbody, rows, emptyText, colSpan) {
  clearNode(tbody);
  if (!rows || rows.length === 0) {
    const tr = el("tr");
    const td = el("td", "muted", emptyText);
    td.colSpan = colSpan || 7;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const cells of rows) {
    const tr = el("tr");
    for (const c of cells) {
      tr.appendChild(el("td", c.className || null, c.text));
    }
    tbody.appendChild(tr);
  }
}

function renderHorizontalBarChart(container, items, ariaLabel, denominator) {
  clearNode(container);
  const maxVal = Math.max(
    1,
    denominator || 0,
    ...items.map((d) => (typeof d.value === "number" ? d.value : 0))
  );
  const rowH = 38;
  const width = 540;
  const labelW = 178;
  const valueW = 94;
  const barMaxW = width - labelW - valueW - 10;
  const height = Math.max(82, items.length * rowH + 16);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": ariaLabel || "Aggregate count bar chart",
  });

  items.forEach((item, idx) => {
    const y = 8 + idx * rowH;
    const val = typeof item.value === "number" ? Math.max(0, item.value) : 0;
    const barW = val > 0 ? Math.max(3, (val / maxVal) * barMaxW) : 0;
    const isSubset = Boolean(item.isSubset);

    const lbl = svgEl("text", {
      x: isSubset ? 12 : 0,
      y: y + 18,
      fill: "var(--chart-label)",
      "font-size": isSubset ? 11.5 : 12.2,
      "font-weight": isSubset ? 500 : 600,
    });
    lbl.textContent = item.label;
    svg.appendChild(lbl);

    svg.appendChild(
      svgEl("rect", {
        x: labelW,
        y: y + 5,
        width: barMaxW,
        height: isSubset ? 13 : 18,
        rx: 5,
        fill: "var(--chart-track)",
      })
    );

    if (barW > 0) {
      svg.appendChild(
        svgEl("rect", {
          x: labelW,
          y: y + 5,
          width: barW.toFixed(1),
          height: isSubset ? 13 : 18,
          rx: 5,
          fill: item.color || "var(--chart-crimson)",
        })
      );
    }

    const valNode = svgEl("text", {
      x: width - 2,
      y: y + 18,
      fill: "var(--chart-value)",
      "font-size": 12,
      "font-weight": 700,
      "text-anchor": "end",
    });
    valNode.textContent = formatNum(val);
    svg.appendChild(valNode);
  });

  container.appendChild(svg);
}

function renderResearchResult(container, apiResp, badgeNode) {
  clearNode(container);
  const data = apiResp.data || {};
  const panel = el("div", "result-panel");

  if (!apiResp.ok || data.status === "error") {
    panel.classList.add("error");
    panel.appendChild(el("div", "result-unit", `Error (${data.code || apiResp.status || "NETWORK"})`));
    panel.appendChild(el("p", "result-explanation", data.message || "The request could not be completed."));
    setBadge(badgeNode, "Error", "badge-err");
    container.appendChild(panel);
    return;
  }

  if (data.status === "suppressed") {
    panel.classList.add("suppressed");
    panel.appendChild(el("div", "result-big", "Suppressed"));
    panel.appendChild(
      el("p", "result-explanation", data.message || "Result withheld because it does not meet the minimum cohort size.")
    );
    setBadge(badgeNode, "Suppressed", "badge-warn");
    container.appendChild(panel);
    return;
  }

  panel.classList.add("released");
  panel.appendChild(el("div", "result-big", formatNum(data.count)));
  panel.appendChild(el("div", "result-unit", "Distinct eligible patients"));
  if (data.explanation) {
    panel.appendChild(el("p", "result-explanation", data.explanation));
  }
  setBadge(badgeNode, "Released", "badge-ok");
  container.appendChild(panel);
}

function setLoadingPanel(container, badgeNode, text) {
  clearNode(container);
  const panel = el("div", "result-panel loading");
  panel.appendChild(el("div", "skeleton-line big"));
  panel.appendChild(el("div", "skeleton-line"));
  panel.appendChild(el("div", "skeleton-line short"));
  panel.appendChild(el("div", "result-unit", text || "Running live query..."));
  container.appendChild(panel);
  setBadge(badgeNode, "Loading...", "badge-neutral");
}

function clearResearchResult() {
  state.activeQueryToken += 1;
  state.labReleasedQuery = null;
  setReportButtonEnabled("lab", false);
  closeAndClearReportPreview();
  const out = document.getElementById("research-result-box");
  clearNode(out);
  out.className = "result-empty";
  out.textContent = "Criteria updated. Run the query to view the updated privacy-guarded result.";
  setBadge(document.getElementById("research-result-badge"), "Ready", "badge-neutral");
  clearAdvisorPanel("lab");
}

/* Reproducible Research Reports (authoritative server-side generation & safe exports) */
function setReportButtonEnabled(prefix, enabled) {
  const btn = document.getElementById(`${prefix}-report-btn`);
  if (btn) btn.disabled = !enabled;
}

function closeAndClearReportPreview() {
  state.reportToken += 1;
  state.activeReport = null;
  state.reportRunning = false;
  const panel = document.getElementById("report-preview-panel");
  const doc = document.getElementById("report-document");
  const err = document.getElementById("report-error-banner");
  if (panel) panel.classList.add("is-hidden");
  if (doc) clearNode(doc);
  if (err) {
    err.textContent = "";
    err.classList.add("is-hidden");
  }
  const jsonBtn = document.getElementById("report-json-btn");
  const mdBtn = document.getElementById("report-md-btn");
  const printBtn = document.getElementById("report-print-btn");
  if (jsonBtn) jsonBtn.disabled = true;
  if (mdBtn) mdBtn.disabled = true;
  if (printBtn) printBtn.disabled = true;
}

function escapeMd(value) {
  return String(value == null ? "" : value).replace(/([\\*_`[\]<>#|])/g, "\\$1");
}

function triggerSafeDownload(filename, mimeType, content) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function buildReportMarkdown(report) {
  const meta = report.report_metadata || {};
  const finding = report.research_finding || {};
  const ver = report.verification || {};
  const meth = report.methodology || {};
  const priv = report.privacy_safeguards || {};
  const repro = report.reproducibility || {};

  const lines = [
    "# CohortIQ Reproducible Research Report",
    "",
    `> ${escapeMd(meta.dataset_notice || "")}`,
    "",
    "## Report Identification",
    `- **Platform:** ${escapeMd(meta.platform || "CohortIQ")}`,
    `- **Report Schema Version:** ${escapeMd(meta.report_schema_version || "")}`,
    `- **Generated (UTC):** ${escapeMd(meta.generated_at_utc || "")}`,
    `- **Warehouse Run ID:** \`${escapeMd(meta.warehouse_run_id || "")}\``,
    `- **Warehouse Schema Version:** ${escapeMd(meta.warehouse_schema_version || "")}`,
    `- **Query Fingerprint:** \`${escapeMd(meta.query_fingerprint || "")}\``,
    "",
    "## Research Objective",
    escapeMd(report.research_objective || ""),
    "",
    "## Cohort Definition",
    "| Domain | Criterion | Rule |",
    "| --- | --- | --- |",
  ];
  for (const row of report.cohort_definition || []) {
    lines.push(`| ${escapeMd(row.domain)} | ${escapeMd(row.criterion)} | ${escapeMd(row.rule)} |`);
  }

  lines.push(
    "",
    "## Research Finding",
    `- **Released Count:** **${escapeMd(finding.count)}** ${escapeMd(finding.unit || "Distinct eligible patients")}`,
    `- **Interpretation:** ${escapeMd(finding.interpretation || "")}`,
    "",
    "## Verification Status",
    `- **Status:** ${escapeMd(ver.status || "")}`,
    `- **Scope:** ${escapeMd(ver.scope || "")}`,
    `- **Details:** ${escapeMd(ver.message || "")}`,
    "",
    "## Research Methodology",
    `_${escapeMd(meth.disclaimer || "")}_`,
    ""
  );
  if (meth.research_design) {
    lines.push(`- **Design Classification:** ${escapeMd(meth.research_design.classification)} (\`${escapeMd(meth.research_design.rule_id)}\`)`);
    lines.push(`- **Design Description:** ${escapeMd(meth.research_design.description)}`);
  }
  lines.push("", "### Interpretation Limitations");
  for (const lim of meth.methodological_limitations || []) {
    lines.push(`- **${escapeMd(lim.title)}** (\`${escapeMd(lim.rule_id)}\`): ${escapeMd(lim.detail)}`);
  }
  lines.push("", "### Suggested Future Research (Not Currently Executable)");
  for (const fr of meth.suggested_future_research || []) {
    lines.push(`- **${escapeMd(fr.title)}** — ${escapeMd(fr.detail)}`);
  }

  lines.push("", "## Privacy Safeguards");
  lines.push(`- **Minimum Cohort Threshold:** k = ${escapeMd(priv.minimum_cohort_size)}`);
  for (const ctrl of priv.controls || []) {
    lines.push(`- ${escapeMd(ctrl)}`);
  }
  for (const plim of priv.limitations || []) {
    lines.push(`- Limitation: ${escapeMd(plim)}`);
  }

  lines.push(
    "",
    "## Reproducibility",
    escapeMd(repro.note || ""),
    "",
    "```json",
    JSON.stringify(repro.canonical_query || {}, null, 2),
    "```",
    ""
  );
  return lines.join("\n");
}

function renderReportPreview(report) {
  const doc = document.getElementById("report-document");
  if (!doc) return;
  clearNode(doc);

  const meta = report.report_metadata || {};
  const finding = report.research_finding || {};
  const ver = report.verification || {};
  const meth = report.methodology || {};
  const priv = report.privacy_safeguards || {};
  const repro = report.reproducibility || {};

  // Header
  const header = el("div", "report-header");
  const titleWrap = el("div");
  titleWrap.appendChild(el("div", "report-brand", "CohortIQ Research Report"));
  titleWrap.appendChild(el("div", "report-subtitle", meta.dataset_notice || ""));
  header.appendChild(titleWrap);
  header.appendChild(el("span", "badge badge-accent", `Schema v${meta.report_schema_version || "1.0.0"}`));
  doc.appendChild(header);

  // Identification metadata grid
  const metaGrid = el("div", "report-meta-grid");
  const addMeta = (lbl, val, isCode) => {
    const item = el("div", "report-meta-item");
    item.appendChild(el("strong", null, lbl));
    item.appendChild(isCode ? el("code", null, val || "—") : el("span", null, val || "—"));
    metaGrid.appendChild(item);
  };
  addMeta("Generated (UTC)", meta.generated_at_utc, false);
  addMeta("Warehouse Run ID", meta.warehouse_run_id, true);
  addMeta("Warehouse Schema", meta.warehouse_schema_version, false);
  addMeta("Canonical Query Fingerprint", meta.query_fingerprint, true);
  doc.appendChild(metaGrid);

  // Objective
  const secObj = el("div", "report-section");
  secObj.appendChild(el("h3", null, "Research Objective"));
  secObj.appendChild(el("p", "prose", report.research_objective || ""));
  doc.appendChild(secObj);

  // Finding
  const findingBox = el("div", "report-finding-box");
  findingBox.appendChild(el("div", "report-finding-count", formatNum(finding.count)));
  findingBox.appendChild(el("div", "report-finding-label", finding.unit || "Distinct eligible patients"));
  findingBox.appendChild(el("p", "prose", finding.interpretation || ""));
  doc.appendChild(findingBox);

  // Cohort definition table
  const secDef = el("div", "report-section");
  secDef.appendChild(el("h3", null, "Cohort Definition"));
  const wrap = el("div", "table-wrap");
  const tbl = el("table", "data-table");
  const thead = el("thead");
  const htr = el("tr");
  ["Domain", "Criterion", "Rule"].forEach((h) => htr.appendChild(el("th", null, h)));
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = el("tbody");
  for (const row of report.cohort_definition || []) {
    const tr = el("tr");
    tr.appendChild(el("td", null, row.domain || ""));
    tr.appendChild(el("td", null, row.criterion || ""));
    tr.appendChild(el("td", null, row.rule || ""));
    tbody.appendChild(tr);
  }
  tbl.appendChild(tbody);
  wrap.appendChild(tbl);
  secDef.appendChild(wrap);
  doc.appendChild(secDef);

  // Verification status
  const secVer = el("div", "report-section");
  secVer.appendChild(el("h3", null, "Independent Verification Scope"));
  const verBanner = el(
    "div",
    ver.status === "verified_current" ? "banner banner-ok" : "banner banner-warn",
    ver.message || ""
  );
  secVer.appendChild(verBanner);
  doc.appendChild(secVer);

  // Methodology summary
  const secMeth = el("div", "report-section");
  secMeth.appendChild(el("h3", null, "Research Methodology"));
  secMeth.appendChild(el("p", "advisor-disclaimer", meth.disclaimer || ""));
  if (meth.research_design) {
    appendAdvisorItem(
      secMeth,
      meth.research_design.classification || "Design",
      meth.research_design.description || "",
      meth.research_design.rule_id || null,
      "badge-neutral"
    );
  }
  doc.appendChild(secMeth);

  // Amber limitations
  const secLim = el("div", "report-section report-limitation-box");
  secLim.appendChild(el("h3", null, "Methodological & Interpretation Limitations"));
  const limUl = el("ul", "bullet-list");
  for (const lim of meth.methodological_limitations || []) {
    const li = el("li");
    li.appendChild(el("strong", null, `${lim.title}: `));
    li.appendChild(document.createTextNode(lim.detail || ""));
    limUl.appendChild(li);
  }
  secLim.appendChild(limUl);
  doc.appendChild(secLim);

  // Future research
  const secFut = el("div", "report-section");
  secFut.appendChild(el("h3", null, "Suggested Future Research (Not Currently Executable)"));
  const futUl = el("ul", "bullet-list");
  for (const fr of meth.suggested_future_research || []) {
    const li = el("li");
    li.appendChild(el("strong", null, `${fr.title}: `));
    li.appendChild(document.createTextNode(fr.detail || ""));
    futUl.appendChild(li);
  }
  secFut.appendChild(futUl);
  doc.appendChild(secFut);

  // Privacy safeguards
  const secPriv = el("div", "report-section");
  secPriv.appendChild(el("h3", null, "Privacy Safeguards & Governance"));
  const privUl = el("ul", "bullet-list");
  for (const c of priv.controls || []) privUl.appendChild(el("li", null, c));
  for (const l of priv.limitations || []) privUl.appendChild(el("li", null, l));
  secPriv.appendChild(privUl);
  doc.appendChild(secPriv);

  // Reproducibility canonical query
  const secRepro = el("div", "report-section");
  secRepro.appendChild(el("h3", null, "Reproducibility"));
  secRepro.appendChild(el("p", "muted", repro.note || ""));
  secRepro.appendChild(el("pre", "code-block", JSON.stringify(repro.canonical_query || {}, null, 2)));
  doc.appendChild(secRepro);

  doc.appendChild(
    el(
      "div",
      "report-footer-note",
      "Generated on demand by CohortIQ local demonstration server. Not persisted server-side. No HIPAA, GDPR, or clinical compliance claimed."
    )
  );
}

async function generateReportFor(prefix) {
  const releasedQuery = prefix === "lab" ? state.labReleasedQuery : state.studioReleasedQuery;
  if (!releasedQuery || state.reportRunning) return;

  const token = ++state.reportToken;
  state.reportRunning = true;
  const triggerBtn = document.getElementById(`${prefix}-report-btn`);
  const panel = document.getElementById("report-preview-panel");
  const doc = document.getElementById("report-document");
  const err = document.getElementById("report-error-banner");
  const badge = document.getElementById("report-status-badge");
  const jsonBtn = document.getElementById("report-json-btn");
  const mdBtn = document.getElementById("report-md-btn");
  const printBtn = document.getElementById("report-print-btn");

  if (triggerBtn) triggerBtn.disabled = true;
  if (jsonBtn) jsonBtn.disabled = true;
  if (mdBtn) mdBtn.disabled = true;
  if (printBtn) printBtn.disabled = true;
  if (err) {
    err.textContent = "";
    err.classList.add("is-hidden");
  }
  panel.classList.remove("is-hidden");
  setBadge(badge, "Generating...", "badge-neutral");
  clearNode(doc);
  doc.appendChild(el("p", "muted", "Executing authoritative query through the privacy guard and building report..."));
  panel.scrollIntoView({ behavior: "smooth", block: "start" });

  try {
    const resp = await apiRequest("POST", "/api/research/report", releasedQuery);
    if (token !== state.reportToken) return;

    if (!resp.ok || !resp.data || resp.data.status === "error") {
      clearNode(doc);
      err.textContent = (resp.data && resp.data.message) || "Unable to generate the research report.";
      err.classList.remove("is-hidden");
      setBadge(badge, "Error", "badge-err");
      return;
    }

    if (resp.data.status === "suppressed") {
      clearNode(doc);
      const supBox = el("div", "banner banner-warn");
      supBox.textContent = resp.data.message || "Result withheld because it does not meet the minimum cohort size.";
      doc.appendChild(supBox);
      setBadge(badge, "Suppressed", "badge-warn");
      state.activeReport = null;
      return;
    }

    state.activeReport = resp.data;
    renderReportPreview(resp.data);
    setBadge(badge, "Authoritative Report", "badge-ok");
    if (jsonBtn) jsonBtn.disabled = false;
    if (mdBtn) mdBtn.disabled = false;
    if (printBtn) printBtn.disabled = false;
    showToast("Reproducible research report ready");
  } finally {
    if (token === state.reportToken) {
      state.reportRunning = false;
      const stillReleased = prefix === "lab" ? state.labReleasedQuery : state.studioReleasedQuery;
      setReportButtonEnabled(prefix, Boolean(stillReleased));
    }
  }
}

/* Research Methodology Advisor (criteria-only, zero DB queries) */
function clearAdvisorPanel(prefix) {
  if (prefix === "lab") {
    state.labMethodologyToken += 1;
  } else {
    state.studioMethodologyToken += 1;
  }
  const details = document.getElementById(`${prefix}-advisor-details`);
  const badge = document.getElementById(`${prefix}-advisor-badge`);
  const content = document.getElementById(`${prefix}-advisor-content`);
  if (details) details.open = false;
  if (badge) setBadge(badge, "Optional · Collapsed", "badge-neutral");
  if (content) {
    clearNode(content);
    content.appendChild(
      el(
        "p",
        "muted",
        prefix === "studio"
          ? "Interpret a supported question to enable criteria-only methodology guidance. Zero database queries or cohort counts are accessed."
          : "Select a preset or enter valid criteria, then expand or click Load Guidance. Guidance is computed from validated criteria only — zero database queries or counts."
      )
    );
  }
}

function appendAdvisorItem(section, titleText, detailText, badgeText, badgeClass, ruleId) {
  const item = el("div", "advisor-item");
  const head = el("div", "advisor-item-head");
  head.appendChild(el("span", null, titleText));
  if (badgeText) {
    head.appendChild(el("span", `badge ${badgeClass || "badge-neutral"}`, badgeText));
  }
  if (ruleId) {
    head.appendChild(el("span", "rule-id-pill", ruleId));
  }
  item.appendChild(head);
  if (detailText) {
    item.appendChild(el("div", null, detailText));
  }
  section.appendChild(item);
}

function makeAdvisorAccordion(title, isWarning, defaultOpen) {
  const acc = el("details", isWarning ? "advisor-acc is-warning" : "advisor-acc");
  if (defaultOpen) acc.open = true;
  const sum = el("summary");
  sum.appendChild(el("span", null, title));
  sum.appendChild(el("span", "badge badge-neutral", isWarning ? "Review" : "Toggle"));
  acc.appendChild(sum);
  const body = el("div", "advisor-acc-body");
  acc.appendChild(body);
  return { acc, body };
}

function renderMethodologyGuidance(container, data) {
  clearNode(container);

  // 1. Study definition (open by default)
  const a1 = makeAdvisorAccordion("1. Study Definition", false, true);
  appendAdvisorItem(a1.body, "Research Question Summary", data.research_question_summary || "");
  if (data.research_design) {
    appendAdvisorItem(
      a1.body,
      data.research_design.classification || "Research design",
      data.research_design.description || "",
      null,
      null,
      data.research_design.rule_id || null
    );
  }
  appendAdvisorItem(a1.body, "Population Definition", data.population_definition || "");
  for (const c of data.clinical_criteria || []) {
    appendAdvisorItem(a1.body, c.title || c.domain, c.detail || "", c.domain || null, "badge-accent", c.rule_id || null);
  }
  if (data.temporal_definition) {
    appendAdvisorItem(
      a1.body,
      `Temporal Definition: ${data.temporal_definition.title || ""}`,
      data.temporal_definition.detail || "",
      null,
      null,
      data.temporal_definition.rule_id || null
    );
  }
  container.appendChild(a1.acc);

  // 2. What this query measures
  const a2 = makeAdvisorAccordion("2. What This Query Measures", false, false);
  if (data.counting_methodology) {
    appendAdvisorItem(
      a2.body,
      data.counting_methodology.title || "Counting Methodology",
      data.counting_methodology.detail || "",
      null,
      null,
      data.counting_methodology.rule_id || null
    );
  }
  for (const g of data.interpretation_guidance || []) {
    const isSup = g.scope === "supported";
    appendAdvisorItem(
      a2.body,
      isSup ? "Supported interpretation" : "Not supported by this query",
      g.statement || "",
      isSup ? "Supported" : "Not Supported",
      isSup ? "badge-ok" : "badge-warn",
      g.rule_id || null
    );
  }
  container.appendChild(a2.acc);

  // 3. Interpretation limitations (open by default, amber warning styling)
  const a3 = makeAdvisorAccordion("3. Interpretation Limitations", true, true);
  for (const lim of data.methodological_limitations || []) {
    appendAdvisorItem(a3.body, lim.title || "Limitation", lim.detail || "", null, null, lim.rule_id || null);
  }
  container.appendChild(a3.acc);

  // 4. Suggested future research (clearly non-executable)
  const a4 = makeAdvisorAccordion("4. Suggested Future Research", false, false);
  for (const fr of data.suggested_future_research || []) {
    appendAdvisorItem(
      a4.body,
      fr.title || "Future design",
      fr.detail || "",
      fr.status_label || "Future research — not currently executable",
      "badge-neutral",
      fr.rule_id || null
    );
  }
  container.appendChild(a4.acc);

  // 5. Privacy considerations
  const a5 = makeAdvisorAccordion("5. Privacy Considerations", false, false);
  for (const pc of data.privacy_considerations || []) {
    appendAdvisorItem(a5.body, pc.title || "Privacy safeguard", pc.detail || "", null, null, pc.rule_id || null);
  }
  container.appendChild(a5.acc);
}

async function fetchAdvisorFor(prefix, queryPayload) {
  const tokenKey = prefix === "lab" ? "labMethodologyToken" : "studioMethodologyToken";
  const token = ++state[tokenKey];
  const badge = document.getElementById(`${prefix}-advisor-badge`);
  const content = document.getElementById(`${prefix}-advisor-content`);
  const details = document.getElementById(`${prefix}-advisor-details`);
  if (!badge || !content) return;

  if (!queryPayload || Object.keys(queryPayload).length === 0) {
    clearNode(content);
    content.appendChild(el("p", "muted", "Enter at least one valid clinical criterion before loading methodology guidance."));
    setBadge(badge, "Criteria Needed", "badge-warn");
    return;
  }

  if (details) details.open = true;
  setBadge(badge, "Loading...", "badge-neutral");
  clearNode(content);
  content.appendChild(el("p", "muted", "Generating deterministic methodology guidance from validated criteria..."));

  const resp = await apiRequest("POST", "/api/research/methodology", queryPayload);
  if (token !== state[tokenKey]) return;

  if (!resp.ok || !resp.data || resp.data.status !== "ok") {
    clearNode(content);
    const errBox = el("div", "banner banner-error");
    errBox.textContent = (resp.data && resp.data.message) || "Unable to generate methodology guidance for the supplied criteria.";
    content.appendChild(errBox);
    setBadge(badge, "Invalid Criteria", "badge-err");
    return;
  }

  renderMethodologyGuidance(content, resp.data);
  setBadge(badge, "Criteria-Only Guidance", "badge-ok");
}

function getCurrentLabQueryPayload() {
  if (state.selectedPresetId && !state.isCustomDirty) {
    const preset = state.presets.find((p) => p.id === state.selectedPresetId);
    if (preset && preset.query) {
      const clean = {};
      for (const [k, v] of Object.entries(preset.query)) {
        if (v !== null && v !== undefined && v !== "") clean[k] = v;
      }
      return clean;
    }
  }
  return buildCustomQueryPayload();
}

/* Data Loaders */
async function loadHealth() {
  const dot = document.getElementById("health-dot");
  const label = document.getElementById("health-label");
  const res = await apiRequest("GET", "/api/health");
  if (res.ok && res.data && res.data.warehouse_ready && res.data.schema_compatible) {
    dot.className = "status-dot ok";
    label.textContent = "Warehouse ready";
  } else {
    dot.className = "status-dot err";
    label.textContent = "Warehouse unavailable";
  }
}

async function loadOverview() {
  const res = await apiRequest("GET", "/api/overview");
  const kpiGrid = document.getElementById("overview-kpis");
  clearNode(kpiGrid);
  if (!res.ok || !res.data || res.data.status !== "ok") {
    showAlert("Unable to load warehouse overview from the local API.");
    kpiGrid.appendChild(makeKpiCard("Status", "Unavailable", "Check local API server"));
    return;
  }

  const d = res.data;
  const rec = d.etl_reconciliation_records || {};
  const wc = d.warehouse_counts || {};
  const dp = wc.distinct_patients || {};
  const cr = wc.clinical_record_counts || {};
  const perf = d.pipeline_performance || {};

  const isVerifiedCurrent = d.verification_status === "current" && d.eligible_sets_agree === true;
  const patientDisplay = dp.status === "released" ? formatNum(dp.count) : "Suppressed";

  kpiGrid.appendChild(makeKpiCard("Source Records", formatNum(rec.source_rows_total), "Across 4 raw CSV datasets", "layers", "brand"));
  kpiGrid.appendChild(makeKpiCard("Accepted Records", formatNum(rec.accepted_rows_total), "Reconciled warehouse rows", "check", "brand"));
  kpiGrid.appendChild(makeKpiCard("Distinct Patients", patientDisplay, "Minimum cohort threshold: 10", "users", "brand"));
  kpiGrid.appendChild(
    makeKpiCard(
      "Verification",
      isVerifiedCurrent ? "Verified" : "Unverified",
      isVerifiedCurrent ? "Current run · sets agree" : "Review Verification tab",
      "shield",
      isVerifiedCurrent ? "ok" : "warn"
    )
  );

  setBadge(
    document.getElementById("overview-recon-badge"),
    rec.reconciled ? "Reconciled" : "Mismatch",
    rec.reconciled ? "badge-ok" : "badge-err"
  );

  document.getElementById("overview-counts-note").textContent =
    "Bars show accepted clinical event rows (multiple rows per patient), not distinct patient counts.";

  renderReconciliationDonut(document.getElementById("recon-donut-box"), rec);

  renderHorizontalBarChart(
    document.getElementById("records-chart"),
    [
      { label: "Observations", value: cr.observations, color: "var(--chart-crimson)" },
      { label: "Medications", value: cr.medications, color: "var(--chart-rose)" },
      { label: "Conditions", value: cr.conditions, color: "var(--chart-slate)" },
    ],
    "Accepted clinical event row counts"
  );

  setBadge(
    document.getElementById("overview-schema-badge"),
    `Schema ${d.schema_version || "—"}`,
    "badge-neutral"
  );
  const perfList = document.getElementById("overview-perf-list");
  clearNode(perfList);
  appendMetricTile(perfList, "Pipeline Status", d.pipeline_status || "—");
  appendMetricTile(perfList, "ETL Runtime", perf.elapsed_seconds != null ? `${perf.elapsed_seconds} s` : "—");
  appendMetricTile(perfList, "Peak RSS Memory", perf.peak_rss_mb != null ? `${perf.peak_rss_mb} MB` : "—");
  appendMetricTile(perfList, "SQLite DB Size", perf.db_size_mb != null ? `${perf.db_size_mb} MB` : "—");
}

function populateFormFromQuery(query) {
  const q = query || {};
  document.getElementById("q-diag").value = q.diagnosis_code || "";
  document.getElementById("q-med-ing").value = q.medication_ingredient || "";
  document.getElementById("q-med-code").value = q.medication_code || "";
  document.getElementById("q-min-age").value = q.min_age_at_med_start != null ? String(q.min_age_at_med_start) : "";
  document.getElementById("q-max-age").value = q.max_age_at_med_start != null ? String(q.max_age_at_med_start) : "";
  document.getElementById("q-lab-code").value = q.lab_code || "";
  document.getElementById("q-lab-unit").value = q.lab_unit || "";
  document.getElementById("q-lab-op").value = q.lab_operator || "";
  document.getElementById("q-lab-thr").value = q.lab_threshold != null ? String(q.lab_threshold) : "";
  document.getElementById("q-temporal").value = q.temporal_relation || "";
  syncDependentFields();
}

function syncDependentFields() {
  const hasMed = Boolean(
    document.getElementById("q-med-ing").value.trim() ||
    document.getElementById("q-med-code").value.trim()
  );
  const hasLab = Boolean(document.getElementById("q-lab-code").value.trim());

  const minAgeEl = document.getElementById("q-min-age");
  const maxAgeEl = document.getElementById("q-max-age");
  const tempEl = document.getElementById("q-temporal");
  const unitEl = document.getElementById("q-lab-unit");
  const opEl = document.getElementById("q-lab-op");
  const thrEl = document.getElementById("q-lab-thr");

  minAgeEl.disabled = !hasMed;
  maxAgeEl.disabled = !hasMed;
  if (!hasMed) {
    minAgeEl.value = "";
    maxAgeEl.value = "";
  }

  tempEl.disabled = !hasMed;
  const afterOpt = tempEl.querySelector('option[value="after"]');
  const beforeOpt = tempEl.querySelector('option[value="before"]');
  if (afterOpt) afterOpt.disabled = !(hasMed && hasLab);
  if (beforeOpt) beforeOpt.disabled = !(hasMed && hasLab);
  if (!hasMed) {
    tempEl.value = "";
  } else if (!hasLab && (tempEl.value === "after" || tempEl.value === "before")) {
    tempEl.value = "";
  }

  unitEl.disabled = !hasLab;
  opEl.disabled = !hasLab;
  thrEl.disabled = !hasLab;
  if (!hasLab) {
    unitEl.value = "";
    opEl.value = "";
    thrEl.value = "";
  }

  document.getElementById("med-dep-hint").textContent = hasMed
    ? hasLab
      ? "Age filters and relative observation timing are enabled."
      : "Age filters are enabled. Add an observation code to enable 'after' or 'before' timing."
    : "Enter a medication ingredient or code to enable age and timing filters.";

  document.getElementById("lab-dep-hint").textContent = hasLab
    ? "Unit and threshold filters are enabled. Supply operator and threshold together."
    : "Enter an observation code to enable unit and threshold filters.";
}

function updatePresetSelectionUI() {
  document.querySelectorAll(".preset-item").forEach((btn) => {
    const selected = btn.dataset.presetId === state.selectedPresetId && !state.isCustomDirty;
    btn.classList.toggle("is-selected", selected);
    btn.setAttribute("aria-selected", selected ? "true" : "false");
    const selBadge = btn.querySelector(".preset-selected-badge");
    if (selBadge) selBadge.classList.toggle("is-hidden", !selected);
  });
  const modeBadge = document.getElementById("active-query-mode");
  if (state.selectedPresetId && !state.isCustomDirty) {
    setBadge(modeBadge, `Preset: ${state.selectedPresetId}`, "badge-accent");
  } else {
    setBadge(modeBadge, "Custom Query", "badge-neutral");
  }
}

async function loadPresets() {
  const list = document.getElementById("preset-list");
  clearNode(list);
  const res = await apiRequest("GET", "/api/presets");
  if (!res.ok || !res.data || !Array.isArray(res.data.presets)) {
    state.presets = [];
    list.appendChild(el("p", "muted", "Presets are currently unavailable."));
    return;
  }
  state.presets = res.data.presets;
  for (const preset of state.presets) {
    const btn = el("button", "preset-item");
    btn.type = "button";
    btn.role = "option";
    btn.dataset.presetId = preset.id;
    if (preset.id === "mandatory") btn.classList.add("is-mandatory");

    const textWrap = el("div");
    textWrap.appendChild(el("div", "preset-item-title", preset.title || preset.id));
    textWrap.appendChild(el("div", "preset-item-desc", preset.description || ""));
    btn.appendChild(textWrap);

    const badgeWrap = el("div", "preset-badges");
    if (preset.id === "mandatory") {
      badgeWrap.appendChild(el("span", "badge badge-accent", "Mandatory"));
    }
    badgeWrap.appendChild(el("span", "badge badge-ok preset-selected-badge is-hidden", "Selected"));
    btn.appendChild(badgeWrap);

    btn.addEventListener("click", () => {
      state.selectedPresetId = preset.id;
      state.isCustomDirty = false;
      populateFormFromQuery(preset.query);
      updatePresetSelectionUI();
      clearResearchResult();
    });
    list.appendChild(btn);
  }
  updatePresetSelectionUI();
}

async function loadQuality() {
  const res = await apiRequest("GET", "/api/quality");
  const kpiGrid = document.getElementById("quality-kpis");
  clearNode(kpiGrid);
  if (!res.ok || !res.data || res.data.status !== "ok") {
    setBadge(document.getElementById("quality-recon-badge"), "Unavailable", "badge-warn");
    fillTableBody(document.getElementById("quality-tables-body"), [], "Aggregate quality report unavailable.", 7);
    fillTableBody(document.getElementById("unit-conversions-body"), [], "Unavailable.", 4);
    fillTableBody(document.getElementById("unit-quarantines-body"), [], "Unavailable.", 4);
    return;
  }

  const d = res.data;
  const med = d.medication_normalization || {};
  const lab = d.laboratory_normalization || {};

  setBadge(
    document.getElementById("quality-recon-badge"),
    d.all_reconciled ? "All Reconciled" : "Check Tables",
    d.all_reconciled ? "badge-ok" : "badge-warn"
  );

  kpiGrid.appendChild(makeKpiCard("Unit Conversions", formatNum(lab.total_unit_conversions), "Exact Decimal normalization", "exchange", "brand"));
  kpiGrid.appendChild(makeKpiCard("Quarantined Units", formatNum(lab.total_quarantined_units), "Excluded incompatible rows", "alert", "warn"));
  kpiGrid.appendChild(makeKpiCard("Literal Null Unit Markers", formatNum(lab.total_sentinel_null_units), "Literal 'null' unit sentinels normalized to SQL NULL", "layers", "neutral"));
  kpiGrid.appendChild(makeKpiCard("Redacted Free-Text Observations", formatNum(lab.total_redacted_text_observations), "Non-allowlisted values cleared", "shield", "neutral"));

  const tRows = [];
  for (const name of ["patients", "conditions", "medications", "observations"]) {
    const t = d.tables && d.tables[name];
    if (!t) continue;
    tRows.push([
      { text: READABLE_TABLE_NAMES[name] || name },
      { text: formatNum(t.source_rows), className: "num" },
      { text: formatNum(t.accepted_rows), className: "num" },
      { text: formatNum(t.rejected_rows), className: "num" },
      { text: formatNum(t.duplicate_rows_removed), className: "num" },
      { text: formatNum(t.corrected_rows), className: "num" },
      { text: t.reconciled ? "Yes" : "No" },
    ]);
  }
  fillTableBody(document.getElementById("quality-tables-body"), tRows, "No table metrics found.", 7);

  setBadge(
    document.getElementById("med-coverage-badge"),
    med.row_coverage_pct != null ? `${med.row_coverage_pct}% row coverage` : "—",
    "badge-accent"
  );
  const medList = document.getElementById("med-coverage-list");
  clearNode(medList);
  appendKvRow(medList, "Mapped prescription rows", formatNum(med.mapped_rows));
  appendKvRow(medList, "Ingredient-matched rows", formatNum(med.ingredient_match_rows));
  appendKvRow(medList, "Unmapped rows (audited)", formatNum(med.unmapped_rows));
  appendKvRow(medList, "Unique medication code coverage", med.code_coverage_pct != null ? `${med.code_coverage_pct}%` : "—");
  appendKvRow(medList, "Mapped / unmapped unique codes", `${formatNum(med.distinct_mapped_codes)} / ${formatNum(med.distinct_unmapped_codes)}`);
  appendKvRow(medList, "HbA1c flagged below 4.0% (unclipped)", formatNum(lab.hba1c_below_typical_range_flagged_count));

  const convRows = (lab.unit_conversions || []).map((c) => [
    { text: c.code || "—" },
    { text: c.from_unit || "—" },
    { text: c.to_unit || "—" },
    { text: formatNum(c.row_count), className: "num" },
  ]);
  fillTableBody(document.getElementById("unit-conversions-body"), convRows, "No unit conversions recorded.", 4);

  const qRows = (lab.quarantined_units || []).map((q) => [
    { text: q.code || "—" },
    { text: q.unit || "—" },
    { text: q.reason_code || "—" },
    { text: formatNum(q.row_count), className: "num" },
  ]);
  fillTableBody(document.getElementById("unit-quarantines-body"), qRows, "No quarantined units recorded.", 4);
}

function showResilienceAlert(message) {
  const box = document.getElementById("resilience-alert");
  if (!box) return;
  if (!message) {
    box.textContent = "";
    box.classList.add("is-hidden");
    return;
  }
  box.textContent = message;
  box.classList.remove("is-hidden");
}

function updateResilienceKpis() {
  const grid = document.getElementById("resilience-kpis");
  if (!grid) return;
  clearNode(grid);
  const total = state.resilienceScenarios.length;
  const results = Object.values(state.resilienceResults);
  const executed = results.length;
  const passed = results.filter((r) => r.status === "passed").length;
  const failed = results.filter((r) => r.status === "failed" || r.status === "error").length;

  grid.appendChild(makeKpiCard("Available Scenarios", formatNum(total), "Isolated synthetic ETL tests", "activity", "neutral"));
  grid.appendChild(makeKpiCard("Tests Executed", formatNum(executed), "Executed against live API", "layers", "brand"));
  grid.appendChild(makeKpiCard("Tests Passed", formatNum(passed), "Verified against temp warehouse", "check", "ok"));
  grid.appendChild(makeKpiCard("Tests Failed", formatNum(failed), "Includes failed or errored runs", "alert", failed > 0 ? "err" : "neutral"));

  // Update CSP-safe SVG progress bar (zero .style.* mutations).
  const lbl = document.getElementById("resilience-progress-label");
  const bar = document.getElementById("resilience-progress-bar");
  const fill = document.getElementById("resilience-progress-fill");
  if (lbl) lbl.textContent = `${executed} / ${total} scenarios executed`;
  if (bar) {
    bar.setAttribute("aria-valuemax", String(total || 1));
    bar.setAttribute("aria-valuenow", String(executed));
  }
  if (fill) {
    clearNode(fill);
    const pct = total > 0 ? Math.round((executed / total) * 100) : 0;
    const svg = svgEl("svg", {
      viewBox: "0 0 100 8",
      preserveAspectRatio: "none",
      class: "chart-svg",
      "aria-hidden": "true",
    });
    if (pct > 0) {
      svg.appendChild(
        svgEl("rect", {
          x: 0,
          y: 0,
          width: pct,
          height: 8,
          rx: 4,
          fill: failed > 0 ? "var(--chart-rejected)" : "var(--chart-accepted)",
        })
      );
    }
    fill.appendChild(svg);
  }
}

function applyResilienceResultToCard(res) {
  const id = res.scenario_id;
  const badge = document.getElementById(`resilience-badge-${id}`);
  const out = document.getElementById(`resilience-out-${id}`);
  if (!badge || !out) return;

  const statusMap = {
    passed: ["Passed", "badge-ok"],
    failed: ["Failed", "badge-err"],
    error: ["Error", "badge-err"],
  };
  const [label, variant] = statusMap[res.status] || ["Not Run", "badge-neutral"];
  setBadge(badge, label, variant);

  clearNode(out);
  out.classList.remove("is-hidden");
  out.appendChild(el("div", "safety-label", "Observed Outcome"));
  out.appendChild(el("p", "resilience-block", res.actual_outcome || "No outcome details available."));

  if (res.synthetic_metrics) {
    const m = res.synthetic_metrics;
    const mw = el("div", "resilience-metrics");
    mw.appendChild(el("span", "badge badge-neutral", `Source: ${m.source_rows}`));
    mw.appendChild(el("span", "badge badge-ok", `Accepted: ${m.accepted_rows}`));
    if (m.rejected_rows > 0) mw.appendChild(el("span", "badge badge-warn", `Rejected: ${m.rejected_rows}`));
    if (m.duplicate_rows_removed > 0) mw.appendChild(el("span", "badge badge-neutral", `Duplicates: ${m.duplicate_rows_removed}`));
    if (m.corrected_rows > 0) mw.appendChild(el("span", "badge badge-indigo", `Corrected: ${m.corrected_rows}`));
    if (res.synthetic_elapsed_ms != null) {
      mw.appendChild(el("span", "badge badge-accent", `${res.synthetic_elapsed_ms} ms`));
    }
    out.appendChild(el("div", "safety-label", "Synthetic Reconciliation"));
    out.appendChild(mw);
  }

  if (Array.isArray(res.audit_reasons) && res.audit_reasons.length > 0) {
    const tech = el("details", "resilience-tech");
    tech.appendChild(el("summary", null, "Technical Audit Reason Codes"));
    const rw = el("div", "resilience-reasons");
    for (const code of res.audit_reasons) {
      rw.appendChild(el("span", "rule-id-pill", code));
    }
    tech.appendChild(rw);
    out.appendChild(tech);
  }
}

function renderResilienceCards() {
  const grid = document.getElementById("resilience-grid");
  if (!grid) return;
  clearNode(grid);
  if (state.resilienceScenarios.length === 0) {
    grid.appendChild(el("p", "muted", "Resilience scenarios are currently unavailable."));
    updateResilienceKpis();
    return;
  }

  for (const sc of state.resilienceScenarios) {
    const card = el("div", "resilience-card");
    const head = el("div", "resilience-card-head");
    head.appendChild(el("h3", null, sc.title || sc.id));
    const badge = el("span", "badge badge-neutral", "Not Run");
    badge.id = `resilience-badge-${sc.id}`;
    head.appendChild(badge);
    card.appendChild(head);

    card.appendChild(el("div", "safety-label", "Clinical Data Problem"));
    card.appendChild(el("p", "resilience-block", sc.problem || ""));
    card.appendChild(el("div", "safety-label", "Expected Pipeline Behavior"));
    card.appendChild(el("p", "resilience-block", sc.expected_behavior || ""));

    const btn = el("button", "btn btn-secondary btn-sm", "Run Test");
    btn.type = "button";
    btn.dataset.resilienceTest = sc.id;
    btn.addEventListener("click", () => runSingleResilience(sc.id));
    card.appendChild(btn);

    const out = el("div", "resilience-outcome is-hidden");
    out.id = `resilience-out-${sc.id}`;
    card.appendChild(out);

    grid.appendChild(card);
    if (state.resilienceResults[sc.id]) {
      applyResilienceResultToCard(state.resilienceResults[sc.id]);
    }
  }
  updateResilienceKpis();
}

function setResilienceButtonsDisabled(disabled) {
  const allBtn = document.getElementById("run-all-resilience-btn");
  if (allBtn) allBtn.disabled = disabled;
  document.querySelectorAll("[data-resilience-test]").forEach((b) => {
    b.disabled = disabled;
  });
}

async function loadResilienceScenarios() {
  const res = await apiRequest("GET", "/api/resilience/scenarios");
  if (!res.ok || !res.data || !Array.isArray(res.data.scenarios)) {
    state.resilienceScenarios = [];
    showResilienceAlert("Unable to load resilience scenario definitions from the API.");
    renderResilienceCards();
    return;
  }
  state.resilienceScenarios = res.data.scenarios;
  renderResilienceCards();
}

async function runSingleResilience(scenarioId) {
  if (state.resilienceRunning) return;
  state.resilienceRunning = true;
  const token = ++state.activeResilienceToken;
  showResilienceAlert("");
  setResilienceButtonsDisabled(true);
  setBadge(document.getElementById(`resilience-badge-${scenarioId}`), "Running...", "badge-neutral");

  try {
    const resp = await apiRequest("POST", "/api/resilience/run", { scenario: scenarioId });
    if (token !== state.activeResilienceToken) return;
    if (!resp.ok || !resp.data || !resp.data.result) {
      const msg = (resp.data && resp.data.message) || "Resilience scenario could not be executed.";
      showResilienceAlert(msg);
      const errRes = {
        scenario_id: scenarioId,
        status: "error",
        actual_outcome: msg,
        audit_reasons: [],
        synthetic_metrics: null,
      };
      state.resilienceResults[scenarioId] = errRes;
      applyResilienceResultToCard(errRes);
    } else {
      state.resilienceResults[scenarioId] = resp.data.result;
      applyResilienceResultToCard(resp.data.result);
    }
    updateResilienceKpis();
  } finally {
    state.resilienceRunning = false;
    setResilienceButtonsDisabled(false);
  }
}

async function runAllResilience() {
  if (state.resilienceRunning) return;
  state.resilienceRunning = true;
  const token = ++state.activeResilienceToken;
  showResilienceAlert("");
  setResilienceButtonsDisabled(true);
  for (const sc of state.resilienceScenarios) {
    setBadge(document.getElementById(`resilience-badge-${sc.id}`), "Running...", "badge-neutral");
  }

  try {
    const resp = await apiRequest("POST", "/api/resilience/run", { run_all: true });
    if (token !== state.activeResilienceToken) return;
    if (!resp.ok || !resp.data || !Array.isArray(resp.data.results)) {
      const msg = (resp.data && resp.data.message) || "Unable to execute resilience scenario suite.";
      showResilienceAlert(msg);
      for (const sc of state.resilienceScenarios) {
        const errRes = {
          scenario_id: sc.id,
          status: "error",
          actual_outcome: msg,
          audit_reasons: [],
          synthetic_metrics: null,
        };
        state.resilienceResults[sc.id] = errRes;
        applyResilienceResultToCard(errRes);
      }
    } else {
      for (const r of resp.data.results) {
        state.resilienceResults[r.scenario_id] = r;
        applyResilienceResultToCard(r);
      }
    }
    updateResilienceKpis();
  } finally {
    state.resilienceRunning = false;
    setResilienceButtonsDisabled(false);
  }
}

function resetResilienceResults() {
  state.activeResilienceToken += 1;
  state.resilienceResults = {};
  showResilienceAlert("");
  renderResilienceCards();
}

function renderSafetyLab() {
  const grid = document.getElementById("safety-grid");
  clearNode(grid);
  for (const test of SAFETY_TESTS) {
    const card = el("div", "safety-card");
    card.id = `safety-card-${test.id}`;

    const head = el("div", "safety-card-head");
    head.appendChild(el("h3", null, test.title));
    const badge = el("span", "badge badge-neutral", "Not Run");
    badge.id = `safety-badge-${test.id}`;
    head.appendChild(badge);
    card.appendChild(head);

    card.appendChild(el("p", "safety-purpose", test.purpose));
    card.appendChild(el("div", "safety-label", `Sanitized Request (${test.method} ${test.path})`));
    card.appendChild(el("pre", "code-block", JSON.stringify(test.payload, null, 2)));

    const runBtn = el("button", "btn btn-secondary btn-sm", "Run Test");
    runBtn.type = "button";
    runBtn.dataset.safetyTest = test.id;
    runBtn.addEventListener("click", () => runSingleSafetyTest(test));
    card.appendChild(runBtn);

    const meta = el("div", "safety-meta", "Actual HTTP status: —");
    meta.id = `safety-meta-${test.id}`;
    card.appendChild(meta);

    const respPre = el("pre", "code-block is-hidden");
    respPre.id = `safety-resp-${test.id}`;
    card.appendChild(respPre);

    grid.appendChild(card);
  }
}

async function runSingleSafetyTest(test) {
  const badge = document.getElementById(`safety-badge-${test.id}`);
  const meta = document.getElementById(`safety-meta-${test.id}`);
  const respPre = document.getElementById(`safety-resp-${test.id}`);
  const btn = document.querySelector(`[data-safety-test="${test.id}"]`);

  if (btn) btn.disabled = true;
  setBadge(badge, "Running...", "badge-neutral");
  meta.textContent = "Actual HTTP status: sending...";

  const resp = await apiRequest(test.method, test.path, test.payload);
  const verdict = test.validate(resp);

  setBadge(badge, verdict.passed ? "Passed" : "Failed", verdict.passed ? "badge-ok" : "badge-err");
  meta.textContent = `Actual HTTP status: ${resp.status || "Network Error"} — ${verdict.note}`;
  respPre.textContent = JSON.stringify(resp.data, null, 2);
  respPre.classList.remove("is-hidden");

  if (btn) btn.disabled = false;
}

async function runAllSafetyTests() {
  if (state.safetyRunning) return;
  state.safetyRunning = true;
  const allBtn = document.getElementById("run-all-safety-btn");
  allBtn.disabled = true;
  try {
    for (const test of SAFETY_TESTS) {
      await runSingleSafetyTest(test);
    }
  } finally {
    allBtn.disabled = false;
    state.safetyRunning = false;
  }
}

async function loadPrivacy() {
  const res = await apiRequest("GET", "/api/privacy");
  if (!res.ok || !res.data || res.data.status !== "ok") return;
  const d = res.data;

  setBadge(
    document.getElementById("privacy-threshold-badge"),
    `Minimum cohort: ${d.minimum_cohort_size}`,
    "badge-accent"
  );
  document.getElementById("privacy-suppression-text").textContent = d.suppression_policy || "";
  document.getElementById("privacy-pseudo-text").textContent = d.pseudonymization_policy || "";
  document.getElementById("privacy-access-text").textContent = d.access_policy || "";

  const fillList = (id, items, mapFn) => {
    const node = document.getElementById(id);
    clearNode(node);
    for (const item of items || []) {
      node.appendChild(el("li", null, mapFn ? mapFn(item) : item));
    }
  };
  fillList("privacy-excluded-list", d.excluded_identifiers, (x) => READABLE_IDENTIFIER_LABELS[x] || x);
  fillList("privacy-restricted-list", d.restricted_local_fields);
  fillList("privacy-limitations-list", d.known_limitations);
  fillList("privacy-mitigations-list", d.recommended_future_mitigations);
}

async function loadVerification() {
  const res = await apiRequest("GET", "/api/verification");
  const badge = document.getElementById("verify-status-badge");
  const cards = document.getElementById("verify-cards");
  const banner = document.getElementById("verify-agreement-banner");
  clearNode(cards);

  if (!res.ok || !res.data || res.data.status !== "ok") {
    setBadge(badge, "Unavailable", "badge-warn");
    banner.className = "banner banner-warn";
    banner.textContent = "Independent verification report is not currently available.";
    return;
  }

  const d = res.data;
  const isCurrent = d.report_status === "current";
  setBadge(
    badge,
    isCurrent ? "Verified (Current Warehouse)" : "Historical / Unverified",
    isCurrent ? "badge-ok" : "badge-warn"
  );

  const makeVerifyCard = (title, section) => {
    const c = el("div", "verify-card");
    c.appendChild(el("h3", null, title));
    if (!section || section.status !== "released") {
      c.appendChild(el("div", "result-big", "Suppressed"));
      c.appendChild(el("div", "result-unit", "Withheld under minimum cohort threshold (10)"));
    } else {
      c.appendChild(el("div", "result-big", formatNum(section.count)));
      c.appendChild(el("div", "result-unit", "Distinct eligible patients"));
    }
    return c;
  };
  cards.appendChild(makeVerifyCard("Primary SQLite Warehouse", d.primary_sql));
  cards.appendChild(makeVerifyCard("Independent Raw CSV Verifier", d.independent_raw_csv));

  const agree = d.agreement && d.agreement.eligible_sets_agree;
  if (agree === true && isCurrent) {
    banner.className = "banner banner-ok";
    banner.textContent = "Eligible patient sets agree exactly and are linked to the current warehouse run.";
  } else if (agree === true) {
    banner.className = "banner banner-warn";
    banner.textContent = "Eligible patient sets agreed in a historical or unlinked report — re-run verification to link to the current warehouse.";
  } else {
    banner.className = "banner banner-error";
    banner.textContent = "Verification agreement could not be confirmed for the current warehouse.";
  }
}

function buildCustomQueryPayload() {
  const payload = {};
  const strField = (id, key) => {
    const node = document.getElementById(id);
    if (node.disabled) return;
    const val = node.value.trim();
    if (val) payload[key] = val;
  };
  strField("q-diag", "diagnosis_code");
  strField("q-med-ing", "medication_ingredient");
  strField("q-med-code", "medication_code");
  strField("q-temporal", "temporal_relation");
  strField("q-lab-code", "lab_code");
  strField("q-lab-unit", "lab_unit");
  strField("q-lab-op", "lab_operator");

  const minAgeNode = document.getElementById("q-min-age");
  if (!minAgeNode.disabled && minAgeNode.value.trim() !== "") {
    payload.min_age_at_med_start = Number.parseInt(minAgeNode.value.trim(), 10);
  }
  const maxAgeNode = document.getElementById("q-max-age");
  if (!maxAgeNode.disabled && maxAgeNode.value.trim() !== "") {
    payload.max_age_at_med_start = Number.parseInt(maxAgeNode.value.trim(), 10);
  }
  const thrNode = document.getElementById("q-lab-thr");
  if (!thrNode.disabled && thrNode.value.trim() !== "") {
    payload.lab_threshold = Number.parseFloat(thrNode.value.trim());
  }
  return payload;
}

function switchView(viewId) {
  const meta = VIEW_META[viewId];
  if (!meta) return;
  if (viewId !== "research" && viewId !== "studio") {
    closeAndClearReportPreview();
  }
  document.getElementById("view-title").textContent = meta.title;
  document.getElementById("view-subtitle").textContent = meta.subtitle;
  const crumb = document.getElementById("view-breadcrumb");
  if (crumb) crumb.textContent = `${meta.group || "Workspace"} / ${meta.title}`;

  // Close mobile menu after navigating.
  const sidebar = document.getElementById("sidebar");
  const mBtn = document.getElementById("mobile-menu-btn");
  if (sidebar && sidebar.classList.contains("is-mobile-open")) {
    sidebar.classList.remove("is-mobile-open");
    if (mBtn) mBtn.setAttribute("aria-expanded", "false");
  }

  document.querySelectorAll(".nav-btn").forEach((b) => {
    const active = b.dataset.view === viewId;
    b.classList.toggle("is-active", active);
    if (active) {
      b.setAttribute("aria-current", "page");
    } else {
      b.removeAttribute("aria-current");
    }
  });
  document.querySelectorAll(".view").forEach((s) => {
    s.classList.toggle("is-active", s.id === `view-${viewId}`);
  });
}

async function refreshAll() {
  showAlert("");
  await Promise.all([
    loadHealth(),
    loadOverview(),
    loadPresets(),
    loadQuality(),
    loadResilienceScenarios(),
    loadPrivacy(),
    loadVerification(),
  ]);
}

function renderStudioExamples() {
  const container = document.getElementById("studio-examples");
  if (!container) return;
  clearNode(container);
  for (const item of STUDIO_SUGGESTED_QUESTIONS) {
    const chip = el("button", "studio-chip", item.label);
    chip.type = "button";
    chip.addEventListener("click", () => {
      const textarea = document.getElementById("studio-question");
      textarea.value = item.question;
      updateStudioCharCount();
      invalidateStudioInterpretation("Question updated. Click Interpret Question to validate before running.");
      textarea.focus();
    });
    container.appendChild(chip);
  }
}

function updateStudioCharCount() {
  const textarea = document.getElementById("studio-question");
  const badge = document.getElementById("studio-char-count");
  if (!textarea || !badge) return;
  const len = textarea.value.length;
  setBadge(
    badge,
    `${len} / ${STUDIO_MAX_LEN}`,
    len > STUDIO_MAX_LEN ? "badge-err" : len > STUDIO_MAX_LEN - 40 ? "badge-warn" : "badge-neutral"
  );
}

function setStudioActionButtonsEnabled(enabled) {
  const runBtn = document.getElementById("studio-run-btn");
  const openBtn = document.getElementById("studio-open-lab-btn");
  const advBtn = document.getElementById("studio-advisor-btn");
  if (runBtn) runBtn.disabled = !enabled;
  if (openBtn) openBtn.disabled = !enabled;
  if (advBtn) advBtn.disabled = !enabled;
}

function clearStudioResultBox(text) {
  state.studioReleasedQuery = null;
  setReportButtonEnabled("studio", false);
  closeAndClearReportPreview();
  const out = document.getElementById("studio-result-box");
  if (!out) return;
  clearNode(out);
  out.className = "result-empty";
  out.textContent =
    text ||
    "Interpretation never executes queries automatically. Confirm a ready interpretation and click Run Validated Query.";
  setBadge(document.getElementById("studio-result-badge"), "Not Executed", "badge-neutral");
}

function invalidateStudioInterpretation(placeholderMsg) {
  state.studioInterpretToken += 1;
  state.studioRunToken += 1;
  state.studioQuery = null;
  state.studioStatus = null;
  setStudioActionButtonsEnabled(false);

  setBadge(document.getElementById("studio-interp-badge"), "Awaiting Interpretation", "badge-neutral");
  const banner = document.getElementById("studio-status-banner");
  if (banner) {
    banner.textContent = "";
    banner.className = "banner is-hidden";
  }
  const guide = document.getElementById("studio-guidance-list");
  if (guide) {
    clearNode(guide);
    guide.classList.add("is-hidden");
  }
  const grid = document.getElementById("studio-criteria-grid");
  if (grid) {
    clearNode(grid);
    grid.appendChild(
      el(
        "p",
        "muted",
        placeholderMsg || "Enter or select a research question and click Interpret Question to inspect validated criteria before running."
      )
    );
  }
  const details = document.getElementById("studio-json-details");
  if (details) {
    details.open = false;
    details.classList.add("is-hidden");
  }
  const pre = document.getElementById("studio-json-preview");
  if (pre) pre.textContent = "";
  updateStudioStepper(1);
  clearAdvisorPanel("studio");
  clearStudioResultBox();
}

function renderStudioInterpretation(apiResp) {
  const d = apiResp.data || {};
  const badge = document.getElementById("studio-interp-badge");
  const banner = document.getElementById("studio-status-banner");
  const guide = document.getElementById("studio-guidance-list");
  const grid = document.getElementById("studio-criteria-grid");
  const details = document.getElementById("studio-json-details");
  const pre = document.getElementById("studio-json-preview");

  clearNode(guide);
  clearNode(grid);
  details.open = false;
  details.classList.add("is-hidden");
  pre.textContent = "";

  const status = d.status || "invalid";
  state.studioStatus = status;

  if (status === "ready" && apiResp.ok && d.query && typeof d.query === "object") {
    state.studioQuery = d.query;
    setBadge(badge, "Ready to Execute", "badge-ok");
    banner.className = "banner banner-ok";
    banner.textContent = d.explanation || d.message || "Validated deterministically. Confirm before executing.";
    banner.classList.remove("is-hidden");
    guide.classList.add("is-hidden");

    for (const card of d.criteria || []) {
      const box = el("div", "criteria-card");
      box.appendChild(el("div", "criteria-domain", card.domain || "Criterion"));
      box.appendChild(el("div", "criteria-label", card.label || ""));
      if (card.detail) box.appendChild(el("div", "criteria-detail", card.detail));
      grid.appendChild(box);
    }

    pre.textContent = JSON.stringify(d.query, null, 2);
    details.classList.remove("is-hidden");
    setStudioActionButtonsEnabled(true);
    updateStudioStepper(2);
    return;
  }

  state.studioQuery = null;
  setStudioActionButtonsEnabled(false);

  if (status === "needs_clarification") {
    setBadge(badge, "Needs Clarification", "badge-warn");
    banner.className = "banner banner-warn";
  } else if (status === "unsupported") {
    setBadge(badge, "Unsupported", "badge-warn");
    banner.className = "banner banner-warn";
  } else {
    setBadge(badge, "Invalid", "badge-err");
    banner.className = "banner banner-error";
  }
  banner.textContent = d.message || "The question could not be interpreted safely.";
  banner.classList.remove("is-hidden");

  if (Array.isArray(d.guidance) && d.guidance.length > 0) {
    for (const tip of d.guidance) {
      guide.appendChild(el("li", null, tip));
    }
    guide.classList.remove("is-hidden");
  } else {
    guide.classList.add("is-hidden");
  }

  grid.appendChild(
    el(
      "p",
      "muted",
      "No partial or executable query was generated. Adjust the wording above and re-interpret."
    )
  );
}

async function runStudioInterpret(ev) {
  ev.preventDefault();
  const btn = document.getElementById("studio-interpret-btn");
  const textarea = document.getElementById("studio-question");
  if (!btn || !textarea || btn.disabled) return;

  const token = ++state.studioInterpretToken;
  state.studioRunToken += 1;
  state.studioQuery = null;
  setStudioActionButtonsEnabled(false);
  clearStudioResultBox("Awaiting confirmation of the newly interpreted query.");

  const badge = document.getElementById("studio-interp-badge");
  const banner = document.getElementById("studio-status-banner");
  setBadge(badge, "Interpreting...", "badge-neutral");
  banner.className = "banner banner-info";
  banner.textContent = "Checking question against the local deterministic grammar...";
  banner.classList.remove("is-hidden");

  btn.disabled = true;
  try {
    const resp = await apiRequest("POST", "/api/research/interpret", { question: textarea.value });
    if (token !== state.studioInterpretToken) return;
    renderStudioInterpretation(resp);
  } finally {
    btn.disabled = false;
  }
}

async function runStudioValidatedQuery() {
  if (!state.studioQuery || state.studioStatus !== "ready" || state.studioRunning) return;
  const runBtn = document.getElementById("studio-run-btn");
  const badge = document.getElementById("studio-result-badge");
  const out = document.getElementById("studio-result-box");
  const token = ++state.studioRunToken;

  state.studioRunning = true;
  runBtn.disabled = true;
  out.className = "";
  setLoadingPanel(out, badge, "Executing validated query...");

  try {
    const resp = await apiRequest("POST", "/api/research/query", state.studioQuery);
    if (token === state.studioRunToken) {
      renderResearchResult(out, resp, badge);
      if (resp.ok && resp.data && resp.data.status === "released") {
        state.studioReleasedQuery = Object.assign({}, state.studioQuery);
        setReportButtonEnabled("studio", true);
        updateStudioStepper(3);
      } else {
        state.studioReleasedQuery = null;
        setReportButtonEnabled("studio", false);
        updateStudioStepper(3);
      }
    }
  } finally {
    state.studioRunning = false;
    runBtn.disabled = !(state.studioQuery && state.studioStatus === "ready");
  }
}

function handoffStudioToResearchLab() {
  if (!state.studioQuery || state.studioStatus !== "ready") return;
  const handoffQuery = Object.assign({}, state.studioQuery);
  switchView("research");
  state.selectedPresetId = null;
  state.isCustomDirty = true;
  populateFormFromQuery(handoffQuery);
  updatePresetSelectionUI();
  clearResearchResult();
  const modeBadge = document.getElementById("active-query-mode");
  setBadge(modeBadge, "From Research Studio", "badge-accent");
  const out = document.getElementById("research-result-box");
  out.textContent = "Loaded exact validated criteria from Research Studio. Click Run Cohort Query to execute.";
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  renderSafetyLab();
  renderStudioExamples();
  updateStudioCharCount();
  syncDependentFields();

  document.getElementById("theme-toggle-btn").addEventListener("click", toggleTheme);
  document.getElementById("sidebar-collapse-btn").addEventListener("click", () => {
    document.getElementById("app-shell").classList.toggle("is-sidebar-collapsed");
  });
  document.getElementById("mobile-menu-btn").addEventListener("click", (ev) => {
    const sidebar = document.getElementById("sidebar");
    const open = sidebar.classList.toggle("is-mobile-open");
    ev.currentTarget.setAttribute("aria-expanded", open ? "true" : "false");
  });

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.getElementById("refresh-btn").addEventListener("click", async () => {
    await refreshAll();
    showToast("Workspace data refreshed");
  });

  document.getElementById("goto-research-btn").addEventListener("click", () => {
    switchView("research");
    const mand = state.presets.find((p) => p.id === "mandatory");
    if (mand) {
      state.selectedPresetId = mand.id;
      state.isCustomDirty = false;
      populateFormFromQuery(mand.query);
      updatePresetSelectionUI();
    }
  });

  document.getElementById("quick-mandatory-btn").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    if (btn.disabled) return;
    btn.disabled = true;
    const slot = document.getElementById("quick-mandatory-result");
    const statusBadge = document.getElementById("overview-mandatory-status");
    setLoadingPanel(slot, statusBadge, "Executing mandatory query...");
    const r = await apiRequest("POST", "/api/research/preset", { preset: "mandatory" });
    renderResearchResult(slot, r, statusBadge);
    btn.disabled = false;
  });

  // Track edits to clear stale results and disable incompatible fields.
  const form = document.getElementById("custom-query-form");
  form.querySelectorAll("input, select").forEach((input) => {
    const onChange = () => {
      state.isCustomDirty = true;
      syncDependentFields();
      updatePresetSelectionUI();
      clearResearchResult();
    };
    input.addEventListener("input", onChange);
    input.addEventListener("change", onChange);
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = document.getElementById("run-custom-btn");
    if (btn.disabled) return;

    const token = ++state.activeQueryToken;
    const badge = document.getElementById("research-result-badge");
    const out = document.getElementById("research-result-box");
    out.className = "";
    btn.disabled = true;
    setLoadingPanel(out, badge, "Running cohort query...");

    const executedQuery = getCurrentLabQueryPayload();
    state.labReleasedQuery = null;
    setReportButtonEnabled("lab", false);
    closeAndClearReportPreview();

    const r =
      state.selectedPresetId && !state.isCustomDirty
        ? await apiRequest("POST", "/api/research/preset", { preset: state.selectedPresetId })
        : await apiRequest("POST", "/api/research/query", executedQuery);

    if (token === state.activeQueryToken) {
      renderResearchResult(out, r, badge);
      if (r.ok && r.data && r.data.status === "released" && Object.keys(executedQuery).length > 0) {
        state.labReleasedQuery = Object.assign({}, executedQuery);
        setReportButtonEnabled("lab", true);
      }
    }
    btn.disabled = false;
  });

  document.getElementById("clear-query-btn").addEventListener("click", () => {
    state.selectedPresetId = null;
    state.isCustomDirty = false;
    form.reset();
    syncDependentFields();
    updatePresetSelectionUI();
    clearResearchResult();
  });

  document.getElementById("run-all-safety-btn").addEventListener("click", runAllSafetyTests);
  document.getElementById("reset-safety-btn").addEventListener("click", renderSafetyLab);
  document.getElementById("run-all-resilience-btn").addEventListener("click", runAllResilience);
  document.getElementById("reset-resilience-btn").addEventListener("click", resetResilienceResults);

  document.getElementById("studio-form").addEventListener("submit", runStudioInterpret);
  document.getElementById("studio-question").addEventListener("input", () => {
    updateStudioCharCount();
    invalidateStudioInterpretation("Question edited — click Interpret Question to validate the updated wording.");
  });
  document.getElementById("studio-clear-btn").addEventListener("click", () => {
    const textarea = document.getElementById("studio-question");
    textarea.value = "";
    updateStudioCharCount();
    invalidateStudioInterpretation();
    textarea.focus();
  });
  document.getElementById("studio-run-btn").addEventListener("click", runStudioValidatedQuery);
  document.getElementById("studio-open-lab-btn").addEventListener("click", handoffStudioToResearchLab);
  document.getElementById("studio-edit-btn").addEventListener("click", () => {
    const textarea = document.getElementById("studio-question");
    textarea.focus();
  });

  document.getElementById("lab-advisor-btn").addEventListener("click", () => {
    fetchAdvisorFor("lab", getCurrentLabQueryPayload());
  });
  document.getElementById("studio-advisor-btn").addEventListener("click", () => {
    if (state.studioQuery && state.studioStatus === "ready") {
      fetchAdvisorFor("studio", state.studioQuery);
    }
  });
  document.getElementById("lab-advisor-details").addEventListener("toggle", (ev) => {
    if (ev.currentTarget.open) {
      const content = document.getElementById("lab-advisor-content");
      if (content && !content.querySelector(".advisor-acc")) {
        fetchAdvisorFor("lab", getCurrentLabQueryPayload());
      }
    }
  });
  document.getElementById("studio-advisor-details").addEventListener("toggle", (ev) => {
    if (ev.currentTarget.open && state.studioQuery && state.studioStatus === "ready") {
      const content = document.getElementById("studio-advisor-content");
      if (content && !content.querySelector(".advisor-acc")) {
        fetchAdvisorFor("studio", state.studioQuery);
      }
    }
  });

  document.getElementById("lab-report-btn").addEventListener("click", () => generateReportFor("lab"));
  document.getElementById("studio-report-btn").addEventListener("click", () => generateReportFor("studio"));
  document.getElementById("report-close-btn").addEventListener("click", closeAndClearReportPreview);
  document.getElementById("report-print-btn").addEventListener("click", () => {
    if (state.activeReport) window.print();
  });
  document.getElementById("report-json-btn").addEventListener("click", () => {
    if (!state.activeReport) return;
    triggerSafeDownload(
      "cohortiq-research-report.json",
      "application/json;charset=utf-8",
      JSON.stringify(state.activeReport, null, 2)
    );
    showToast("Downloaded cohortiq-research-report.json");
  });
  document.getElementById("report-md-btn").addEventListener("click", () => {
    if (!state.activeReport) return;
    triggerSafeDownload(
      "cohortiq-research-report.md",
      "text/markdown;charset=utf-8",
      buildReportMarkdown(state.activeReport)
    );
    showToast("Downloaded cohortiq-research-report.md");
  });

  refreshAll();
});
