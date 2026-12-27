import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizePulls, normalizeTaskDetail } from "../api/normalize";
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
    // Two folds carry versions: the pull request's and the page's own, last one.
    const folds = [...view.querySelectorAll("details")].filter((node) => node.querySelector("summary")?.textContent === "Details");
    expect(folds.at(-1)!.textContent).toContain("approval is checked against version 4bd7a10");
    folds.forEach((node) => node.remove());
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

describe("TaskView what was delivered", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  const at = "2026-12-25T10:00:00Z";
  const check = (more: object = {}) => ({ verdict: "pass", by: "lead", at, note: "Looks right", who: "lead", ...more });
  const handIn = { summary: "Built the page.\n\nCommit 79eab98.", by: "maker", at, changed_files: ["src/a.py"], test_summary: "12 passed", commit: "79eab98cafe" };
  const task = (state: string, more: object = {}) =>
    normalizeTaskDetail({
      task: { task_id: "task_1", state, assignee: "maker", delivered: { hand_in: handIn, review: check(), test: check({ who: "tess" }) }, ...more },
    });
  const card = (view: HTMLDivElement) => view.querySelector(".task-delivered");
  /** The card without its fold: what the human reads. */
  const read = (view: HTMLDivElement) => {
    const copy = card(view)!.cloneNode(true) as HTMLElement;
    copy.querySelector("details")?.remove();
    return copy.textContent ?? "";
  };

  it("shows the hand-in and who passed it above the decision, with the rest folded", () => {
    const view = mount(task("final_gate"));
    const text = view.textContent ?? "";
    expect(text).toContain("Your turn: approve the result.");
    expect(text).toContain("Read what was delivered, then decide.");
    expect(text.indexOf("What was delivered")).toBeLessThan(text.indexOf("Approve the result"));
    expect(read(view)).toContain("Built the page.");
    expect(read(view)).toContain("In the words of maker, handed in ");
    expect(read(view)).toContain("Reviewed: passed. By lead, ");
    expect(read(view)).toContain("Tested: passed. By lead, ");
    for (const hidden of ["79eab98", "src/a.py", "12 passed", "Looks right"]) {
      expect(read(view)).not.toContain(hidden);
      expect(card(view)!.querySelector("details")!.textContent).toContain(hidden);
    }
  });

  it("says when no summary was handed in", () => {
    const none = { hand_in: null, review: check(), test: check() };
    const view = mount(task("final_gate", { delivered: none }));
    expect(read(view)).toContain("No summary was handed in for this result. Ask for changes if you want one.");
  });

  it("never shows a plain pass for an older version, and says who has to act", () => {
    const delivered = {
      hand_in: handIn,
      review: { verdict: "", who: "" },
      test: check({ older: true, who: "tess" }),
    };
    const view = mount(task("final_gate", { delivered }));
    expect(read(view)).toContain("Reviewed: not yet. The master has to choose a reviewer.");
    expect(read(view)).toContain("Tested: an older version passed. tess has to test the new one.");
    expect(read(view)).not.toContain("Tested: passed");
  });

  it("says the tester sent the work back and shows the reason", () => {
    const delivered = { hand_in: handIn, review: check(), test: check({ verdict: "fail", note: "The button is gone.\n\nrev_1" }) };
    const view = mount(task("in_progress", { delivered }));
    expect(view.textContent).toContain("The tester sent it back. maker is fixing it.");
    expect(view.textContent).toContain("Nothing is needed from you.");
    expect(read(view)).toContain("Tested: failed. By lead, ");
    expect(read(view)).toContain("The button is gone.");
    expect(read(view)).not.toContain("rev_1");
  });

  it("stays on a finished task, which has no form to link a pull request", () => {
    const view = mount(task("done"));
    expect(card(view)).not.toBeNull();
    expect(view.querySelector("#pr-heading")).not.toBeNull();
    expect(view.textContent).not.toContain("Link pull request");
  });

  it("keeps the link form while work goes on, and no card before the hand-in", () => {
    const view = mount(task("in_progress", { delivered: { hand_in: null } }));
    expect(card(view)).toBeNull();
    expect(view.textContent).toContain("Link pull request");
  });

  it("asks nobody to act on a finished task", () => {
    const delivered = { hand_in: null, review: { verdict: "", who: "lead" }, test: check({ older: true, who: "tess" }) };
    const view = mount(task("done", { delivered }));
    expect([...card(view)!.querySelectorAll(":scope > p, :scope > div > p")].map((line) => line.textContent)).toEqual([
      "No summary was handed in for this result.",
      "Reviewed: not done.",
      "Tested: an older version passed.",
    ]);
  });

  it("says you asked for changes to the plan and marks that plan", () => {
    const view = mount(task("planning", { plans: [{ plan_id: "2", version: 2, status: "changes_requested" }] }));
    expect(view.textContent).toContain("You asked for changes. maker is writing a new plan.");
    expect(view.textContent).toContain("Plan 2, you asked for changes");
  });
});

