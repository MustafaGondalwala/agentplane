import { render, type VNode } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClientError, requestJson } from "./api/client";
import {
  normalizeController,
  normalizeHome,
  normalizeJoin,
  normalizeKnowledge,
  normalizeProjectHealth,
  normalizeThreads,
} from "./api/normalize";
import { AppShell } from "./components/AppShell";
import { PrTable } from "./components/PrTable";
import { mockProjectHealth, mockProjectHealthEmpty } from "./api/mocks/health";
import { mockKnowledge, mockKnowledgeEmpty } from "./api/mocks/knowledge";
import { enrichTicketsWithMockFields, mockTickets } from "./api/mocks/tickets";
import { BoardView } from "./pages/BoardPage";
import { GatesView } from "./pages/GatesPage";
import { HealthView } from "./pages/HealthPage";
import { HomeView } from "./pages/HomePage";
import { JoinText } from "./pages/JoinPage";
import { App, PAGE_TITLES } from "./App";
import { KnowledgeView } from "./pages/KnowledgePage";
import { ListenersView } from "./pages/ListenersPage";
import { SearchView } from "./pages/SearchPage";
import { TaskView } from "./pages/TaskPage";
import { TalkView } from "./pages/TalkPage";
import { TicketsView } from "./pages/TicketsPage";
import { evidenceLabel, groupEntriesByModule, UNSCOPED_MODULE } from "./model/knowledge";
import { filterTickets, groupTicketsByModule } from "./model/tickets";
import type { ControllerRow, HomeModel, PullRequestRecords, TaskCard } from "./api/types";

afterEach(() => {
  document.body.innerHTML = "";
});

function mount(node: VNode): HTMLDivElement {
  const container = document.createElement("div");
  document.body.appendChild(container);
  render(node, container);
  return container;
}

const noop = () => {};
const asyncNoop = async () => {};

function card(partial: Partial<TaskCard> & Pick<TaskCard, "task_id" | "state">): TaskCard {
  return {
    title: partial.task_id,
    module: "core",
    assignee: "ap-core",
    reviewer: "ap-architect",
    qa_agent: "ap-qa",
    next_action: "Continue",
    updated_at: "2026-12-07T09:00:00Z",
    prev_state: null,
    blocked_reason: null,
    ...partial,
  };
}

function row(partial: Partial<ControllerRow> & Pick<ControllerRow, "agent_id">): ControllerRow {
  return {
    role: "lead",
    tier: "worker",
    listener: { state: "up", since: null },
    last_activity_at: "2026-12-07T09:00:00Z",
    current_tool: null,
    declared_status: "idle",
    observed_state: "quiet",
    mismatch_text: null,
    heavy_job: false,
    inbox: { count: 0, oldest_at: null },
    violations: [],
    eta: null,
    nudge: null,
    quarantined: false,
    ...partial,
  };
}

