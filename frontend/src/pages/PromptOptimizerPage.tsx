import { useState } from "react";
import { api } from "../api/client";

export function PromptOptimizerPage() {
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const handleOptimize = async () => {
    if (!input.trim()) return;
    setLoading(true);
    setError(null);
    setResult(null);
    setCopied(false);

    try {
      const response = await api.enhancePrompt(input);
      setResult(response.enhanced_prompt);
    } catch (err: any) {
      setError(err.message || "Erreur lors de l'optimisation.");
    } finally {
      setLoading(false);
    }
  };

  const handleCopy = () => {
    if (result) {
      navigator.clipboard.writeText(result);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <>
      <header className="header">
        <h1 className="header__title">✨ Optimiseur de prompt</h1>
        <p className="header__desc">
          Vous avez une idée de pipeline mais vous ne savez pas comment la formuler à l'assistant ? 
          Tapez votre idée simple ici, et l'IA la transformera en un prompt parfait.
        </p>
      </header>

      <div className="optimizer-container">
        <div className="optimizer-card">
          <textarea
            className="optimizer-textarea"
            placeholder="Ex: je veux mes données sql server dans duckdb avec une clé primaire sur l'ID..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            rows={5}
            disabled={loading}
          />
          <div className="optimizer-actions">
            <button
              className="btn btn--primary"
              onClick={handleOptimize}
              disabled={loading || !input.trim()}
            >
              {loading ? "Optimisation en cours..." : "Optimiser"}
            </button>
          </div>

          {error && <div className="optimizer-error">{error}</div>}

          {result && (
            <div className="optimizer-result">
              <h3>Prompt suggéré :</h3>
              <div className="optimizer-result-box">{result}</div>
              <button className="btn btn--secondary" onClick={handleCopy}>
                {copied ? "✓ Copié !" : "Copier le prompt"}
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
