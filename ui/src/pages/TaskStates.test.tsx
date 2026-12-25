import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import type { PullRequestRecords, TaskDetail } from "../api/types";
import { nextActor, TaskView } from "./TaskPage";

const NO_PULLS: PullRequestRecords = { prs: [], gate2_ready: false, gate2_blockers: [] };

function mount(detail: TaskDetail, pulls: PullRequestRecords = NO_PULLS): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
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
        pulls={pulls}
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

describe("TaskView finished tasks", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows no stepper or gate promise for a cancelled task", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "cancelled" } }));
    expect(view.querySelector(".stepper")).toBeNull();
    expect(view.textContent).not.toContain("You can approve the result after");
  });

  it("shows no gate promise for a done task", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "done" } }));
    expect(view.textContent).not.toContain("You can approve the result after");
  });

  it("prints a decision without underscores", () => {
    const view = mount(
      normalizeTaskDetail({
        task: { task_id: "task_1", state: "planning" },
        decisions: [{ gate: 1, decision: "changes_requested", decided_by: "human", at: "2026-12-07T09:00:00Z" }],
      }),
    );
    expect(view.textContent).toContain("You asked for changes to the plan");
  });
});

describe("TaskView Gate 2 approval", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  const waiting = () => normalizeTaskDetail({ task: { task_id: "task_1", state: "final_gate" } });
  const approve = (view: HTMLDivElement) =>
    [...view.querySelectorAll("button")].find((button) => button.textContent === "Approve the result")!;

  it("approves a task with no linked pull request and says none is linked", () => {
    const view = mount(waiting(), { prs: [], gate2_ready: true, gate2_blockers: [] });
    expect(approve(view).disabled).toBe(false);
    expect(view.textContent).toContain("No pull request is linked to this task.");
    expect(view.textContent).not.toContain("needs at least one");
  });

  it("refuses approval while a linked pull request is failing", () => {
    const view = mount(waiting(), {
      prs: [
        {
          number: 20,
          title: "Core",
          state: "ready",
          head_sha: "4bd7a10",
          ci: { status: "fail", checks: [] },
          reviews: [],
          qa: { verdict: "PASS", head_sha: "4bd7a10", at: "2026-12-07T12:00:00Z" },
          stale: false,
        },
      ],
      gate2_ready: false,
      gate2_blockers: ["#20 has failing CI"],
    });
    expect(approve(view).disabled).toBe(true);
    const box = view.querySelector(".task-held")!;
    expect(box.querySelector("h2")?.textContent).toBe("You cannot approve the result yet");
    expect(box.textContent).toContain("The automatic checks of pull request #20 failed.");
    expect(box.textContent).toContain("Who actsthe assignee has to fix this. You do nothing yet.");
    expect(view.textContent?.split("pull request #20 failed").length).toBe(2);
    expect(view.textContent).not.toContain("has failing CI");
    expect(view.textContent).not.toContain("You decide");
    expect(view.textContent).not.toContain("No pull request is linked to this task.");
  });
});

describe("TaskView plain words", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("keeps gate names and version codes out of what the human reads", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "final_gate" } }), {
      prs: [
        {
          number: 20,
          title: "Core",
          state: "ready",
          head_sha: "4bd7a10",
          ci: { status: "pass", checks: [] },
          reviews: [{ reviewer: "ap-qa", verdict: "approved", head_sha: "4bd7a10", at: "2026-12-07T12:00:00Z" }],
          qa: { verdict: "PASS", head_sha: "4bd7a10", at: "2026-12-07T12:00:00Z" },
          stale: false,
        },
      ],
      gate2_ready: true,
      gate2_blockers: [],
    });
    const details = [...view.querySelectorAll("details")].find((node) => node.querySelector("summary")?.textContent === "Details")!;
    expect(details.textContent).toContain("approval is checked against version 4bd7a10");
    details.remove();
    for (const word of ["Gate 1", "Gate 2", "no module", "4bd7a10", "head SHA"]) {
      expect(view.textContent).not.toContain(word);
    }
  });

  it("shows what a waiting plan removes", () => {
    const view = mount(
      normalizeTaskDetail({
        task: {
          task_id: "task_1",
          state: "plan_review",
          plans: [
            { plan_id: "1", version: 1, status: "approved", steps: ["build"], test_plan: ["run a"] },
            { plan_id: "2", version: 2, status: "pending_approval", steps: ["build"] },
          ],
        },
      }),
    );
    const box = view.querySelector(".task-changes")!;
    expect(box.querySelector("h2")?.textContent).toBe("What changed since you approved plan 1");
    expect(box.querySelector("li")?.textContent).toBe("Removed: check: run a");
    expect(box.textContent).not.toContain("stay allowed");
  });

  it("says approved files stay allowed instead of showing them as removed", () => {
    const view = mount(
      normalizeTaskDetail({
        task: {
          task_id: "task_1",
          state: "plan_review",
          plans: [
            { plan_id: "1", version: 1, status: "approved", files_to_touch: ["a.py"], steps: ["build"] },
            { plan_id: "2", version: 2, status: "pending_approval", steps: ["build"] },
          ],
        },
      }),
    );
    const text = view.querySelector(".task-changes")!.textContent ?? "";
    expect(text).toContain("The files you approved before stay allowed.");
    expect(text).toContain("No step or check was added or removed, and no file was added.");
    expect(text).not.toContain("Removed:");
    expect(text).not.toContain("are the same");
  });
});