describe("read-model normalisation", () => {
  it("maps daemon listener rows onto declared status, observed activity, and listener up or down", () => {
    const model = normalizeController({
      project: { id: "core", name: "Core" },
      generated_at: "2026-12-07T09:00:00Z",
      controller: {
        agents: [
          {
            agent_id: "ap-qa",
            declared_status: "busy",
            observed_activity: "offline",
            listener: "down",
            state_since: "2026-12-07T08:54:00Z",
            alerts: ["deaf"],
          },
          {
            agent_id: "ap-ux",
            declared_status: "busy",
            observed_activity: "active",
            listener: "up",
          },
        ],
      },
    });
    expect(model.project_id).toBe("core");
    expect(model.project_name).toBe("Core");
    expect(model.rows.map((item) => [item.agent_id, item.declared_status, item.observed_state, item.listener.state])).toEqual([
      ["ap-qa", "busy", "offline", "down"],
      ["ap-ux", "busy", "active", "up"],
    ]);
    expect(model.rows[0]?.violations[0]?.rule).toBe("deaf");
  });

  it("normalizes the E1 project health envelope and a bare health object", () => {
    const wrapped = normalizeProjectHealth({
      project: { id: "core", name: "Core", source: "repo" },
      health: {
        generated_at: "2026-12-12T06:00:00Z",
        lease: null,
        agents: [
          {
            agent_id: "ap-ux",
            declared_status: "busy",
            observed_activity: "active",
            agent_status: "working",
            listener: "up",
            inbox: 1,
          },
        ],
        items: [{ item_id: "ask_1", kind: "thread", owner: "ap-ux", health: "overdue_eta", eta_at: "2026-12-12T05:00:00Z" }],
        alerts: [{ id: "a1", agent_id: "ap-ux", rule: "deaf", detail: "down", opened_at: "2026-12-12T05:01:00Z" }],
      },
    });
    expect(wrapped.project.id).toBe("core");
    expect(wrapped.agents[0]?.inbox).toBe(1);
    expect(wrapped.agents[0]?.agent_status).toBe("working");
    expect(wrapped.items[0]?.health).toBe("overdue_eta");
    expect(wrapped.alerts[0]?.rule).toBe("deaf");

    const bare = normalizeProjectHealth({
      generated_at: "2026-12-12T06:00:00Z",
      agents: [{ agent_id: "ap-qa", listener: { state: "down" }, inbox: { count: 2 } }],
      items: [],
      alerts: [],
    });
    expect(bare.agents[0]?.listener).toBe("down");
    expect(bare.agents[0]?.inbox).toBe(2);
  });

  it("keeps mock health details free of personal home paths", () => {
    const model = mockProjectHealth("core", "Core");
    const blob = JSON.stringify(model);
    expect(blob).not.toMatch(/\/Users\//);
    expect(blob).not.toMatch(/mustafa-p/);
  });

  it("maps thread rounds and a late ETA", () => {
    const threads = normalizeThreads({
      threads: [
        {
          thread_id: "order_1",
          kind: "order",
          from_agent: "agy-master",
          to_agent: "ap-ux",
          subject: "Build the dashboard",
          status: "open",
          rounds: 2,
          max_rounds: 20,
          eta_at: "2000-01-01T00:00:00Z",
          updated_at: "2026-12-07T09:00:00Z",
        },
      ],
    });
    expect(threads[0]?.round).toBe(2);
    expect(threads[0]?.max_rounds).toBe(20);
    expect(threads[0]?.eta_late).toBe(true);
  });

  it("refuses a project mismatch", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        status: 200,
        statusText: "OK",
        text: async () => JSON.stringify({ project: "other", items: [] }),
      })),
    );
    await expect(requestJson("/v1/projects/core/gates", { projectId: "core" })).rejects.toMatchObject({
      code: "project_mismatch",
    });
    vi.unstubAllGlobals();
  });
});

