import type { RunStatus } from "../api/types";

const LABELS: Record<RunStatus | "none", string> = {
  none: "jamais lancé",
  pending: "en attente",
  running: "en cours",
  succeeded: "réussi",
  failed: "échoué",
};

export function StatusBadge({ status }: { status: RunStatus | "none" }) {
  return (
    <span className="status" data-status={status}>
      {LABELS[status]}
    </span>
  );
}
