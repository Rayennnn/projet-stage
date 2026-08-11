/**
 * Saisie d'un secret.
 *
 * Auparavant c'était un champ texte comme un autre : on y tapait soit un mot
 * de passe en clair, soit `${VAR}` de mémoire, sans savoir si la variable
 * existait. Deux façons de se tromper, découvertes au premier run.
 *
 * Ici le mode est explicite. En mode référence, l'interface interroge le
 * serveur pour dire si la variable est définie — sans jamais en recevoir la
 * valeur. En mode valeur directe, elle prévient que le secret ressortira en
 * clair à l'export YAML.
 */

import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api } from "../api/client";
import type { OptionField } from "../api/types";

const MASK = "••••••••";
const REFERENCE = /^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$/;

interface Props {
  field: OptionField;
  value: unknown;
  error?: string;
  onChange: (name: string, value: unknown) => void;
}

export function SecretField({ field, value, error, onChange }: Props) {
  const id = useId();
  const text = typeof value === "string" ? value : "";
  const stored = text === MASK;
  const referenced = REFERENCE.exec(text);

  const [mode, setMode] = useState<"reference" | "literal">(
    referenced || text === "" ? "reference" : "literal",
  );
  const [revealed, setRevealed] = useState(false);

  const variable = referenced?.[1] ?? "";

  const { data: envStatus } = useQuery({
    queryKey: ["env-status", variable],
    queryFn: () => api.envStatus([variable]),
    enabled: mode === "reference" && variable.length > 0,
    staleTime: 15_000,
  });

  const defined = variable ? envStatus?.[variable] : undefined;

  // Une valeur stockée revient masquée : on ne la remplace que si l'on saisit
  // vraiment quelque chose, sinon l'édition effacerait le secret.
  if (stored) {
    return (
      <div className="field">
        <Label field={field} id={id} />
        <div className="secret__stored">
          <span className="mono">{MASK}</span>
          <button
            type="button"
            className="btn btn--small"
            onClick={() => {
              setMode("reference");
              onChange(field.name, "");
            }}
          >
            Remplacer
          </button>
        </div>
        <span className="field__help">
          Un secret est déjà enregistré. Il n'est jamais réaffiché ; laissez ce
          champ tel quel pour le conserver.
        </span>
        {error && <span className="field__error">{error}</span>}
      </div>
    );
  }

  return (
    <div className="field">
      <Label field={field} id={id} />

      <div className="secret__modes" role="tablist" aria-label="Mode de saisie">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "reference"}
          className="secret__mode"
          data-active={mode === "reference" || undefined}
          onClick={() => {
            setMode("reference");
            onChange(field.name, "");
          }}
        >
          Variable d'environnement
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "literal"}
          className="secret__mode"
          data-active={mode === "literal" || undefined}
          onClick={() => {
            setMode("literal");
            onChange(field.name, "");
          }}
        >
          Valeur directe
        </button>
      </div>

      {mode === "reference" ? (
        <>
          <div className="secret__ref">
            <span className="secret__sigil mono">${"{"}</span>
            <input
              id={id}
              className="input"
              value={variable}
              placeholder="PG_PASSWORD"
              spellCheck={false}
              onChange={(event) => {
                const name = event.target.value.trim();
                onChange(field.name, name ? `\${${name}}` : "");
              }}
              aria-invalid={error ? true : undefined}
            />
            <span className="secret__sigil mono">{"}"}</span>
          </div>

          {variable && (
            <span
              className="secret__status"
              data-state={defined === undefined ? "unknown" : defined ? "ok" : "missing"}
            >
              {defined === undefined
                ? "Vérification…"
                : defined
                  ? `${variable} est définie sur le serveur.`
                  : `${variable} n'est pas définie : le run échouera.`}
            </span>
          )}

          <span className="field__help">
            Recommandé. La configuration ne contient que le nom de la variable,
            jamais le secret — elle reste versionnable dans Git.
          </span>
        </>
      ) : (
        <>
          <div className="secret__literal">
            <input
              id={id}
              className="input"
              type={revealed ? "text" : "password"}
              value={text}
              placeholder={field.placeholder ?? undefined}
              spellCheck={false}
              autoComplete="off"
              onChange={(event) => onChange(field.name, event.target.value)}
              aria-invalid={error ? true : undefined}
            />
            <button
              type="button"
              className="btn btn--small"
              onClick={() => setRevealed((current) => !current)}
              aria-pressed={revealed}
            >
              {revealed ? "Masquer" : "Afficher"}
            </button>
          </div>

          {text && (
            <span className="secret__status" data-state="warn">
              Cette valeur ressortira en clair à l'export YAML.
            </span>
          )}
        </>
      )}

      {field.help && <span className="field__help">{field.help}</span>}
      {error && <span className="field__error">{error}</span>}
    </div>
  );
}

function Label({ field, id }: { field: OptionField; id: string }) {
  return (
    <label className="field__label" htmlFor={id}>
      {field.label}
      {field.required && (
        <span className="field__req" aria-hidden="true">
          *
        </span>
      )}
    </label>
  );
}
