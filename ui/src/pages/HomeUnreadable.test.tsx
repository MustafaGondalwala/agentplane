import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeHome } from "../api/normalize";
import { HomeView, onlyProject } from "./HomePage";

const STEP = "Run agentplane upgrade --project old in a terminal and type yes, then reload.";
// A project that could not be read, as the daemon sends it: no counts and no master known.
const old = { id: "old", name: "Old", readable: false, open_tasks: null, has_master: false, unreadable_step: STEP };
const fresh = { id: "new", name: "New", readable: true, open_tasks: 0, has_master: false, unreadable_step: "" };

function show(projects: Record<string, unknown>[], only: string | null = null): HTMLElement {
  const container = document.body.appendChild(document.createElement("div"));
  const model = onlyProject(normalizeHome({ projects, attention: [] }, null), only);
  render(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />, container);
  return container;
}

function expectNoSetup(view: HTMLElement) {
  expect(view.textContent).not.toContain("How to start");
  expect(view.textContent).not.toContain("Nothing has started");
  expect(view.querySelector(".page-sentence")!.textContent).toBe(
    "A project could not be read, so this list may be incomplete.",
  );
}

describe("Home with a project that cannot be read", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it.each([
    ["alone", [old], null],
    ["beside a new one", [fresh, old], null],
    ["on its own page", [fresh, old], "old"],
  ])("offers no first-time setup and names the step: %s", (_, projects, only) => {
    const view = show(projects, only);

    expectNoSetup(view);
    expect(view.textContent).toContain(`Project Old could not be read, its decisions are missing here. ${STEP}`);
  });

  it("still shows how to start for a truly new project", () => {
    const view = show([fresh]);

    expect(view.textContent).toContain("How to start");
    expect(view.querySelector(".page-sentence")!.textContent).toContain("Nothing has started yet");
  });

  it("gives a line when the daemon names no step", () => {
    const view = show([{ id: "old", name: "Old", readable: false }]);

    expectNoSetup(view);
    expect(view.textContent).toContain(
      "Project Old could not be read, its decisions are missing here. " +
        "Reload in a moment. If it stays, the daemon log says why.",
    );
  });
});
