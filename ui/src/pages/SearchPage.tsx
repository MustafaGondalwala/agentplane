import { EmptyState } from "../components/states";
import { useProject } from "../project-context";

/** Stub until hybrid search HTTP lands (lane D). No live query yet. */
export function SearchView({ projectName }: { projectName: string }) {
  return (
    <div class="stack">
      <h1 class="page-title">{projectName} · Search</h1>
      <p class="lede">
        Project search across code and knowledge. Waiting on the hybrid search HTTP route (lane D);
        keyword fallback will land with that API.
      </p>
      <EmptyState title="Search is not wired yet.">
        <p class="muted">
          No GET /v1/projects/{"{p}"}/search (or equivalent) on main. This page is a stub so the
          header entry has a place to land. Knowledge stays on domain-shaped mocks until a list route
          ships.
        </p>
      </EmptyState>
    </div>
  );
}

export function SearchPage() {
  const { name } = useProject();
  return <SearchView projectName={name} />;
}
