import { PageHeader } from "../components/PageHeader";
import { EmptyState } from "../components/states";
import { useProject } from "../project-context";

/** Plain message pointing users to terminal search until a dashboard search page ships. */
export function SearchView({ projectName }: { projectName: string }) {
  return (
    <div class="stack">
      <PageHeader title={`${projectName} · Search`} sentence="Search works in the terminal for now." />
      <EmptyState title="Run search from the terminal.">
        <p class="muted">
          Build the search index once with <code>agentplane index</code>, then search your code
          with <code>agentplane search &quot;&lt;query&gt;&quot;</code>.
        </p>
      </EmptyState>
    </div>
  );
}

export function SearchPage() {
  const { name } = useProject();
  return <SearchView projectName={name} />;
}
