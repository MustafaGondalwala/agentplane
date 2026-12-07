import { ConnectionIndicator, type ConnectionState } from "../components/ConnectionIndicator";

export interface HomePageProps {
  connectionState?: ConnectionState;
}

export function HomePage({ connectionState = "connected" }: HomePageProps) {
  return (
    <>
      <header class="shell-header">
        <div class="shell-header-inner">
          <a class="shell-brand" href="/">
            agentplane
          </a>
          <ConnectionIndicator state={connectionState} />
        </div>
      </header>
      <main class="shell-main">
        <h1 class="home-title">agentplane</h1>
        <p class="home-subtitle">
          Local coordination layer and control plane for AI coding agents.
        </p>
        <section class="card" aria-labelledby="home-status-heading">
          <h2 id="home-status-heading" class="card-title">
            Projects
          </h2>
          <p class="card-body">
            Dashboard scaffold ready. Connect to the daemon API to list registered projects.
          </p>
        </section>
      </main>
    </>
  );
}
