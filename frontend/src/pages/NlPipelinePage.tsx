import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState, useMemo } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import {
  ApiError,
  type ChatMessage,
  type NlPipelineGeneration,
  type SuggestedChange,
} from "../api/types";
import { YamlPreview } from "../components/YamlPreview";
import { toYaml } from "../lib/yaml";

const AUTO_ANALYZE = "__AUTO_ANALYZE__";

const WELCOME: ChatMessage = {
  role: "assistant",
  content:
    "Bonjour ! Je suis votre assistant de configuration de pipeline. Décrivez votre besoin : source (SQL, API REST, Fichiers), destination, mode de chargement (append, merge, replace) et son type (insert only, upsert, SCD2, truncate…). Je poserai une question à la fois si la stratégie n'est pas encore claire.\n\nEn cas d'erreur de connexion ou de chargement, je vous proposerai immédiatement d'ajuster la configuration pour que tout fonctionne correctement.",
};

interface PresetPrompt {
  id: string;
  icon: string;
  category: "creation" | "modification";
  title: string;
  prompt: string;
}

const PRESET_PROMPTS: PresetPrompt[] = [
  {
    id: "sql-merge",
    icon: "🗄️",
    category: "creation",
    title: "SQL vers DuckDB (Merge)",
    prompt: "Créer un pipeline SQL synchronisant la table clients de sqlite:///demo_source.db vers DuckDB en mode merge avec la clé id",
  },
  {
    id: "rest-api",
    icon: "🌐",
    category: "creation",
    title: "API REST (Pagination offset)",
    prompt: "Ingérer l'endpoint /users depuis l'API REST https://api.github.com avec pagination offset de 50 éléments vers DuckDB",
  },
  {
    id: "csv-local",
    icon: "📁",
    category: "creation",
    title: "Fichiers CSV locaux",
    prompt: "Charger les fichiers CSV du dossier local file:///exports vers DuckDB en mode append dans le dataset staging",
  },
  {
    id: "incremental-sql",
    icon: "📅",
    category: "creation",
    title: "Incrémental (updated_at)",
    prompt: "Synchroniser la table commandes avec un curseur incrémental sur updated_at et la clé primaire id",
  },
  {
    id: "mod-pk",
    icon: "🔑",
    category: "modification",
    title: "Définir clé primaire (id)",
    prompt: "Modifie la configuration pour ajouter id comme clé primaire du mode merge.",
  },
  {
    id: "mod-cursor",
    icon: "⏱️",
    category: "modification",
    title: "Ajouter curseur incrémental",
    prompt: "Ajoute un curseur d'ingestion incrémentale sur la colonne updated_at dans source.hints.",
  },
  {
    id: "mod-replace",
    icon: "🔄",
    category: "modification",
    title: "Passer en mode Replace",
    prompt: "Change le mode de chargement (write_disposition) en replace.",
  },
  {
    id: "mod-pagination",
    icon: "📄",
    category: "modification",
    title: "Pagination Offset (size=100)",
    prompt: "Ajuste les options de pagination de la source REST pour utiliser paginator=offset et page_size=100.",
  },
];

