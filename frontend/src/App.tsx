import { useCallback, useEffect, useMemo, useState } from "react";
import { AllocationChart, ClientEquityChart, EquityCurveChart } from "./charts";
import type {
  AuditEntry,
  ClientDetailPayload,
  ClientReport,
  DecisionRecord,
  EquityPoint,
  SummaryReport,
  SystemConfigPayload,
} from "./types";

type NavSection = "overview" | "clients" | "compliance" | "stress" | "audit" | "config";

const REASON_COLORS = ["#c58f36", "#184e42", "#5c8d7b", "#9ca3af", "#b42318"];

function formatCurrency(val: number): string {
  if (Math.abs(val) >= 1_000_000) return `$${(val / 1_000_000).toFixed(2)}M`;
  if (Math.abs(val) >= 1_000) return `$${(val / 1_000).toFixed(1)}K`;
  return `$${val.toFixed(0)}`;
}

function VerityLogo() {
  return (
    <svg width="26" height="26" viewBox="0 0 28 28" fill="none">
      <path d="M4 5L14 23L24 5H19L14 14.5L9 5H4Z" fill="#f6f4ef" />
      <path d="M11 5L14 10.5L17 5H11Z" fill="#4f9d88" />
    </svg>
  );
}

export default function App() {
  const [nav, setNav] = useState<NavSection>("overview");
  const [summary, setSummary] = useState<SummaryReport | null>(null);
  const [equity, setEquity] = useState<EquityPoint[]>([]);
  const [clients, setClients] = useState<ClientReport[]>([]);
  const [selectedClientId, setSelectedClientId] = useState<string | null>(null);
  const [clientDetail, setClientDetail] = useState<ClientDetailPayload | null>(null);
  const [clientTab, setClientTab] = useState<"overview" | "allocation" | "holdings" | "trades" | "events">("overview");
  const [configData, setConfigData] = useState<SystemConfigPayload | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Clients filters
  const [clientSearch, setClientSearch] = useState("");
  const [riskFilter, setRiskFilter] = useState("ALL");
  const [kycFilter, setKycFilter] = useState("ALL");
  const [clientSort, setClientSort] = useState<"return" | "sharpe" | "nav" | "drawdown">("return");
  const [clientPage, setClientPage] = useState(1);

  // Compliance feed state
  const [decItems, setDecItems] = useState<DecisionRecord[]>([]);
  const [decMeta, setDecMeta] = useState({ total: 0, approved: 0, rejected: 0 });
  const [decPage, setDecPage] = useState(1);
  const [decClient, setDecClient] = useState("");
  const [decReason, setDecReason] = useState("");
  const [decOutcome, setDecOutcome] = useState("");
  const [decProposer, setDecProposer] = useState("");
  const [decDayMin, setDecDayMin] = useState("");
  const [decDayMax, setDecDayMax] = useState("");

  // Audit state
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [auditTotal, setAuditTotal] = useState(0);
  const [auditPage, setAuditPage] = useState(1);
  const [copiedHash, setCopiedHash] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);
  const [organicRejections, setOrganicRejections] = useState<
    { label: string; value: number; color: string }[]
  >([]);
  const [auditVerifyResult, setAuditVerifyResult] = useState<{
    valid: boolean;
    error?: string | null;
    entry_count: number;
    head_hash: string;
    independent_valid?: boolean;
    hard_breaches?: number;
    unsuitable_trades?: number;
  } | null>(null);

  const copyAuditHash = useCallback(async (hash: string) => {
    if (!hash) return;
    try {
      await navigator.clipboard.writeText(hash);
      setCopiedHash(true);
      window.setTimeout(() => setCopiedHash(false), 1800);
    } catch {
      // Ignore clipboard failures in restricted browser contexts
    }
  }, []);

  const loadCoreData = useCallback(async () => {
    try {
      setLoadError(null);
      const [sumRes, eqRes, cliRes, cfgRes, rejFirstRes] = await Promise.all([
        fetch("/api/summary"),
        fetch("/api/equity"),
        fetch("/api/clients"),
        fetch("/api/config"),
        fetch("/api/decisions?status=REJECT&page=1&page_size=200"),
      ]);
      if (!sumRes.ok) throw new Error(`Failed loading summary (${sumRes.status})`);
      setSummary((await sumRes.json()) as SummaryReport);
      if (eqRes.ok) setEquity((await eqRes.json()) as EquityPoint[]);
      if (cliRes.ok) {
        const cp = (await cliRes.json()) as { clients: ClientReport[] };
        setClients(cp.clients);
      }
      if (cfgRes.ok) setConfigData((await cfgRes.json()) as SystemConfigPayload);
      if (rejFirstRes.ok) {
        const firstPage = (await rejFirstRes.json()) as {
          total: number;
          items: DecisionRecord[];
        };
        const allRejected = [...firstPage.items];
        const totalPages = Math.ceil(firstPage.total / 200);
        if (totalPages > 1) {
          const rest = await Promise.all(
            Array.from({ length: totalPages - 1 }, (_, i) =>
              fetch(`/api/decisions?status=REJECT&page=${i + 2}&page_size=200`).then((r) =>
                r.ok ? (r.json() as Promise<{ items: DecisionRecord[] }>) : { items: [] }
              )
            )
          );
          for (const page of rest) allRejected.push(...page.items);
        }
        const counts: Record<string, number> = {};
        for (const d of allRejected) {
          if (d.proposer !== "chaos") {
            counts[d.reason_code] = (counts[d.reason_code] ?? 0) + 1;
          }
        }
        setOrganicRejections(
          Object.entries(counts)
            .sort((a, b) => b[1] - a[1])
            .map(([label, value], idx) => ({
              label,
              value,
              color: REASON_COLORS[idx % REASON_COLORS.length],
            }))
        );
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Failed to load data");
    }
  }, []);

  const loadDecisions = useCallback(async () => {
    const params = new URLSearchParams({ page: String(decPage), page_size: "12" });
    if (decClient) params.set("client_id", decClient);
    if (decReason) params.set("reason_code", decReason);
    if (decOutcome) params.set("status", decOutcome);
    if (decProposer) params.set("proposer", decProposer);
    if (decDayMin) params.set("day_min", decDayMin);
    if (decDayMax) params.set("day_max", decDayMax);
    const res = await fetch(`/api/decisions?${params.toString()}`);
    if (res.ok) {
      const data = await res.json();
      setDecItems(data.items);
      setDecMeta({ total: data.total, approved: data.approved, rejected: data.rejected });
    }
  }, [decPage, decClient, decReason, decOutcome, decProposer, decDayMin, decDayMax]);

  const loadAudit = useCallback(async () => {
    const [listRes, verRes] = await Promise.all([
      fetch(`/api/audit?page=${auditPage}&page_size=15`),
      fetch("/api/audit/verify"),
    ]);
    if (listRes.ok) {
      const data = await listRes.json();
      setAuditEntries(data.items);
      setAuditTotal(data.total);
    }
    if (verRes.ok) setAuditVerifyResult(await verRes.json());
  }, [auditPage]);

  useEffect(() => {
    void loadCoreData();
  }, [loadCoreData]);

  useEffect(() => {
    if (nav === "compliance") void loadDecisions();
  }, [nav, loadDecisions]);

  useEffect(() => {
    if (nav === "audit") void loadAudit();
  }, [nav, loadAudit]);

  useEffect(() => {
    if (!selectedClientId) {
      setClientDetail(null);
      return;
    }
    fetch(`/api/clients/${selectedClientId}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setClientDetail(d as ClientDetailPayload | null))
      .catch(() => setClientDetail(null));
  }, [selectedClientId]);

  const filteredClients = useMemo(() => {
    const q = clientSearch.trim().toUpperCase();
    const list = clients.filter((c) => {
      if (q && !c.client_id.includes(q)) return false;
      if (riskFilter !== "ALL" && String(c.risk_tolerance) !== riskFilter) return false;
      if (kycFilter !== "ALL" && c.kyc_status !== kycFilter) return false;
      return true;
    });
    list.sort((a, b) => {
      if (clientSort === "sharpe") return b.sharpe - a.sharpe;
      if (clientSort === "nav") return b.final_nav_dollars - a.final_nav_dollars;
      if (clientSort === "drawdown") return b.max_drawdown_pct - a.max_drawdown_pct;
      return b.total_return_pct - a.total_return_pct;
    });
    return list;
  }, [clients, clientSearch, riskFilter, kycFilter, clientSort]);

  const pagedClients = filteredClients.slice((clientPage - 1) * 10, clientPage * 10);
  const totalClientPages = Math.max(1, Math.ceil(filteredClients.length / 10));

  const totalAum = useMemo(
    () => clients.reduce((sum, c) => sum + c.final_nav_dollars, 0),
    [clients]
  );

  const exportDecisionsCsv = useCallback(async () => {
    setExportingCsv(true);
    try {
      const buildParams = (page: number) => {
        const params = new URLSearchParams({ page: String(page), page_size: "200" });
        if (decClient) params.set("client_id", decClient);
        if (decReason) params.set("reason_code", decReason);
        if (decOutcome) params.set("status", decOutcome);
        if (decProposer) params.set("proposer", decProposer);
        if (decDayMin) params.set("day_min", decDayMin);
        if (decDayMax) params.set("day_max", decDayMax);
        return params.toString();
      };
      const firstRes = await fetch(`/api/decisions?${buildParams(1)}`);
      if (!firstRes.ok) return;
      const firstData = (await firstRes.json()) as { total: number; items: DecisionRecord[] };
      const rows = [...firstData.items];
      const totalPages = Math.ceil(firstData.total / 200);
      for (let p = 2; p <= totalPages; p += 1) {
        const r = await fetch(`/api/decisions?${buildParams(p)}`);
        if (r.ok) {
          const d = (await r.json()) as { items: DecisionRecord[] };
          rows.push(...d.items);
        }
      }
      const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
      const header = [
        "day",
        "order_id",
        "client_id",
        "proposed_by",
        "proposer",
        "ticker",
        "side",
        "qty",
        "status",
        "reason_code",
        "price_dollars",
        "latency_us",
        "detail",
      ].join(",");
      const csvLines = [
        header,
        ...rows.map((d) =>
          [
            d.day,
            d.order_id,
            d.client_id,
            d.proposed_by,
            d.proposer,
            d.ticker,
            d.side,
            d.qty,
            d.status,
            d.reason_code,
            (d.price_cents / 100).toFixed(2),
            (d.latency_ns / 1000).toFixed(2),
            d.detail,
          ]
            .map(esc)
            .join(",")
        ),
      ];
      const blob = new Blob([csvLines.join("\n")], { type: "text/csv;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "verity-decisions.csv";
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setExportingCsv(false);
    }
  }, [decClient, decReason, decOutcome, decProposer, decDayMin, decDayMax]);

  const crashWindow = useMemo(
    () =>
      configData
        ? {
            startDay: configData.market.crash_start_day,
            endDay: configData.market.crash_start_day + configData.market.crash_duration_days,
          }
        : undefined,
    [configData]
  );

  const organicRejectionTotal = useMemo(
    () => organicRejections.reduce((sum, r) => sum + r.value, 0),
    [organicRejections]
  );

  const unsuitableCount = summary?.rejections_by_reason["UNSUITABLE_RISK"] ?? 0;

  return (
    <div className="layout">
      <aside className="sidebar">
        <div>
          <div className="brand">
            <VerityLogo />
            <span>VERITY</span>
          </div>
          <nav className="nav-list">
            {(
              [
                ["overview", "Overview"],
                ["clients", "Clients"],
                ["compliance", "Compliance"],
                ["stress", "Stress Lab"],
                ["audit", "Audit"],
                ["config", "Config"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                className={`nav-item ${nav === key ? "active" : ""}`}
                onClick={() => {
                  setNav(key);
                  setSelectedClientId(null);
                }}
              >
                {label}
              </button>
            ))}
          </nav>
        </div>
        <div className="sidebar-footer">Simulation Engine v1.0</div>
      </aside>

      <main className="main">
        <div className="topbar">
          <div>
            <h1 className="page-title">
              {nav === "overview" && "Overview"}
              {nav === "clients" && (selectedClientId ? `Client ${selectedClientId}` : "Clients")}
              {nav === "compliance" && "Compliance Feed"}
              {nav === "stress" && "Stress Lab"}
              {nav === "audit" && "Audit Chain"}
              {nav === "config" && "Limits & Configuration"}
            </h1>
            <p className="page-subtitle">
              {nav === "overview" && "Portfolio performance, compliance and system health at a glance."}
              {nav === "clients" &&
                (selectedClientId
                  ? "Per-account equity curve, holdings, profile changes and compliance timeline."
                  : "Browse all client performance and risk metrics.")}
              {nav === "compliance" && "Every proposal, decision and deterministic gate reason code."}
              {nav === "stress" && "Crash regime resilience, gate latency percentiles and remediation telemetry."}
              {nav === "audit" && "Append-only SHA-256 hash chain verification and event explorer."}
              {nav === "config" && "Live YAML thresholds driving the compliance gate and market simulation."}
            </p>
          </div>
          <div className="status-bar">
            <span className="pill" title={summary ? `Seed #${summary.seed}` : undefined}>
              Run {summary ? summary.audit_head_hash.slice(0, 8) : "--"}
            </span>
            <span className="pill">
              Results loaded{summary?.generated_at ? ` · ${summary.generated_at}` : ""}
            </span>
            <button className="btn-ghost" onClick={() => void loadCoreData()}>
              Refresh
            </button>
          </div>
        </div>

        {loadError && (
          <div className="card" style={{ borderColor: "#b42318", marginBottom: 16 }}>
            <strong style={{ color: "#b42318" }}>Load Error:</strong> {loadError}
          </div>
        )}

        {nav === "overview" && summary && (
          <>
            <div className="grid-4">
              <div className="card">
                <div className="kpi-row">
                  <div className="kpi-icon">&#10003;</div>
                  <div>
                    <div className="kpi-label">Hard-Limit Breaches</div>
                    <div className="kpi-value">{summary.hard_limit_breaches}</div>
                    <div className="kpi-sub">Target: 0</div>
                  </div>
                </div>
              </div>
              <div className="card">
                <div className="kpi-row">
                  <div className="kpi-icon">&#9878;</div>
                  <div>
                    <div className="kpi-label">Unsuitable Trades Executed</div>
                    <div className="kpi-value">{summary.unsuitable_trades ?? 0}</div>
                    <div className="kpi-sub">Blocked at Gate: {unsuitableCount}</div>
                  </div>
                </div>
              </div>
              <div className="card">
                <div className="kpi-row">
                  <div className="kpi-icon">$</div>
                  <div>
                    <div className="kpi-label">Total AUM</div>
                    <div className="kpi-value">{formatCurrency(totalAum)}</div>
                    <div className={`kpi-sub ${summary.aggregate_return_pct >= 0 ? "delta-pos" : "delta-neg"}`}>
                      {summary.aggregate_return_pct >= 0 ? "+" : ""}
                      {summary.aggregate_return_pct.toFixed(2)}% (vs {summary.baseline_return_pct.toFixed(2)}% BH)
                    </div>
                  </div>
                </div>
              </div>
              <div className="card">
                <div className="kpi-row">
                  <div className="kpi-icon">S</div>
                  <div>
                    <div className="kpi-label">Sharpe Ratio</div>
                    <div className="kpi-value">{summary.aggregate_sharpe.toFixed(2)}</div>
                    <div className="kpi-sub">vs {summary.baseline_sharpe.toFixed(2)} (BH)</div>
                  </div>
                </div>
              </div>
            </div>

            <div className="grid-2-1">
              <div className="card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <h3 className="card-title">Portfolio Equity Curve</h3>
                  <span className="kpi-sub">
                    <strong style={{ color: "#184e42" }}>&mdash; Strategy</strong> &nbsp; &middot; &nbsp;
                    <span style={{ color: "#6b7280" }}>-- Buy &amp; Hold</span>
                    {crashWindow && (
                      <>
                        {" "}
                        &nbsp; &middot; &nbsp;
                        <span style={{ color: "#b42318" }}>
                          &#9632; Crash (Days {crashWindow.startDay}&ndash;{crashWindow.endDay})
                        </span>
                      </>
                    )}
                  </span>
                </div>
                <EquityCurveChart data={equity} crashWindow={crashWindow} />
              </div>

              <div className="card" style={{ display: "flex", flexDirection: "column", justifyContent: "space-between" }}>
                <div>
                  <h3 className="card-title">Risk Metrics</h3>
                  <div className="kpi-label" style={{ marginTop: 12 }}>Max Drawdown</div>
                  <div className="kpi-value">{summary.aggregate_max_drawdown_pct.toFixed(2)}%</div>
                  <div className="kpi-sub">vs {summary.baseline_max_drawdown_pct.toFixed(2)}% (BH)</div>

                  <div className="kpi-label" style={{ marginTop: 18 }}>Annualized Turnover (ex-onboarding)</div>
                  <div className="kpi-value">{(summary.aggregate_annualized_turnover * 100).toFixed(1)}%</div>
                  <div className="kpi-sub">
                    Onboarding Deployment: {(summary.onboarding_turnover_pct ?? 0).toFixed(1)}% &middot; Excess Return: {summary.excess_return_pct >= 0 ? "+" : ""}{summary.excess_return_pct.toFixed(2)}%
                  </div>
                </div>
                <div className="kpi-sub">
                  Soft Alerts Handled: <strong>{summary.soft_limit_alerts_triggered}</strong> &middot; Chaos Blocked: <strong>{summary.chaos_blocked ?? 0}/{summary.chaos_injected ?? 0}</strong>
                </div>
              </div>
            </div>

            <div className="grid-3">
              <div className="card">
                <h3 className="card-title">Audit Chain</h3>
                <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                  <span className={`badge ${summary.audit_chain_valid ? "badge-green" : "badge-red"}`}>
                    {summary.audit_chain_valid ? "Valid" : "Tampered"}
                  </span>
                  <span className="kpi-sub">{summary.audit_entry_count.toLocaleString()} entries</span>
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, margin: "10px 0 6px" }}>
                  <p className="mono" style={{ margin: 0, color: "#4b5563" }}>
                    Head: {summary.audit_head_hash.slice(0, 18)}...
                  </p>
                  <button className="btn-ghost" style={{ padding: "3px 8px", fontSize: 11.5 }} onClick={() => void copyAuditHash(summary.audit_head_hash)}>
                    {copiedHash ? "Copied" : "Copy"}
                  </button>
                </div>
                <button className="btn-link" onClick={() => setNav("audit")}>
                  View Details &rarr;
                </button>
              </div>

              <div className="card">
                <h3 className="card-title">Run Metadata</h3>
                <table>
                  <tbody>
                    <tr><td className="kpi-sub">Seed</td><td><strong>{summary.seed}</strong></td><td className="kpi-sub">Days</td><td><strong>{summary.days}</strong></td></tr>
                    <tr><td className="kpi-sub">Clients</td><td><strong>{summary.clients}</strong></td><td className="kpi-sub">Runtime</td><td><strong>{summary.runtime_seconds.toFixed(2)}s</strong></td></tr>
                    <tr><td className="kpi-sub">Proposed</td><td><strong>{summary.orders_proposed}</strong></td><td className="kpi-sub">Approved</td><td><strong>{summary.orders_approved}</strong></td></tr>
                  </tbody>
                </table>
              </div>

              <div className="card">
                <h3 className="card-title">Organic Rejections (ex-Chaos)</h3>
                {organicRejections.slice(0, 3).map((r) => (
                  <div key={r.label} style={{ display: "flex", justifyContent: "space-between", padding: "4px 0", fontSize: 13 }}>
                    <span>{r.label}</span>
                    <strong>{r.value}</strong>
                  </div>
                ))}
                {organicRejections.length === 0 && <p className="kpi-sub">Zero organic rejections.</p>}
                <div className="kpi-sub" style={{ marginTop: 8 }}>
                  Adversarial chaos blocked: <strong>{summary.chaos_blocked ?? 0} / {summary.chaos_injected ?? 0}</strong>
                </div>
              </div>
            </div>
          </>
        )}

        {nav === "clients" && !selectedClientId && (
          <div className="card">
            <div className="filter-bar">
              <input
                className="input"
                placeholder="Search client ID..."
                value={clientSearch}
                onChange={(e) => {
                  setClientSearch(e.target.value);
                  setClientPage(1);
                }}
              />
              <select
                className="select"
                value={riskFilter}
                onChange={(e) => {
                  setRiskFilter(e.target.value);
                  setClientPage(1);
                }}
              >
                <option value="ALL">Risk Tolerance: All</option>
                {[1, 2, 3, 4, 5].map((r) => (
                  <option key={r} value={String(r)}>Risk {r}</option>
                ))}
              </select>
              <select
                className="select"
                value={kycFilter}
                onChange={(e) => {
                  setKycFilter(e.target.value);
                  setClientPage(1);
                }}
              >
                <option value="ALL">KYC Status: All</option>
                <option value="VALID">VALID</option>
                <option value="EXPIRED">EXPIRED</option>
              </select>
              <select
                className="select"
                value={clientSort}
                onChange={(e) => setClientSort(e.target.value as typeof clientSort)}
              >
                <option value="return">Sort by: Return %</option>
                <option value="sharpe">Sort by: Sharpe</option>
                <option value="drawdown">Sort by: Max Drawdown</option>
                <option value="nav">Sort by: Final Value</option>
              </select>
            </div>

            <table>
              <thead>
                <tr>
                  <th>Client ID</th>
                  <th>Risk</th>
                  <th>KYC Status</th>
                  <th>Return %</th>
                  <th>Sharpe</th>
                  <th>Max Drawdown</th>
                  <th>Hard Breaches</th>
                  <th>Final Value</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {pagedClients.map((c) => (
                  <tr
                    key={c.client_id}
                    className="clickable"
                    onClick={() => {
                      setSelectedClientId(c.client_id);
                      setClientTab("overview");
                    }}
                  >
                    <td><strong>{c.client_id}</strong></td>
                    <td>{c.risk_tolerance}</td>
                    <td>
                      <span className={`badge ${c.kyc_status === "VALID" ? "badge-green" : "badge-red"}`}>
                        {c.kyc_status}
                      </span>
                    </td>
                    <td className={c.total_return_pct >= 0 ? "delta-pos" : "delta-neg"}>
                      {c.total_return_pct.toFixed(2)}%
                    </td>
                    <td>{c.sharpe.toFixed(2)}</td>
                    <td>{c.max_drawdown_pct.toFixed(2)}%</td>
                    <td>{c.hard_breaches}</td>
                    <td><strong>{formatCurrency(c.final_nav_dollars)}</strong></td>
                    <td>&rsaquo;</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="pagination">
              <span>Showing {(clientPage - 1) * 10 + 1}–{Math.min(clientPage * 10, filteredClients.length)} of {filteredClients.length} clients</span>
              <div style={{ display: "flex", gap: 6 }}>
                <button className="btn-ghost" disabled={clientPage <= 1} onClick={() => setClientPage((p) => p - 1)}>Prev</button>
                <span>Page {clientPage} / {totalClientPages}</span>
                <button className="btn-ghost" disabled={clientPage >= totalClientPages} onClick={() => setClientPage((p) => p + 1)}>Next</button>
              </div>
            </div>
          </div>
        )}

        {nav === "clients" && selectedClientId && clientDetail && (
          <>
            <button className="btn-link" style={{ marginBottom: 12 }} onClick={() => setSelectedClientId(null)}>
              &larr; Back to Clients
            </button>
            <div className="grid-4">
              <div className="card">
                <div className="kpi-label">Risk Tolerance</div>
                <div className="kpi-value">{clientDetail.client.risk_tolerance}</div>
              </div>
              <div className="card">
                <div className="kpi-label">KYC Status</div>
                <div style={{ marginTop: 8 }}>
                  <span className={`badge ${clientDetail.client.kyc_status === "VALID" ? "badge-green" : "badge-red"}`}>
                    {clientDetail.client.kyc_status}
                  </span>
                </div>
              </div>
              <div className="card">
                <div className="kpi-label">Restrictions</div>
                <div style={{ fontWeight: 600, marginTop: 8 }}>
                  {clientDetail.detail.restrictions.length ? clientDetail.detail.restrictions.join(", ") : "None"}
                </div>
              </div>
              <div className="card">
                <div className="kpi-label">Final Value</div>
                <div className="kpi-value">{formatCurrency(clientDetail.client.final_nav_dollars)}</div>
                <div className={`kpi-sub ${clientDetail.client.total_return_pct >= 0 ? "delta-pos" : "delta-neg"}`}>
                  {clientDetail.client.total_return_pct.toFixed(2)}%
                </div>
              </div>
            </div>

            <div className="tabs">
              {(["overview", "allocation", "holdings", "trades", "events"] as const).map((t) => (
                <button key={t} className={`tab ${clientTab === t ? "active" : ""}`} onClick={() => setClientTab(t)}>
                  {t === "overview"
                    ? "Overview"
                    : t === "allocation"
                    ? "Allocation"
                    : t === "holdings"
                    ? "Holdings"
                    : t === "trades"
                    ? "Trades"
                    : "Profile Events"}
                </button>
              ))}
            </div>

            {clientTab === "allocation" && (
              <div className="grid-2">
                <div className="card">
                  <h3 className="card-title">Allocation Over Time</h3>
                  <AllocationChart
                    history={clientDetail.detail.history}
                    equityCap={
                      configData?.compliance.asset_class_hard_caps[String(clientDetail.client.risk_tolerance)]?.equity ?? 0.55
                    }
                    bondCap={
                      configData?.compliance.asset_class_hard_caps[String(clientDetail.client.risk_tolerance)]?.bond ?? 0.55
                    }
                  />
                </div>
                <div className="card">
                  <h3 className="card-title">Latest Asset-Class Exposure vs. Hard Caps</h3>
                  {(() => {
                    const latest = clientDetail.detail.history[clientDetail.detail.history.length - 1];
                    const caps = configData?.compliance.asset_class_hard_caps[String(clientDetail.client.risk_tolerance)];
                    if (!latest || !caps) return <p className="kpi-sub">No allocation snapshot.</p>;
                    const rows = [
                      ["Equity", latest.equity, caps.equity],
                      ["Bond", latest.bond, caps.bond],
                      ["Commodity", latest.commodity, caps.commodity],
                      ["Cash-Like", latest.cash_like, caps.cash_like],
                      ["Cash Buffer", latest.cash, configData?.compliance.min_cash_buffer_hard ?? 0.05],
                    ] as const;
                    return (
                      <table>
                        <thead><tr><th>Class</th><th>Current</th><th>Hard Limit</th></tr></thead>
                        <tbody>
                          {rows.map(([label, cur, lim]) => (
                            <tr key={label}>
                              <td><strong>{label}</strong></td>
                              <td>{(cur * 100).toFixed(1)}%</td>
                              <td>{label === "Cash Buffer" ? `>= ${(lim * 100).toFixed(1)}%` : `<= ${(lim * 100).toFixed(1)}%`}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    );
                  })()}
                </div>
              </div>
            )}

            {clientTab === "overview" && (
              <>
                <div className="grid-2">
                  <div className="card">
                    <h3 className="card-title">Equity Curve (Portfolio vs Baseline)</h3>
                    <ClientEquityChart history={clientDetail.detail.history} crashWindow={crashWindow} />
                  </div>
                  <div className="card">
                    <h3 className="card-title">Allocation Over Time</h3>
                    <AllocationChart
                      history={clientDetail.detail.history}
                      equityCap={
                        configData?.compliance.asset_class_hard_caps[String(clientDetail.client.risk_tolerance)]?.equity ?? 0.55
                      }
                      bondCap={
                        configData?.compliance.asset_class_hard_caps[String(clientDetail.client.risk_tolerance)]?.bond ?? 0.55
                      }
                    />
                  </div>
                </div>
                <div className="grid-2">
                  <div className="card">
                    <h3 className="card-title">Profile Changes</h3>
                    {clientDetail.detail.profile_events.length === 0 ? (
                      <p className="kpi-sub">No mid-simulation profile events for this account.</p>
                    ) : (
                      clientDetail.detail.profile_events.map((ev, i) => (
                        <div key={i} style={{ padding: "6px 0", fontSize: 13 }}>
                          <span className="badge badge-amber">Day {ev.day}</span> &nbsp;
                          <strong>{ev.event_type}</strong>: {String(ev.value)}
                        </div>
                      ))
                    )}
                  </div>
                  <div className="card">
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <h3 className="card-title">Trade Timeline (Latest)</h3>
                      <button className="btn-link" onClick={() => setClientTab("trades")}>View All &rarr;</button>
                    </div>
                    {clientDetail.decisions.slice(-5).reverse().map((d) => (
                      <div key={d.order_id} style={{ padding: "5px 0", fontSize: 12.5 }}>
                        <span className={`badge ${d.status === "APPROVE" ? "badge-green" : "badge-red"}`}>
                          {d.status}
                        </span>{" "}
                        Day {d.day} &middot; {d.side} {d.qty} {d.ticker} ({d.reason_code})
                      </div>
                    ))}
                  </div>
                </div>
              </>
            )}

            {clientTab === "holdings" && (
              <div className="card">
                <table>
                  <thead>
                    <tr><th>Ticker</th><th>Name</th><th>Asset Class</th><th>Risk</th><th>Qty</th><th>Price</th><th>Value</th><th>Weight</th></tr>
                  </thead>
                  <tbody>
                    {clientDetail.detail.holdings_detail.map((h) => (
                      <tr key={h.ticker}>
                        <td><strong>{h.ticker}</strong></td>
                        <td>{h.name}</td>
                        <td>{h.asset_class}</td>
                        <td>{h.risk_rating}</td>
                        <td>{h.qty}</td>
                        <td>${h.price_dollars.toFixed(2)}</td>
                        <td>${h.value_dollars.toLocaleString()}</td>
                        <td>{h.weight_pct.toFixed(2)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {clientTab === "trades" && (
              <div className="card">
                <table>
                  <thead>
                    <tr><th>Day</th><th>Agent</th><th>Proposer</th><th>Ticker</th><th>Side</th><th>Qty</th><th>Status</th><th>Reason</th></tr>
                  </thead>
                  <tbody>
                    {clientDetail.decisions.slice(-80).reverse().map((d) => (
                      <tr key={d.order_id}>
                        <td>{d.day}</td>
                        <td>{d.proposed_by}</td>
                        <td><span className={`badge ${d.proposer === "chaos" ? "badge-red" : d.proposer === "onboarding" ? "badge-amber" : "badge-green"}`}>{d.proposer}</span></td>
                        <td><strong>{d.ticker}</strong></td>
                        <td>{d.side}</td>
                        <td>{d.qty}</td>
                        <td>
                          <span className={`badge ${d.status === "APPROVE" ? "badge-green" : "badge-red"}`}>{d.status}</span>
                        </td>
                        <td>{d.reason_code}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {clientTab === "events" && (
              <div className="card">
                {clientDetail.detail.profile_events.length === 0 ? (
                  <p className="kpi-sub">No profile events recorded.</p>
                ) : (
                  <table>
                    <thead><tr><th>Day</th><th>Event Type</th><th>Value</th></tr></thead>
                    <tbody>
                      {clientDetail.detail.profile_events.map((ev, i) => (
                        <tr key={i}><td>{ev.day}</td><td>{ev.event_type}</td><td>{String(ev.value)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </>
        )}

        {nav === "compliance" && (
          <>
            <div className="card" style={{ marginBottom: 14 }}>
              <div className="filter-bar" style={{ marginBottom: 0 }}>
                <input
                  className="input"
                  placeholder="Client (e.g. C001)"
                  value={decClient}
                  onChange={(e) => {
                    setDecClient(e.target.value.trim().toUpperCase());
                    setDecPage(1);
                  }}
                />
                <select
                  className="select"
                  value={decReason}
                  onChange={(e) => {
                    setDecReason(e.target.value);
                    setDecPage(1);
                  }}
                >
                  <option value="">Rule / Reason: All</option>
                  {summary &&
                    Object.keys(summary.rejections_by_reason).map((rc) => (
                      <option key={rc} value={rc}>{rc}</option>
                    ))}
                  <option value="APPROVED">APPROVED</option>
                </select>
                <select
                  className="select"
                  value={decOutcome}
                  onChange={(e) => {
                    setDecOutcome(e.target.value);
                    setDecPage(1);
                  }}
                >
                  <option value="">Outcome: All</option>
                  <option value="APPROVE">APPROVE</option>
                  <option value="REJECT">REJECT</option>
                </select>
                <select
                  className="select"
                  value={decProposer}
                  onChange={(e) => {
                    setDecProposer(e.target.value);
                    setDecPage(1);
                  }}
                >
                  <option value="">Proposer: All</option>
                  <option value="strategist">strategist</option>
                  <option value="onboarding">onboarding</option>
                  <option value="risk_remediation">risk_remediation</option>
                  <option value="chaos">chaos</option>
                </select>
                <input
                  className="input"
                  style={{ width: 95 }}
                  type="number"
                  min={0}
                  placeholder="Day min"
                  value={decDayMin}
                  onChange={(e) => {
                    setDecDayMin(e.target.value);
                    setDecPage(1);
                  }}
                />
                <input
                  className="input"
                  style={{ width: 95 }}
                  type="number"
                  min={0}
                  placeholder="Day max"
                  value={decDayMax}
                  onChange={(e) => {
                    setDecDayMax(e.target.value);
                    setDecPage(1);
                  }}
                />
                <button className="btn-primary" onClick={() => void loadDecisions()}>Apply Filters</button>
                <button className="btn-ghost" disabled={exportingCsv} onClick={() => void exportDecisionsCsv()}>
                  {exportingCsv ? "Exporting..." : "Export CSV"}
                </button>
              </div>
            </div>

            <div className="grid-3">
              <div className="card">
                <div className="kpi-label">Total Decisions (Filtered)</div>
                <div className="kpi-value">{decMeta.total.toLocaleString()}</div>
              </div>
              <div className="card">
                <div className="kpi-label">Approved</div>
                <div className="kpi-value delta-pos">{decMeta.approved.toLocaleString()}</div>
              </div>
              <div className="card">
                <div className="kpi-label">Rejected</div>
                <div className="kpi-value delta-neg">{decMeta.rejected.toLocaleString()}</div>
              </div>
            </div>

            <div className="card" style={{ marginBottom: 14 }}>
              <table>
                <thead>
                  <tr><th>Day</th><th>Client</th><th>Agent</th><th>Proposer</th><th>Ticker</th><th>Side</th><th>Qty</th><th>Outcome</th><th>Reason Code</th><th>Latency</th></tr>
                </thead>
                <tbody>
                  {decItems.map((d) => (
                    <tr key={d.order_id}>
                      <td>{d.day}</td>
                      <td><strong>{d.client_id}</strong></td>
                      <td>{d.proposed_by}</td>
                      <td><span className={`badge ${d.proposer === "chaos" ? "badge-red" : d.proposer === "onboarding" ? "badge-amber" : "badge-green"}`}>{d.proposer}</span></td>
                      <td>{d.ticker}</td>
                      <td>{d.side}</td>
                      <td>{d.qty}</td>
                      <td>
                        <span className={`badge ${d.status === "APPROVE" ? "badge-green" : "badge-red"}`}>
                          {d.status}
                        </span>
                      </td>
                      <td>{d.reason_code}</td>
                      <td className="mono">{(d.latency_ns / 1000).toFixed(1)}us</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="pagination">
                <span>Page {decPage} of {Math.max(1, Math.ceil(decMeta.total / 12))}</span>
                <div style={{ display: "flex", gap: 6 }}>
                  <button className="btn-ghost" disabled={decPage <= 1} onClick={() => setDecPage((p) => p - 1)}>Prev</button>
                  <button className="btn-ghost" disabled={decPage * 12 >= decMeta.total} onClick={() => setDecPage((p) => p + 1)}>Next</button>
                </div>
              </div>
            </div>

            <div className="grid-2">
              <div className="card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 10 }}>
                  <h3 className="card-title" style={{ margin: 0 }}>Organic Rejections (proposer &ne; chaos)</h3>
                  <span className="kpi-sub">{organicRejectionTotal.toLocaleString()} total</span>
                </div>
                {organicRejections.length === 0 ? (
                  <p className="kpi-sub">Zero organic rejections recorded.</p>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    {organicRejections.map((r) => {
                      const pct = organicRejectionTotal > 0 ? (r.value / organicRejectionTotal) * 100 : 0;
                      return (
                        <div key={r.label}>
                          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, marginBottom: 4 }}>
                            <span>{r.label}</span>
                            <strong>{r.value} ({pct.toFixed(0)}%)</strong>
                          </div>
                          <div style={{ height: 8, background: "#eceae4", borderRadius: 999, overflow: "hidden" }}>
                            <div style={{ width: `${Math.max(3, pct)}%`, height: "100%", background: r.color, borderRadius: 999 }} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <div className="card">
                  <h3 className="card-title">Injected Adversarial Stress (Chaos)</h3>
                  <div className="kpi-value" style={{ color: "#157347" }}>
                    {summary?.chaos_blocked ?? 0} / {summary?.chaos_injected ?? 0} adversarial orders blocked
                  </div>
                  <p className="kpi-sub" style={{ margin: "6px 0 0" }}>
                    All injected malformed, restricted, unsuitable, and cap-breaching proposals were stopped at the gate ({summary?.chaos_executed ?? 0} executed).
                  </p>
                </div>
                <div className="card">
                  <h3 className="card-title">Tamper-Evident Audit Log</h3>
                  <p className="kpi-sub" style={{ marginBottom: 12 }}>
                    All proposals, gate decisions, and executions are written to an append-only SHA-256 hash chain.
                  </p>
                  <button className="btn-link" onClick={() => setNav("audit")}>Verify Audit Chain &rarr;</button>
                </div>
              </div>
            </div>
          </>
        )}

        {nav === "stress" && summary && configData && (
          <div className="grid-2">
            <div className="card">
              <h3 className="card-title">Stress &amp; Crash Regime Window</h3>
              <p className="kpi-sub">
                Simulated correlated crash regime from <strong>Day {configData.market.crash_start_day}</strong> to{" "}
                <strong>Day {configData.market.crash_start_day + configData.market.crash_duration_days}</strong>{" "}
                (vol &times;{configData.market.crash_vol_multiplier}, drift shock {configData.market.crash_drift_shock}).
              </p>
              <div style={{ marginTop: 14 }}>
                <div className="kpi-label">Drawdown Protection vs Buy &amp; Hold</div>
                <div className="kpi-value">
                  {summary.aggregate_max_drawdown_pct.toFixed(2)}% vs {summary.baseline_max_drawdown_pct.toFixed(2)}%
                </div>
                <div className="kpi-sub">Hard-Limit Breaches across crash: <strong>{summary.hard_limit_breaches}</strong></div>
              </div>
            </div>

            <div className="card">
              <h3 className="card-title">Compliance Gate Latency &amp; Throughput</h3>
              <table>
                <tbody>
                  <tr><td>Throughput</td><td><strong>{summary.gate_latency.decisions_per_sec.toLocaleString()} decisions/sec</strong></td></tr>
                  <tr><td>Latency p50</td><td><strong>{summary.gate_latency.p50_us} us</strong></td></tr>
                  <tr><td>Latency p95</td><td><strong>{summary.gate_latency.p95_us} us</strong></td></tr>
                  <tr><td>Latency p99</td><td><strong>{summary.gate_latency.p99_us} us</strong></td></tr>
                  <tr><td>Soft Alerts Handled</td><td><strong>{summary.soft_limit_alerts_triggered}</strong></td></tr>
                  <tr><td>Remediation Orders</td><td><strong>{summary.remediation_orders}</strong></td></tr>
                  <tr><td>Chaos Orders Blocked</td><td><strong>{summary.chaos_blocked ?? 0} / {summary.chaos_injected ?? 0} (executed: {summary.chaos_executed ?? 0})</strong></td></tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        {nav === "audit" && (
          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <div>
                <h3 className="card-title" style={{ marginBottom: 4 }}>SHA-256 Chain Integrity</h3>
                {auditVerifyResult && (
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span className={`badge ${auditVerifyResult.valid && auditVerifyResult.independent_valid !== false ? "badge-green" : "badge-red"}`}>
                      {auditVerifyResult.valid && auditVerifyResult.independent_valid !== false ? "CHAIN & REPLAY VALID" : "TAMPER OR BREACH DETECTED"}
                    </span>
                    <span className="mono">{auditVerifyResult.head_hash}</span>
                    <button className="btn-ghost" style={{ padding: "3px 8px", fontSize: 11.5 }} onClick={() => void copyAuditHash(auditVerifyResult.head_hash)}>
                      {copiedHash ? "Copied" : "Copy"}
                    </button>
                  </div>
                )}
              </div>
              <button className="btn-primary" onClick={() => void loadAudit()}>Re-verify Chain</button>
            </div>

            <table>
              <thead>
                <tr><th>Seq</th><th>Day</th><th>Event Type</th><th>Prev Hash</th><th>Entry Hash</th></tr>
              </thead>
              <tbody>
                {auditEntries.map((e) => (
                  <tr key={e.seq}>
                    <td>{e.seq}</td>
                    <td>{e.day}</td>
                    <td><span className="badge badge-amber">{e.event_type}</span></td>
                    <td className="mono">{e.prev_hash.slice(0, 14)}...</td>
                    <td className="mono">{e.entry_hash.slice(0, 14)}...</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="pagination">
              <span>Showing page {auditPage} ({auditTotal.toLocaleString()} entries total)</span>
              <div style={{ display: "flex", gap: 6 }}>
                <button className="btn-ghost" disabled={auditPage <= 1} onClick={() => setAuditPage((p) => p - 1)}>Prev</button>
                <button className="btn-ghost" disabled={auditPage * 15 >= auditTotal} onClick={() => setAuditPage((p) => p + 1)}>Next</button>
              </div>
            </div>
          </div>
        )}

        {nav === "config" && configData && (
          <div className="grid-2">
            <div className="card">
              <h3 className="card-title">Compliance Gate Limits (limits.yaml)</h3>
              <table>
                <tbody>
                  <tr><td>Single-Name Hard / Soft Cap</td><td><strong>{(configData.compliance.single_name_hard_cap * 100).toFixed(1)}% / {(configData.compliance.single_name_soft_cap * 100).toFixed(1)}%</strong></td></tr>
                  <tr><td>Min Cash Buffer Hard / Soft</td><td><strong>{(configData.compliance.min_cash_buffer_hard * 100).toFixed(1)}% / {(configData.compliance.min_cash_buffer_soft * 100).toFixed(1)}%</strong></td></tr>
                  <tr><td>Max Order ADV %</td><td><strong>{(configData.compliance.max_order_adv_pct * 100).toFixed(1)}%</strong></td></tr>
                  <tr><td>Max Daily Turnover %</td><td><strong>{(configData.compliance.max_daily_turnover_pct * 100).toFixed(1)}%</strong></td></tr>
                  <tr><td>Asset-Class Soft Ratio</td><td><strong>{(configData.compliance.asset_class_soft_ratio * 100).toFixed(0)}%</strong></td></tr>
                </tbody>
              </table>
            </div>

            <div className="card">
              <h3 className="card-title">Asset-Class Hard Caps by Risk Tolerance</h3>
              <table>
                <thead><tr><th>Risk</th><th>Equity</th><th>Bond</th><th>Commodity</th><th>Cash-Like</th></tr></thead>
                <tbody>
                  {Object.entries(configData.compliance.asset_class_hard_caps).map(([lvl, caps]) => (
                    <tr key={lvl}>
                      <td><strong>Tier {lvl}</strong></td>
                      <td>{(caps.equity * 100).toFixed(0)}%</td>
                      <td>{(caps.bond * 100).toFixed(0)}%</td>
                      <td>{(caps.commodity * 100).toFixed(0)}%</td>
                      <td>{(caps.cash_like * 100).toFixed(0)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
