const API_BASE = (window.APP_CONFIG?.API_BASE_URL || "").replace(/\/$/, "");

const els = {
  customerState: document.getElementById("filter-customer-state"),
  sellerState: document.getElementById("filter-seller-state"),
  category: document.getElementById("filter-category"),
  btnReset: document.getElementById("btn-reset"),
  btnCopilot: document.getElementById("btn-copilot"),
  loadingOverlay: document.getElementById("loading-overlay"),
  loadingText: document.getElementById("loading-text"),
  errorBanner: document.getElementById("error-banner"),
  emptyState: document.getElementById("empty-state"),
  chartsGrid: document.getElementById("charts-grid"),
  cacheBadge: document.getElementById("cache-badge"),
  kpiPedidos: document.getElementById("kpi-pedidos"),
  kpiTasa: document.getElementById("kpi-tasa"),
  kpiReal: document.getElementById("kpi-real"),
  kpiEstimado: document.getElementById("kpi-estimado"),
  kpiRetraso: document.getElementById("kpi-retraso"),
  copilotStatus: document.getElementById("copilot-status"),
  copilotError: document.getElementById("copilot-error"),
  copilotOutput: document.getElementById("copilot-output"),
};

const charts = { rutas: null, categorias: null, vendedores: null, reviews: null };
let universesLoaded = false;
let activeFetchController = null;

Chart.defaults.color = "#cbd5e1";
Chart.defaults.borderColor = "rgba(148, 163, 184, 0.16)";

const valueLabelsPlugin = {
  id: "valueLabels",
  afterDatasetsDraw(chart, _args, pluginOptions) {
    const { ctx } = chart;
    const isHorizontal = chart.options.indexAxis === "y";
    const mode = pluginOptions?.mode || "percent";
    const dataset = chart.data.datasets[0];
    const meta = chart.getDatasetMeta(0);
    if (!dataset || !meta) return;

    ctx.save();
    ctx.font = '600 11px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';

    meta.data.forEach((bar, i) => {
      const raw = dataset.data[i];

      if (mode === "score") {
        ctx.textAlign = "center";
        ctx.textBaseline = "bottom";
        if (raw === null || raw === undefined) {
          ctx.fillStyle = "#64748b";
          ctx.fillText("Sin datos", bar.x, chart.scales.y.bottom - 8);
        } else {
          ctx.fillStyle = "#e2e8f0";
          ctx.fillText(Number(raw).toFixed(2), bar.x, bar.y - 6);
        }
        return;
      }

      if (raw === null || raw === undefined) return;
      const num = Number(raw);
      const isZero = num === 0;
      const formatted = Number.isInteger(num) ? `${num}%` : `${num.toFixed(2)}%`;

      if (isHorizontal) {
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillStyle = isZero ? "#34d399" : "#e2e8f0";
        ctx.fillText(isZero ? "0% (a tiempo)" : formatted, bar.x + 8, bar.y);
      } else {
        ctx.textAlign = "center";
        ctx.textBaseline = "bottom";
        ctx.fillStyle = isZero ? "#34d399" : "#e2e8f0";
        ctx.fillText(formatted, bar.x, bar.y - 6);
      }
    });

    ctx.restore();
  },
};

function getActiveFilters() {
  const f = {};
  if (els.customerState.value) f.customer_state = els.customerState.value;
  if (els.sellerState.value) f.seller_state = els.sellerState.value;
  if (els.category.value) f.product_category = els.category.value;
  return f;
}

function setLoading(isLoading, text = "Consultando métricas en AWS...") {
  els.loadingText.textContent = text;
  els.loadingOverlay.classList.toggle("hidden", !isLoading);
  els.btnReset.disabled = isLoading;
}

function showError(msg) {
  if (!msg) {
    els.errorBanner.classList.add("hidden");
    els.errorBanner.textContent = "";
    return;
  }
  els.errorBanner.textContent = msg;
  els.errorBanner.classList.remove("hidden");
}

