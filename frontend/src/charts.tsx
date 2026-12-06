import type { ClientHistoryPoint, EquityPoint } from "./types";

export interface CrashWindow {
  startDay: number;
  endDay: number;
}

export function EquityCurveChart({
  data,
  height = 230,
  crashWindow,
}: {
  data: EquityPoint[];
  height?: number;
  crashWindow?: CrashWindow;
}) {
  if (!data.length) return <p className="kpi-sub">No equity curve available.</p>;
  const w = 680;
  const padL = 48;
  const padR = 26;
  const padT = 18;
  const padB = 30;
  const base = data[0].portfolio_nav_dollars || 1;
  const port = data.map((d) => d.portfolio_nav_dollars / base);
  const bh = data.map((d) => d.baseline_nav_dollars / base);
  const minV = Math.min(...port, ...bh, 0.85);
  const maxV = Math.max(...port, ...bh, 1.05);
  const yMin = Math.floor(minV * 20) / 20;
  const yMax = Math.ceil(maxV * 20) / 20;
  const ySpan = Math.max(yMax - yMin, 0.05);
  const n = Math.max(data.length - 1, 1);
  const firstDay = data[0].day;
  const lastDay = data[data.length - 1].day;
  const daySpan = Math.max(lastDay - firstDay, 1);
  const plotW = w - padL - padR;

  const dayToX = (day: number) => padL + ((day - firstDay) / daySpan) * plotW;

  const toPoints = (arr: number[]) =>
    arr
      .map((v, idx) => {
        const x = padL + (idx / n) * plotW;
        const y = height - padB - ((v - yMin) / ySpan) * (height - padT - padB);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  const yTicks = [yMin, (yMin + yMax) / 2, yMax];
  const rawXTicks = [
    firstDay,
    Math.round(firstDay + daySpan * 0.25),
    Math.round(firstDay + daySpan * 0.5),
    Math.round(firstDay + daySpan * 0.75),
    lastDay,
  ];
  const xTicks = Array.from(new Set(rawXTicks));

  const crashVisible =
    crashWindow && crashWindow.endDay >= firstDay && crashWindow.startDay <= lastDay;
  const crashX1 = crashVisible ? dayToX(Math.max(firstDay, crashWindow.startDay)) : 0;
  const crashX2 = crashVisible ? dayToX(Math.min(lastDay, crashWindow.endDay)) : 0;

  return (
    <svg viewBox={`0 0 ${w} ${height}`} width="100%" style={{ display: "block" }}>
      {crashVisible && crashX2 > crashX1 && (
        <g>
          <rect
            x={crashX1}
            y={padT}
            width={Math.max(2, crashX2 - crashX1)}
            height={height - padT - padB}
            fill="#ef4444"
            fillOpacity={0.12}
            rx={2}
          />
          <text
            x={(crashX1 + crashX2) / 2}
            y={padT + 12}
            textAnchor="middle"
            fontSize="10"
            fontWeight="600"
            fill="#b42318"
          >
            Crash
          </text>
        </g>
      )}
      {yTicks.map((tv) => {
        const y = height - padB - ((tv - yMin) / ySpan) * (height - padT - padB);
        return (
          <g key={tv}>
            <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#eceae4" />
            <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="11" fill="#6b7280">
              {tv.toFixed(2)}x
            </text>
          </g>
        );
      })}
      {xTicks.map((dt, idx) => {
        const x = dayToX(dt);
        const anchor = idx === 0 ? "start" : idx === xTicks.length - 1 ? "end" : "middle";
        return (
          <text key={dt} x={x} y={height - 6} textAnchor={anchor} fontSize="11" fill="#6b7280">
            Day {dt}
          </text>
        );
      })}
      <polyline
        fill="none"
        stroke="#9ca3af"
        strokeWidth="2"
        strokeDasharray="5 4"
        points={toPoints(bh)}
      />
      <polyline fill="none" stroke="#184e42" strokeWidth="2.4" points={toPoints(port)} />
    </svg>
  );
}

export function ClientEquityChart({
  history,
  crashWindow,
}: {
  history: ClientHistoryPoint[];
  crashWindow?: CrashWindow;
}) {
  if (!history.length) return <p className="kpi-sub">No client history.</p>;
  const mapped: EquityPoint[] = history.map((h) => ({
    day: h.day,
    portfolio_nav_dollars: h.nav_dollars,
    baseline_nav_dollars: h.baseline_dollars,
    portfolio_return_pct: 0,
    baseline_return_pct: 0,
    hard_breaches: 0,
  }));
  return <EquityCurveChart data={mapped} height={195} crashWindow={crashWindow} />;
}

export function AllocationChart({
  history,
  equityCap,
  bondCap,
}: {
  history: ClientHistoryPoint[];
  equityCap: number;
  bondCap: number;
}) {
  if (!history.length) return <p className="kpi-sub">No allocation history.</p>;
  const w = 520;
  const h = 195;
  const padL = 38;
  const padR = 14;
  const padT = 16;
  const padB = 26;
  const n = Math.max(history.length - 1, 1);

  const series = (key: "equity" | "bond" | "commodity" | "cash") =>
    history
      .map((pt, idx) => {
        const x = padL + (idx / n) * (w - padL - padR);
        const y = h - padB - pt[key] * (h - padT - padB);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  const capY = (cap: number) => h - padB - cap * (h - padT - padB);

  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" style={{ display: "block" }}>
      {[0, 0.25, 0.5, 0.75, 1.0].map((v) => {
        const y = h - padB - v * (h - padT - padB);
        return (
          <g key={v}>
            <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#eceae4" />
            <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#6b7280">
              {Math.round(v * 100)}%
            </text>
          </g>
        );
      })}
      <line
        x1={padL}
        y1={capY(equityCap)}
        x2={w - padR}
        y2={capY(equityCap)}
        stroke="#184e42"
        strokeDasharray="4 4"
        opacity="0.55"
      />
      <line
        x1={padL}
        y1={capY(bondCap)}
        x2={w - padR}
        y2={capY(bondCap)}
        stroke="#c58f36"
        strokeDasharray="4 4"
        opacity="0.55"
      />
      <polyline fill="none" stroke="#184e42" strokeWidth="2" points={series("equity")} />
      <polyline fill="none" stroke="#c58f36" strokeWidth="2" points={series("bond")} />
      <polyline fill="none" stroke="#64748b" strokeWidth="1.7" points={series("commodity")} />
      <polyline fill="none" stroke="#9ca3af" strokeWidth="1.7" points={series("cash")} />
      <text x={padL} y={h - 6} fontSize="10" fill="#6b7280">
        Day {history[0].day}
      </text>
      <text x={w - padR} y={h - 6} textAnchor="end" fontSize="10" fill="#6b7280">
        Day {history[history.length - 1].day}
      </text>
    </svg>
  );
}

export function DonutChart({ slices }: { slices: { label: string; value: number; color: string }[] }) {
  const total = slices.reduce((acc, s) => acc + s.value, 0);
  if (total === 0) return <p className="kpi-sub">No rejections recorded.</p>;
  const r = 36;
  const cx = 48;
  const cy = 48;
  const circ = 2 * Math.PI * r;
  let offset = 0;

  return (
    <svg width="96" height="96" viewBox="0 0 96 96">
      {slices.map((s) => {
        const dash = (s.value / total) * circ;
        const el = (
          <circle
            key={s.label}
            cx={cx}
            cy={cy}
            r={r}
            fill="transparent"
            stroke={s.color}
            strokeWidth="16"
            strokeDasharray={`${dash} ${circ - dash}`}
            strokeDashoffset={-offset}
            transform={`rotate(-90 ${cx} ${cy})`}
          />
        );
        offset += dash;
        return el;
      })}
    </svg>
  );
}