describe("dashboard pages", () => {
  it("puts the project name in the header", () => {
    const container = mount(
      <LocationProvider>
        <AppShell
          page="Gate centre"
          section="gates"
          projectId="core"
          projectName="Core"
          namePending={false}
          projects={[{ id: "core", name: "Core" }]}
        >
          <p>Body</p>
        </AppShell>
      </LocationProvider>,
    );
    expect(container.querySelector(".shell-project-name")?.textContent).toBe("Core");
    expect(container.querySelector(".shell-project-id")?.textContent).toBe("core");
    expect(container.querySelectorAll("[style]").length).toBe(0);
    expect(document.title).toBe("Gate centre · Core · agentplane");
  });

  it("covers loading, empty, and error for each page", () => {
    const home = mount(
      <HomeView phase="loading" model={null} error={null} onRetry={noop} />,
    );
    expect(home.textContent).toContain("Loading projects…");
    home.innerHTML = "";
    render(<HomeView phase="error" model={null} error="500" onRetry={noop} />, home);
    expect(home.textContent).toContain("Could not load what waits for you.");
    const emptyHome: HomeModel = {
      attention: [],
      in_progress: [],
      projects: [],
      coordination: { agents_active: 0, tickets_open: 0, threads_open: 0 },
      daemon: { state: "ok", version: "0.1.0", port: null, schema_version: null, doctor: [] },
      as_of: "",
    };
    render(<HomeView phase="ready" model={emptyHome} error={null} onRetry={noop} />, home);
    expect(home.textContent).toContain("No projects yet");

    const gates = mount(
      <GatesView
        projectId="core"
        projectName="Core"
        phase="loading"
        items={null}
        error={null}
        asOf={null}
        onRetry={noop}
        expandedId={null}
        onToggle={noop}
        pullsPhase="loading"
        pulls={null}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={asyncNoop}
      />,
    );
    expect(gates.textContent).toContain("Core · Gate centre");
    expect(gates.textContent).toContain("Loading gates…");
    render(
      <GatesView
        projectId="core"
        projectName="Core"
        phase="ready"
        items={[]}
        error={null}
        asOf={null}
        onRetry={noop}
        expandedId={null}
        onToggle={noop}
        pullsPhase="ready"
        pulls={null}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={asyncNoop}
      />,
      gates,
    );
    expect(gates.textContent).toContain("No gates waiting");
    render(
      <GatesView
        projectId="core"
        projectName="Core"
        phase="error"
        items={null}
        error="503"
        asOf={null}
        onRetry={noop}
        expandedId={null}
        onToggle={noop}
        pullsPhase="error"
        pulls={null}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={asyncNoop}
      />,
      gates,
    );
    expect(gates.textContent).toContain("Could not load gates.");

    const board = mount(
      <BoardView projectId="core" projectName="Core" phase="loading" cards={null} error={null} asOf={null} onRetry={noop} />,
    );
    expect(board.textContent).toContain("Loading tasks…");
    render(
      <BoardView projectId="core" projectName="Core" phase="ready" cards={[]} error={null} asOf={null} onRetry={noop} />,
      board,
    );
    expect(board.textContent).toContain("No tasks yet");
    render(
      <BoardView projectId="core" projectName="Core" phase="error" cards={null} error="503" asOf={null} onRetry={noop} />,
      board,
    );
    expect(board.textContent).toContain("Could not load tasks.");

    const talk = mount(
      <TalkView
        projectId="core"
        projectName="Core"
        phase="loading"
        threads={null}
        error={null}
        asOf={null}
        onRetry={noop}
        filter="open"
        onFilter={noop}
        agents={[]}
        agentsError={null}
        onSend={asyncNoop}
      />,
    );
    expect(talk.textContent).toContain("Loading threads…");
    render(
      <TalkView
        projectId="core"
        projectName="Core"
        phase="ready"
        threads={[]}
        error={null}
        asOf={null}
        onRetry={noop}
        filter="open"
        onFilter={noop}
        agents={[]}
        agentsError={null}
        onSend={asyncNoop}
      />,
      talk,
    );
    expect(talk.textContent).toContain("No threads yet");
    render(
      <TalkView
        projectId="core"
        projectName="Core"
        phase="error"
        threads={null}
        error="503"
        asOf={null}
        onRetry={noop}
        filter="open"
        onFilter={noop}
        agents={[]}
        agentsError={null}
        onSend={asyncNoop}
      />,
      talk,
    );
    expect(talk.textContent).toContain("Could not load threads.");

    const tickets = mount(
      <TicketsView
        projectId="core"
        projectName="Core"
        phase="loading"
        tickets={null}
        error={null}
        asOf={null}
        onRetry={noop}
        concernsPhase="loading"
        concerns={null}
        concernsError={null}
        onRetryConcerns={noop}
      />,
    );
    expect(tickets.textContent).toContain("Loading tickets…");
    render(
      <TicketsView
        projectId="core"
        projectName="Core"
        phase="ready"
        tickets={[]}
        error={null}
        asOf={null}
        onRetry={noop}
        concernsPhase="ready"
        concerns={[]}
        concernsError={null}
        onRetryConcerns={noop}
      />,
      tickets,
    );
    expect(tickets.textContent).toContain("No tickets");
    render(
      <TicketsView
        projectId="core"
        projectName="Core"
        phase="error"
        tickets={null}
        error="503"
        asOf={null}
        onRetry={noop}
        concernsPhase="error"
        concerns={null}
        concernsError="503"
        onRetryConcerns={noop}
      />,
      tickets,
    );
    expect(tickets.textContent).toContain("Could not load tickets.");

    const listeners = mount(
      <ListenersView
        projectName="Core"
        phase="loading"
        model={null}
        error={null}
        asOf={null}
        onRetry={noop}
        actionsDisabledReason={null}
        onNudge={asyncNoop}
        onAlert={asyncNoop}
        onEscalate={asyncNoop}
        onQuarantine={asyncNoop}
        onRelease={asyncNoop}
      />,
    );
    expect(listeners.textContent).toContain("Loading controller state…");
    render(
      <ListenersView
        projectName="Core"
        phase="ready"
        model={{
          as_of: "",
          seq: 1,
          project_id: "core",
          project_name: "Core",
          rows: [],
          summary: { violations: 0, quarantined: 0, last_reconcile_at: null, stale: false },
        }}
        error={null}
        asOf={null}
        onRetry={noop}
        actionsDisabledReason={null}
        onNudge={asyncNoop}
        onAlert={asyncNoop}
        onEscalate={asyncNoop}
        onQuarantine={asyncNoop}
        onRelease={asyncNoop}
      />,
      listeners,
    );
    expect(listeners.textContent).toContain("No agents are registered");
    render(
      <ListenersView
        projectName="Core"
        phase="error"
        model={null}
        error="503"
        asOf={null}
        onRetry={noop}
        actionsDisabledReason="Daemon not reachable"
        onNudge={asyncNoop}
        onAlert={asyncNoop}
        onEscalate={asyncNoop}
        onQuarantine={asyncNoop}
        onRelease={asyncNoop}
      />,
      listeners,
    );
    expect(listeners.textContent).toContain("Controller state unavailable");
    expect(listeners.querySelectorAll("[style]").length).toBe(0);

    const health = mount(
      <HealthView
        projectName="Core"
        phase="loading"
        model={null}
        error={null}
        asOf={null}
        onRetry={noop}
      />,
    );
    expect(health.textContent).toContain("Loading health…");
    render(
      <HealthView
        projectName="Core"
        phase="ready"
        model={mockProjectHealthEmpty("core", "Core")}
        error={null}
        asOf={null}
        onRetry={noop}
      />,
      health,
    );
    expect(health.textContent).toContain("No agents are registered");
    render(
      <HealthView
        projectName="Core"
        phase="error"
        model={null}
        error="503"
        asOf={null}
        onRetry={noop}
      />,
      health,
    );
    expect(health.textContent).toContain("Could not load project health.");
    expect(health.querySelectorAll("[style]").length).toBe(0);
  });

  it("renders the Health controller table, findings, and open alerts from the E1 mock", () => {
    const model = mockProjectHealth("core", "Core");
    const health = mount(
      <HealthView
        projectName="Core"
        phase="ready"
        model={model}
        error={null}
        asOf="12 Dec, 06:00"
        onRetry={noop}
      />,
    );
    expect(health.textContent).toContain("Core · Health");
    expect(health.textContent).toContain("ap-qa");
    expect(health.textContent).toContain("deaf");
    expect(health.textContent).toContain("overdue_eta");
    expect(health.textContent).toContain("wrong_worktree");
    expect(health.textContent).toContain("Open alerts");
    expect(health.textContent).not.toContain("Knowledge health");
    expect(health.querySelectorAll("[style]").length).toBe(0);
  });

  it("normalizes knowledge entries and candidates from nested or bare envelopes", () => {
    const wrapped = normalizeKnowledge({
      project_id: "core",
      project_name: "Core",
      as_of: "2026-12-12T07:00:00.000Z",
      knowledge: {
        entries: [
          {
            id: "ux.tokens.contrast",
            kind: "invariant",
            scopes: ["ui"],
            title: "Token text pairs meet WCAG AA",
            summary: "Stay AA.",
            evidence: [{ path: "docs/ux/design-system.md", start_line: 40, end_line: 55 }],
            author: "ap-ux",
            status: "active",
          },
        ],
        candidates: [{ kind: "gotcha", scopes: ["ui"], title: "No route yet", summary: "Mock until /knowledge.", evidence: [] }],
      },
    });
    expect(wrapped.entries).toHaveLength(1);
    expect(wrapped.entries[0]?.status).toBe("active");
    expect(wrapped.candidates[0]?.title).toBe("No route yet");

    const bare = normalizeKnowledge({
      entries: [{ title: "Only title", kind: "weird", status: "unknown", scopes: [] }],
      candidates: [],
    });
    expect(bare.entries[0]?.kind).toBe("gotcha");
    expect(bare.entries[0]?.status).toBe("proposed");
    expect(bare.entries[0]?.id).toBe("Only title");
  });

  it("renders the Search stub with project name and no inline styles", () => {
    const search = mount(<SearchView projectName="Core" />);
    expect(search.textContent).toContain("Core · Search");
    expect(search.textContent).toContain("Search is not wired yet.");
    expect(search.querySelectorAll("[style]").length).toBe(0);
  });

  it("groups knowledge by first scope then status and renders empty/loading/error", () => {
    expect(evidenceLabel("a.md", 1, 3)).toBe("a.md:1-3");
    expect(evidenceLabel("a.md", null, null)).toBe("a.md");

    const model = mockKnowledge("core", "Core");
    const groups = groupEntriesByModule(model.entries);
    expect(groups.map((group) => group.module)).toEqual(["ui", "api", "knowledge"]);
    expect(groups[0]?.statuses.map((status) => status.status)).toEqual([
      "proposed",
      "active",
      "superseded",
    ]);
    expect(groupEntriesByModule([{ ...model.entries[0]!, scopes: [] }])[0]?.module).toBe(UNSCOPED_MODULE);

    const knowledge = mount(
      <KnowledgeView
        projectName="Core"
        phase="loading"
        model={null}
        error={null}
        asOf={null}
        onRetry={noop}
      />,
    );
    expect(knowledge.textContent).toContain("Loading knowledge…");
    render(
      <KnowledgeView
        projectName="Core"
        phase="ready"
        model={mockKnowledgeEmpty("core", "Core")}
        error={null}
        asOf={null}
        onRetry={noop}
      />,
      knowledge,
    );
    expect(knowledge.textContent).toContain("No knowledge entries yet.");
    expect(knowledge.textContent).toContain("No candidates in the queue.");
    render(
      <KnowledgeView
        projectName="Core"
        phase="error"
        model={null}
        error="503"
        asOf={null}
        onRetry={noop}
      />,
      knowledge,
    );
    expect(knowledge.textContent).toContain("Could not load knowledge.");
    expect(knowledge.querySelectorAll("[style]").length).toBe(0);

    const ready = mount(
      <KnowledgeView
        projectName="Core"
        phase="ready"
        model={model}
        error={null}
        asOf="12 Dec, 07:00"
        onRetry={noop}
      />,
    );
    expect(ready.textContent).toContain("Core · Knowledge");
    expect(ready.textContent).toContain("Module ui");
    expect(ready.textContent).toContain("ux.tokens.contrast");
    expect(ready.textContent).toContain("Candidates");
    expect(ready.textContent).toContain("Knowledge page has no HTTP route yet");
    expect(ready.querySelectorAll("[style]").length).toBe(0);
  });

  it("keeps live module and short_id; overlays only stale/links", () => {
    const live = [
      {
        ticket_id: "ticket_ui_health",
        severity: "major",
        title: "Live title",
        owner: "ap-ux",
        state: "fixing" as const,
        qa_agent: "ap-qa",
        updated_at: "2026-12-12T04:00:00.000Z",
        module: "live-module",
        short_id: "T-99",
        eta_at: null,
        stale: false,
        task_id: null,
        pr_numbers: [] as number[],
        knowledge_ids: [] as string[],
      },
      {
        ticket_id: "unknown_ticket",
        severity: "minor",
        title: "No fixture",
        owner: "ap-ux",
        state: "reported" as const,
        qa_agent: "ap-qa",
        updated_at: "2026-12-12T04:00:00.000Z",
        module: null,
        short_id: null,
        eta_at: null,
        stale: false,
        task_id: null,
        pr_numbers: [] as number[],
        knowledge_ids: [] as string[],
      },
    ];
    const enriched = enrichTicketsWithMockFields(live);
    expect(enriched[0]?.module).toBe("live-module");
    expect(enriched[0]?.short_id).toBe("T-99");
    expect(enriched[0]?.pr_numbers).toEqual([42]);
    expect(enriched[1]?.module).toBeNull();
    expect(enriched[1]?.short_id).toBeNull();
  });

  it("groups tickets by module and applies mine and stale filters", () => {
    const tickets = mockTickets();
    const groups = groupTicketsByModule(tickets);
    expect(groups.map((group) => group.module)).toEqual(["ui", "api", "unassigned"]);
    expect(filterTickets(tickets, { group: "all", mine: true, stale: false, viewerId: "human" }).map((t) => t.short_id)).toEqual([
      "T-8",
    ]);
    expect(filterTickets(tickets, { group: "all", mine: false, stale: true, viewerId: "human" }).map((t) => t.short_id)).toEqual([
      "T-8",
      "T-3",
    ]);

    const view = mount(
      <TicketsView
        projectId="core"
        projectName="Core"
        phase="ready"
        tickets={tickets}
        error={null}
        asOf={null}
        onRetry={noop}
        concernsPhase="ready"
        concerns={[]}
        concernsError={null}
        onRetryConcerns={noop}
        viewerId="human"
      />,
    );
    expect(view.textContent).toContain("Module ui");
    expect(view.textContent).toContain("T-12");
    expect(view.textContent).toContain("Mine");
    expect(view.textContent).toContain("Stale");
    const mine = [...view.querySelectorAll("button.chip")].find((el) => el.textContent === "Mine");
    expect(mine?.getAttribute("aria-pressed")).toBe("false");
    const stale = [...view.querySelectorAll("button.chip")].find((el) => el.textContent === "Stale");
    expect(stale?.getAttribute("aria-pressed")).toBe("false");
    expect(view.querySelectorAll("[style]").length).toBe(0);

    const mineOnly = mount(
      <TicketsView
        projectId="core"
        projectName="Core"
        phase="ready"
        tickets={filterTickets(tickets, { group: "all", mine: true, stale: false, viewerId: "human" })}
        error={null}
        asOf={null}
        onRetry={noop}
        concernsPhase="ready"
        concerns={[]}
        concernsError={null}
        onRetryConcerns={noop}
        viewerId="human"
      />,
    );
    expect(mineOnly.textContent).toContain("T-8");
    expect(mineOnly.textContent).not.toContain("T-12");
  });

  it("shows ETA, rounds, the M13 table, and listener health", () => {
    const talk = mount(
      <TalkView
        projectId="core"
        projectName="Core"
        phase="ready"
        threads={[
          {
            thread_id: "ask_1",
            kind: "ask",
            from_agent: "ap-architect",
            to_agent: "ap-ux",
            subject: "Token handoff",
            status: "open",
            eta_at: "2026-12-07T12:40:00Z",
            eta_late: true,
            round: 2,
            max_rounds: 20,
            updated_at: "2026-12-07T09:00:00Z",
          },
        ]}
        error={null}
        asOf={null}
        onRetry={noop}
        filter="open"
        onFilter={noop}
        agents={[{ agent_id: "ap-architect", role: "lead", declared_status: "busy", observed_state: "active", listener_state: "up" }]}
        agentsError={null}
        onSend={asyncNoop}
      />,
    );
    expect(talk.textContent).toContain("ETA passed");
    expect(talk.textContent).toContain("Round 2 of 20");
    expect(talk.textContent).toContain("ask");

    const records: PullRequestRecords = {
      gate2_ready: false,
      gate2_blockers: ["#23 is a draft"],
      prs: [
        {
          number: 22,
          title: "PR-1b move storage",
          state: "ready",
          head_sha: "c02e9f3aaa",
          ci: { status: "pass", checks: ["lint"] },
          reviews: [{ reviewer: "ap-architect", verdict: "changes_requested", head_sha: "c02e9f3aaa", at: "2026-12-07T14:02:00Z" }],
          qa: { verdict: "PASS", head_sha: "4bd7a10", at: "2026-12-07T12:00:00Z" },
          stale: true,
        },
        {
          number: 23,
          title: "PR-2 talk service",
          state: "draft",
          head_sha: "77aa1d0",
          ci: { status: "pending", checks: [] },
          reviews: [],
          qa: null,
          stale: false,
        },
      ],
    };
    const prs = mount(
      <PrTable phase="ready" records={records} error={null} asOf={null} onRetry={noop} />,
    );
    expect(prs.textContent).toContain("stale (PASS on 4bd7a10, head now c02e9f3)");
    expect(prs.textContent).toContain("draft");
    expect(prs.textContent).toContain("#23 is a draft");
    expect(prs.textContent).toContain("c02e9f3");

    const listeners = mount(
      <ListenersView
        projectName="Core"
        phase="ready"
        model={{
          as_of: "2026-12-07T09:00:00Z",
          seq: 3,
          project_id: "core",
          project_name: "Core",
          summary: { violations: 1, quarantined: 0, last_reconcile_at: "2026-12-07T09:00:00Z", stale: false },
          rows: [
            row({ agent_id: "ap-qa", declared_status: "busy", observed_state: "offline", listener: { state: "down", since: "2026-12-07T08:54:00Z" }, violations: [{ rule: "deaf", text: "1 item waiting", threshold: "2 min", threshold_source: "settings" }] }),
            row({ agent_id: "ap-ux", declared_status: "busy", observed_state: "active", listener: { state: "up", since: null }, heavy_job: true }),
          ],
        }}
        error={null}
        asOf={null}
        onRetry={noop}
        actionsDisabledReason={null}
        onNudge={asyncNoop}
        onAlert={asyncNoop}
        onEscalate={asyncNoop}
        onQuarantine={asyncNoop}
        onRelease={asyncNoop}
      />,
    );
    expect(listeners.textContent).toContain("busy");
    expect(listeners.textContent).toContain("offline");
    expect(listeners.textContent).toContain("active");
    expect(listeners.textContent).toContain("down");
    expect(listeners.textContent).toContain("up");
    expect(listeners.textContent).toContain("deaf");
    expect(listeners.textContent).toContain("heavy");
  });

  it("keeps a blocked task in its previous column and hides cancelled tasks", () => {
    const container = mount(
      <BoardView
        projectId="core"
        projectName="Core"
        phase="ready"
        cards={[
          card({ task_id: "task_blocked", state: "blocked", prev_state: "in_progress", blocked_reason: "waiting on CI" }),
          card({ task_id: "task_cancelled", state: "cancelled" }),
        ]}
        error={null}
        asOf={null}
        onRetry={noop}
      />,
    );
    expect(container.textContent).toContain("Blocked: waiting on CI");
    expect(container.textContent).toContain("task_blocked");
    expect(container.textContent).not.toContain("task_cancelled");
    const dev = container.querySelector("#col-dev")?.parentElement;
    expect(dev?.textContent).toContain("task_blocked");
  });

  it("shows task loading and error states", () => {
    const container = mount(
      <TaskView
        projectId="core"
        projectName="Core"
        phase="loading"
        detail={null}
        error={null}
        asOf={null}
        onRetry={noop}
        pullsPhase="loading"
        pulls={null}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={asyncNoop}
        onLink={asyncNoop}
      />,
    );
    expect(container.textContent).toContain("Loading task…");
    render(
      <TaskView
        projectId="core"
        projectName="Core"
        phase="error"
        detail={null}
        error="503"
        asOf={null}
        onRetry={noop}
        pullsPhase="error"
        pulls={null}
        pullsError="503"
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={asyncNoop}
        onLink={asyncNoop}
      />,
      container,
    );
    expect(container.textContent).toContain("Could not load this task.");
    // One error for an unknown task: the pull request box shows only for a loaded task.
    expect(container.textContent).not.toContain("Could not load review records");
    expect(container.querySelector("#pr-heading")).toBeNull();
    expect(container.querySelectorAll("[style]").length).toBe(0);
  });
});

