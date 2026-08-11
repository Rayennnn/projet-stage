/**
 * Découverte : lister ce que la source contient, puis cocher.
 *
 * Remplace la saisie à l'aveugle d'un nom de table — dont la faute de frappe
 * ne se voyait qu'au premier run raté.
 *
 * Générique : le composant ne sait pas ce qu'il liste. Le backend annonce, par
 * type de source, s'il sait s'explorer et quelle option les résultats
 * remplissent (`discovery.target`). Un connecteur qui le déclare hérite du
 * comportement sans code ici.
 */

import { useMutation } from "@tanstack/react-query";
import { api } from "../api/client";
import {
  ApiError,
  type DiscoveryCapability,
  type PipelineConfig,
} from "../api/types";

interface Props {
  capability: DiscoveryCapability;
  config: PipelineConfig;
  selected: string[];
  onSelect: (assets: string[]) => void;
}

export function DiscoveryPanel({
  capability,
  config,
  selected,
  onSelect,
}: Props) {
  const discover = useMutation({
    mutationFn: () => api.discover(config),
  });

  if (!capability.supported) return null;

  const result = discover.data;
  const fills = capability.target !== null;

  const toggle = (asset: string) => {
    onSelect(
      selected.includes(asset)
        ? selected.filter((item) => item !== asset)
        : [...selected, asset],
    );
  };

  return (
    <div className="discovery">
      <div className="discovery__head">
        <button
          type="button"
          className="btn btn--small"
          onClick={() => discover.mutate()}
          disabled={discover.isPending}
        >
          {discover.isPending ? "Exploration…" : capability.label}
        </button>
        {result?.note && <span className="discovery__note">{result.note}</span>}
      </div>

      {discover.isError && (
        <p className="field__error">
          {discover.error instanceof ApiError
            ? discover.error.message
            : String(discover.error)}
        </p>
      )}

      {result && result.assets.length > 0 && (
        <div className="discovery__assets">
          {result.assets.map((asset) =>
            fills ? (
              <label key={asset} className="asset">
                <input
                  type="checkbox"
                  checked={selected.includes(asset)}
                  onChange={() => toggle(asset)}
                />
                <span className="mono">{asset}</span>
              </label>
            ) : (
              // Rien à remplir : la liste sert à vérifier que le motif attrape
              // bien ce qu'on croit.
              <span key={asset} className="asset asset--readonly mono">
                {asset}
              </span>
            ),
          )}
        </div>
      )}

      {fills && result && result.assets.length > 0 && (
        <div className="discovery__bulk">
          <button
            type="button"
            className="btn btn--small"
            onClick={() => onSelect(result.assets)}
          >
            Tout sélectionner
          </button>
          <button
            type="button"
            className="btn btn--small"
            onClick={() => onSelect([])}
            disabled={selected.length === 0}
          >
            Tout décocher
          </button>
        </div>
      )}
    </div>
  );
}