describe("TaskView pull request card", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  const task = (state: string) => normalizeTaskDetail({ task: { task_id: "task_1", state } });
  const pulls = (extra: Record<string, unknown>, blockers: string[] = []) =>
    normalizePulls({
      prs: [{ number: 306, title: "Stop the copies", state: "draft", head_sha: "4bd7a10", ...extra }],
      gate2_blockers: blockers,
    });
  const card = (view: HTMLDivElement) => view.querySelector(".pr-block")!;

  it("gives the number, the state, the link and one sentence, with the rest folded", () => {
    const url = "https://github.com/acme/app/pull/306";
    const view = mount(task("in_progress"), pulls({ url, ci: { status: "pass", checks: ["lint"] } }));
    const link = card(view).querySelector("a")!;

    expect(card(view).querySelector("h2")?.textContent).toBe("Pull request #306");
    expect(card(view).querySelector(".pill")?.textContent).toBe("Draft");
    expect([link.getAttribute("href"), link.textContent?.trim()]).toEqual([url, "Open on GitHub"]);
    expect([...card(view).querySelectorAll(":scope > p")].map((p) => p.textContent)).toEqual([
      "The work is here. A pull request is the proposed change to your code.",
    ]);
    const fold = card(view).querySelector("details")!;
    expect(fold.open).toBe(false);
    expect(fold.textContent).toContain("Passed: lint");
    expect(view.textContent).not.toContain("Pull request review records");
    expect(view.textContent).not.toContain("current QA PASS");
  });

  it("links nowhere but GitHub", () => {
    const view = mount(task("in_progress"), pulls({ url: "javascript:alert(1)" }));
    expect(card(view).querySelector("a")).toBeNull();
    expect(card(view).textContent).not.toContain("Open on GitHub");
  });

  it("says when the automatic checks failed or have not finished", () => {
    const failed = mount(task("in_progress"), pulls({ ci: { status: "fail", checks: [] } }));
    expect(card(failed).textContent).toContain("Its automatic checks failed.");

    document.body.innerHTML = "";
    const waiting = mount(task("in_progress"), pulls({}, ["#306 has pending CI"]));
    expect(card(waiting).textContent).toContain("Its automatic checks have not finished.");

    // A project without checks has them pending for ever, and nothing waits for them.
    document.body.innerHTML = "";
    const without = mount(task("in_progress"), pulls({}));
    expect(card(without).textContent).not.toContain("Its automatic checks");
  });

  it("asks nothing of anybody on a finished task and says where the change went", () => {
    const view = mount(task("done"), pulls({ state: "merged" }, ["#306 has no QA verdict"]));

    expect(card(view).textContent).toContain("This change is in your code now.");
    expect(view.textContent).not.toContain("You cannot approve the result yet");
  });
});

describe("TaskView in plain words and coloured edges", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  const task = (fields: Record<string, unknown>, records?: Parameters<typeof mount>[1]) =>
    mount(normalizeTaskDetail({ task: { task_id: "task_1", ...fields } }), records);
  const edge = (view: HTMLDivElement) => view.querySelector(".page-intro")?.className;

  it.each(["intake", "assigned"])("says a task in %s with no owner is not started", (state) => {
    const view = task({ state, next_action: "master assigns an owner" });
    expect(view.querySelector(".pill")?.textContent).toBe("Not started");
    expect(view.querySelector(".cluster .muted")?.textContent).toBe("No owner yet");
    expect(view.querySelector(".page-hint")).toBeNull();
    for (const word of ["Intake", "unassigned", "master assigns an owner"]) {
      expect(view.textContent).not.toContain(word);
    }
  });

  it("does not call an assigned task with an owner not started", () => {
    const view = task({ state: "assigned", assignee: "worker-2", next_action: "worker-2 writes the plan" });
    expect(view.querySelector(".pill")?.textContent).toBe("Plan");
    expect(view.querySelector(".page-hint")?.textContent).toBe("worker-2 writes the plan");
  });

  it("colours the first box by whose turn it is", () => {
    expect(edge(task({ state: "done" }))).toBe("page-intro page-intro--done");
    expect(edge(task({ state: "blocked" }))).toBe("page-intro page-intro--wait");
    expect(edge(task({ state: "plan_review" }))).toBe("page-intro page-intro--decide");
    expect(edge(task({ state: "in_progress", assignee: "worker-2" }))).toBe("page-intro page-intro--calm");
    const held = { prs: [], gate2_ready: false, gate2_blockers: ["#20 has failing CI"] };
    expect(edge(task({ state: "final_gate" }, held))).toBe("page-intro page-intro--wait");
  });
});
