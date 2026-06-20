"use strict";

const POLL_MS = 1500;
const MAX_POINTS = 240; // ~6 min at 1.5s polling

// Okabe-Ito colorblind-safe qualitative palette (8th swapped to light grey so
// it reads on the dark theme). Solid lines for a clean, readable legend.
const PALETTE = [
  "#E69F00", "#56B4E9", "#009E73", "#F0E442",
  "#0072B2", "#D55E00", "#CC79A7", "#BBBBBB",
];

const chartData = { datasets: [] };
let chart;
let chartStartMs = null; // fallback origin: first plotted point (pre-capture)
const datasetByChannel = new Map();

// Capture origin: the chart's X axis and the CSV elapsed_s column are measured
// in seconds from this instant. `undefined` = not yet synced from the server,
// `null` = no capture set (origin falls back to the first sample => starts at 0).
let captureStartTs = undefined;
let captureT0Ms = null;

const DEFAULT_HIGH = 80; // fallback max-alarm °C if the server hasn't replied yet

// Channel display names (channel -> custom name). Kept in sync from the API.
let channelNames = {};
// Channel max-alarm temperature (channel -> °C). Kept in sync from the API.
let channelThresholds = {};
let editingChannel = null; // pause edit-card refresh while a name is edited
let lastLatest = null;
let lastConnected = false;

function displayName(channel) {
  return channelNames[channel] || `Channel ${channel}`;
}

function applyNames(list) {
  channelNames = {};
  channelThresholds = {};
  (list || []).forEach((c) => {
    if (c.name) channelNames[c.channel] = c.name;
    if (c.high != null) channelThresholds[c.channel] = c.high;
  });
  updateChartLabels();
}

function isAlarm(c) {
  // Over the max-alarm temperature. No lower limit.
  return c.temp_c != null && c.high != null && c.temp_c > c.high;
}

function updateChartLabels() {
  let changed = false;
  datasetByChannel.forEach((ds, channel) => {
    const label = displayName(channel);
    if (ds.label !== label) {
      ds.label = label;
      changed = true;
    }
  });
  if (changed && chart) chart.update("none");
}

function initChart() {
  const ctx = document.getElementById("chart").getContext("2d");
  chart = new Chart(ctx, {
    type: "line",
    data: chartData,
    options: {
      animation: false,
      responsive: true,
      maintainAspectRatio: false,
      parsing: false, // data is already {x, y}
      interaction: { mode: "nearest", axis: "x", intersect: false },
      scales: {
        x: {
          type: "linear",
          title: { display: true, text: "Time since capture (s)", color: "#8b98a5" },
          ticks: { color: "#8b98a5", maxTicksLimit: 10, precision: 0 },
          grid: { color: "#2a3441" },
        },
        y: {
          // Autoscale with padding so readings outside any fixed band are still
          // visible (no silent clipping). Nulls are excluded by Chart.js.
          grace: "8%",
          ticks: { color: "#8b98a5", maxTicksLimit: 11 },
          grid: { color: "#2a3441" },
          title: { display: true, text: "Temperature (°C)", color: "#8b98a5" },
        },
      },
      plugins: {
        legend: {
          labels: {
            color: "#e6edf3",
            usePointStyle: true,
            pointStyle: "rectRounded",
            boxWidth: 12,
            boxHeight: 12,
            padding: 14,
          },
        },
        tooltip: {
          callbacks: {
            // X is "seconds since capture"; show the absolute wall-clock time.
            title: (items) => {
              if (!items.length) return "";
              const xSec = items[0].parsed.x;
              if (captureT0Ms != null) {
                return new Date(captureT0Ms + xSec * 1000).toLocaleString();
              }
              return `${xSec}s`;
            },
            label: (item) => {
              const y = item.parsed.y;
              return `${item.dataset.label}: ${y == null ? "--" : y.toFixed(2)} °C`;
            },
          },
        },
        zoom: {
          pan: { enabled: true, mode: "xy" },
          zoom: {
            wheel: { enabled: true },
            pinch: { enabled: true },
            mode: "xy",
          },
        },
      },
    },
  });
}

function datasetFor(channel) {
  if (datasetByChannel.has(channel)) return datasetByChannel.get(channel);
  const color = PALETTE[(channel - 1) % PALETTE.length];
  const ds = {
    label: displayName(channel),
    data: [],
    borderColor: color,
    backgroundColor: color,
    borderWidth: 2,
    pointRadius: 0,
    tension: 0.25,
    // Faults arrive as null; render a real gap (not a bridged "alive" line).
    spanGaps: false,
  };
  chartData.datasets.push(ds);
  datasetByChannel.set(channel, ds);
  return ds;
}

