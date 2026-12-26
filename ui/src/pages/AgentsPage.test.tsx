import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeController, normalizeJoin, normalizeProtected } from "../api/normalize";
import type { TaskCard } from "../api/types";
import { AddAgentView } from "../components/AddAgent";
import { ProtectedFilesView } from "../components/ProtectedFiles";
import { AgentsView } from "./AgentsPage";

function mount(node: preact.VNode): HTMLElement {
  const container = document.body.appendChild(document.createElement("div"));
  void act(() => {
    render(node, container);
  });
  return container;
}

function button(view: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...view.querySelectorAll("button")].find((item) => item.textContent?.trim() === label);
}

async function click(view: HTMLElement, label: string) {
  const found = button(view, label);
  expect(found, label).toBeDefined();
  await act(async () => {
    found!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function task(assignee: string, state: TaskCard["state"]): TaskCard {
  return {
    task_id: `task_${assignee}_${state}`,
    title: `Work of ${assignee}`,
    module: "",
    assignee,
    reviewer: "",
    qa_agent: "",
    state,
    next_action: "",
    updated_at: "2026-12-25T08:00:00Z",
    prev_state: null,
    blocked_reason: null,
  };
}

const MODEL = normalizeController({
  controller: {
    agents: [
      { agent_id: "busy", agent_status: "working", listener: "up" },
      { agent_id: "asked", agent_status: "waiting", listener: "up" },
      { agent_id: "lost", agent_status: "not reachable", listener: "down" },
      { agent_id: "left", agent_status: "gone", listener: "down" },
      { agent_id: "yours", agent_status: "gone", listener: "down" },
      { agent_id: "free", agent_status: "waiting", listener: "up", name_clash_at: "2026-12-25T07:00:00Z" },
      { agent_id: "ancient", agent_status: "gone", listener: "down", hidden: true },
    ],
  },
});
const TASKS = [
  task("asked", "in_review"),
  task("lost", "in_progress"),
  task("left", "planning"),
  task("yours", "final_gate"),
];

function page(overrides: Partial<Parameters<typeof AgentsView>[0]> = {}): HTMLElement {
  return mount(
    <AgentsView
      phase="ready"
      model={MODEL}
      tasks={TASKS}
      error={null}
      onRetry={() => {}}
      onAction={async () => {}}
      {...overrides}
    />,
  );
}

function group(view: HTMLElement, title: string): string {
  const found = [...view.querySelectorAll(".agents-card")].find((card) =>
    card.querySelector("h2, :scope > summary")?.textContent?.startsWith(title),
  );
  return [...(found?.querySelectorAll(".agents-name") ?? [])].map((name) => name.textContent).join(" ");
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("Agents page", () => {
  it("puts each agent in the group of its status, and folds those with nothing to look at", () => {
    const view = page();

    expect(group(view, "Working")).toBe("busy");
    expect(group(view, "Not reachable")).toBe("lost");
    expect(group(view, "Gone")).toBe("left");
    expect(group(view, "Waiting")).toBe("asked yours");
    expect(group(view, "No open work")).toBe("free");
    expect(group(view, "Old agents")).toBe("ancient");
    expect(view.textContent).toContain("1 agent is working now. 2 agents hold work and cannot be reached.");
    expect(view.textContent).toContain("result waits for you");
  });

  it("says when a busy agent was last active, and names the other states on a pill", () => {
    const rows = MODEL.rows.map((row) => ({ ...row, last_activity_at: new Date(Date.now() - 120_000).toISOString() }));
    const view = page({ model: { ...MODEL, rows } });

    expect(view.querySelector(".agents-seen")?.textContent).toBe("active 2 min ago");
    const pills = [...view.querySelectorAll(".agents-row summary .pill")].map((pill) => pill.textContent);
    expect(pills).toContain("Not reachable");
    expect(pills).toContain("Gone");
    expect(pills).not.toContain("working");
  });

  it("warns when two chats use one name", () => {
    expect(page().textContent).toContain("Two chats use the name free.");
  });

  it("says so while loading, when empty and when it cannot load", () => {
    expect(page({ phase: "loading", model: null }).textContent).toContain("Loading agents…");
    document.body.innerHTML = "";
    expect(page({ model: normalizeController({ controller: { agents: [] } }) }).textContent).toContain(
      "No agent has joined this project yet.",
    );
    document.body.innerHTML = "";
    expect(page({ phase: "error", model: null, error: "down" }).textContent).toContain("Could not load the agents. down");
  });

  it("keeps loading until the task list is in", () => {
    const view = page({ tasksPhase: "loading", tasks: null });
    expect(view.textContent).toContain("Loading agents…");
    expect(view.textContent).not.toContain("No work is stuck");
    expect(view.textContent).not.toContain("no open task");
  });

  it("shows the agents and a retry when the task list fails", () => {
    const view = page({ tasksPhase: "error", tasks: null, tasksError: "down", onRetryTasks: () => {} });
    expect(view.textContent).toContain("busy");
    expect(view.textContent).toContain("Could not load the tasks. down");
    expect(view.textContent).toContain("Retry");
    expect(view.textContent).not.toContain("No work is stuck");
    expect(view.textContent).not.toContain("no open task");
  });

  it("keeps the rows when a later read fails", () => {
    const view = page({ phase: "error", error: "down", tasks: TASKS });
    expect(view.textContent).toContain("Could not load the agents. down");
    expect(view.textContent).toContain("busy");
    expect(view.textContent).toContain("lost");
    expect(group(view, "Working")).toBe("busy");
    document.body.innerHTML = "";
    const again = page({ tasksPhase: "error", tasks: TASKS, tasksError: "down", onRetryTasks: () => {} });
    expect(again.textContent).toContain("Could not load the tasks. down");
    expect(again.textContent).toContain("busy");
    expect(again.textContent).toContain("no open task");
  });

  it("puts the alert count on the closed row and does not say nothing is waiting", () => {
    const rows = MODEL.rows.map((row) =>
      row.agent_id === "busy"
        ? {
            ...row,
            violations: [{ rule: "deaf", text: "deaf", threshold: "", threshold_source: "origin_default" as const }],
          }
        : row,
    );
    const view = page({ model: { ...MODEL, rows } });
    const busy = [...view.querySelectorAll(".agents-row")].find((row) => row.textContent?.includes("busy"));
    expect(busy?.querySelector("summary .pill")?.textContent).toBe("1 warning");
    expect(view.textContent).not.toContain("Nothing for you to do here.");
  });

  it("leaves the not-reachable pill and deaf warning off a Waiting row that only waits for you", () => {
    const model = normalizeController({
      controller: {
        agents: [
          { agent_id: "busy", agent_status: "working", listener: "up" },
          {
            agent_id: "dev-wait",
            agent_status: "not reachable",
            listener: "down",
            violations: [{ rule: "deaf", text: "deaf", threshold: "", threshold_source: "origin_default" }],
          },
        ],
      },
    });
    const view = page({
      model,
      tasks: [task("busy", "in_progress"), task("dev-wait", "plan_review")],
    });
    const wait = [...view.querySelectorAll(".agents-row")].find((row) => row.textContent?.includes("dev-wait"));
    expect(group(view, "Waiting")).toBe("dev-wait");
    expect(wait?.textContent).not.toContain("Not reachable");
    expect(wait?.textContent).not.toContain("1 warning");
    expect(wait?.textContent).not.toContain("deaf");
    expect(view.textContent).toContain("Nothing for you to do here.");
    expect(view.textContent).not.toContain("Open an agent with a warning.");
  });

  it("leaves old-agent warnings out of the hint count", () => {
    const model = normalizeController({
      controller: {
        agents: [
          { agent_id: "busy", agent_status: "working", listener: "up" },
          { agent_id: "ancient", agent_status: "gone", listener: "down", hidden: true },
        ],
      },
    });
    const rows = model.rows.map((row) =>
      row.agent_id === "ancient"
        ? {
            ...row,
            violations: [{ rule: "deaf", text: "deaf", threshold: "", threshold_source: "origin_default" as const }],
          }
        : row,
    );
    const view = page({ model: { ...model, rows }, tasks: [] });
    expect(view.textContent).toContain("1 warning");
    expect(view.textContent).toContain("Nothing for you to do here.");
    expect(view.textContent).not.toContain("Open an agent with a warning.");
  });

  it("shows the bring-back line only when the listener is not up", () => {
    const view = page();
    const busy = [...view.querySelectorAll(".agents-row")].find((row) => row.querySelector(".agents-name")?.textContent === "busy");
    const lost = [...view.querySelectorAll(".agents-row")].find((row) => row.querySelector(".agents-name")?.textContent === "lost");
    expect(busy?.textContent).not.toContain("To bring it back");
    expect(lost?.textContent).toContain("To bring it back");
  });

  it("keeps every action of the old pages", async () => {
    const onAction = vi.fn(async () => {});
    const view = page({ onAction });

    await click(view, "Nudge");
    await click(view, "Alert");
    expect(onAction.mock.calls.map((call) => (call as unknown[])[0])).toEqual(["nudge", "alert"]);
    for (const label of ["Escalate", "Quarantine", "Remove", "Remove all old agents (1)"]) {
      expect(button(view, label), label).toBeDefined();
    }
    await click(view, "Remove all old agents (1)");
    await click(view, "Remove all old agents");
    expect(onAction).toHaveBeenLastCalledWith("remove-old", "", "", undefined);
  });
});

describe("Agents page, parked tasks", () => {
  const rows = normalizeController({
    controller: {
      agents: [
        {
          agent_id: "dev-9",
          agent_status: "gone",
          listener: "down",
          violations: [{ rule: "deaf", text: "dev-9 does not hear its messages" }],
        },
        { agent_id: "here", agent_status: "waiting", listener: "up" },
      ],
    },
  });
  const tasks = [task("dev-9", "blocked"), task("here", "blocked")];

  it("says in one quiet line which task is parked, and does not call its holder stuck", () => {
    const view = page({ model: rows, tasks });

    expect(view.querySelector(".agents-parked")!.textContent).toBe(
      "1 task is parked: Work of dev-9, held by dev-9.",
    );
    expect(group(view, "No open work")).toBe("dev-9");
    expect(group(view, "Gone")).toBe("");
    expect(view.textContent).not.toContain("hold work and cannot be reached");
    expect(view.textContent).not.toContain("holds work and cannot be reached");
    expect(view.textContent).not.toContain("does not hear its messages");
    expect(view.textContent).not.toContain("1 warning");
    // An agent that can be reached is as before: its blocked task is work it holds.
    expect(group(view, "Waiting")).toBe("here");
  });

  it("counts the other work of an agent that also has a parked task", () => {
    const view = page({ model: rows, tasks: [...tasks, task("dev-9", "in_progress")] });

    expect(group(view, "Gone")).toBe("dev-9");
    expect(view.textContent).toContain("does not hear its messages");
    expect(view.querySelector(".agents-parked")!.textContent).toBe(
      "1 task is parked: Work of dev-9, held by dev-9.",
    );
  });

  it("says nothing about parking when nothing is parked", () => {
    expect(page().querySelector(".agents-parked")).toBeNull();
  });
});

describe("Add an agent", () => {
  it("gives one line with the free name, per role", () => {
    for (const [role, name] of [["worker", "worker-3"], ["qa", "tester-2"]] as const) {
      const view = mount(
        <AddAgentView
          role={role}
          phase="ready"
          view={normalizeJoin({ role, agent_id: name, prompt: "full text" })}
          error={null}
          onRole={() => {}}
          onRetry={() => {}}
        />,
      );
      expect(view.querySelector("code")?.textContent).toBe(`agentplane join --role ${role} --id ${name}`);
      document.body.innerHTML = "";
    }
  });
});

describe("Protected files", () => {
  const list = normalizeProtected({
    settings: { "protected.paths": "src/a.py,docs/**" },
    protected_built_in: ["a git ignore file"],
  });

  function show(onSave: (paths: string[]) => Promise<void>): HTMLElement {
    return mount(
      <ProtectedFilesView projectName="demo" phase="ready" list={list} error={null} onRetry={() => {}} onSave={onSave} />,
    );
  }

  async function add(view: HTMLElement, path: string) {
    const input = view.querySelector("input")!;
    await act(async () => {
      input.value = path;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await click(view, "Add");
  }

  it("adds and removes a path of the project's own list", async () => {
    const onSave = vi.fn(async () => {});
    const view = show(onSave);

    await add(view, " deploy.sh ");
    expect(onSave).toHaveBeenLastCalledWith(["src/a.py", "docs/**", "deploy.sh"]);
    await click(view, "Remove");
    expect(onSave).toHaveBeenLastCalledWith(["docs/**"]);
    expect(view.textContent).toContain("a git ignore file");
  });

  it("shows why a change was refused and keeps the list", async () => {
    const view = show(async () => {
      throw new Error("only the human can set protected.paths");
    });

    await add(view, "deploy.sh");

    expect(view.querySelector('[role="alert"]')?.textContent).toContain("only the human can set protected.paths");
    expect([...view.querySelectorAll("li code")].map((item) => item.textContent)).toEqual(["src/a.py", "docs/**"]);
  });
});
