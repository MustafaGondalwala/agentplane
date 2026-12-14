import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { removeAgents } from "../api/client";
import { AgentUsageView } from "../components/AgentUsage";
import { normalizeController, normalizeHome, normalizeProjectHealth, normalizeUsage } from "../api/normalize";
import { HealthView } from "./HealthPage";
import { HomeView } from "./HomePage";
import { ListenersView } from "./ListenersPage";

const AGENTS = [{ agent_id: "here" }, { agent_id: "gone", hidden: true }];

function mount(node: preact.VNode): HTMLElement {
  const container = document.body.appendChild(document.createElement("div"));
  void act(() => {
    render(node, container);
  });
  return container;
}

function button(container: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...container.querySelectorAll("button")].find((item) => item.textContent?.trim() === label);
}

async function click(container: HTMLElement, label: string) {
  const found = button(container, label);
  expect(found, label).toBeDefined();
  await act(async () => {
    found?.click();
  });
}

function listeners(rows: object[], handlers: { onRemove?: () => Promise<void>; onRemoveOld?: () => Promise<void> }) {
  const nothing = async () => {};
  return mount(
    <ListenersView
      projectName="Core"
      phase="ready"
      model={normalizeController({ rows })}
      error={null}
      asOf={null}
      onRetry={() => {}}
      actionsDisabledReason={null}
      onNudge={nothing}
      onAlert={nothing}
      onEscalate={nothing}
      onQuarantine={nothing}
      onRelease={nothing}
      {...handlers}
    />,
  );
}

describe("old agents", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.unstubAllGlobals();
  });

  it("are hidden on Listeners until Show all, where one can be removed", async () => {
    const onRemove = vi.fn(async () => {});
    const view = listeners(AGENTS, { onRemove, onRemoveOld: async () => {} });
    expect(view.textContent).not.toContain("gone");

    await click(view, "Show all (1 hidden)");
    await click(view, "Remove gone");
    expect(view.querySelector('[role="dialog"]')?.textContent).toContain("stay readable");
    const confirm = view.querySelector<HTMLButtonElement>(".dialog-actions .btn--danger");
    await act(async () => {
      confirm?.click();
    });

    expect(onRemove).toHaveBeenCalledWith("gone");
    await vi.waitFor(() => expect(view.textContent).toContain("Removed gone."));
  });

  it("can all be removed in one step, and a failure stays in the dialog", async () => {
    const onRemoveOld = vi.fn(async () => {
      throw new Error("not allowed");
    });
    const view = listeners(AGENTS, { onRemove: async () => {}, onRemoveOld });

    await click(view, "Remove all old agents (1)");
    await click(view, "Remove 1 agent(s)");

    expect(onRemoveOld).toHaveBeenCalled();
    await vi.waitFor(() => expect(view.querySelector('[role="alert"]')?.textContent).toBe("not allowed"));
  });

  it("offer no control when none is hidden", () => {
    const view = listeners([{ agent_id: "here" }], {});
    expect(view.textContent).not.toContain("hidden");
  });

  it("are hidden on Health until Show all", async () => {
    const view = mount(
      <HealthView
        projectName="Core"
        phase="ready"
        model={normalizeProjectHealth({ agents: AGENTS })}
        error={null}
        asOf={null}
        onRetry={() => {}}
      />,
    );
    expect(view.textContent).not.toContain("gone");

    await click(view, "Show all (1 hidden)");
    expect(view.textContent).toContain("gone");
    await click(view, "Hide old agents (1)");
    expect(view.textContent).not.toContain("gone");
  });

  it("are left out of Token use on Health until Show all", async () => {
    const usage = normalizeUsage({
      usage: {
        not_measured: ["here", "gone"],
        not_measured_reasons: { here: "no chat is bound", gone: "no chat is bound" },
      },
    });
    const view = mount(
      <HealthView
        projectName="Core"
        phase="ready"
        model={normalizeProjectHealth({ agents: AGENTS })}
        error={null}
        asOf={null}
        onRetry={() => {}}
        tokenUse={(hide) => <AgentUsageView phase="ready" usage={usage} error={null} onRetry={() => {}} hide={hide} />}
      />,
    );
    const lines = () => [...view.querySelectorAll("li .mono")].map((item) => item.textContent);
    expect(lines()).toEqual(["here"]);

    await click(view, "Show all (1 hidden)");

    expect(lines()).toEqual(["here", "gone"]);
  });

  it("are left out of the Home counts until Show all", async () => {
    const project = {
      id: "core",
      agents_active: 1,
      agents_total: 2,
      listeners_up: 1,
      listeners_total: 2,
      agents_hidden: 3,
    };
    const view = mount(
      <HomeView phase="ready" model={normalizeHome({ projects: [project] }, null)} error={null} onRetry={() => {}} />,
    );
    const cell = (label: string) => view.querySelector(`td[data-label="${label}"]`)?.textContent;
    expect(cell("Agents")).toBe("1/2");

    await click(view, "Show all (3 hidden)");

    expect(cell("Agents")).toBe("1/5");
    expect(cell("Listeners")).toBe("1 up / 5");
  });

  it("are removed through the two actions", async () => {
    const fetched = vi.fn(async (_path: string) => new Response(JSON.stringify({ removal: { removed: ["gone"] } })));
    vi.stubGlobal("fetch", fetched);

    expect(await removeAgents("core", "gone")).toEqual(["gone"]);
    expect(await removeAgents("core")).toEqual(["gone"]);

    expect(fetched.mock.calls.map((call) => call[0])).toEqual([
      "/v1/projects/core/agents/gone/actions/remove",
      "/v1/projects/core/agents/actions/remove-old",
    ]);
  });
});
