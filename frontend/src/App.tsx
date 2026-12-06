import { useEffect, useState } from "react";

interface SummaryData {
  status: string;
  seed?: number;
  clients?: number;
  days?: number;
  hard_limit_breaches?: number;
}

export default function App() {
  const [summary, setSummary] = useState<SummaryData | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/summary")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<SummaryData>;
      })
      .then(setSummary)
      .catch((err: Error) => setError(err.message));
  }, []);

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", maxWidth: 960, margin: "2rem auto", padding: "0 1rem" }}>
      <h1>Autonomous Portfolio Management System</h1>
      <p>Deterministic Compliance Gate &amp; Multi-Agent Simulation Dashboard</p>
      {error && <p style={{ color: "#b91c1c" }}>Summary load error: {error}</p>}
      {summary ? (
        <pre style={{ background: "#f3f4f6", padding: "1rem", borderRadius: 8 }}>
          {JSON.stringify(summary, null, 2)}
        </pre>
      ) : (
        !error && <p>Loading simulation summary...</p>
      )}
    </main>
  );
}