function populateSelect(selectEl, items, defaultLabel) {
  const current = selectEl.value;
  selectEl.innerHTML = "";
  const opt0 = document.createElement("option");
  opt0.value = "";
  opt0.textContent = defaultLabel;
  selectEl.appendChild(opt0);

  for (const item of items) {
    const opt = document.createElement("option");
    opt.value = item;
    opt.textContent = item;
    selectEl.appendChild(opt);
  }
  if (current) selectEl.value = current;
}

function fmtNum(val, suffix = "") {
  if (val === null || val === undefined) return "—";
  return `${Number(val).toLocaleString("es-PE", { maximumFractionDigits: 2 })}${suffix}`;
}

function destroyChart(key) {
  if (charts[key]) {
    charts[key].destroy();
    charts[key] = null;
  }
}

function zeroDelaySubtitle(allZero) {
  return {
    display: allZero,
    text: "✓ 0% de retraso — Entregas 100% a tiempo en esta selección",
    color: "#34d399",
    align: "start",
    padding: { bottom: 10 },
    font: { size: 12, weight: "600" },
  };
}

function pctScaleConfig(values, allZero) {
  const maxVal = values.length ? Math.max(...values.map((v) => Number(v) || 0)) : 0;
  return {
    beginAtZero: true,
    max: maxVal >= 85 ? 100 : undefined,
    suggestedMax: allZero ? 10 : undefined,
    grace: maxVal >= 85 ? 0 : "10%",
    title: { display: true, text: "%" },
  };
}

