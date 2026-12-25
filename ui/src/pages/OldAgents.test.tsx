import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { removeAgents } from "../api/client";
import { AgentUsageView } from "../components/AgentUsage";
import { normalizeController, normalizeHome, normalizeUsage } from "../api/normalize";
import { AgentsView } from "./AgentsPage";
import { HomeView } from "./HomePage";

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

function agentsPage(rows: object[], onAction: (action: string, agentId: string) => Promise<void> = async () => {}) {
  return mount(
    <AgentsView
      phase="ready"
      model={normalizeController({ rows })}
      tasks={[]}
      error={null}
      onRetry={() => {}}
      onAction={onAction}
    />,
  );
}

describe("old agents", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.unstubAllGlobals();
  });

  it("are folded on Agents, where one can be removed", async () => {
    const onAction = vi.fn(async () => {});
    const view = agentsPage(AGENTS, onAction);
    const folded = [...view.querySelectorAll("details.agents-card")].find((card) =>
      card.querySelector("summary")?.textContent?.startsWith("Old agents"),
    ) as HTMLDetailsElement;
    expect(folded.open).toBe(false);
    expect(folded.textContent).toContain("gone");

    await click(view, "Remove");
    expect(view.querySelector('[role="dialog"]')?.textContent).toContain("stay readable");
    const confirm = view.querySelector<HTMLButtonElement>(".dialog-actions .btn--danger");
    await act(async () => {
      confirm?.click();
    });

    expect(onAction).toHaveBeenCalledWith("remove", "gone", "", undefined);
    await vi.waitFor(() => expect(view.textContent).toContain("Done: remove gone."));
  });

  it("can all be removed in one step, and a failure stays in the dialog", async () => {
    const view = agentsPage(AGENTS, async () => {
      throw new Error("not allowed");
    });

    await click(view, "Remove all old agents (1)");
    await click(view, "Remove all old agents");

    await vi.waitFor(() => expect(view.querySelector('[role="alert"]')?.textContent).toContain("not allowed"));
  });

  it("offer no control when none is hidden", () => {
    expect(agentsPage([{ agent_id: "here" }]).textContent).not.toContain("Old agents");
  });

  it("are left out of Token use when asked", () => {
    const usage = normalizeUsage({
      usage: {
        not_measured: ["here", "gone"],
        not_measured_reasons: { here: "no chat is bound", gone: "no chat is bound" },
      },
    });
    const view = mount(
      <AgentUsageView phase="ready" usage={usage} error={null} onRetry={() => {}} hide={new Set(["gone"])} />,
    );
    expect([...view.querySelectorAll("li .mono")].map((item) => item.textContent)).toEqual(["here"]);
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
