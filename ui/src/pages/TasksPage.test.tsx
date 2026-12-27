import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskCards, normalizeTickets } from "../api/normalize";
import type { Concern, TaskCard, TicketSummary } from "../api/types";
import { TasksView, type Read, type TasksTab } from "./TasksPage";

const NOW = Date.parse("2026-12-25T12:00:00Z");

const CARDS = normalizeTaskCards({
  tasks: [
    {
      task_id: "task_1a2b3c4d5e",
      title: "Export rows",
      for_you: "You can open your rows.",
      state: "plan_review",
      assignee: "dev-1",
      role: "coding",
      size: { size: "big", reason: "6 files" },
      pr: { number: 4, state: "draft" },
      files: 2,
      updated_at: "2026-12-21T12:00:00Z",
    },
    { task_id: "task_9f8e7d6c5b", title: "Old task", state: "in_progress", assignee: "dev-2", updated_at: "2026-12-14T12:00:00Z" },
  ],
});

const TICKETS = normalizeTickets({
  tickets: [
    { ticket_id: "tkt_aaaaaaaaaa", short_id: "T-2", title: "Closed one", state: "closed", severity: "minor", updated_at: "2026-12-24T12:00:00Z" },
    { ticket_id: "tkt_bbbbbbbbbb", short_id: "T-3", title: "Open one", state: "reported", severity: "major", updated_at: "2026-12-25T11:00:00Z" },
  ],
});

function ready<T>(data: T): Read<T> {
  return { phase: "ready", data, error: null, asOf: null, retry: () => {} };
}

function mount(
  tab: TasksTab,
  tasks: Read<TaskCard[]> = ready(CARDS),
  tickets: Read<TicketSummary[]> = ready(TICKETS),
  concerns: Read<Concern[]> = ready([]),
  cutFinished = false,
) {
  const container = document.body.appendChild(document.createElement("div"));
  render(
    <TasksView
      projectId="core"
      tab={tab}
      tasks={tasks}
      tickets={tickets}
      concerns={concerns}
      cutFinished={cutFinished}
      now={NOW}
    />,
    container,
  );
  return container;
}

afterEach(() => {
  for (const child of [...document.body.children]) {
    render(null, child);
    child.remove();
  }
});

describe("Tasks page", () => {
  it("shows plain cards with no ids", () => {
    const text = mount("board").textContent ?? "";
    for (const shown of [
      "Export rows",
      "You can open your rows.",
      "Read the plan · waiting 4 days",
      "Code · from dev-1",
      "Big",
      "Pull request · draft",
      "2 files",
      "Old task",
      "Stuck · 11 days",
    ]) {
      expect(text).toContain(shown);
    }
    expect(text).not.toContain("task_");
  });

  it("switches to the list and filters it", () => {
    const view = mount("list");
    expect(view.querySelectorAll(".plain-row").length).toBe(2);
    const stuck = [...view.querySelectorAll("button")].find((b) => b.textContent === "Stuck (1)");
    void act(() => stuck?.click());
    expect(view.querySelectorAll(".plain-row").length).toBe(1);
    expect(view.textContent).toContain("Old task");
  });

  it("lists open problems first and folds the closed ones", () => {
    const text = mount("problems").textContent ?? "";
    expect(text).toContain("1 problem is open; it has no owner yet. It was filed today.");
    expect(text).toContain("T-3Major");
    expect(text.indexOf("Open one")).toBeLessThan(text.indexOf("Closed one"));
    expect(text).not.toContain("tkt_");
  });

  it("has an empty, loading and error state", () => {
    const loading: Read<never> = { phase: "loading", data: null, error: null, asOf: null, retry: () => {} };
    const failed: Read<never> = { phase: "error", data: null, error: "no", asOf: null, retry: () => {} };
    for (const tab of ["board", "list"] as const) {
      expect(mount(tab, ready([])).textContent).toContain("No tasks yet");
      expect(mount(tab, loading).textContent).toContain("Loading tasks");
      expect(mount(tab, failed).textContent).toContain("Could not load tasks.");
    }
    expect(mount("problems", ready(CARDS), ready([])).textContent).toContain("No problems are open.");
    const raised: Concern[] = [{ concern_id: "con_1", raised_by: "qa-9", status: "open", created_at: "" }];
    const withConcern = mount("problems", ready(CARDS), ready(TICKETS), ready(raised)).textContent ?? "";
    expect(withConcern).toContain("Concerns (1)");
    expect(withConcern).not.toContain("con_1");
    expect(mount("problems", ready(CARDS), ready(TICKETS), failed).textContent).toContain("Could not load concerns.");
    expect(mount("problems", ready(CARDS), loading).textContent).toContain("Loading problems");
    expect(mount("problems", ready(CARDS), failed).textContent).toContain("Could not load problems.");
  });

  it("says when old finished tasks are left out", () => {
    const cut = mount("board", ready(CARDS), ready(TICKETS), ready([]), true);
    expect(cut.querySelector(".page-sentence")?.textContent).toContain("decision waits for you");
    expect(cut.querySelector(".page-hint")?.textContent).toBe(
      "Old finished tasks are left out. Open tasks are all here.",
    );
    expect(mount("board").textContent).not.toContain("Old finished tasks are left out.");
  });
});


