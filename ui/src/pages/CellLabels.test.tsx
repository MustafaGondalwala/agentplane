import { render, type VNode } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HomeView } from "./HomePage";
import { TalkView } from "./TalkPage";

afterEach(() => {
  document.body.innerHTML = "";
});

function mount(node: VNode): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  render(<LocationProvider>{node}</LocationProvider>, container);
  return container;
}

/** Under 640px the header row is hidden, so each data cell must name its own column. */
function expectCellsLabelled(container: HTMLElement) {
  const headers = [...container.querySelectorAll("thead th")].map((th) => th.textContent);
  const rows = [...container.querySelectorAll("tbody tr")];
  expect(rows.length).toBeGreaterThan(0);
  for (const row of rows) {
    const cells = [...row.children];
    expect(cells).toHaveLength(headers.length);
    expect(cells.some((cell) => cell.tagName === "TD")).toBe(true);
    cells.forEach((cell, index) => {
      if (cell.tagName === "TD") expect(cell.getAttribute("data-label")).toBe(headers[index]);
    });
  }
}

const noop = () => {};

describe("table cell labels on phone width", () => {
  it("labels every Talk data cell with its column", () => {
    const container = mount(
      <TalkView
        projectId="core"
        projectName="Core"
        phase="ready"
        threads={[
          {
            thread_id: "ask_1",
            kind: "ask",
            from_agent: "human",
            to_agent: "ap-qa",
            subject: "Colour?",
            status: "open",
            eta_at: null,
            eta_late: false,
            round: 0,
            max_rounds: 20,
            updated_at: "",
          },
        ]}
        error={null}
        asOf={null}
        onRetry={noop}
        filter="open"
        onFilter={noop}
        agents={[]}
        agentsError={null}
        onSend={async () => {}}
      />,
    );
    expectCellsLabelled(container);
  });

  it("labels every Home data cell with its column", () => {
    const container = mount(
      <HomeView
        phase="ready"
        model={{
          as_of: "",
          attention: null,
          in_progress: [],
          coordination: null,
          daemon: null,
          projects: [
            {
              id: "core",
              name: "Core",
              repo_label: "core",
              open_tasks: null,
              pending_gates: null,
              agents_active: null,
              agents_total: null,
              listeners_up: null,
              listeners_total: null,
              last_activity_at: null,
            },
          ],
        }}
        error={null}
        onRetry={noop}
      />,
    );
    expectCellsLabelled(container);
  });
});
