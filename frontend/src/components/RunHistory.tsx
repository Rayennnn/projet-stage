import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { formatDate } from "./FlowRow";
import { StatusBadge } from "./StatusBadge";

export function RunHistory({ pipelineId }: { pipelineId: number }) {
  const { data: runs } = useQuery({
    queryKey: ["runs", pipelineId],
    queryFn: () => api.listRuns(pipelineId),
    refetchInterval: (query) => {
      const data = query.state.data;
      // On ne sonde que tant qu'un chargement est en cours.
      const active = data?.some(
        (run) => run.status === "running" || run.status === "pending",
      );
      return active ? 1500 : false;
    },
  });

  if (!runs || runs.length === 0) return null;

  return (
    <section style={{ marginTop: 26 }}>
      <div className="card">
        <div className="card__head">
          <span className="eyebrow">Historique</span>
          <span className="muted" style={{ fontSize: 12.5 }}>
            {runs.length} chargement{runs.length > 1 ? "s" : ""}
          </span>
        </div>
        <table className="table">
          <thead>
            <tr>
              <th>Run</th>
              <th>État</th>
              <th>Démarré</th>
              <th>Durée</th>
              <th>Lignes</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.id}>
                <td className="num">#{run.id}</td>
                <td>
                  <StatusBadge status={run.status} />
                  {run.error && <div className="error-text">{run.error}</div>}
                  {run.status === "failed" && (
                    <Link
                      className="btn btn--small"
                      style={{ marginTop: 8, display: "inline-block" }}
                      to={`/creer-par-description?pipelineId=${pipelineId}&runId=${run.id}`}
                    >
                      Corriger avec l'assistant
                    </Link>
                  )}
                </td>
                <td className="num">{formatDate(run.started_at)}</td>
                <td className="num">
                  {run.duration_seconds !== null
                    ? `${run.duration_seconds.toFixed(1)} s`
                    : "—"}
                </td>
                <td className="num">{run.rows_loaded}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