export function NlPipelinePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const pipelineIdParam = searchParams.get("pipelineId");
  const runIdParam = searchParams.get("runId");
  const existingPipelineId = pipelineIdParam ? Number(pipelineIdParam) : null;


  const [messages, setMessages] = useState<ChatMessage[]>([WELCOME]);
  const [input, setInput] = useState("");
  const [result, setResult] = useState<NlPipelineGeneration | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<SuggestedChange[]>([]);
  const [banner, setBanner] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [bootstrapped, setBootstrapped] = useState(false);
  const [analyzedError, setAnalyzedError] = useState<string | null>(null);
  const [showPresets, setShowPresets] = useState(false);
  const [presetCategory, setPresetCategory] = useState<"creation" | "modification">("creation");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const presetsRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (presetsRef.current && !presetsRef.current.contains(event.target as Node)) {
        setShowPresets(false);
      }
    }
    if (showPresets) {
      document.addEventListener("mousedown", handleClickOutside);
    }
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, [showPresets]);

  const { data: bootstrapPipeline } = useQuery({
    queryKey: ["pipeline", pipelineIdParam],
    queryFn: () => api.getPipeline(Number(pipelineIdParam)),
    enabled: Boolean(pipelineIdParam) && !bootstrapped,
  });
  const { data: bootstrapRun } = useQuery({
    queryKey: ["run", runIdParam],
    queryFn: () => api.getRun(Number(runIdParam)),
    enabled: Boolean(runIdParam) && !bootstrapped,
  });

  useEffect(() => {
    if (bootstrapped || !pipelineIdParam || !bootstrapPipeline) return;
    // Si un runId est fourni, on doit impérativement attendre qu'il soit chargé
    // pour ne pas évaluer `error` à null par erreur (race condition).
    if (runIdParam && !bootstrapRun) return;

    const error = bootstrapRun?.error ?? null;
    setRunError(error);
    
    // Pré-remplir le prompt avec l'erreur pour faciliter la correction
    if (error) {
      setInput(`Corrige l'erreur d'exécution suivante :\n${error}\n\n[Indiquez ici ce que vous souhaitez changer dans la configuration]`);
    }
    
    setResult({
      config: bootstrapPipeline.config,
      yaml: toYaml(bootstrapPipeline.config),
      missing_fields: [],
      questions: [],
      validation_errors: {},
      assistant_message: "",
      messages: [],
      suggested_changes: [],
    });
    setMessages([
      WELCOME,
      {
        role: "assistant",
        content: error
          ? `J'ai chargé le pipeline « ${bootstrapPipeline.name} ». Le run #${runIdParam ?? "?"} a échoué — j'analyse l'erreur pour vous proposer un ajustement...`
          : `J'ai chargé le pipeline « ${bootstrapPipeline.name} ». Que souhaitez-vous modifier ou ajouter ?`,
      },
    ]);
    setBootstrapped(true);
  }, [bootstrapped, pipelineIdParam, runIdParam, bootstrapPipeline, bootstrapRun]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, result, suggestions]);

  const threadId = useMemo(() => crypto.randomUUID(), []);

  const chat = useMutation({
    mutationFn: (payload: { message: string; silent?: boolean }) =>
      api.chatPipeline({
        message: payload.message,
        messages: payload.silent
          ? messages.filter((item) => item !== WELCOME)
          : messages.filter((item) => item !== WELCOME),
        current_config: result?.config ?? bootstrapPipeline?.config ?? null,
        run_error: runError,
        thread_id: threadId,
      }),
    onMutate: (payload) => {
      if (!payload.silent) {
        setMessages((prev) => [...prev, { role: "user", content: payload.message }]);
        setInput("");
      }
      setBanner(null);
    },
    onSuccess: (generation, payload) => {
      if (payload.silent) {
        // Auto-analyse : on préserve la config et le YAML du pipeline d'origine,
        // on ne prend que les suggestions et le message de l'assistant.
        setResult((prev) => ({
          ...prev!,
          config: prev?.config ?? generation.config,
          yaml: prev?.yaml ?? generation.yaml,
          missing_fields: generation.missing_fields,
          questions: generation.questions,
          validation_errors: generation.validation_errors,
          assistant_message: generation.assistant_message,
          suggested_changes: generation.suggested_changes,
          messages: generation.messages,
        }));
        setAnalyzedError(runError);
      } else {
        // Interaction utilisateur : on prend la config renvoyée par le backend,
        // et on génère le YAML côté client si le backend n'en renvoie pas.
        setResult((prev) => ({
          ...generation,
          config: generation.config ?? prev?.config ?? null,
          yaml:
            generation.yaml ??
            (generation.missing_fields.length
              ? prev?.yaml ?? null
              : generation.config
                ? toYaml(generation.config)
                : null),
        }));
      }
      setSuggestions(generation.suggested_changes ?? []);
      if (generation.messages.length) {
        setMessages([WELCOME, ...generation.messages]);
      }
    },
    onError: (error, payload) => {
      if (payload.silent && runError) {
        setAnalyzedError(runError);
      }
      if (!payload.silent) {
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: `Impossible de traiter votre message : ${message(error)}`,
          },
        ]);
      }
      setBanner({ kind: "error", text: message(error) });
    },
  });

  const triggerErrorAnalysis = useCallback(() => {
    if (!runError || chat.isPending) return;
    if (analyzedError === runError) return;
    chat.mutate({ message: AUTO_ANALYZE, silent: true });
  }, [runError, chat, analyzedError]);

  useEffect(() => {
    if (runError && runError !== analyzedError && !chat.isPending) {
      triggerErrorAnalysis();
    }
  }, [runError, analyzedError, chat.isPending, triggerErrorAnalysis]);

  function sendUserMessage(text: string) {
    if (!text.trim() || chat.isPending) return;
    chat.mutate({ message: text.trim() });
  }

  const test = useMutation({
    mutationFn: () => api.testConnection(result!.config!),
    onSuccess: (connection) => {
      setBanner({ kind: connection.ok ? "ok" : "error", text: connection.message });
      if (connection.ok) {
        setRunError(null);
        setAnalyzedError(null);
        setSuggestions([]);
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: "✅ **Test de connexion réussi !** La source est accessible et la configuration est valide. Vous pouvez maintenant enregistrer ou lancer le pipeline.",
          },
        ]);
        return;
      }
      setRunError(connection.message);
      setAnalyzedError(null);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
            content: `⚠️ **Le test de connexion a échoué.**\n\nErreur : \`${connection.message}\`\n\nJ'analyse cette erreur pour vous proposer les ajustements nécessaires. Vous pouvez toutefois enregistrer ou lancer le pipeline dès maintenant.`,
        },
      ]);
    },
    onError: (error) => setBanner({ kind: "error", text: message(error) }),
  });

  const save = useMutation({
    mutationFn: async () => {
      const config = result!.config!;
      if (existingPipelineId) {
        return api.updatePipeline(existingPipelineId, config);
      }
      return api.createPipeline(config);
    },
    onSuccess: (pipeline) => {
      queryClient.invalidateQueries({ queryKey: ["pipelines"] });
      setRunError(null);
      setAnalyzedError(null);
      navigate(`/pipelines/${pipeline.id}`);
    },
    onError: (error) => setBanner({ kind: "error", text: message(error) }),
  });

  const run = useMutation({
    mutationFn: async () => {
      const config = result!.config!;
      const pipeline = existingPipelineId
        ? await api.updatePipeline(existingPipelineId, config)
        : await api.createPipeline(config);
      const runRecord = await api.triggerRun(pipeline.id);
      return { pipeline, runRecord };
    },
    onSuccess: async ({ pipeline, runRecord }) => {
      queryClient.invalidateQueries({ queryKey: ["pipelines"] });
      queryClient.invalidateQueries({ queryKey: ["runs", pipeline.id] });
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: "🚀 **Lancement du pipeline en cours...** Ingestion des données." },
      ]);

      const finalRun = await pollRun(runRecord.id);
      if (finalRun.status === "succeeded") {
        setRunError(null);
        setAnalyzedError(null);
        setSuggestions([]);
        setMessages((prev) => [
          ...prev.slice(0, -1),
          {
            role: "assistant",
            content: `🎉 **Chargement réussi !** ${finalRun.rows_loaded.toLocaleString("fr-FR")} ligne(s) ingérée(s) sans erreur. Le pipeline est enregistré sous « **${pipeline.name}** ».`,
          },
        ]);
        navigate(`/pipelines/${pipeline.id}`);
        return;
      }

      const errorText = finalRun.error ?? "Échec inconnu lors du chargement";
      setRunError(errorText);
      setAnalyzedError(null);
      setMessages((prev) => [
        ...prev.slice(0, -1),
        {
          role: "assistant",
          content: `❌ **Le chargement (run) a échoué.**\n\nErreur : \`${errorText}\`\n\nJ'analyse l'erreur pour vous proposer des corrections...`,
        },
      ]);
    },
    onError: (error) => setBanner({ kind: "error", text: message(error) }),
  });

  const approve = useMutation({
    mutationFn: (decision: "approve" | "reject") =>
      api.resumeApproval(threadId, decision),
    onSuccess: (generation) => {
      setResult(generation);
      setSuggestions(generation.suggested_changes ?? []);
      if (generation.messages.length) {
        setMessages([WELCOME, ...generation.messages]);
      }
      if (generation.approved) {
        setBanner({ kind: "ok", text: "Configuration approuvée avec succès par l'agent !" });
      } else {
        setBanner({ kind: "error", text: "La configuration a été rejetée. Vous pouvez la corriger ou la modifier dans le chat." });
      }
    },
    onError: (error) => setBanner({ kind: "error", text: message(error) }),
  });

  const ready = Boolean(
    result?.config &&
      result.yaml &&
      !result.missing_fields.length &&
      !Object.keys(result.validation_errors).length,
  );

  const showFixActions = Boolean(runError && suggestions.length);

  function submitMessage(event: React.FormEvent) {
    event.preventDefault();
    sendUserMessage(input);
  }

  return (
    <>
      <header className="page-head">
        <div>
          <span className="eyebrow">Assistant IA</span>
          <h1>Discussion & Conception de Pipeline</h1>
          <p>
            Échangez en langage naturel pour créer, valider et corriger votre pipeline sans aucune erreur.
          </p>
        </div>
      </header>

      {banner && (
        <div className="banner" data-kind={banner.kind} role="status">
          {banner.text}
        </div>
      )}

      <div className="builder builder--chat">
        <section className="card chat">
          <div className="chat__thread" ref={scrollRef}>
            {messages.map((item, index) => (
              <ChatBubble
                key={`${item.role}-${index}`}
                message={item}
                isLast={index === messages.length - 1}
                suggestions={suggestions}
                onApplyFix={() => sendUserMessage("Oui, applique les corrections suggérées")}
                onCustomFix={(field, sug) => sendUserMessage(`Modifie ${field} : ${sug}`)}
                chatPending={chat.isPending}
              />
            ))}
            {chat.isPending && (
              <div className="chat__bubble" data-role="assistant">
                <span className="chat__label">🤖 Assistant IA</span>
                <span className="chat__typing">Analyse et réponse en cours…</span>
              </div>
            )}
          </div>

          {showFixActions && (
            <div className="chat__quick-replies">
              <span className="chat__quick-label">⚡ Actions rapides de correction</span>
              <div className="chat__quick-row">
                <button
                  type="button"
                  className="btn btn--primary btn--sm"
                  disabled={chat.isPending}
                  onClick={() => sendUserMessage("Oui, applique les corrections suggérées")}
                >
                  🪄 Oui, corriger automatiquement
                </button>
                <button
                  type="button"
                  className="btn btn--sm"
                  disabled={chat.isPending}
                  onClick={() => inputRef.current?.focus()}
                >
                  ✏️ Non, je précise la modification
                </button>
              </div>
              <div className="chat__chips-list">
                {suggestions.map((item) => (
                  <button
                    key={item.field}
                    type="button"
                    className="chat__quick-chip"
                    disabled={chat.isPending}
                    onClick={() =>
                      sendUserMessage(`Modifie ${item.field} : ${item.suggestion}`)
                    }
                    title={item.issue}
                  >
                    🔧 {item.field}
                  </button>
                ))}
              </div>
            </div>
          )}

          {ready && result?.approval_required && result?.approved !== true && (
            <div className="chat__approval-card">
              <div className="chat__approval-header">
                <span className="chat__approval-icon">🛡️</span>
                <h4>Validation humaine requise</h4>
                <span className="chat__approval-badge">En attente</span>
              </div>
              <div className="chat__approval-body">
                <p className="chat__approval-text">
                  L'agent a produit une configuration. Approuvez-la pour activer les actions, ou rejetez pour la corriger.
                </p>
              </div>
              <div className="chat__approval-buttons">
                <button
                  type="button"
                  className="btn--hil-approve"
                  disabled={approve.isPending}
                  onClick={() => approve.mutate("approve")}
                >
                  {approve.isPending ? "…" : "✓ Approuver"}
                </button>
                <button
                  type="button"
                  className="btn--hil-reject"
                  disabled={approve.isPending}
                  onClick={() => approve.mutate("reject")}
                >
                  ✕ Rejeter
                </button>
              </div>
            </div>
          )}

          {ready && (!result?.approval_required || result?.approved === true) && (
            <div className="chat__actions">
              <button
                type="button"
                className="btn"
                onClick={() => test.mutate()}
                disabled={test.isPending || run.isPending}
              >
                {test.isPending ? "Test en cours…" : "🧪 Tester la connexion"}
              </button>
              <button
                type="button"
                className="btn btn--primary"
                onClick={() => save.mutate()}
                disabled={save.isPending || run.isPending}
              >
                {save.isPending ? "Enregistrement…" : existingPipelineId ? "💾 Mettre à jour" : "💾 Enregistrer"}
              </button>
              <button
                type="button"
                className="btn btn--primary"
                onClick={() => run.mutate()}
                disabled={run.isPending || save.isPending}
              >
                {run.isPending ? "Chargement…" : "🚀 Lancer le chargement"}
              </button>
            </div>
          )}

          <div className="chat__presets-bar" ref={presetsRef}>
            <button
              type="button"
              className={`btn btn--preset-toggle ${showPresets ? "is-open" : ""}`}
              onClick={() => setShowPresets((prev) => !prev)}
            >
              💡 Pipelines préparés {showPresets ? "▲" : "▼"}
            </button>

            {showPresets && (
              <div className="chat__presets-popover">
                <div className="chat__presets-header">
                  <span className="chat__presets-title">Sélectionnez une proposition de pipeline :</span>
                  <div className="chat__presets-tabs">
                    <button
                      type="button"
                      className={`chat__preset-tab ${presetCategory === "creation" ? "is-active" : ""}`}
                      onClick={() => setPresetCategory("creation")}
                    >
                      ✨ Modèles de création
                    </button>
                    <button
                      type="button"
                      className={`chat__preset-tab ${presetCategory === "modification" ? "is-active" : ""}`}
                      onClick={() => setPresetCategory("modification")}
                    >
                      ⚙️ Quick Modifs
                    </button>
                  </div>
                </div>
                <div className="chat__presets-grid">
                  {PRESET_PROMPTS.filter((p) => p.category === presetCategory).map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className="chat__preset-btn"
                      disabled={chat.isPending}
                      onClick={() => {
                        sendUserMessage(item.prompt);
                        setShowPresets(false);
                      }}
                      title={`Lancer : "${item.prompt}"`}
                    >
                      <span className="chat__preset-icon">{item.icon}</span>
                      <div className="chat__preset-text">
                        <strong className="chat__preset-label">{item.title}</strong>
                        <small className="chat__preset-sub">{item.prompt}</small>
                      </div>
                      <span className="chat__preset-arrow">🚀</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          <form className="chat__composer" onSubmit={submitMessage}>
            <textarea
              ref={inputRef}
              className="textarea chat__input"
              value={input}
              onChange={(event) => setInput(event.target.value)}
              placeholder={
                runError
                  ? "Indiquez les changements souhaités ou tapez « oui » pour la correction automatique…"
                  : "Posez votre question ou décrivez le pipeline à créer/modifier…"
              }
              rows={3}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  submitMessage(event);
                }
              }}
            />
            <button
              type="submit"
              className="btn btn--primary"
              disabled={!input.trim() || chat.isPending}
            >
              Envoyer 💬
            </button>
          </form>
        </section>


        <aside className="yaml">
          <div className="yaml__header">
            <span className="eyebrow">Aperçu temps réel</span>
            <h3>YAML Généré</h3>
          </div>
          {(result?.yaml || result?.config) ? (
            <YamlPreview
              content={
                result.yaml ??
                (result.missing_fields?.length ? "" : result.config ? toYaml(result.config) : "")
              }
            />
          ) : (
            <div className="yaml__empty">
              <p className="muted">Le code YAML validé apparaîtra ici au fil de la discussion.</p>
            </div>
          )}
        </aside>
      </div>
    </>
  );
}

