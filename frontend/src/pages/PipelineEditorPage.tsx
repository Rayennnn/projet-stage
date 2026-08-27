/**
 * Création et édition d'un pipeline.
 *
 * Les formulaires sont entièrement dérivés du catalogue : changer le type de
 * source recompose les champs. En regard, l'aperçu YAML montre que le
 * formulaire et le fichier décrivent le même objet (F10).
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import {
  ApiError,
  type OptionValues,
  type PipelineConfig,
  type SourceHints,
  type WriteDisposition,
  type LoadStrategy,
} from "../api/types";
import { DiscoveryPanel } from "../components/DiscoveryPanel";
import { OptionFields, defaultsFor } from "../components/OptionFields";
import { RunHistory } from "../components/RunHistory";
import { TypePicker } from "../components/TypePicker";
import { toYaml } from "../lib/yaml";

const EMPTY_HINTS: SourceHints = {
  write_disposition: "append",
  load_strategy: "insert_only",
  primary_key: [],
  incremental: null,
};

const DEFAULT_LOAD_STRATEGY: Record<WriteDisposition, LoadStrategy> = {
  append: "insert_only",
  merge: "delete_insert",
  replace: "truncate_and_insert",
};

export function PipelineEditorPage() {
  const { id } = useParams<{ id: string }>();
  const isNew = id === "nouveau";
  const pipelineId = isNew ? null : Number(id);

  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const { data: catalog } = useQuery({ queryKey: ["catalog"], queryFn: api.catalog });
  const { data: existing } = useQuery({
    queryKey: ["pipeline", pipelineId],
    queryFn: () => api.getPipeline(pipelineId!),
    enabled: pipelineId !== null,
  });

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [sourceType, setSourceType] = useState("");
  const [sourceOptions, setSourceOptions] = useState<OptionValues>({});
  const [hints, setHints] = useState<SourceHints>(EMPTY_HINTS);
  const [destinationType, setDestinationType] = useState("");
  const [datasetName, setDatasetName] = useState("");
  const [destinationOptions, setDestinationOptions] = useState<OptionValues>({});

  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [banner, setBanner] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null,
  );

  // Premières valeurs : défauts du catalogue pour une création, configuration
  // stockée pour une édition.
  useEffect(() => {
    if (!catalog) return;
    if (existing) {
      const config = existing.config;
      setName(config.name);
      setDescription(config.description);
      setSourceType(config.source.type);
      setSourceOptions(config.source.options);
      setHints({
        write_disposition: config.source.hints.write_disposition,
        load_strategy:
          config.source.hints.load_strategy ??
          DEFAULT_LOAD_STRATEGY[config.source.hints.write_disposition],
        primary_key: config.source.hints.primary_key ?? [],
        incremental: config.source.hints.incremental ?? null,
      });
      setDestinationType(config.destination.type);
      setDatasetName(config.destination.dataset_name);
      setDestinationOptions(config.destination.options);
    } else if (isNew && !sourceType) {
      const firstSource = catalog.sources[0];
      const firstDestination =
        catalog.destinations.find((d) => d.type === "duckdb") ??
        catalog.destinations[0];
      setSourceType(firstSource.type);
      setSourceOptions(defaultsFor(firstSource.options));
      setDestinationType(firstDestination.type);
      setDestinationOptions(defaultsFor(firstDestination.options));
      setDatasetName("staging");
    }
  }, [catalog, existing, isNew, sourceType]);

  const sourceEntry = catalog?.sources.find((entry) => entry.type === sourceType);
  const destinationEntry = catalog?.destinations.find(
    (entry) => entry.type === destinationType,
  );

  // Les éléments cochés dans la découverte ne sont pas un état séparé : ils
  // *sont* la valeur de l'option qu'ils remplissent. Une seule source de
  // vérité, donc pas de désynchronisation possible avec le formulaire.
  const discoveryTarget = sourceEntry?.discovery?.target ?? null;
  const selectedAssets = discoveryTarget
    ? toStringList(sourceOptions[discoveryTarget])
    : [];

  const config: PipelineConfig = useMemo(
    () => ({
      name,
      description,
      source: { type: sourceType, options: sourceOptions, hints },
      destination: {
        type: destinationType,
        dataset_name: datasetName,
        options: destinationOptions,
      },
    }),
    [
      name,
      description,
      sourceType,
      sourceOptions,
      hints,
      destinationType,
      datasetName,
      destinationOptions,
    ],
  );

  const save = useMutation({
    mutationFn: (payload: PipelineConfig) =>
      pipelineId === null
        ? api.createPipeline(payload)
        : api.updatePipeline(pipelineId, payload),
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["pipelines"] });
      navigate(`/pipelines/${saved.id}`, { replace: true });
      setFieldErrors({});
      setBanner({ kind: "ok", text: "Pipeline enregistré." });
    },
    onError: (error) => handleError(error),
  });

  const test = useMutation({
    mutationFn: api.testConnection,
    onSuccess: (result) => {
      setBanner({
        kind: result.ok ? "ok" : "error",
        text: result.message,
      });
    },
    onError: (error) => {
      handleError(error);
    },
  });

  const remove = useMutation({
    mutationFn: () => api.deletePipeline(pipelineId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipelines"] });
      navigate("/");
    },
  });

  const runNow = useMutation({
    mutationFn: () => api.triggerRun(pipelineId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["runs", pipelineId] });
      setBanner({ kind: "ok", text: "Chargement lancé." });
    },
  });

  function handleError(error: unknown) {
    if (error instanceof ApiError) {
      setFieldErrors(error.fieldErrors);
      setBanner({ kind: "error", text: error.message });
    } else {
      setBanner({ kind: "error", text: String(error) });
    }
  }

  function changeSourceType(type: string) {
    const entry = catalog?.sources.find((source) => source.type === type);
    setSourceType(type);
    // Les options de l'ancien type n'ont aucun sens pour le nouveau.
    setSourceOptions(entry ? defaultsFor(entry.options) : {});
    setFieldErrors({});
  }

  function changeDestinationType(type: string) {
    const entry = catalog?.destinations.find((dest) => dest.type === type);
    setDestinationType(type);
    setDestinationOptions(entry ? defaultsFor(entry.options) : {});
    setFieldErrors({});
  }

  if (!catalog) return <p className="muted">Chargement du catalogue…</p>;

  return (
    <>
      <header className="page-head">
        <div>
          <span className="eyebrow">{isNew ? "Nouveau" : "Édition"}</span>
          <h1>{isNew ? "Créer un pipeline" : name}</h1>
          <p>
            Les champs proposés viennent du moteur. Ajouter un connecteur côté
            serveur les fait apparaître ici sans modifier l'interface.
          </p>
        </div>
        {pipelineId !== null && (
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => runNow.mutate()}
              disabled={runNow.isPending}
            >
              {runNow.isPending ? "Lancement…" : "Lancer"}
            </button>
            <button
              type="button"
              className="btn btn--danger"
              onClick={() => {
                if (confirm(`Supprimer le pipeline « ${name} » ?`)) remove.mutate();
              }}
            >
              Supprimer
            </button>
          </div>
        )}
      </header>

      {banner && (
        <div className="banner" data-kind={banner.kind} role="status">
          {banner.text}
        </div>
      )}

      <div className="builder">
        <form
          className="card"
          onSubmit={(event) => {
            event.preventDefault();
            setBanner(null);
            save.mutate(config);
          }}
        >
          <div className="card__body">
            <fieldset className="fieldset">
              <legend className="fieldset__legend">
                <span className="eyebrow">Identité</span>
              </legend>
              <div className="grid">
                <div className="field">
                  <label className="field__label" htmlFor="name">
                    Nom
                    <span className="field__req">*</span>
                  </label>
                  <input
                    id="name"
                    className="input"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="clients_vers_bigquery"
                    aria-invalid={fieldErrors.name ? true : undefined}
                  />
                  <span className="field__help">
                    Minuscules, chiffres et underscores.
                  </span>
                  {fieldErrors.name && (
                    <span className="field__error">{fieldErrors.name}</span>
                  )}
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="description">
                    Description
                  </label>
                  <input
                    id="description"
                    className="input"
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    placeholder="À quoi sert ce flux"
                  />
                </div>
              </div>
            </fieldset>

            <fieldset className="fieldset">
              <legend className="fieldset__legend">
                <span className="eyebrow">Source</span>
              </legend>
              <TypePicker
                entries={catalog.sources}
                value={sourceType}
                onChange={changeSourceType}
                name="source"
              />

              {sourceEntry && (
                <OptionFields
                  fields={sourceEntry.options}
                  values={sourceOptions}
                  errors={fieldErrors}
                  idPrefix="src"
                  onChange={(field, value) =>
                    setSourceOptions((current) => ({ ...current, [field]: value }))
                  }
                  slots={
                    sourceEntry.discovery
                      ? {
                          // La découverte s'affiche sous le champ qu'elle
                          // remplit ; à défaut, sous le premier champ.
                          [sourceEntry.discovery.target ??
                          sourceEntry.options[0]?.name ??
                          ""]: (
                            <DiscoveryPanel
                              capability={sourceEntry.discovery}
                              config={config}
                              selected={selectedAssets}
                              onSelect={(assets) => {
                                const target = sourceEntry.discovery?.target;
                                if (target) {
                                  setSourceOptions((current) => ({
                                    ...current,
                                    [target]: assets,
                                  }));
                                }
                              }}
                            />
                          ),
                        }
                      : undefined
                  }
                />
              )}
            </fieldset>

            <fieldset className="fieldset">
              <legend className="fieldset__legend">
                <span className="eyebrow">Écriture</span>
              </legend>
              <div className="grid">
                <div className="field">
                  <label className="field__label" htmlFor="write-disposition">
                    Mode d'écriture
                  </label>
                  <select
                    id="write-disposition"
                    className="select"
                    value={hints.write_disposition}
                    onChange={(event) => {
                      const next = event.target.value as WriteDisposition;
                      setHints((current) => ({
                        ...current,
                        write_disposition: next,
                        load_strategy: DEFAULT_LOAD_STRATEGY[next],
                      }));
                    }}
                  >
                    {catalog.write_dispositions.map((mode) => (
                      <option key={mode} value={mode}>
                        {mode}
                      </option>
                    ))}
                  </select>
                  <span className="field__help">
                    merge met à jour les lignes existantes ; il exige une clé.
                  </span>
                </div>

                <div className="field">
                  <span className="field__label" id="load-strategy-label">
                    Type de chargement
                  </span>
                  <div
                    className="strategy-tabs"
                    role="tablist"
                    aria-labelledby="load-strategy-label"
                  >
                    {(catalog.load_strategies?.[hints.write_disposition] ?? []).map(
                      (option) => {
                        const selected = hints.load_strategy === option.value;
                        return (
                          <button
                            key={option.value}
                            type="button"
                            role="tab"
                            aria-selected={selected}
                            className="strategy-tabs__tab"
                            data-active={selected ? "true" : undefined}
                            title={option.description}
                            onClick={() =>
                              setHints((current) => ({
                                ...current,
                                load_strategy: option.value,
                              }))
                            }
                          >
                            {option.label}
                          </button>
                        );
                      },
                    )}
                  </div>
                  <span className="field__help">
                    {(catalog.load_strategies?.[hints.write_disposition] ?? []).find(
                      (option) => option.value === hints.load_strategy,
                    )?.description ?? "Choisissez le sous-type adapté au volume et à la mise à jour."}
                  </span>
                </div>

                <div className="field">
                  <label className="field__label" htmlFor="primary-key">
                    Clé primaire
                  </label>
                  <input
                    id="primary-key"
                    className="input"
                    value={hints.primary_key.join(", ")}
                    placeholder="id"
                    onChange={(event) =>
                      setHints((current) => ({
                        ...current,
                        primary_key: splitList(event.target.value),
                      }))
                    }
                  />
                </div>

                <div className="field">
                  <label className="field__label" htmlFor="cursor">
                    Colonne de curseur
                  </label>
                  <input
                    id="cursor"
                    className="input"
                    value={hints.incremental?.cursor_path ?? ""}
                    placeholder="updated_at"
                    onChange={(event) =>
                      setHints((current) => ({
                        ...current,
                        incremental: event.target.value
                          ? {
                              cursor_path: event.target.value,
                              initial_value:
                                current.incremental?.initial_value ?? null,
                            }
                          : null,
                      }))
                    }
                  />
                  <span className="field__help">
                    Renseignée, elle active le chargement incrémental.
                  </span>
                </div>

                {hints.incremental && (
                  <div className="field">
                    <label className="field__label" htmlFor="cursor-start">
                      Valeur de départ
                    </label>
                    <input
                      id="cursor-start"
                      className="input"
                      value={hints.incremental.initial_value ?? ""}
                      placeholder="2026-01-01"
                      onChange={(event) =>
                        setHints((current) => ({
                          ...current,
                          incremental: current.incremental && {
                            ...current.incremental,
                            initial_value: event.target.value || null,
                          },
                        }))
                      }
                    />
                  </div>
                )}
              </div>
            </fieldset>

            <fieldset className="fieldset">
              <legend className="fieldset__legend">
                <span className="eyebrow">Destination</span>
              </legend>
              <TypePicker
                entries={catalog.destinations}
                value={destinationType}
                onChange={changeDestinationType}
                name="destination"
              />
              <p className="field__help" style={{ margin: "0 0 14px" }}>
                Changer de cible ne touche pas la source.
              </p>

              <div className="grid" style={{ marginBottom: 14 }}>
                <div className="field">
                  <label className="field__label" htmlFor="dataset">
                    Dataset
                    <span className="field__req">*</span>
                  </label>
                  <input
                    id="dataset"
                    className="input"
                    value={datasetName}
                    onChange={(event) => setDatasetName(event.target.value)}
                    placeholder="staging"
                    aria-invalid={fieldErrors.dataset_name ? true : undefined}
                  />
                </div>
              </div>

              {destinationEntry && (
                <OptionFields
                  fields={destinationEntry.options}
                  values={destinationOptions}
                  errors={fieldErrors}
                  idPrefix="dst"
                  onChange={(field, value) =>
                    setDestinationOptions((current) => ({
                      ...current,
                      [field]: value,
                    }))
                  }
                />
              )}
            </fieldset>

            <div className="actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={save.isPending}
              >
                {save.isPending ? "Enregistrement…" : "Enregistrer"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setBanner(null);
                  test.mutate(config);
                }}
                disabled={test.isPending}
              >
                {test.isPending ? "Test en cours…" : "Tester la connexion"}
              </button>
              <button type="button" className="btn" onClick={() => navigate("/")}>
                Annuler
              </button>
            </div>
            {pipelineId !== null && (
              <p className="field__help">
                Le test de connexion est facultatif : vous pouvez lancer le pipeline
                même s'il échoue. Le résultat du chargement indiquera l'erreur exacte.
              </p>
            )}
          </div>
        </form>

        <aside className="yaml">
          <div className="card">
            <div className="card__head">
              <span className="eyebrow">Équivalent YAML</span>
            </div>
            <div style={{ padding: 12 }}>
              <pre>{toYaml({ pipelines: [stripEmpty(config)] })}</pre>
            </div>
          </div>
          <p className="field__help" style={{ marginTop: 10 }}>
            Ce bloc est exactement ce qu'un export produirait. Formulaire et
            fichier décrivent le même objet.
          </p>
        </aside>
      </div>

      {pipelineId !== null && <RunHistory pipelineId={pipelineId} />}
    </>
  );
}

/** Une option de type liste peut arriver en tableau ou en texte « a, b ». */
function toStringList(value: unknown): string[] {
  if (Array.isArray(value)) return value.map(String);
  if (typeof value === "string") return splitList(value);
  return [];
}

function splitList(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

/** Retire les valeurs vides pour que l'aperçu reste lisible. */
function stripEmpty(config: PipelineConfig): unknown {
  const clean = (options: OptionValues) =>
    Object.fromEntries(
      Object.entries(options).filter(
        ([, value]) => value !== "" && value !== null && value !== undefined,
      ),
    );

  return {
    name: config.name || "sans_nom",
    ...(config.description ? { description: config.description } : {}),
    source: {
      type: config.source.type,
      options: clean(config.source.options),
      hints: {
        write_disposition: config.source.hints.write_disposition,
        load_strategy: config.source.hints.load_strategy,
        ...(config.source.hints.primary_key.length
          ? { primary_key: config.source.hints.primary_key }
          : {}),
        ...(config.source.hints.incremental
          ? { incremental: config.source.hints.incremental }
          : {}),
      },
    },
    destination: {
      type: config.destination.type,
      dataset_name: config.destination.dataset_name,
      options: clean(config.destination.options),
    },
  };
}
