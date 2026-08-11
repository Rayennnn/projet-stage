/**
 * La ligne de flux : source ──[dataset]──▶ destination.
 *
 * Élément signature de la console. Le connecteur porte l'état du dernier run,
 * si bien qu'un pipeline se lit d'un seul regard — quoi, vers où, et si ça
 * marche — sans avoir à parcourir des colonnes.
 */

import { Link } from "react-router-dom";
import type { PipelineSummary } from "../api/types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  pipeline: PipelineSummary;
  onRun: (id: number) => void;
  running: boolean;
}

export function FlowRow({ pipeline, onRun, running }: Props) {
  const status = running ? "running" : (pipeline.last_run?.status ?? "none");

  return (
    <article className="flow">
      <div className="flow__top">
        <div>
          <Link to={`/pipelines/${pipeline.id}`} className="flow__name">
            {pipeline.name}
          </Link>
          {pipeline.description && (
            <div className="flow__desc">{pipeline.description}</div>
          )}
        </div>
        <StatusBadge status={status} />
      </div>

      <div className="flow__line">
        <span className="node">
          <span className="node__role">source</span>
          {pipeline.source_type}
        </span>

        <span className="conduit" data-status={status}>
          <span className="conduit__rail" />
          <span className="conduit__tip" />
          <span className="conduit__label">{pipeline.dataset_name}</span>
        </span>

        <span className="node">
          <span className="node__role">cible</span>
          {pipeline.destination_type}
        </span>
      </div>

      <div className="flow__foot">
        <span>
          {pipeline.last_run ? (
            <>
              Dernier chargement&nbsp;:{" "}
              <span className="num">{pipeline.last_run.rows_loaded}</span> lignes,{" "}
              {formatDate(pipeline.last_run.started_at)}
            </>
          ) : (
            "Jamais exécuté"
          )}
        </span>

        <span style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
          <button
            type="button"
            className="btn btn--small"
            onClick={() => onRun(pipeline.id)}
            disabled={running}
          >
            {running ? "Chargement…" : "Lancer"}
          </button>
          <Link
            to={`/pipelines/${pipeline.id}`}
            className="btn btn--small"
            role="button"
          >
            Modifier
          </Link>
        </span>
      </div>
    </article>
  );
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString("fr-FR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
