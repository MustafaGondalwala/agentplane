import { loadKnowledge } from "../api/client";
import type { KnowledgeCandidate, KnowledgeEntry, KnowledgeModel, LoadPhase } from "../api/types";
import { useRead } from "../api/useRead";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime } from "../format";
import { evidenceLabel, groupEntriesByModule } from "../model/knowledge";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

function statusTone(status: string): "ok" | "warn" | "danger" | "neutral" | "info" {
  if (status === "active") return "ok";
  if (status === "proposed") return "info";
  if (status === "needs_review") return "warn";
  if (status === "superseded") return "neutral";
  return "neutral";
}

function EvidenceList({ entry }: { entry: KnowledgeEntry | KnowledgeCandidate }) {
  if (entry.evidence.length === 0) return <span>—</span>;
  return (
    <ul class="knowledge-evidence">
      {entry.evidence.map((item) => (
        <li key={`${item.path}-${item.start_line}-${item.end_line}`} class="mono">
          {evidenceLabel(item.path, item.start_line, item.end_line)}
        </li>
      ))}
    </ul>
  );
}

function Shown({ shown, total }: { shown: number; total: number | undefined }) {
  if (total === undefined || total <= shown) return null;
  return (
    <p class="muted">
      Showing the newest {shown} of {total}.
    </p>
  );
}

export function KnowledgeView({
  projectName,
  phase,
  model,
  error,
  asOf,
  onRetry,
}: {
  projectName: string;
  phase: LoadPhase;
  model: KnowledgeModel | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
}) {
  const entries = model?.entries ?? [];
  const candidates = model?.candidates ?? [];
  const groups = groupEntriesByModule(entries);

  return (
    <div class="stack">
      <PageHeader
        title="Lessons"
        sentence="These are the lessons your agents follow."
        hint="The ones that still wait for a decision are marked."
      />

      {(model?.warnings ?? []).map((warning) => (
        <p key={warning} class="banner banner--warn">
          {warning}
        </p>
      ))}

      {phase === "loading" && !model ? <LoadingState label="Loading knowledge…" /> : null}
      {phase === "error" ? (
        <ErrorState title="Could not load knowledge." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}

      <section aria-labelledby="knowledge-entries-heading">
        <h2 id="knowledge-entries-heading">Entries</h2>
        <Shown shown={entries.length} total={model?.total_entries} />
        {model && entries.length === 0 ? (
          <EmptyState title="No knowledge entries yet." />
        ) : null}
        {groups.map((group) => (
          <div key={group.module} class="knowledge-module">
            <h3 class="knowledge-module-title">Module {group.module}</h3>
            {group.statuses.map((statusGroup) => (
              <div key={`${group.module}-${statusGroup.status}`} class="knowledge-status-block">
                <h4 class="knowledge-status-title">
                  <StatusPill tone={statusTone(statusGroup.status)}>{statusGroup.status}</StatusPill>
                </h4>
                <div class="table-wrap">
                  <table class="data-table">
                    <caption>
                      {group.module} · {statusGroup.status}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Id</th>
                        <th scope="col">Kind</th>
                        <th scope="col">Title</th>
                        <th scope="col">Author</th>
                        <th scope="col">Evidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      {statusGroup.entries.map((entry) => (
                        <tr key={entry.id || entry.title}>
                          <th scope="row" class="mono">
                            {entry.id || "—"}
                          </th>
                          <td data-label="Kind">{entry.kind}</td>
                          <td data-label="Title">
                            <p class="knowledge-title">{entry.title}</p>
                            <p class="muted knowledge-summary">{entry.summary}</p>
                            {entry.subject ? (
                              <p class="mono muted">subject {entry.subject}</p>
                            ) : null}
                          </td>
                          <td data-label="Author">{entry.author}</td>
                          <td data-label="Evidence">
                            <EvidenceList entry={entry} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        ))}
      </section>

      <section aria-labelledby="knowledge-candidates-heading">
        <h2 id="knowledge-candidates-heading">Candidates</h2>
        <p class="muted">Waiting for a decision, newest first. Text is shown as it was written.</p>
        <Shown shown={candidates.length} total={model?.total_candidates} />
        {model && candidates.length === 0 ? <EmptyState title="No candidates in the queue." /> : null}
        {candidates.length > 0 ? (
          <div class="table-wrap">
            <table class="data-table">
              <caption>Knowledge candidates</caption>
              <thead>
                <tr>
                  <th scope="col">Kind</th>
                  <th scope="col">Status</th>
                  <th scope="col">Scopes</th>
                  <th scope="col">Title</th>
                  <th scope="col">Evidence</th>
                </tr>
              </thead>
              <tbody>
                {candidates.map((candidate) => (
                  <tr key={`${candidate.kind}-${candidate.title}`}>
                    <td data-label="Kind">{candidate.kind}</td>
                    <td data-label="Status">
                      <StatusPill tone="info">proposed</StatusPill>
                    </td>
                    <td data-label="Scopes" class="mono">
                      {candidate.scopes.join(", ") || "—"}
                    </td>
                    <th scope="row">
                      <p class="knowledge-title">{candidate.title}</p>
                      <p class="muted knowledge-summary">{candidate.summary}</p>
                    </th>
                    <td data-label="Evidence">
                      <EvidenceList entry={candidate} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </div>
  );
}

export function KnowledgePage() {
  const { id, name } = useProject();
  const read = useRead(
    `knowledge:${id}`,
    () => loadKnowledge(id),
    (model) => model.as_of,
  );
  return (
    <KnowledgeView
      projectName={name}
      phase={read.phase}
      model={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
    />
  );
}
