import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import { TaskView } from "./TaskPage";

function mount(warnings: string[], outside: string[] = []): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
  const detail = normalizeTaskDetail({
    task: { task_id: "task_1", state: "plan_review" },
    plans: [{ plan_id: "plan_1", version: 1, validation: { warnings, scope_violations: outside } }],
  });
  render(
    <LocationProvider>
      <TaskView
        projectId="core"
        projectName="Core"
        phase="ready"
        detail={detail}
        error={null}
        asOf={null}
        onRetry={() => {}}
        pullsPhase="ready"
        pulls={{ prs: [], gate2_ready: false, gate2_blockers: [] }}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={() => {}}
        onDecide={noop}
        onLink={noop}
      />
    </LocationProvider>,
    container,
  );
  return container;
}

describe("TaskView plan warnings", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  const said = (view: HTMLDivElement) => [...view.querySelectorAll(".banner--warn > p")].map((line) => line.textContent);
  const folded = (view: HTMLDivElement) =>
    [...view.querySelectorAll(".banner--warn details")].map((fold) => ({
      name: fold.querySelector("summary")?.textContent,
      under: fold.querySelector("p")?.textContent,
      open: (fold as HTMLDetailsElement).open,
    }));

  it("names the other work by its title and folds the id and the paths", () => {
    const view = mount(["also in the open plan of task_2 (Add export (CSV)): src/a.py"]);
    expect(said(view)).toEqual(["The work “Add export (CSV)” also plans to change one of these files."]);
    expect(folded(view)).toEqual([{ name: "Details", under: "task_2: src/a.py", open: false }]);
  });

  it("counts the shared files", () => {
    const view = mount(["also in the open plan of task_2 (Add export): src/a.py, src/b.py"]);
    expect(said(view)).toEqual(["The work “Add export” also plans to change 2 of these files."]);
  });

  it("says in plain words that files are outside the task's part of the code", () => {
    const one = mount([], ["src/b.py"]);
    expect(said(one)).toEqual(["One file is outside the part of the code this task is for."]);
    expect(folded(one)[0]?.under).toBe("src/b.py");
    document.body.innerHTML = "";
    expect(said(mount([], ["src/b.py", "src/c.py"]))).toEqual([
      "2 files are outside the part of the code this task is for.",
    ]);
  });

  it("shows a warning written another way as it is", () => {
    const view = mount(["capped at 200 files"]);
    expect(said(view)).toEqual(["Warning: capped at 200 files"]);
    expect(folded(view)).toEqual([]);
  });

  it("does not repeat the scope warning", () => {
    const view = mount(["files outside allowed module scope: src/b.py"]);
    expect(view.textContent).not.toContain("Warning:");
  });
});