describe("ApiClientError", () => {
  it("is an error", () => {
    const error = new ApiClientError("no", "not_found", 404, false);
    expect(error).toBeInstanceOf(Error);
    expect(error.code).toBe("not_found");
  });
});

// The body the API sends from GET /v1/projects (src/agentplane/api/routes.py).
const apiBody = {
  projects: [
    {
      id: "demo",
      name: "Demo",
      repo_path: "/work/demo",
      state_dir: "/work/demo/.agentplane",
      db_path: "/work/demo/.agentplane/plane.db",
      open_tasks: 2,
      pending_gates: 1,
      agents_active: 1,
      agents_total: 2,
      listeners_up: 1,
      listeners_total: 2,
      last_activity_at: "2026-12-06T10:00:00Z",
    },
  ],
  project: null,
  attention: [
    {
      id: "gate_plan",
      project: "demo",
      kind: "gate",
      severity: "warn",
      title: "plan_approval waits for you: Plan the next thing",
      since: "2026-12-06T10:00:00Z",
      link: "/p/demo/gates",
    },
  ],
  in_progress: [
    {
      id: "task_build",
      project: "demo",
      title: "Build the thing",
      link: "/p/demo/tasks/task_build",
    },
  ],
  coordination: { agents_active: 1, tickets_open: 0, threads_open: 0 },
  as_of: "2026-12-06T10:00:00Z",
};