function setStatus(state, text) {
  const el = document.getElementById("status");
  el.className = `status status--${state}`;
  document.getElementById("status-text").textContent = text;
}

function valText(c) {
  return c.temp_c == null ? "--" : c.temp_c.toFixed(2);
}

function metaText(c) {
  let m = `Ch ${c.channel} \u00B7 ${c.tc_type}`;
  if (c.high != null) m += ` \u00B7 max ${c.high}\u00B0C`;
  return m;
}

function cardClass(stale, alarm) {
  let cls = "card";
  if (stale) cls += " card--stale";
  if (alarm) cls += " card--alarm";
  return cls;
}

function buildCard(c, stale) {
  const color = PALETTE[(c.channel - 1) % PALETTE.length];
  const div = document.createElement("div");
  div.className = cardClass(stale, isAlarm(c));
  div.style.borderLeftColor = color;
  div.dataset.channel = c.channel;

  const head = document.createElement("div");
  head.className = "card__ch";
  const nameSpan = document.createElement("span");
  nameSpan.className = "card__name";
  nameSpan.textContent = displayName(c.channel); // textContent => XSS-safe
  const editBtn = document.createElement("button");
  editBtn.className = "card__edit";
  editBtn.title = "Edit channel";
  editBtn.setAttribute("aria-label", `Edit channel ${c.channel}`);
  editBtn.textContent = "\u270E"; // pencil
  editBtn.addEventListener("click", () => startEdit(c.channel));
  head.appendChild(nameSpan);
  head.appendChild(editBtn);

  const meta = document.createElement("div");
  meta.className = "card__meta";
  meta.textContent = metaText(c);

  const valDiv = document.createElement("div");
  valDiv.className = "card__val";
  valDiv.innerHTML = `${valText(c)}<small> °C</small>`; // val numeric/"--", safe

  div.appendChild(head);
  div.appendChild(meta);
  div.appendChild(valDiv);
  return div;
}

function updateCard(card, c, stale) {
  // In-place update (no full rebuild) so the cards don't flicker each poll.
  card.className = cardClass(stale, isAlarm(c));
  card.style.borderLeftColor = PALETTE[(c.channel - 1) % PALETTE.length];
  const nameSpan = card.querySelector(".card__name");
  if (nameSpan) nameSpan.textContent = displayName(c.channel);
  const meta = card.querySelector(".card__meta");
  if (meta) meta.textContent = metaText(c);
  const valDiv = card.querySelector(".card__val");
  if (valDiv) valDiv.innerHTML = `${valText(c)}<small> °C</small>`;
}

function renderCards(latest, stale) {
  const cards = document.getElementById("cards");
  const seen = new Set();
  latest.channels
    .slice()
    .sort((a, b) => a.channel - b.channel)
    .forEach((c) => {
      seen.add(String(c.channel));
      const existing = cards.querySelector(`.card[data-channel="${c.channel}"]`);
      if (!existing) {
        cards.appendChild(buildCard(c, stale));
      } else if (editingChannel !== c.channel) {
        // Skip the card being edited so typing isn't clobbered.
        updateCard(existing, c, stale);
      }
    });
  // Drop cards for channels no longer present.
  Array.from(cards.children).forEach((card) => {
    if (!seen.has(card.dataset.channel)) card.remove();
  });
  document.getElementById("cj").textContent =
    latest.cj_c == null ? "CJ: --" : `CJ: ${latest.cj_c.toFixed(2)} °C`;
}

function startEdit(channel) {
  editingChannel = channel;
  const card = document.querySelector(`.card[data-channel="${channel}"]`);
  if (!card) return;
  card.classList.add("card--editing");
  const head = card.querySelector(".card__ch");
  head.innerHTML = "";
  head.classList.add("card__ch--editing");

  const input = document.createElement("input");
  input.className = "card__input";
  input.maxLength = 40;
  input.value = channelNames[channel] || "";
  input.placeholder = `Channel ${channel}`;
  input.setAttribute("autocomplete", "off");
  input.setAttribute("spellcheck", "false");

  // Max-alarm input (°C). Blank reverts to the default max.
  const curHigh = channelThresholds[channel];
  const threshRow = document.createElement("div");
  threshRow.className = "card__thresh";
  const highInput = document.createElement("input");
  highInput.type = "number";
  highInput.step = "any";
  highInput.className = "card__num";
  highInput.placeholder = `max \u00B0C (default ${DEFAULT_HIGH})`;
  highInput.value = curHigh != null ? curHigh : "";
  threshRow.appendChild(highInput);

  // Live preview of the typed name on the card meta line.
  const preview = card.querySelector(".card__meta");
  const basePreview = preview ? preview.textContent : "";
  const updatePreview = () => {
    if (preview) {
      const typed = input.value.trim();
      preview.textContent = typed ? `${basePreview} — "${typed}"` : basePreview;
    }
  };

  const actions = document.createElement("div");
  actions.className = "card__edit-actions";

  const doSave = () => saveEdit(channel, input.value, highInput.value);

  const save = document.createElement("button");
  save.className = "card__save";
  save.textContent = "Save";
  save.addEventListener("click", doSave);

  const cancel = document.createElement("button");
  cancel.className = "card__cancel";
  cancel.textContent = "Cancel";
  cancel.addEventListener("click", () => endEdit());

  actions.appendChild(save);
  actions.appendChild(cancel);

  const onKey = (e) => {
    if (e.key === "Enter") doSave();
    else if (e.key === "Escape") endEdit();
  };
  input.addEventListener("input", updatePreview);
  input.addEventListener("keydown", onKey);
  highInput.addEventListener("keydown", onKey);

  head.appendChild(input);
  head.appendChild(threshRow);
  head.appendChild(actions);
  input.focus();
  input.select();
}