function renderCharts(data) {
  const hasData = (data.kpi_general?.pedidos_entregados || 0) > 0;
  els.emptyState.classList.toggle("hidden", hasData);
  els.chartsGrid.classList.toggle("hidden", !hasData);

  if (!hasData) {
    Object.keys(charts).forEach(destroyChart);
    return;
  }

  // 1. Rutas críticas (barras horizontales)
  destroyChart("rutas");
  const rutas = data.rutas || [];
  const rutasVals = rutas.map((r) => r.tasa_retraso);
  const rutasAllZero = rutas.length > 0 && rutasVals.every((v) => Number(v) === 0);
  charts.rutas = new Chart(document.getElementById("chart-rutas"), {
    type: "bar",
    plugins: [valueLabelsPlugin],
    data: {
      labels: rutas.map((r) => r.ruta),
      datasets: [{
        label: "Tasa de retraso (%)",
        data: rutasVals,
        backgroundColor: "#f87171",
        borderRadius: 6,
        maxBarThickness: 38,
      }],
    },
    options: {
      indexAxis: "y",
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { right: rutasAllZero ? 100 : 58 } },
      plugins: {
        legend: { display: false },
        subtitle: zeroDelaySubtitle(rutasAllZero),
        valueLabels: { mode: "percent" },
        tooltip: {
          callbacks: {
            afterLabel: (ctx) => {
              const item = rutas[ctx.dataIndex];
              return `Pedidos: ${item.pedidos_entregados.toLocaleString("es-PE")} | Retraso prom: ${item.dias_retraso_prom} d`;
            },
          },
        },
      },
      scales: { x: pctScaleConfig(rutasVals, rutasAllZero) },
    },
  });

  // 2. Categorías
  destroyChart("categorias");
  const cats = data.categorias || [];
  const catsVals = cats.map((c) => c.tasa_retraso);
  const catsAllZero = cats.length > 0 && catsVals.every((v) => Number(v) === 0);
  charts.categorias = new Chart(document.getElementById("chart-categorias"), {
    type: "bar",
    plugins: [valueLabelsPlugin],
    data: {
      labels: cats.map((c) => c.categoria),
      datasets: [{
        label: "Tasa de retraso (%)",
        data: catsVals,
        backgroundColor: "#fbbf24",
        borderRadius: 6,
        maxBarThickness: 38,
      }],
    },
    options: {
      indexAxis: "y",
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { right: catsAllZero ? 100 : 58 } },
      plugins: {
        legend: { display: false },
        subtitle: zeroDelaySubtitle(catsAllZero),
        valueLabels: { mode: "percent" },
        tooltip: {
          callbacks: {
            afterLabel: (ctx) => {
              const item = cats[ctx.dataIndex];
              return `Pedidos: ${item.pedidos_entregados.toLocaleString("es-PE")} | Retraso prom: ${item.dias_retraso_prom} d`;
            },
          },
        },
      },
      scales: { x: pctScaleConfig(catsVals, catsAllZero) },
    },
  });

  // 3. Top 10 Vendedores
  destroyChart("vendedores");
  const vends = data.vendedores || [];
  const vendsVals = vends.map((v) => v.tasa_retraso);
  const vendsAllZero = vends.length > 0 && vendsVals.every((v) => Number(v) === 0);
  charts.vendedores = new Chart(document.getElementById("chart-vendedores"), {
    type: "bar",
    plugins: [valueLabelsPlugin],
    data: {
      labels: vends.map((v) => `${v.seller_id.slice(0, 8)}…`),
      datasets: [{
        label: "Tasa de retraso (%)",
        data: vendsVals,
        backgroundColor: "#38bdf8",
        borderRadius: 6,
        maxBarThickness: 44,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { top: 24 } },
      plugins: {
        legend: { display: false },
        subtitle: zeroDelaySubtitle(vendsAllZero),
        valueLabels: { mode: "percent" },
        tooltip: {
          callbacks: {
            title: (items) => `Vendedor (ID anonimizado): ${vends[items[0].dataIndex].seller_id}`,
            afterLabel: (ctx) => `Pedidos entregados: ${vends[ctx.dataIndex].pedidos_entregados.toLocaleString("es-PE")}`,
          },
        },
      },
      scales: { y: pctScaleConfig(vendsVals, vendsAllZero) },
    },
  });

  // 4. Impacto en review_score por grupo de retraso
  destroyChart("reviews");
  const rev = data.reviews_por_grupo || {};
  const revKeys = ["a_tiempo", "retraso_1_3", "retraso_4_7", "retraso_8_mas"];
  const revLabels = ["A tiempo (≤0 d)", "Retraso 1–3 d", "Retraso 4–7 d", "Retraso ≥8 d"];
  charts.reviews = new Chart(document.getElementById("chart-reviews"), {
    type: "bar",
    plugins: [valueLabelsPlugin],
    data: {
      labels: revLabels,
      datasets: [{
        label: "review_score promedio (1–5)",
        data: revKeys.map((k) => rev[k]?.review_score_prom ?? null),
        backgroundColor: ["#34d399", "#fbbf24", "#fb923c", "#f87171"],
        borderRadius: 6,
        maxBarThickness: 64,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { top: 24 } },
      plugins: {
        legend: { display: false },
        valueLabels: { mode: "score" },
        tooltip: {
          callbacks: {
            afterLabel: (ctx) => {
              const k = revKeys[ctx.dataIndex];
              return `Reseñas: ${(rev[k]?.pedidos || 0).toLocaleString("es-PE")}`;
            },
          },
        },
      },
      scales: { y: { min: 0, max: 5, title: { display: true, text: "Puntaje (1 a 5)" } } },
    },
  });
}

function renderDashboard(data) {
  const g = data.kpi_general || {};
  els.kpiPedidos.textContent = fmtNum(g.pedidos_entregados);
  els.kpiTasa.textContent = fmtNum(g.tasa_retraso, "%");
  els.kpiReal.textContent = fmtNum(g.lead_time_real_prom, " d");
  els.kpiEstimado.textContent = fmtNum(g.lead_time_estimado_prom, " d");
  els.kpiRetraso.textContent = fmtNum(g.dias_retraso_prom, " d");

  if (g.tasa_retraso === null || g.tasa_retraso === undefined) {
    els.kpiTasa.style.color = "#94a3b8";
  } else if (Number(g.tasa_retraso) === 0) {
    els.kpiTasa.style.color = "#34d399";
  } else if (Number(g.tasa_retraso) <= 8) {
    els.kpiTasa.style.color = "#fbbf24";
  } else {
    els.kpiTasa.style.color = "#f87171";
  }

  if (g.dias_retraso_prom === null || g.dias_retraso_prom === undefined) {
    els.kpiRetraso.style.color = "#f1f5f9";
  } else {
    els.kpiRetraso.style.color = Number(g.dias_retraso_prom) <= 0 ? "#34d399" : "#f87171";
  }

  const active = Object.entries(data.meta?.filtros || {})
    .filter(([, v]) => v)
    .map(([k, v]) => `${k}: ${v}`);
  els.cacheBadge.textContent = active.length ? `Filtros: ${active.join(" · ")}` : "Vista global (Caché S3)";

  if (!universesLoaded && data.universos) {
    populateSelect(els.customerState, data.universos.customer_states || [], "Todos los estados");
    populateSelect(els.sellerState, data.universos.seller_states || [], "Todos los estados");
    populateSelect(els.category, data.universos.product_categories || [], "Todas las categorías");
    universesLoaded = true;
  }

  renderCharts(data);
}

async function loadDashboard() {
  if (activeFetchController) activeFetchController.abort();
  const controller = new AbortController();
  activeFetchController = controller;

  showError(null);
  const filters = getActiveFilters();
  const qs = new URLSearchParams(filters).toString();
  const url = `${API_BASE}/api/dashboard${qs ? `?${qs}` : ""}`;

  setLoading(true, qs ? "Consultando Athena / caché en AWS..." : "Cargando vista inicial desde S3...");
  try {
    const res = await fetch(url, { signal: controller.signal });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `Error HTTP ${res.status}`);
    }
    renderDashboard(data);
  } catch (err) {
    if (err.name === "AbortError") return;
    showError(`No se pudo actualizar el dashboard: ${err.message}. Se conserva la última vista válida.`);
  } finally {
    if (activeFetchController === controller) {
      activeFetchController = null;
      setLoading(false);
    }
  }
}

