/**
 * Rend un formulaire à partir d'un schéma d'options venu du backend.
 *
 * C'est le composant qui tient NF7 : aucune connaissance de « postgres »,
 * « bigquery » ou « kafka » ici. Enregistrer un connecteur côté Python le fait
 * apparaître dans l'interface sans toucher à ce fichier.
 *
 * Deux règles de lisibilité, dérivées du seul schéma :
 *  - un champ obligatoire, ou sans valeur par défaut, est *essentiel* ;
 *  - le reste est un réglage fin, replié par défaut.
 * Un connecteur bien déclaré côté serveur hérite donc d'un bon formulaire.
 */

import type { OptionField, OptionValues } from "../api/types";
import { SecretField } from "./SecretField";

interface Props {
  fields: OptionField[];
  values: OptionValues;
  errors?: Record<string, string>;
  onChange: (name: string, value: unknown) => void;
  idPrefix: string;
  /** Rendu injecté sous un champ précis — utilisé par la découverte. */
  slots?: Record<string, React.ReactNode>;
}

export function OptionFields({
  fields,
  values,
  errors = {},
  onChange,
  idPrefix,
  slots = {},
}: Props) {
  if (fields.length === 0) {
    return <p className="muted">Ce type ne demande aucune option.</p>;
  }

  const essential = fields.filter(isEssential);
  const advanced = fields.filter((field) => !isEssential(field));

  // Une erreur cachée dans le repli serait introuvable : on ouvre le bloc si
  // l'un de ses champs est en faute.
  const advancedHasError = advanced.some((field) => errors[field.name]);

  const render = (list: OptionField[]) => (
    <div className="grid">
      {list.map((field) => (
        <div key={field.name} className="field-slot">
          <Field
            field={field}
            value={values[field.name]}
            error={errors[field.name]}
            onChange={onChange}
            id={`${idPrefix}-${field.name}`}
          />
          {slots[field.name]}
        </div>
      ))}
    </div>
  );

  return (
    <>
      {essential.length > 0 && render(essential)}

      {advanced.length > 0 && (
        <details className="advanced" open={advancedHasError || undefined}>
          <summary className="advanced__toggle">
            Réglages avancés
            <span className="advanced__count">{advanced.length}</span>
          </summary>
          <div className="advanced__body">{render(advanced)}</div>
        </details>
      )}
    </>
  );
}

/** Obligatoire, ou marqué comme essentiel, ou sans défaut utilisable : l'utilisateur doit le voir. */
function isEssential(field: OptionField): boolean {
  return field.required || field.essential === true || field.default === null || field.default === undefined;
}

function Field({
  field,
  value,
  error,
  onChange,
  id,
}: {
  field: OptionField;
  value: unknown;
  error?: string;
  onChange: (name: string, value: unknown) => void;
  id: string;
}) {
  // Les secrets ont leur propre traitement : mode référence ou valeur directe,
  // vérification de la variable, avertissement d'export.
  if (field.secret) {
    return (
      <SecretField field={field} value={value} error={error} onChange={onChange} />
    );
  }

  const describedBy = [
    field.help ? `${id}-help` : null,
    error ? `${id}-error` : null,
  ]
    .filter(Boolean)
    .join(" ");

  const label = (
    <label className="field__label" htmlFor={id}>
      {field.label}
      {field.required && (
        <span className="field__req" aria-hidden="true">
          *
        </span>
      )}
    </label>
  );

  const footer = (
    <>
      {field.help && (
        <span className="field__help" id={`${id}-help`}>
          {field.help}
        </span>
      )}
      {error && (
        <span className="field__error" id={`${id}-error`}>
          {error}
        </span>
      )}
    </>
  );

  if (field.type === "boolean") {
    return (
      <div className="field">
        <div className="checkbox">
          <input
            id={id}
            type="checkbox"
            checked={Boolean(value)}
            onChange={(event) => onChange(field.name, event.target.checked)}
            aria-describedby={describedBy || undefined}
          />
          {label}
        </div>
        {footer}
      </div>
    );
  }

  if (field.type === "select") {
    return (
      <div className="field">
        {label}
        <select
          id={id}
          className="select"
          value={String(value ?? field.default ?? "")}
          onChange={(event) => onChange(field.name, event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy || undefined}
        >
          {!field.required && <option value="">— par défaut —</option>}
          {field.choices
            .filter((choice) => choice !== "")
            .map((choice) => (
              <option key={choice} value={choice}>
                {choice}
              </option>
            ))}
        </select>
        {footer}
      </div>
    );
  }

  if (field.type === "text") {
    return (
      <div className="field">
        {label}
        <textarea
          id={id}
          className="textarea"
          value={String(value ?? "")}
          placeholder={field.placeholder ?? undefined}
          onChange={(event) => onChange(field.name, event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy || undefined}
        />
        {footer}
      </div>
    );
  }

  return (
    <div className="field">
      {label}
      <input
        id={id}
        className="input"
        type={field.type === "integer" ? "number" : "text"}
        value={formatValue(value)}
        placeholder={field.placeholder ?? undefined}
        onChange={(event) => onChange(field.name, event.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy || undefined}
      />
      {footer}
    </div>
  );
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

/** Valeurs initiales dérivées des défauts déclarés par le backend. */
export function defaultsFor(fields: OptionField[]): OptionValues {
  const values: OptionValues = {};
  for (const field of fields) {
    if (field.default !== null && field.default !== undefined) {
      values[field.name] = field.default;
    }
  }
  return values;
}
