/**
 * Import / export du référentiel — la façade fichier de F10.
 *
 * Cette page existe pour que le versionnement Git reste possible : ce qui est
 * créé au formulaire s'exporte, se relit, et se réimporte.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import { ApiError } from "../api/types";

/**
 * Contrôle des secrets, affiché là où le risque se matérialise : c'est cette
 * page qui produit le fichier qu'on versionnera.
 */
function SecretAudit() {
  const { data: findings } = useQuery({
    queryKey: ["secret-audit"],
    queryFn: api.auditSecrets,
  });

  if (!findings || findings.length === 0) return null;

  const errors = findings.filter((finding) => finding.level === "error");

  return (
    <div className="audit" data-level={errors.length > 0 ? "error" : "warning"}>
      <p className="audit__title">
        {errors.length > 0
          ? "Des secrets référencés sont introuvables"
          : "Des secrets sont stockés en clair"}
      </p>
      <ul className="audit__list">
        {findings.map((finding) => (
          <li key={`${finding.pipeline}-${finding.field}`}>
            <span className="mono">
              {finding.pipeline} · {finding.field}
            </span>{" "}
            — {finding.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function YamlPage() {
  const queryClient = useQueryClient();
  const [content, setContent] = useState("");
  const [banner, setBanner] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null,
  );

  const { data } = useQuery({ queryKey: ["yaml"], queryFn: api.exportYaml });

  useEffect(() => {
    if (data) setContent(data.content);
  }, [data]);

  const importer = useMutation({
    mutationFn: () => api.importYaml(content),
    onSuccess: (pipelines) => {
      queryClient.invalidateQueries({ queryKey: ["pipelines"] });
      queryClient.invalidateQueries({ queryKey: ["yaml"] });
      setBanner({
        kind: "ok",
        text: `Référentiel remplacé : ${pipelines.length} pipeline${
          pipelines.length > 1 ? "s" : ""
        }.`,
      });
    },
    onError: (error) =>
      setBanner({
        kind: "error",
        text: error instanceof ApiError ? error.message : String(error),
      }),
  });

  function download() {
    const blob = new Blob([content], { type: "text/yaml" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "pipelines.yml";
    link.click();
    URL.revokeObjectURL(url);
  }

  return (
    <>
      <header className="page-head">
        <div>
          <span className="eyebrow">Configuration</span>
          <h1>Fichier YAML</h1>
          <p>
            Le référentiel complet, dans le format que lit le moteur. À
            versionner dans Git, ou à modifier ici puis réimporter.
          </p>
        </div>
        <button type="button" className="btn" onClick={download}>
          Télécharger
        </button>
      </header>

      {banner && (
        <div className="banner" data-kind={banner.kind} role="status">
          {banner.text}
        </div>
      )}

      <SecretAudit />

      <div className="card">
        <div className="card__head">
          <span className="eyebrow">pipelines.yml</span>
        </div>
        <div className="card__body">
          <textarea
            className="textarea"
            style={{ minHeight: "48vh", fontSize: 12.5 }}
            value={content}
            onChange={(event) => setContent(event.target.value)}
            spellCheck={false}
            aria-label="Contenu du fichier pipelines.yml"
          />
          <div className="actions">
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => {
                setBanner(null);
                if (
                  confirm(
                    "L'import remplace tout le référentiel. Les pipelines absents du fichier seront supprimés. Continuer ?",
                  )
                ) {
                  importer.mutate();
                }
              }}
              disabled={importer.isPending}
            >
              {importer.isPending ? "Import en cours…" : "Importer ce fichier"}
            </button>
            <span className="field__help">
              Tout est validé avant écriture : un fichier invalide laisse le
              référentiel intact.
            </span>
          </div>
        </div>
      </div>
    </>
  );
}
