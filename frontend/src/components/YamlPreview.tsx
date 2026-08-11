/** Aperçu YAML en lecture seule, réutilisable hors de la page d'import. */
export function YamlPreview({ content }: { content: string }) {
  return (
    <div className="card">
      <div className="card__head">
        <span className="eyebrow">YAML généré</span>
      </div>
      <div style={{ padding: 12 }}>
        <pre>{content}</pre>
      </div>
    </div>
  );
}
