/**
 * Choix du type de source ou de destination, en cartes plutôt qu'en liste
 * déroulante.
 *
 * Un menu déroulant cache les options : on ne sait ce qui existe qu'après
 * l'avoir ouvert, et la description du type n'apparaît qu'une fois choisi.
 * Ici tout est visible d'emblée, avec le rôle de chaque type.
 *
 * Les pictogrammes sont dessinés à partir du `type` connu, avec un repli
 * neutre : un connecteur ajouté côté serveur apparaît immédiatement, même
 * sans icône dédiée. La règle « zéro développement front par connecteur »
 * tient toujours.
 */

import type { TypeEntry } from "../api/types";

interface Props {
  entries: TypeEntry[];
  value: string;
  onChange: (type: string) => void;
  name: string;
}

export function TypePicker({ entries, value, onChange, name }: Props) {
  return (
    <div className="picker" role="radiogroup" aria-label={`Type de ${name}`}>
      {entries.map((entry) => {
        const selected = entry.type === value;
        return (
          <button
            key={entry.type}
            type="button"
            role="radio"
            aria-checked={selected}
            className="picker__card"
            data-selected={selected || undefined}
            onClick={() => onChange(entry.type)}
          >
            <span className="picker__glyph" aria-hidden="true">
              <TypeGlyph type={entry.type} />
            </span>
            <span className="picker__text">
              <span className="picker__label">{entry.label}</span>
              <span className="picker__desc">{entry.description}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * Pictogrammes tracés en SVG : pas de fichier d'icônes à charger, et le trait
 * suit la couleur du texte, donc l'état sélectionné se propage tout seul.
 */
function TypeGlyph({ type }: { type: string }) {
  const common = {
    width: 20,
    height: 20,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.6,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
  };

  switch (type) {
    case "sql":
    case "postgres":
      // Cylindre : la base de données.
      return (
        <svg {...common}>
          <ellipse cx="12" cy="6" rx="7" ry="3" />
          <path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6" />
          <path d="M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3" />
        </svg>
      );
    case "rest_api":
      // Nœud relié : l'appel réseau.
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="3" />
          <path d="M12 3v6M12 15v6M3 12h6M15 12h6" />
        </svg>
      );
    case "filesystem":
      // Feuillets empilés : les fichiers.
      return (
        <svg {...common}>
          <path d="M8 3h6l4 4v10a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z" />
          <path d="M14 3v4h4" />
        </svg>
      );
    case "duckdb":
      // Disque local.
      return (
        <svg {...common}>
          <rect x="3" y="4" width="18" height="16" rx="2" />
          <path d="M7 8h10M7 12h10M7 16h5" />
        </svg>
      );
    case "bigquery":
    case "snowflake":
      // Entrepôt cloud.
      return (
        <svg {...common}>
          <path d="M6 17a4 4 0 0 1 .6-8 5.5 5.5 0 0 1 10.5 1.5A3.5 3.5 0 0 1 17 17Z" />
        </svg>
      );
    default:
      // Repli : un connecteur inconnu du frontend reste utilisable.
      return (
        <svg {...common}>
          <rect x="4" y="4" width="16" height="16" rx="3" />
          <path d="M9 12h6" />
        </svg>
      );
  }
}