describe("Home with the API's overview", () => {
  it("shows the waiting gate and the task in progress, each with a link", () => {
    const model = normalizeHome(apiBody, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    const links = [...el.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(links).toContain("/p/demo/gates");
    expect(links).toContain("/p/demo/tasks/task_build");
    expect(el.textContent).toContain("Approved / in work (1)");
    expect(el.textContent).toContain("Build the thing");
  });

  it("shows the counts as numbers, not dashes, when the data exists", () => {
    const model = normalizeHome(apiBody, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    const cell = (label: string) =>
      el.querySelector(`td[data-label="${label}"]`)?.textContent ?? "";
    expect(cell("Open tasks")).toBe("2");
    expect(cell("Gates")).toBe("1");
    expect(cell("Agents")).toBe("1/2");
    expect(cell("Listeners")).toBe("1 up / 2");
  });

  it("uses plain words, not the developer texts the ticket names", () => {
    const model = normalizeHome(apiBody, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).not.toContain("No attention list was returned");
    expect(el.textContent).not.toContain("were not included");
    expect(el.textContent).toContain("Coordination");
    expect(el.textContent).toContain("Agents working 1");
  });

  it("says plainly when nothing is in progress", () => {
    const model = normalizeHome({ ...apiBody, in_progress: [] }, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).toContain("No task is approved or in work.");
  });
});

describe("Home with a project that could not be read", () => {
  it("says the project could not be read, not that it has no database", () => {
    const model = normalizeHome(
      {
        projects: [
          { id: "broken", name: "Broken", repo_path: "/x", state_dir: "/x/.agentplane", db_path: "/x/db", readable: false },
        ],
        attention: [],
        in_progress: [],
        coordination: { agents_active: 0, tickets_open: 0, threads_open: 0 },
        as_of: "2026-12-06T10:00:00Z",
      },
      null,
    );
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).toContain("could not be read");
    expect(model.projects[0]?.readable).toBe(false);
  });
});

describe("Home attention wording", () => {
  it("says the decisions could not be loaded when the list is missing", () => {
    const model = normalizeHome(
      { projects: [], attention: null, in_progress: [], coordination: null, as_of: "" },
      null,
    );
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).toContain("The waiting decisions could not be loaded.");
    expect(el.textContent).not.toContain("Nothing needs you right now.");
  });

  it("names a project that could not be read under Attention", () => {
    const model = normalizeHome(
      {
        projects: [
          { id: "broken", name: "Broken", repo_path: "/x", state_dir: "/x/.agentplane", db_path: "/x/db", readable: false },
        ],
        attention: [],
        in_progress: [],
        coordination: null,
        as_of: "",
      },
      null,
    );
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).toContain("Project Broken could not be read, its decisions are missing here.");
    expect(el.textContent).not.toContain("Nothing needs you right now.");
  });
});

