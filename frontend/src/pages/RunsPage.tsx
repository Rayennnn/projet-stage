import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { formatDate } from "../components/FlowRow";
import { StatusBadge } from "../components/StatusBadge";

export function RunsPage() {
  const { data: runs, isLoading } = useQuery({
    queryKey: ["runs"],
    queryFn: api.listRecentRuns,
    refetchInterval: 4000,
  });

  return (
    <>
      <header className="page-head">
        <div>
          <span className="eyebrow">Observabilité</span>
          <h1>Chargements récents</h1>
          <p>
            Tous les pipelines produisent les mêmes métriques : c'est le moteur
            qui les mesure, pas chaque script.
          </p>
        </div>
      </header>

      {isLoading && <p className="muted">Chargement de l'historique…</p>}

      {runs && runs.length === 0 && (
        <div className="empty">
          <h2>Aucun chargement enregistré</h2>
          <p>Lancez un pipeline depuis le référentiel pour voir son résultat ici.</p>
        </div>
      )}

      {runs && runs.length > 0 && (
        <div className="card">
          <table className="table">
            <thead>
              <tr>
                <th>Run</th>
                <th>État</th>
                <th>Démarré</th>
                <th>Durée</th>
                <th>Lignes</th>
                <th>Tables</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id}>
                  <td className="num">#{run.id}</td>
                  <td>
                    <StatusBadge status={run.status} />
                    {run.error && <div className="error-text">{run.error}</div>}
                  </td>
                  <td className="num">{formatDate(run.started_at)}</td>
                  <td className="num">
                    {run.duration_seconds !== null
                      ? `${run.duration_seconds.toFixed(1)} s`
                      : "—"}
                  </td>
                  <td className="num">{run.rows_loaded}</td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {Object.entries(run.tables).length > 0
                      ? Object.entries(run.tables)
                          .map(([table, rows]) => `${table} (${rows})`)
                          .join(", ")
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
