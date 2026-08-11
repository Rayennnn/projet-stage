/**
 * Sérialiseur YAML minimal, pour l'aperçu uniquement.
 *
 * Volontairement pas une dépendance : cet aperçu est indicatif. L'export qui
 * fait foi est produit par le backend (`GET /pipelines/export/yaml`), à partir
 * du même modèle que le moteur — c'est lui qui garantit F10, pas ce fichier.
 */

export function toYaml(value: unknown, indent = 0): string {
  const pad = "  ".repeat(indent);

  if (value === null || value === undefined) return "null";
  if (typeof value === "boolean" || typeof value === "number") return String(value);
  if (typeof value === "string") return quote(value);

  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    return value
      .map((item) => {
        const rendered = toYaml(item, indent + 1);
        if (isScalar(item)) return `\n${pad}- ${rendered}`;
        // Remonte la première clé sur la ligne du tiret — `- name: x` plutôt
        // qu'un tiret seul suivi du bloc.
        const firstLineIndent = "  ".repeat(indent + 1).length + 1;
        return `\n${pad}- ${rendered.slice(firstLineIndent)}`;
      })
      .join("");
  }

  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return "{}";
    return entries
      .map(([key, item]) => {
        const rendered = toYaml(item, indent + 1);
        return isScalar(item) || rendered === "[]" || rendered === "{}"
          ? `\n${pad}${key}: ${rendered}`
          : `\n${pad}${key}:${rendered}`;
      })
      .join("");
  }

  return String(value);
}

function isScalar(value: unknown): boolean {
  return (
    value === null ||
    value === undefined ||
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  );
}

function quote(value: string): string {
  // Une référence de secret ${VAR} doit rester lisible telle quelle.
  if (/^[A-Za-z0-9_./:${}@-]+$/.test(value) && !/^\d+$/.test(value)) {
    return value;
  }
  return `"${value.replace(/"/g, '\\"')}"`;
}