function formatDiagnosisHtml(rawText) {
  const escaped = rawText
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  const cleaned = escaped
    .replace(/^#{1,6}\s+(.+)$/gm, "<strong>$1</strong>")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  return cleaned
    .split(/\n{2,}/)
    .map((p) => `<p>${p.replace(/\n/g, "<br>")}</p>`)
    .join("");
}

async function requestDiagnosis() {
  els.copilotError.classList.add("hidden");
  els.copilotStatus.classList.remove("hidden");
  els.btnCopilot.disabled = true;

  try {
    const res = await fetch(`${API_BASE}/api/copilot`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(getActiveFilters()),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `Error HTTP ${res.status}`);
    }
    els.copilotOutput.classList.remove("muted");
    els.copilotOutput.innerHTML = formatDiagnosisHtml(data.diagnostico || "");
  } catch (err) {
    els.copilotError.textContent = `No se pudo generar el diagnóstico con Bedrock: ${err.message}`;
    els.copilotError.classList.remove("hidden");
  } finally {
    els.copilotStatus.classList.add("hidden");
    els.btnCopilot.disabled = false;
  }
}

function onFilterChange() {
  els.copilotOutput.classList.add("muted");
  els.copilotOutput.innerHTML =
    "Filtros actualizados. Haz clic en <strong>Generar diagnóstico (Copiloto)</strong> para analizar esta nueva vista.";
  els.copilotError.classList.add("hidden");
  loadDashboard();
}

[els.customerState, els.sellerState, els.category].forEach((sel) => {
  sel.addEventListener("change", onFilterChange);
});

els.btnReset.addEventListener("click", () => {
  els.customerState.value = "";
  els.sellerState.value = "";
  els.category.value = "";
  onFilterChange();
});
els.btnCopilot.addEventListener("click", requestDiagnosis);

loadDashboard();