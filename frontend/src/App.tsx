import { useEffect, useState } from "react";

type Check = { ok: boolean; detail: string };
type Health = { status: string; checks: Record<string, Check> };

export function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/health/")
      .then((r) => r.json())
      .then(setHealth)
      .catch((e) => setError(String(e)));
  }, []);

  return (
    <main className="shell">
      <h1>WSI Viewer</h1>
      <p className="sub">Phase 0 — scaffolding. Backend health:</p>

      {error && <pre className="err">{error}</pre>}

      {health && (
        <table className="checks">
          <tbody>
            <tr>
              <td>overall</td>
              <td className={health.status === "ok" ? "good" : "bad"}>
                {health.status}
              </td>
            </tr>
            {Object.entries(health.checks).map(([name, c]) => (
              <tr key={name}>
                <td>{name}</td>
                <td className={c.ok ? "good" : "bad"}>{c.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {!health && !error && <p>checking…</p>}
    </main>
  );
}