describe("the Problems tab", () => {
  const ticket = (id: number, more: Record<string, unknown>) => ({
    ticket_id: `tkt_${id}`,
    short_id: `T-${id}`,
    title: `Problem ${id}`,
    state: "reported",
    severity: "minor",
    updated_at: "2026-12-25T11:00:00Z",
    ...more,
  });
  const problems = (...rows: Array<Record<string, unknown>>) =>
    mount("problems", ready(CARDS), ready(normalizeTickets({ tickets: rows })));
  const first = (view: HTMLElement) => ({
    sentence: view.querySelector(".page-sentence")?.textContent,
    hint: view.querySelector(".page-hint")?.textContent,
    edge: view.querySelector(".page-intro")?.className,
  });

  it("says that none is open, with no line under it and no amber edge", () => {
    expect(first(problems(ticket(1, { state: "closed" })))).toEqual({
      sentence: "No problem is open.",
      hint: undefined,
      edge: "page-intro page-intro--calm",
    });
  });

  it("says that a single one has no owner and names no major one", () => {
    expect(first(problems(ticket(1, { created_at: "2026-12-22T12:00:00Z" })))).toEqual({
      sentence: "1 problem is open; it has no owner yet. It is 3 days old.",
      hint: "To fix one, tell the master in its chat.",
      edge: "page-intro page-intro--wait",
    });
  });

  it("counts the ones without an owner and names the major one that waited longest", () => {
    const view = problems(
      ticket(1, { severity: "major", title: "The list stops at 50 rows.", created_at: "2026-12-14T12:00:00Z" }),
      ticket(2, { severity: "major", owner: "dev-1", state: "fixing", created_at: "2026-12-24T12:00:00Z" }),
      ticket(3, { created_at: "2026-12-21T12:00:00Z" }),
    );
    expect(first(view).sentence).toBe("3 problems are open; 2 have no owner yet. The oldest is 11 days old.");
    expect(first(view).hint).toBe(
      "2 are major, among them: The list stops at 50 rows. To fix one, tell the master in its chat.",
    );
  });

  it("puts a blocker first, and says when each has an owner or none has", () => {
    const owned = problems(
      ticket(1, { severity: "major", owner: "dev-1" }),
      ticket(2, { severity: "blocker", owner: "dev-2", title: "Nothing loads" }),
    );
    expect(first(owned).sentence).toBe("2 problems are open; each has an owner. The oldest was filed today.");
    expect(first(owned).hint).toContain("One is a blocker: Nothing loads. ");
    expect(first(problems(ticket(1, {}), ticket(2, {}))).sentence).toContain("open; none has an owner yet.");
  });

  it("gives each row a severity pill and the age since filing at the right", () => {
    const view = problems(
      ticket(1, { severity: "major", created_at: "2026-12-21T12:00:00Z" }),
      ticket(2, { updated_at: "2026-12-23T12:00:00Z" }),
    );
    const rows = [...view.querySelectorAll(".plain-row")].map((row) => ({
      pill: row.querySelector(".pill")?.textContent,
      tone: row.querySelector(".pill")?.className,
      words: row.querySelector("div p:last-child")?.textContent,
      age: row.querySelector(":scope > .plain-row-age")?.textContent,
    }));
    // Newest filed first; with no filing date the last change counts.
    expect(rows).toEqual([
      { pill: "Minor", tone: "pill pill--neutral", words: "Reported, not looked at", age: "2 days" },
      { pill: "Major", tone: "pill pill--danger", words: "Reported, not looked at", age: "4 days" },
    ]);
  });

  it("shows one error with one Retry that reads the problems and the concerns again", () => {
    let again = 0;
    const retry = () => {
      again += 1;
    };
    const lost = <T,>(data: T): Read<T> => ({ phase: "error", data, error: "no answer", asOf: null, retry });
    const raised: Concern[] = [{ concern_id: "cnc_1", raised_by: "qa-9", status: "open", created_at: "" }];
    const view = mount("problems", ready(CARDS), lost(TICKETS), lost(raised));
    expect(view.querySelectorAll('[role="alert"]').length).toBe(1);
    // What was read before stays.
    expect(view.textContent).toContain("Open one");
    expect(view.textContent).toContain("Concerns (1)");
    void act(() => [...view.querySelectorAll("button")].find((b) => b.textContent === "Retry")?.click());
    expect(again).toBe(2);
  });
});