describe("TaskView before Gate 1", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("names the assignee who must send a plan", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "planning", assignee: "worker-2" } }));
    expect(view.textContent).toContain("Waiting for worker-2 to send a plan.");
    expect(view.textContent).not.toContain("You can approve the result after");
    expect(view.querySelector("#pr-heading")).toBeNull();
  });

  it("names the master while the task waits for an assignment", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "intake" } }));
    expect(view.textContent).toContain("Waiting for the master to assign this task.");
  });

  it("shows the Gate 2 text and the pull request box once work has started", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "in_progress", assignee: "worker-2" } }));
    expect(view.textContent).toContain("You can approve the result after the review and the test pass.");
    expect(view.querySelector("#pr-heading")).not.toBeNull();
    expect(view.textContent).not.toContain("Waiting for worker-2 to send a plan.");
  });
});

describe("nextActor", () => {
  const task = (state: string, assignee = "") => normalizeTaskDetail({ task: { task_id: "t", state, assignee } }).task;

  it("gives the actor for each state before Gate 1 and nothing after", () => {
    expect(nextActor(task("intake"))).toBe("Waiting for the master to assign this task.");
    expect(nextActor(task("assigned", "worker-2"))).toBe("Waiting for worker-2 to send a plan.");
    expect(nextActor(task("planning", "worker-2"))).toBe("Waiting for worker-2 to send a plan.");
    expect(nextActor(task("planning"))).toBe("Waiting for an assignee to send a plan.");
    expect(nextActor(task("plan_review", "worker-2"))).toBeNull();
    expect(nextActor(task("in_progress", "worker-2"))).toBeNull();
    expect(nextActor(task("done", "worker-2"))).toBeNull();
  });
});

describe("TaskView cancelled task with linked pull requests", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("keeps the pull request box when there are records", () => {
    const pulls: PullRequestRecords = {
      prs: [
        {
          number: 9,
          title: "A linked pull request",
          state: "draft",
          head_sha: "abc1234",
          ci: { status: "pass", checks: [] },
          reviews: [],
          qa: null,
          stale: false,
        } as PullRequestRecords["prs"][number],
      ],
      gate2_ready: false,
      gate2_blockers: [],
    };
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "cancelled" } }), pulls);

    expect(view.querySelector("#pr-heading")).not.toBeNull();
    expect(view.textContent).toContain("A linked pull request");
  });
});

describe("TaskView unknown task", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows one error and no pull request box for a task that does not exist", () => {
    const container = document.body.appendChild(document.createElement("div"));
    const message = "unknown task: task_9";
    const noop = () => Promise.resolve();
    render(
      <LocationProvider>
        <TaskView
          projectId="core"
          projectName="Core"
          phase="error"
          detail={null}
          error={message}
          asOf={null}
          onRetry={() => {}}
          pullsPhase="error"
          pulls={null}
          pullsError={message}
          pullsAsOf={null}
          onRetryPulls={() => {}}
          onDecide={noop}
          onLink={noop}
        />
      </LocationProvider>,
      container,
    );
    const occurrences = container.textContent?.split(message).length ?? 1;
    expect(occurrences - 1).toBe(1);
    expect(container.querySelector("#pr-heading")).toBeNull();
  });
});

describe("TaskView names the actor in review and blocked", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the server's next action for a task in review", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "in_review", next_action: "ap-qa reviews the work" } }));
    expect(view.textContent).toContain("ap-qa reviews the work");
  });

  it("shows who unblocks a blocked task", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "blocked", next_action: "master unblocks the task" } }));
    expect(view.textContent).toContain("master unblocks the task");
  });
});


describe("TaskView Gate 1", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the task above the decision, then the plan and its files", () => {
    const view = mount(
      normalizeTaskDetail({
        task: { task_id: "task_1", state: "plan_review", description: "Make the thing" },
        plans: [{ plan_id: "plan_1", version: 1, summary: "Do it", files_to_touch: ["src/a.py"] }],
      }),
    );
    const text = view.textContent ?? "";
    const decide = text.indexOf("Approve plan 1");
    expect(text.indexOf("Make the thing")).toBeGreaterThan(-1);
    expect(text.indexOf("Make the thing")).toBeLessThan(decide);
    for (const shown of ["Do it", "src/a.py"]) expect(text.indexOf(shown)).toBeGreaterThan(decide);
    expect(text.split("Do it").length).toBe(2);
  });

  it("shows the For you text first and folds the agent's text", () => {
    const view = mount(
      normalizeTaskDetail({
        task: {
          task_id: "task_1",
          state: "plan_review",
          for_you: "You see one line.",
          description: "Edit the thing",
        },
      }),
    );
    const text = view.textContent ?? "";
    expect(text.indexOf("You see one line.")).toBeGreaterThan(-1);
    expect(text.indexOf("You see one line.")).toBeLessThan(text.indexOf("Edit the thing"));
    const folded = [...view.querySelectorAll("details")].find(
      (node) => node.querySelector("summary")?.textContent === "For the agent",
    );
    expect(folded?.open).toBe(false);
    expect(folded?.textContent).toContain("Edit the thing");
    expect(text.split("Edit the thing").length).toBe(2);
  });

  it("makes no QA promise when a pull request is what holds Gate 2", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "in_review" } }), {
      prs: [],
      gate2_ready: false,
      gate2_blockers: ["#4 is a draft"],
    });
    expect(view.textContent).not.toContain("You can approve the result after");
  });
});