function parseNum(s) {
  s = (s ?? "").trim();
  if (s === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

async function saveEdit(channel, name, highStr) {
  try {
    const res = await fetch(`/api/channels/${channel}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.trim(), high: parseNum(highStr) }),
    });
    if (res.ok) {
      const data = await res.json();
      applyNames(data.channels);
    }
  } catch (err) {
    // On failure the next poll re-syncs from the server.
  }
  endEdit();
}

function endEdit() {
  const ch = editingChannel;
  editingChannel = null;
  // Remove the edited card so renderCards rebuilds its normal (non-editor) DOM.
  if (ch != null) {
    const card = document.querySelector(`.card[data-channel="${ch}"]`);
    if (card) card.remove();
  }
  if (lastLatest) renderCards(lastLatest, !lastConnected);
}

function chartOrigin(tMs) {
  // After capture, measure from the capture instant; otherwise from the first
  // plotted point so the timeline still starts at zero.
  if (captureT0Ms !== null) return captureT0Ms;
  if (chartStartMs === null) chartStartMs = tMs;
  return chartStartMs;
}

function pushChartPoint(latest) {
  if (!latest.ts) return;
  const tMs = Date.parse(latest.ts);
  const tSec = Math.round((tMs - chartOrigin(tMs)) / 1000);
  // Don't plot samples from before the capture instant.
  if (captureT0Ms !== null && tSec < 0) return;
  latest.channels.forEach((c) => {
    const ds = datasetFor(c.channel);
    const last = ds.data[ds.data.length - 1];
    // Same-second point (e.g. backfill tail vs first live poll) => replace,
    // don't duplicate.
    if (last && last.x === tSec) {
      last.y = c.temp_c;
    } else {
      ds.data.push({ x: tSec, y: c.temp_c });
      if (ds.data.length > MAX_POINTS) ds.data.shift();
    }
  });
  chart.update("none");
}

function resetChart() {
  chartStartMs = null;
  datasetByChannel.forEach((ds) => {
    ds.data = [];
  });
  if (chart && chart.resetZoom) chart.resetZoom();
  if (chart) chart.update("none");
}

function applyCapture(ts) {
  // ts: ISO string (the persistent timeline origin) or null.
  if (ts === captureStartTs) return; // unchanged -> keep the chart as-is
  captureStartTs = ts;
  captureT0Ms = ts ? Date.parse(ts) : null;
  const info = document.getElementById("capture-info");
  if (info) {
    info.textContent = ts
      ? `t=0 at ${new Date(ts).toLocaleTimeString()}`
      : "not captured";
  }
  resetChart(); // restart the timeline from the new origin
}

// Format an epoch-ms as "YYYY-MM-DDTHH:MM:SS+00:00" so it sorts correctly
// against the stored "+00:00" timestamps in SQLite string comparisons.
function toServerIso(ms) {
  const d = new Date(ms);
  const p = (n) => String(n).padStart(2, "0");
  return (
    `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}` +
    `T${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}+00:00`
  );
}

// Populate the chart with recent history so a page refresh shows a continuous
// line instead of redrawing from the current elapsed value.
async function backfill(channels) {
  if (captureT0Ms === null) return;
  const windowMs = MAX_POINTS * POLL_MS;
  const fromMs = Math.max(captureT0Ms, Date.now() - windowMs);
  const from = toServerIso(fromMs);
  await Promise.all(
    (channels || []).map(async (ch) => {
      try {
        const r = await fetch(
          `/api/history?channel=${ch}&from=${encodeURIComponent(from)}&limit=2000`
        );
        const d = await r.json();
        const ds = datasetFor(ch);
        (d.points || []).forEach((pt) => {
          const x = Math.round((Date.parse(pt.ts) - captureT0Ms) / 1000);
          if (x >= 0) ds.data.push({ x, y: pt.temp_c });
        });
        if (ds.data.length > MAX_POINTS) {
          ds.data.splice(0, ds.data.length - MAX_POINTS);
        }
      } catch (err) {
        // ignore; live polling will fill the chart
      }
    })
  );
  if (chart) chart.update("none");
}

async function doCapture() {
  try {
    const res = await fetch("/api/capture", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      applyCapture(data.capture_start_ts);
    }
  } catch (err) {
    // next poll will re-sync capture state
  }
}

async function poll() {
  try {
    const [latestRes, statusRes] = await Promise.all([
      fetch("/api/latest"),
      fetch("/api/status"),
    ]);
    const latest = await latestRes.json();
    const status = await statusRes.json();
    lastLatest = latest;
    lastConnected = status.connected;

    // Sync capture origin (also reflects a capture done in another browser).
    applyCapture(status.capture_start_ts ?? null);

    if (status.connected) {
      const since = status.seconds_since_last;
      setStatus("ok", `connected · last reading ${since == null ? "?" : since.toFixed(1)}s ago`);
    } else if (status.last_reading_ts) {
      setStatus("bad", `no recent data · last ${status.seconds_since_last == null ? "?" : Math.round(status.seconds_since_last) + "s"} ago`);
    } else {
      setStatus("unknown", "waiting for first reading…");
    }

    if (latest.channels && latest.channels.length) {
      // Sync names + thresholds from the poll (also reflects edits made in
      // another browser). Skip the channel currently being edited.
      latest.channels.forEach((c) => {
        if (editingChannel === c.channel) return;
        if (c.name) channelNames[c.channel] = c.name;
        else delete channelNames[c.channel];
        if (c.high != null) channelThresholds[c.channel] = c.high;
        else delete channelThresholds[c.channel];
      });
      updateChartLabels();
      renderCards(latest, !status.connected);
      // Only extend the chart with genuinely fresh data so a stalled feed
      // doesn't paint a flat "alive" line.
      if (status.connected) pushChartPoint(latest);
    }
  } catch (err) {
    setStatus("bad", "dashboard cannot reach host");
  }
}

function initDownload() {
  const form = document.getElementById("download-form");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const params = new URLSearchParams();
    const from = document.getElementById("from").value;
    const to = document.getElementById("to").value;
    if (from) params.set("from", toServerIso(new Date(from).getTime()));
    if (to) params.set("to", toServerIso(new Date(to).getTime()));
    const qs = params.toString();
    window.location.href = "/api/download" + (qs ? `?${qs}` : "");
  });
}

function initCapture() {
  const btn = document.getElementById("capture-btn");
  if (btn) btn.addEventListener("click", doCapture);
  const reset = document.getElementById("reset-zoom-btn");
  if (reset) {
    reset.addEventListener("click", () => {
      if (chart && chart.resetZoom) chart.resetZoom();
    });
  }
}

function initDeleteHistory() {
  const btn = document.getElementById("delete-history-btn");
  const modal = document.getElementById("confirm-modal");
  const cancel = document.getElementById("confirm-cancel");
  const confirmBtn = document.getElementById("confirm-delete");
  if (!btn || !modal || !cancel || !confirmBtn) return;

  const open = () => modal.classList.add("open");
  const close = () => modal.classList.remove("open");

  btn.addEventListener("click", open);
  cancel.addEventListener("click", close);
  // Click outside the dialog or press Escape to cancel.
  modal.addEventListener("click", (e) => {
    if (e.target === modal) close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && modal.classList.contains("open")) close();
  });

  confirmBtn.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    try {
      const res = await fetch("/api/history", { method: "DELETE" });
      if (res.ok) {
        const data = await res.json();
        // Timeline origin was reset server-side; apply it and clear the chart.
        applyCapture(data.capture_start_ts ?? null);
        resetChart();
      }
    } catch (err) {
      // ignore; next poll reflects server state
    }
    confirmBtn.disabled = false;
    close();
  });
}

async function init() {
  initChart();
  initDownload();
  initCapture();
  initDeleteHistory();
  // Fetch the persistent origin and backfill the chart before live polling so a
  // refresh continues the same timeline instead of restarting at zero.
  try {
    const status = await (await fetch("/api/status")).json();
    applyCapture(status.capture_start_ts ?? null);
    await backfill(status.active_channels || []);
  } catch (err) {
    // fall through to polling
  }
  poll();
  setInterval(poll, POLL_MS);
}

init();