describe("Join text", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("maps the route response and shows the prompt, the copy button and the pack", () => {
    const view = normalizeJoin({
      project_id: "demo",
      role: "qa",
      agent_id: "qa-1",
      module: null,
      prompt: "You are joining agentplane project demo as agent qa-1 (role qa).",
      context: { text: "module map: none", tokens: 12, omitted: [] },
    });
    const el = document.body.appendChild(document.createElement("div"));
    render(<JoinText view={view} />, el);

    expect(view.agent_id).toBe("qa-1");
    expect(el.textContent).toContain("You are joining agentplane project demo as agent qa-1");
    expect(el.textContent).toContain("Context pack (12 tokens)");
    expect(el.textContent).toContain("module map: none");
    // The text wraps: a long line must not push the page past the screen.
    expect(el.querySelectorAll("pre.join-text").length).toBe(2);
    const copy = [...el.querySelectorAll("button")].find((b) => b.textContent === "Copy prompt");
    expect(copy).toBeDefined();
  });
});

describe("Join page title", () => {
  it("is a known page, so it is not shown as Not found", () => {
    expect(PAGE_TITLES.join).toBe("Join");
  });
});

describe("Board Done column cap", () => {
  it("shows the 10 latest finished tasks with a Show all button", async () => {
    const cards: TaskCard[] = Array.from({ length: 12 }, (_, idx) => {
      const n = String(idx + 1).padStart(2, "0");
      return {
        task_id: `task_done_${n}`,
        goal_id: null,
        module: "general",
        title: `Finished task ${n}`,
        state: "done",
        prev_state: "final_gate",
        priority: 2,
        assignee: "worker-1",
        reviewer: "master-1",
        qa_agent: "qa-1",
        next_action: "",
        blocked_reason: null,
        updated_at: `2026-12-14T10:${n}:00Z`,
      };
    });
    const el = mount(
      <BoardView
        projectId="demo"
        projectName="Demo"
        phase="ready"
        cards={cards}
        error={null}
        asOf={null}
        onRetry={() => {}}
      />,
    );
    const doneCol = el.querySelector('section[aria-labelledby="col-done"]');
    expect(doneCol).not.toBeNull();
    expect(doneCol?.querySelectorAll("article.task-card").length).toBe(10);
    expect(doneCol?.textContent).toContain("Finished task 12");
    expect(doneCol?.textContent).not.toContain("Finished task 01");
    expect(doneCol?.textContent).not.toContain("No next action recorded.");
    const btn = [...(doneCol?.querySelectorAll("button") ?? [])].find((b) =>
      b.textContent?.includes("Show all (12)"),
    );
    expect(btn).toBeDefined();
    btn?.click();
    await Promise.resolve();
    expect(doneCol?.querySelectorAll("article.task-card").length).toBe(12);
    expect(doneCol?.textContent).toContain("Finished task 01");
  });
});

describe("connection header when the page cannot read", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.innerHTML = "";
    window.history.pushState({}, "", "/");
  });

  it("is not Connected when the daemon does not answer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))),
    );
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<App />, container);

    await vi.waitFor(() => expect(container.querySelector(".conn-pill")?.textContent).toContain("Offline"));
    expect(container.querySelector(".conn-pill")?.textContent).not.toContain("Connected");
  });

  it("is not Connected when the session has ended", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ error: { code: "unauthorized", message: "invalid or expired session" } }), {
            status: 401,
          }),
      ),
    );
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<App />, container);

    await vi.waitFor(() => expect(container.querySelector(".conn-pill")?.textContent).toContain("Offline"));
    expect(container.querySelector(".conn-pill")?.textContent).not.toContain("Connected");
  });
});