interface ChatBubbleProps {
  message: ChatMessage;
  isLast?: boolean;
  suggestions?: SuggestedChange[];
  onApplyFix?: () => void;
  onCustomFix?: (field: string, suggestion: string) => void;
  chatPending?: boolean;
}

function ChatBubble({ message }: ChatBubbleProps) {
  const isAssistant = message.role === "assistant";
  return (
    <div className="chat__bubble" data-role={message.role}>
      <span className="chat__label">
        {isAssistant ? "🤖 Assistant IA" : "👤 Vous"}
      </span>
      <div className="chat__body">{renderContent(message.content)}</div>
    </div>
  );
}

function renderContent(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return (
        <code key={index} className="chat__code">
          {part.slice(1, -1)}
        </code>
      );
    }
    return part.split("\n").map((line, lineIndex, lines) => (
      <span key={`${index}-${lineIndex}`}>
        {line}
        {lineIndex < lines.length - 1 ? <br /> : null}
      </span>
    ));
  });
}

async function pollRun(runId: number, attempts = 60, delayMs = 1500) {
  for (let i = 0; i < attempts; i += 1) {
    const run = await api.getRun(runId);
    if (run.status === "succeeded" || run.status === "failed") return run;
    await sleep(delayMs);
  }
  return api.getRun(runId);
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : String(error);
}
