import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { FlowRow } from "../components/FlowRow";

export function PipelinesPage() {
  const queryClient = useQueryClient();
  const [runningIds, setRunningIds] = useState<Set<number>>(new Set());

  const { data: pipelines, isLoading } = useQuery({
    queryKey: ["pipelines"],
    queryFn: api.listPipelines,
    // Tant qu'un run est en cours, on rafraîchit : le backend rend la main
    // avant la fin du chargement (202), l'état arrive donc par polling.
    refetchInterval: runningIds.size > 0 ? 1500 : false,
  });

  const trigger = useMutation({
    mutationFn: api.triggerRun,
    onSuccess: (run) => {
      setRunningIds((current) => new Set(current).add(run.pipeline_id));
    },
  });

  // Un pipeline cesse d'être « en cours » dès que son dernier run est terminé.
  useEffect(() => {
    if (!pipelines || runningIds.size === 0) return;
    const settled = new Set(runningIds);
    for (const pipeline of pipelines) {
      const status = pipeline.last_run?.status;
      if (status === "succeeded" || status === "failed") {
        settled.delete(pipeline.id);
      }
    }
    if (settled.size !== runningIds.size) setRunningIds(settled);
  }, [pipelines, runningIds]);

  const handleRun = (id: number) => {
    trigger.mutate(id, {
      onSettled: () => queryClient.invalidateQueries({ queryKey: ["pipelines"] }),
    });
  };

  return (
    <>
      <header className="page-head">
        <div>
          <span className="eyebrow">Référentiel</span>
          <h1>Pipelines</h1>
          <p>
            Chaque ligne décrit un flux complet. Le trait prend la couleur du
            dernier chargement.
          </p>
        </div>
        <Link to="/pipelines/nouveau" className="btn btn--primary" role="button">
          Créer un pipeline
        </Link>
      </header>

      {isLoading && <p className="muted">Chargement du référentiel…</p>}

      {pipelines && pipelines.length === 0 && (
        <div className="empty">
          <h2>Aucun pipeline pour l'instant</h2>
          <p>
            Décrivez une source et une cible : le moteur s'occupe du reste.
            Aucun code à écrire.
          </p>
          <Link to="/pipelines/nouveau" className="btn btn--primary" role="button">
            Créer le premier pipeline
          </Link>
        </div>
      )}

      {pipelines && pipelines.length > 0 && (
        <div className="flow-list">
          {[...pipelines]
            .sort((a, b) => {
              const dateA = a.last_run?.started_at ? new Date(a.last_run.started_at).getTime() : 0;
              const dateB = b.last_run?.started_at ? new Date(b.last_run.started_at).getTime() : 0;
              return dateB - dateA;
            })
            .map((pipeline) => (
            <FlowRow
              key={pipeline.id}
              pipeline={pipeline}
              onRun={handleRun}
              running={runningIds.has(pipeline.id)}
            />
          ))}
        </div>
      )}
    </>
  );
}
