/* Kestrel Provisions — Supply Chain Control Tower */

const state = {
  fy_label: "FY26-27",
  fy_quarter: "Q1",
  region_id: "",
  uom: "CASE",
  otif_grace_minutes: 0,
  limit: 10,
  min_orders: 5,
  activeTab: "overview",
  tabSeq: 0,
  askSeq: 0,
  lastAskQuestion: "",
  lastAskFilterKey: "",
};

const currentAskFilterKey = () =>
  `${state.fy_label}|${state.fy_quarter}|${state.region_id}|${state.uom}|${state.otif_grace_minutes}`;

const escapeHtml = (v) =>
  String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

const fmtPct = (v) => (v === null || v === undefined ? "N/A" : `${Number(v).toFixed(1)}%`);
const fmtNum = (v) => (v === null || v === undefined ? "N/A" : Number(v).toLocaleString("en-IN"));
const fmtInr = (v) => {
  if (v === null || v === undefined) return "N/A";
  const num = Number(v);
  if (Math.abs(num) >= 1e7) return `₹${(num / 1e7).toFixed(2)} Cr`;
  if (Math.abs(num) >= 1e5) return `₹${(num / 1e5).toFixed(2)} L`;
  return `₹${num.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
};

function deltaBadge(delta, unit = "pp", higherIsBetter = true) {
  if (delta === null || delta === undefined) {
    return `<span class="delta-pill delta-na">YoY: N/A</span>`;
  }
  const val = Number(delta);
  const sign = val > 0 ? "+" : "";
  const isGood = higherIsBetter ? val >= 0 : val <= 0;
  const cls = isGood ? "delta-up" : "delta-down";
  return `<span class="delta-pill ${cls}">YoY: ${sign}${val.toFixed(1)}${unit}</span>`;
}

function buildParams(extra = {}) {
  const params = new URLSearchParams({
    fy_label: state.fy_label,
    fy_quarter: state.fy_quarter,
    uom: state.uom,
    otif_grace_minutes: String(state.otif_grace_minutes),
  });
  if (state.region_id) {
    params.set("region_id", state.region_id);
  }
  for (const [k, v] of Object.entries(extra)) {
    params.set(k, String(v));
  }
  return params.toString();
}

async function apiGet(path) {
  const res = await fetch(path);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

async function apiPost(path, payload) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = Array.isArray(err.detail)
      ? err.detail.map((d) => d.msg || JSON.stringify(d)).join("; ")
      : err.detail;
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return res.json();
}

function showError(msg) {
  const banner = document.getElementById("error-banner");
  if (!msg) {
    banner.classList.add("hidden");
    banner.textContent = "";
  } else {
    banner.textContent = msg;
    banner.classList.remove("hidden");
  }
}

function setHtml(containerId, html) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.removeAttribute("aria-busy");
  el.innerHTML = html;
}

function clearBusyOnActiveTab() {
  const panel = document.getElementById(`tab-${state.activeTab}`);
  if (!panel) return;
  panel.querySelectorAll('[aria-busy="true"]').forEach((el) => {
    el.removeAttribute("aria-busy");
    el.innerHTML = "";
  });
}

function renderKpiCards(containerId, cards) {
  setHtml(
    containerId,
    cards
      .map(
        (c) => `
      <div class="kpi-card">
        <div class="kpi-label">${c.label}</div>
        <div class="kpi-value">${c.value}</div>
        <div class="kpi-sub">${c.sub || ""}</div>
      </div>`
      )
      .join("")
  );
}

function renderSkeletonKpis(containerId, count = 4) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.setAttribute("aria-busy", "true");
  el.innerHTML = Array.from({ length: count })
    .map(
      () => `
      <div class="kpi-card" aria-hidden="true">
        <span class="skeleton sk-label"></span>
        <span class="skeleton sk-value"></span>
        <span class="skeleton sk-sub"></span>
      </div>`
    )
    .join("");
}

function renderSkeletonRecon(containerId = "reconciliation-body") {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.setAttribute("aria-busy", "true");
  el.innerHTML = Array.from({ length: 3 })
    .map(
      () => `
      <div class="recon-box" aria-hidden="true">
        <span class="skeleton sk-label"></span>
        <span class="skeleton sk-value"></span>
      </div>`
    )
    .join("");
}

function skeletonTableHtml(rows = 5, cols = 4) {
  const colTemplate = `2fr ${Array.from({ length: Math.max(1, cols - 1) })
    .map(() => "1fr")
    .join(" ")}`;
  return Array.from({ length: rows })
    .map(
      () => `
      <div class="sk-row" style="grid-template-columns: ${colTemplate}" aria-hidden="true">
        ${Array.from({ length: cols })
          .map(() => `<span class="skeleton sk-cell"></span>`)
          .join("")}
      </div>`
    )
    .join("");
}

function renderSkeletonTable(containerId, rows = 5, cols = 4) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.setAttribute("aria-busy", "true");
  el.innerHTML = skeletonTableHtml(rows, cols);
}

function renderSkeletonWorstGrid(containerId) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.setAttribute("aria-busy", "true");
  el.innerHTML = Array.from({ length: 3 })
    .map(
      () => `
      <div class="sub-card" aria-hidden="true">
        <span class="skeleton sk-title"></span>
        ${skeletonTableHtml(5, 5)}
      </div>`
    )
    .join("");
}

function renderSkeletonAskResult() {
  const card = document.getElementById("ask-result-card");
  if (!card) return;
  card.setAttribute("aria-busy", "true");
  card.classList.remove("hidden");
  card.innerHTML = `
    <div aria-hidden="true">
      <span class="skeleton sk-label"></span>
      <span class="skeleton sk-line"></span>
      <span class="skeleton sk-line short"></span>
      ${skeletonTableHtml(4, 4)}
    </div>`;
}

function renderWorstTable(title, rows, kind) {
  if (!rows || rows.length === 0) {
    return `<div class="sub-card"><h3>${title}</h3><p class="subtitle">No rows match the current filter.</p></div>`;
  }
  const body = rows
    .map((r) => {
      const code = r.code || r.warehouse_code || r.route_code || r.outlet_code || "";
      const name = r.name || code;
      const label = code && name !== code ? `${code} · ${name}` : name;
      return `
        <tr>
          <td>${escapeHtml(label)}</td>
          <td class="num">${fmtNum(r.orders_count ?? r.total_orders)}</td>
          <td class="num">${fmtPct(r.fill_rate_pct)}</td>
          <td class="num">${fmtPct(r.otif_pct)}</td>
          <td class="num">${fmtPct(r.late_2h_pct)}</td>
        </tr>`;
    })
    .join("");

  return `
    <div class="sub-card">
      <h3>${title}</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${kind}</th>
              <th class="num">Orders</th>
              <th class="num">Fill %</th>
              <th class="num">OTIF %</th>
              <th class="num">&gt;2h Late</th>
            </tr>
          </thead>
          <tbody>${body}</tbody>
        </table>
      </div>
    </div>`;
}

async function loadOverview(seq) {
  renderSkeletonKpis("overview-kpis", 5);
  renderSkeletonRecon("reconciliation-body");
  renderSkeletonWorstGrid("overview-worst-grid");

  const qs = buildParams();
  const ov = await apiGet(`/api/v1/overview?${qs}`);
  if (seq !== state.tabSeq) return;

  const mgrBadge = document.getElementById("manager-badge");
  if (ov.regional_manager) {
    document.getElementById("manager-name").textContent = ov.regional_manager;
    mgrBadge.classList.remove("hidden");
  } else {
    mgrBadge.classList.add("hidden");
  }

  renderKpiCards("overview-kpis", [
    {
      label: `Fill Rate (${escapeHtml(ov.uom)})`,
      value: fmtPct(ov.fill_rate_pct),
      sub: `${deltaBadge(ov.yoy_fill_rate_delta_pp, "pp", true)} <span>Prior: ${fmtPct(ov.prior_fill_rate_pct)}</span>`,
    },
    {
      label: `OTIF (${ov.otif_grace_minutes}m grace)`,
      value: fmtPct(ov.otif_pct),
      sub: `${deltaBadge(ov.yoy_otif_delta_pp, "pp", true)} <span>Prior: ${fmtPct(ov.prior_otif_pct)}</span>`,
    },
    {
      label: "Cancellation Rate",
      value: fmtPct(ov.cancellation_rate_pct),
      sub: `<span>Operational exclusions applied</span>`,
    },
    {
      label: "Cold Chain Excursions",
      value: ov.excursion_rate_per_100 !== undefined ? `${Number(ov.excursion_rate_per_100).toFixed(2)} / 100` : "N/A",
      sub: `${deltaBadge(ov.yoy_excursion_delta_pp, "pp", false)} <span>Near-expiry: ${fmtNum(ov.near_expiry_cases)}</span>`,
    },
    {
      label: "Approved Returns Leakage",
      value: fmtPct(ov.returns_pct_of_dispatch),
      sub: `${deltaBadge(ov.yoy_returns_delta_pp, "pp", false)} <span>${fmtInr(ov.approved_returns_inr)} realized</span>`,
    },
  ]);

  const caseFill = ov.case_fill_rate_pct ?? (ov.uom === "CASE" ? ov.fill_rate_pct : null);
  const eachFill = ov.each_fill_rate_pct ?? (ov.uom === "EACH" ? ov.fill_rate_pct : null);
  const gapPp =
    caseFill !== null && eachFill !== null
      ? `${(Number(caseFill) - Number(eachFill)).toFixed(2)} pp`
      : "N/A";

  setHtml(
    "reconciliation-body",
    `
    <div class="recon-box">
      <div class="label">Case Fill Rate (Divya / Ops)</div>
      <div class="val">${fmtPct(caseFill)}</div>
    </div>
    <div class="recon-box">
      <div class="label">Each Fill Rate (Rakesh / Modern Trade)</div>
      <div class="val">${fmtPct(eachFill)}</div>
    </div>
    <div class="recon-box">
      <div class="label">Case − Each Spread</div>
      <div class="val">${gapPp}</div>
    </div>
  `
  );

  setHtml(
    "overview-worst-grid",
    [
      renderWorstTable("Worst Warehouses", ov.worst_warehouses, "Warehouse"),
      renderWorstTable("Worst Routes", ov.worst_routes, "Route"),
      renderWorstTable("Worst Outlets", ov.worst_outlets, "Outlet"),
    ].join("")
  );
}

async function loadService(seq) {
  renderSkeletonKpis("service-kpis", 4);
  renderSkeletonWorstGrid("service-worst-grid");

  const qs = buildParams();
  const [svc, worst] = await Promise.all([
    apiGet(`/api/v1/service/summary?${qs}`),
    apiGet(`/api/v1/service/worst?${buildParams({ limit: state.limit, min_orders: state.min_orders })}`),
  ]);
  if (seq !== state.tabSeq) return;

  renderKpiCards("service-kpis", [
    { label: `Fill Rate (${escapeHtml(svc.uom)})`, value: fmtPct(svc.fill_rate_pct), sub: `<span>Case: ${fmtPct(svc.case_fill_rate_pct)} · Each: ${fmtPct(svc.each_fill_rate_pct)}</span>` },
    { label: `OTIF (${state.otif_grace_minutes}m)`, value: fmtPct(svc.otif_pct), sub: `<span>${fmtNum(svc.otif_deliveries)} / ${fmtNum(svc.total_deliveries)}</span>` },
    { label: "Cancellation Rate", value: fmtPct(svc.cancellation_rate_pct), sub: `<span>${fmtNum(svc.cancelled_orders)} / ${fmtNum(svc.total_orders)} orders</span>` },
    { label: ">2h Late Rate", value: fmtPct(svc.late_2h_rate_pct), sub: `<span>${escapeHtml(state.fy_label)} ${escapeHtml(state.fy_quarter)}</span>` },
  ]);

  setHtml(
    "service-worst-grid",
    [
      renderWorstTable("Warehouses", worst.warehouses, "Warehouse"),
      renderWorstTable("Routes", worst.routes, "Route"),
      renderWorstTable("Outlets", worst.outlets, "Outlet"),
    ].join("")
  );
}

async function loadColdChain(seq) {
  renderSkeletonKpis("cold-chain-kpis", 4);
  renderSkeletonTable("cold-chain-trend-table", 4, 4);

  const cc = await apiGet(`/api/v1/cold-chain?${buildParams()}`);
  if (seq !== state.tabSeq) return;
  document.getElementById("cc-snapshot-badge").textContent = `Snapshot: ${cc.snapshot_date || "N/A"}`;

  renderKpiCards("cold-chain-kpis", [
    {
      label: "Excursions / 100 Chilled",
      value: Number(cc.excursion_rate_per_100 || 0).toFixed(2),
      sub: `${fmtNum(cc.excursions)} excursions / ${fmtNum(cc.chilled_deliveries)} chilled`,
    },
    {
      label: "Non-Reefer Chilled Exposure",
      value: fmtNum(cc.non_reefer_chilled_deliveries),
      sub: `${fmtNum(cc.non_reefer_excursions)} excursions on non-reefer`,
    },
    {
      label: "Near-Expiry Stock",
      value: `${fmtNum(cc.near_expiry_cases)} cases`,
      sub: `As of ${escapeHtml(cc.snapshot_date || "latest")}`,
    },
    {
      label: "RT06 Cold-Chain Returns",
      value: fmtInr(cc.rt06_returns_inr),
      sub: `${fmtNum(cc.rt06_returns_count)} approved claims`,
    },
  ]);

  const trend = cc.monthly_trend || [];
  if (trend.length === 0) {
    setHtml("cold-chain-trend-table", `<p class="subtitle">No monthly trend rows for this selection.</p>`);
    return;
  }
  setHtml(
    "cold-chain-trend-table",
    `
    <table>
      <thead>
        <tr>
          <th>Month</th>
          <th class="num">Chilled Deliveries</th>
          <th class="num">Excursions</th>
          <th class="num">Rate / 100</th>
        </tr>
      </thead>
      <tbody>
        ${trend
          .map(
            (r) => `
          <tr>
            <td>${escapeHtml(r.year_month)}</td>
            <td class="num">${fmtNum(r.chilled_deliveries)}</td>
            <td class="num">${fmtNum(r.excursions)}</td>
            <td class="num">${Number(r.excursion_rate_per_100 || 0).toFixed(2)}</td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>`
  );
}

async function loadLeakage(seq) {
  renderSkeletonKpis("leakage-kpis", 4);
  renderSkeletonTable("leakage-category-table", 5, 3);
  renderSkeletonTable("leakage-reason-table", 5, 3);
  if (!document.getElementById("freight-section").classList.contains("hidden")) {
    renderSkeletonKpis("freight-kpis", 4);
    renderSkeletonTable("freight-warehouse-table", 5, 6);
    renderSkeletonTable("freight-carrier-table", 5, 6);
  }

  const lk = await apiGet(`/api/v1/leakage?${buildParams()}`);
  if (seq !== state.tabSeq) return;

  renderKpiCards("leakage-kpis", [
    { label: "Dispatch Value", value: fmtInr(lk.dispatch_value_inr), sub: "Delivered lines net of discount" },
    { label: "Approved Returns", value: fmtInr(lk.approved_returns_inr), sub: `${fmtPct(lk.returns_pct_of_dispatch)} of dispatch` },
    { label: "Pending / Rejected Returns", value: fmtInr(lk.pending_or_rejected_returns_inr), sub: "Excluded from realized leakage" },
    { label: "Freight Cost / Case", value: lk.freight_available ? fmtInr(lk.freight_cost_per_case) : "Phase 3", sub: lk.freight_available ? "Carrier billed" : "Awaiting Partner Freight API" },
  ]);

  const banner = document.getElementById("freight-banner");
  const freightSection = document.getElementById("freight-section");
  if (!lk.freight_available) {
    banner.textContent = "Carrier-billed freight cost per delivered case will appear here once Phase 3 Partner Logistics API ingestion is completed.";
    banner.classList.remove("hidden");
    freightSection.classList.add("hidden");
  } else {
    banner.classList.add("hidden");
    freightSection.classList.remove("hidden");
    renderFreightDetails(lk);
  }

  const renderLeakTable = (elId, rows, keyCol, labelCol) => {
    if (!rows || rows.length === 0) {
      setHtml(elId, `<p class="subtitle">No approved return rows.</p>`);
      return;
    }
    setHtml(
      elId,
      `
      <table>
        <thead>
          <tr>
            <th>${labelCol}</th>
            <th class="num">Approved INR</th>
            <th class="num">% of Dispatch</th>
          </tr>
        </thead>
        <tbody>
          ${rows
            .map(
              (r) => `
            <tr>
              <td>${escapeHtml(r[keyCol] || r.name || "Unknown")}</td>
              <td class="num">${fmtInr(r.approved_returns_inr ?? r.credit_note_value_inr)}</td>
              <td class="num">${fmtPct(r.returns_pct ?? r.pct_of_dispatch)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    );
  };

  renderLeakTable("leakage-category-table", lk.by_category, "category", "Category");
  renderLeakTable("leakage-reason-table", lk.by_reason || [], "return_reason_code", "Reason Code");
}

function renderFreightDetails(lk) {
  renderKpiCards("freight-kpis", [
    { label: "Freight Cost / Delivered Case", value: `₹${Number(lk.freight_cost_per_case || 0).toFixed(2)}`, sub: "Billed across delivered cases" },
    { label: "Total Freight Spend", value: fmtInr(lk.freight_total_inr), sub: `${escapeHtml(state.fy_label)} ${escapeHtml(state.fy_quarter)}` },
    { label: "Paid Freight", value: fmtInr(lk.freight_paid_inr), sub: "Settled carrier invoices" },
    { label: "Disputed / Pending Freight", value: fmtInr(lk.freight_disputed_pending_inr), sub: "Under carrier review" },
  ]);

  const whRows = lk.freight_by_warehouse || [];
  if (whRows.length === 0) {
    setHtml("freight-warehouse-table", `<p class="subtitle">No warehouse freight rows for this selection.</p>`);
  } else {
    setHtml(
      "freight-warehouse-table",
      `
      <table>
        <thead>
          <tr>
            <th>Warehouse</th>
            <th>Region</th>
            <th class="num">Delivered Cases</th>
            <th class="num">Total Freight</th>
            <th class="num">Paid Freight</th>
            <th class="num">Cost / Case</th>
          </tr>
        </thead>
        <tbody>
          ${whRows
            .map(
              (r) => `
            <tr>
              <td>${escapeHtml(r.warehouse_code)} &middot; ${escapeHtml(r.warehouse_name)}</td>
              <td>${escapeHtml(r.region_name)}</td>
              <td class="num">${fmtNum(r.delivered_cases)}</td>
              <td class="num">${fmtInr(r.freight_total_inr)}</td>
              <td class="num">${fmtInr(r.freight_paid_inr)}</td>
              <td class="num">₹${Number(r.freight_cost_per_case || 0).toFixed(2)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    );
  }

  const carRows = lk.freight_by_carrier || [];
  if (carRows.length === 0) {
    setHtml("freight-carrier-table", `<p class="subtitle">No carrier freight rows for this selection.</p>`);
  } else {
    setHtml(
      "freight-carrier-table",
      `
      <table>
        <thead>
          <tr>
            <th>Carrier</th>
            <th class="num">Invoices</th>
            <th class="num">Total Freight</th>
            <th class="num">Paid</th>
            <th class="num">Disputed / Pending</th>
            <th class="num">Share %</th>
          </tr>
        </thead>
        <tbody>
          ${carRows
            .map(
              (r) => `
            <tr>
              <td>${escapeHtml(r.carrier_name)} (${escapeHtml(r.carrier_id)})</td>
              <td class="num">${fmtNum(r.invoice_count)}</td>
              <td class="num">${fmtInr(r.freight_total_inr)}</td>
              <td class="num">${fmtInr(r.freight_paid_inr)}</td>
              <td class="num">${fmtInr(r.disputed_pending_inr)}</td>
              <td class="num">${fmtPct(r.share_pct)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    );
  }
}

async function loadPricing(seq) {
  renderSkeletonKpis("pricing-kpis", 4);
  renderSkeletonTable("pricing-city-category-table", 5, 6);
  renderSkeletonTable("pricing-top-skus-table", 6, 8);

  const city = (document.getElementById("pricing-city-input")?.value || "").trim();
  const category = (document.getElementById("pricing-category-input")?.value || "").trim();
  const params = new URLSearchParams({ min_match_score: "0.75", limit: "20" });
  if (city) params.set("city", city);
  if (category) params.set("category", category);

  const pr = await apiGet(`/api/v1/pricing?${params.toString()}`);
  if (seq !== state.tabSeq) return;

  renderKpiCards("pricing-kpis", [
    { label: "Matched Listings", value: fmtNum(pr.matched_listings), sub: "BazaarPulse SKUs >= 0.75 score" },
    { label: "Unmatched Listings", value: fmtNum(pr.unmatched_listings), sub: "Below threshold or unmapped" },
    { label: "Avg MRP vs. Shelf Gap", value: fmtPct(pr.avg_gap_pct), sub: "Positive = Kestrel MRP above shelf" },
    { label: "City × Category Pairs", value: fmtNum((pr.by_city_category || []).length), sub: "Active price comparison buckets" },
  ]);

  const ccRows = pr.by_city_category || [];
  if (ccRows.length === 0) {
    setHtml("pricing-city-category-table", `<p class="subtitle">No BazaarPulse price comparisons available for this filter.</p>`);
  } else {
    setHtml(
      "pricing-city-category-table",
      `
      <table>
        <thead>
          <tr>
            <th>City</th>
            <th>Category</th>
            <th class="num">SKUs</th>
            <th class="num">Avg Kestrel MRP</th>
            <th class="num">Avg Competitor Shelf</th>
            <th class="num">Avg Gap %</th>
          </tr>
        </thead>
        <tbody>
          ${ccRows
            .map(
              (r) => `
            <tr>
              <td>${escapeHtml(r.city)}</td>
              <td>${escapeHtml(r.category)}</td>
              <td class="num">${fmtNum(r.sku_count)}</td>
              <td class="num">₹${Number(r.avg_kestrel_mrp || 0).toFixed(2)}</td>
              <td class="num">₹${Number(r.avg_competitor_price || 0).toFixed(2)}</td>
              <td class="num">${fmtPct(r.avg_gap_pct)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    );
  }

  const skuRows = pr.top_skus || [];
  if (skuRows.length === 0) {
    setHtml("pricing-top-skus-table", `<p class="subtitle">No matched SKU listings available for this filter.</p>`);
  } else {
    setHtml(
      "pricing-top-skus-table",
      `
      <table>
        <thead>
          <tr>
            <th>SKU</th>
            <th>Product</th>
            <th>Category</th>
            <th>City</th>
            <th class="num">Kestrel MRP</th>
            <th class="num">Min Shelf</th>
            <th class="num">Avg Shelf</th>
            <th class="num">Gap INR</th>
            <th class="num">Gap %</th>
            <th>Retailer</th>
            <th class="num">Dispatch Value</th>
          </tr>
        </thead>
        <tbody>
          ${skuRows
            .map(
              (r) => `
            <tr>
              <td><code>${escapeHtml(r.sku_code)}</code></td>
              <td>${escapeHtml(r.product_name)}</td>
              <td>${escapeHtml(r.category)}</td>
              <td>${escapeHtml(r.city)}</td>
              <td class="num">₹${Number(r.kestrel_mrp || 0).toFixed(2)}</td>
              <td class="num">₹${Number(r.min_competitor_price || 0).toFixed(2)}</td>
              <td class="num">₹${Number(r.avg_competitor_price || 0).toFixed(2)}</td>
              <td class="num">₹${Number(r.gap_inr || 0).toFixed(2)}</td>
              <td class="num">${fmtPct(r.gap_pct)}</td>
              <td>${escapeHtml(r.retailer)}</td>
              <td class="num">${fmtInr(r.dispatch_value_inr)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    );
  }
}

async function loadDqAudit(seq) {
  renderSkeletonTable("dq-table", 6, 4);

  const dq = await apiGet("/api/v1/dq-audit");
  if (seq !== state.tabSeq) return;
  const rows = dq.anomalies || [];
  setHtml(
    "dq-table",
    `
    <table>
      <thead>
        <tr>
          <th>Anomaly Key</th>
          <th>Description</th>
          <th class="num">Record Count</th>
          <th>Notes</th>
        </tr>
      </thead>
      <tbody>
        ${rows
          .map(
            (r) => `
          <tr>
            <td><code>${escapeHtml(r.anomaly_key)}</code></td>
            <td>${escapeHtml(r.description)}</td>
            <td class="num">${fmtNum(r.record_count)}</td>
            <td>${escapeHtml(r.notes || "")}</td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>`
  );
}

function renderAskResult(res) {
  const card = document.getElementById("ask-result-card");
  card.removeAttribute("aria-busy");
  const cols = res.columns || [];
  const rows = res.rows || [];
  const caveats = res.caveats || [];

  const caveatsHtml =
    caveats.length > 0
      ? `<ul class="ask-caveats">${caveats.map((c) => `<li>${escapeHtml(c)}</li>`).join("")}</ul>`
      : "";

  let tableHtml = "";
  if (cols.length > 0 && rows.length > 0) {
    const headHtml = cols
      .map((col) => {
        const isNum = rows.some((r) => typeof r[col] === "number");
        return `<th${isNum ? ' class="num"' : ""}>${escapeHtml(col)}</th>`;
      })
      .join("");
    const bodyHtml = rows
      .map(
        (row) =>
          `<tr>${cols
            .map((col) => {
              const val = row[col];
              const isNum = typeof val === "number";
              return `<td${isNum ? ' class="num"' : ""}>${escapeHtml(val ?? "")}</td>`;
            })
            .join("")}</tr>`
      )
      .join("");
    tableHtml = `
      <div class="table-wrap">
        <table>
          <thead><tr>${headHtml}</tr></thead>
          <tbody>${bodyHtml}</tbody>
        </table>
      </div>`;
  }

  const traceMeta = res.trace_id
    ? ` · ${escapeHtml(res.trace_id)} · ${Number(res.latency_ms || 0).toFixed(1)} ms`
    : "";
  const sqlHtml = `
    <details class="ask-sql-details">
      <summary>SQL &amp; Trace (${escapeHtml(res.mode || "unknown")}${traceMeta})</summary>
      <pre><code>${escapeHtml(res.sql_used || "No SQL executed")}</code></pre>
    </details>`;

  state.lastAskQuestion = res.question || "";
  state.lastAskFilterKey = currentAskFilterKey();

  card.innerHTML = `
    <div class="ask-result-header">
      <span class="ask-result-question">${escapeHtml(res.question)}</span>
      <div class="ask-result-actions">
        <button type="button" id="ask-rerun-btn" class="ask-rerun-btn hidden">Filters changed · Re-run</button>
        <button type="button" id="ask-clear-btn" class="ask-clear-btn">Clear</button>
      </div>
    </div>
    <p class="ask-answer-text">${escapeHtml(res.answer_text)}</p>
    ${caveatsHtml}
    ${tableHtml}
    ${sqlHtml}`;
  card.classList.remove("hidden");

  document.getElementById("ask-rerun-btn").addEventListener("click", () => {
    if (state.lastAskQuestion) submitAsk(state.lastAskQuestion);
  });
  document.getElementById("ask-clear-btn").addEventListener("click", () => {
    state.lastAskQuestion = "";
    state.lastAskFilterKey = "";
    card.classList.add("hidden");
    card.innerHTML = "";
  });
}

function syncAskFilterBanner() {
  const rerunBtn = document.getElementById("ask-rerun-btn");
  if (!rerunBtn) return;
  const stale = Boolean(state.lastAskQuestion) && currentAskFilterKey() !== state.lastAskFilterKey;
  rerunBtn.classList.toggle("hidden", !stale);
}

async function submitAsk(rawQuestion) {
  const question = (rawQuestion ?? document.getElementById("ask-input").value ?? "").trim();
  if (question.length < 3) {
    showError("Please enter a question of at least 3 characters.");
    return;
  }
  showError(null);
  const seq = ++state.askSeq;
  const btn = document.getElementById("ask-submit-btn");
  btn.disabled = true;
  btn.textContent = "Asking…";
  renderSkeletonAskResult();
  try {
    const res = await apiPost("/api/v1/ask", {
      question,
      fy_label: state.fy_label,
      fy_quarter: state.fy_quarter,
      region_id: state.region_id ? Number(state.region_id) : null,
      uom: state.uom,
      otif_grace_minutes: state.otif_grace_minutes,
    });
    if (seq !== state.askSeq) return;
    renderAskResult(res);
  } catch (err) {
    if (seq !== state.askSeq) return;
    const card = document.getElementById("ask-result-card");
    card.removeAttribute("aria-busy");
    card.innerHTML = "";
    card.classList.add("hidden");
    showError(`Ask-Anything failed: ${err.message}`);
  } finally {
    if (seq === state.askSeq) {
      btn.disabled = false;
      btn.textContent = "Ask";
    }
  }
}

async function refreshActiveTab() {
  showError(null);
  syncAskFilterBanner();
  const seq = ++state.tabSeq;
  try {
    if (state.activeTab === "overview") await loadOverview(seq);
    else if (state.activeTab === "service") await loadService(seq);
    else if (state.activeTab === "cold-chain") await loadColdChain(seq);
    else if (state.activeTab === "leakage") await loadLeakage(seq);
    else if (state.activeTab === "pricing") await loadPricing(seq);
    else if (state.activeTab === "dq-audit") await loadDqAudit(seq);
  } catch (err) {
    if (seq === state.tabSeq) {
      clearBusyOnActiveTab();
      showError(`Failed to load ${state.activeTab}: ${err.message}`);
    }
  }
}

function applyTheme(theme) {
  const isDark = theme === "dark";
  if (isDark) {
    document.documentElement.setAttribute("data-theme", "dark");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  const btn = document.getElementById("theme-toggle");
  const icon = document.getElementById("theme-icon");
  const label = document.getElementById("theme-label");
  if (btn) btn.setAttribute("aria-pressed", String(isDark));
  if (icon) icon.innerHTML = isDark ? "&#9728;" : "&#9790;";
  if (label) label.textContent = isDark ? "Light" : "Dark";
}

function initThemeToggle() {
  const current =
    document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  applyTheme(current);
  const btn = document.getElementById("theme-toggle");
  if (!btn) return;
  btn.addEventListener("click", () => {
    const next =
      document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    applyTheme(next);
    try {
      localStorage.setItem("kp_theme", next);
    } catch (_e) {
      /* ignore storage errors */
    }
  });
}

async function init() {
  initThemeToggle();
  renderSkeletonKpis("overview-kpis", 5);
  renderSkeletonRecon("reconciliation-body");
  renderSkeletonWorstGrid("overview-worst-grid");

  try {
    const [health, filters] = await Promise.all([
      apiGet("/api/v1/health"),
      apiGet("/api/v1/filters"),
    ]);

    const pill = document.getElementById("health-pill");
    pill.classList.add("ok");
    document.getElementById("health-text").textContent = `DB OK (${health.status})`;

    const qSelect = document.getElementById("quarter-select");
    qSelect.innerHTML = filters.quarters
      .map((q) => {
        const val = `${q.fy_label}|${q.fy_quarter}`;
        const selected = q.fy_label === "FY26-27" && q.fy_quarter === "Q1" ? "selected" : "";
        return `<option value="${escapeHtml(val)}" ${selected}>${escapeHtml(q.fy_label)} ${escapeHtml(q.fy_quarter)}</option>`;
      })
      .join("");

    const rSelect = document.getElementById("region-select");
    rSelect.innerHTML =
      `<option value="">All Regions (National)</option>` +
      filters.regions
        .map(
          (r) =>
            `<option value="${escapeHtml(r.region_id)}">${escapeHtml(r.region_name)} (${escapeHtml(r.regional_manager)})</option>`
        )
        .join("");

    qSelect.addEventListener("change", (e) => {
      const [fy_label, fy_quarter] = e.target.value.split("|");
      state.fy_label = fy_label;
      state.fy_quarter = fy_quarter;
      refreshActiveTab();
    });

    rSelect.addEventListener("change", (e) => {
      state.region_id = e.target.value;
      refreshActiveTab();
    });

    document.querySelectorAll("#uom-toggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#uom-toggle .seg-btn").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-pressed", "false");
        });
        btn.classList.add("active");
        btn.setAttribute("aria-pressed", "true");
        state.uom = btn.dataset.uom;
        refreshActiveTab();
      });
    });

    document.querySelectorAll("#grace-toggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#grace-toggle .seg-btn").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-pressed", "false");
        });
        btn.classList.add("active");
        btn.setAttribute("aria-pressed", "true");
        state.otif_grace_minutes = Number(btn.dataset.grace);
        refreshActiveTab();
      });
    });

    document.getElementById("min-orders-select").addEventListener("change", (e) => {
      state.min_orders = Number(e.target.value);
      refreshActiveTab();
    });

    document.getElementById("limit-select").addEventListener("change", (e) => {
      state.limit = Number(e.target.value);
      refreshActiveTab();
    });

    document.getElementById("pricing-apply-btn").addEventListener("click", () => {
      if (state.activeTab === "pricing") refreshActiveTab();
    });

    ["pricing-city-input", "pricing-category-input"].forEach((id) => {
      document.getElementById(id).addEventListener("keydown", (e) => {
        if (e.key === "Enter" && state.activeTab === "pricing") {
          refreshActiveTab();
        }
      });
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-selected", "false");
        });
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        btn.setAttribute("aria-selected", "true");
        state.activeTab = btn.dataset.tab;
        document.getElementById(`tab-${state.activeTab}`).classList.add("active");
        refreshActiveTab();
      });
    });

    document.getElementById("ask-submit-btn").addEventListener("click", () => {
      submitAsk();
    });

    document.getElementById("ask-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        submitAsk();
      }
    });

    document.querySelectorAll(".ask-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const q = chip.dataset.question || "";
        document.getElementById("ask-input").value = q;
        submitAsk(q);
      });
    });

    await refreshActiveTab();
  } catch (err) {
    clearBusyOnActiveTab();
    showError(`Initialization error: ${err.message}`);
  }
}

document.addEventListener("DOMContentLoaded", init);
