import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeHome } from "../api/normalize";
import { waitingItems } from "../components/HomeRows";
import { HomeView, onlyProject, type HomeLessonDone } from "./HomePage";

const NOW = Date.parse("2026-12-26T12:00:00Z");
const hoursAgo = (hours: number) => new Date(NOW - hours * 3_600_000).toISOString();

const projects = [{ id: "demo", name: "Demo", open_tasks: 3, has_master: true, agents_active: 3 }];

function model(body: Record<string, unknown>) {
  return normalizeHome({ projects, attention: [], ...body }, null);
}

function mount(node: preact.VNode, into?: HTMLElement): HTMLElement {
  const container = into ?? document.body.appendChild(document.createElement("div"));
  void act(() => {
    render(node, container);
  });
  return container;
}

function show(body: Record<string, unknown>, more: Partial<Parameters<typeof HomeView>[0]> = {}): HTMLElement {
  return mount(<HomeView phase="ready" model={model(body)} error={null} onRetry={() => {}} now={NOW} {...more} />);
}

const aside = (id: string, group: string, title: string, note: string, more: Record<string, unknown> = {}) => ({
  id,
  project: "demo",
  kind: "alert",
  severity: "warn",
  group,
  title,
  note,
  since: hoursAgo(5),
  link: `/p/demo/${id}`,
  ...more,
});

const ASIDE = [
  aside("d1", "stopped_chat", "dev-9 stopped listening with 2 waiting", "the master sees to it"),
  aside("d2", "stopped_chat", "dev-8 stopped listening with 1 waiting", "the master sees to it"),
  aside("b", "blocked_task", "Blocked task: Parked (on purpose)", "the master unblocks it"),
  aside("r", "not_ready", "Result: Not yet", "it cannot be approved yet", { from: "dev-2" }),
  aside("q1", "agent_question", "Question from dev-1 to dev-2 ran out of time: which?", "the master answers it"),
  aside("q2", "agent_question", "Question from dev-2 to dev-1 ran out of time: where?", "the master answers it"),
];

const gate = (id: string, hours: number) => ({
  id,
  project: "demo",
  kind: "gate",
  title: `Plan to approve: ${id}`,
  since: hoursAgo(hours),
  link: `/p/demo/tasks/${id}`,
});

const sentence = (view: HTMLElement) => view.querySelector(".page-sentence")!.textContent;

function fold(view: HTMLElement, start: string): HTMLDetailsElement | undefined {
  return [...view.querySelectorAll("details")].find((item) =>
    item.querySelector("summary")!.textContent!.startsWith(start),
  );
}

describe("Home shows what needs you", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("puts the rest in one closed line with a count of each kind", () => {
    const view = show({ attention: [gate("One", 48)], not_for_you: ASIDE });

    const line = fold(view, "Not for you")!;
    expect(line.open).toBe(false);
    expect(line.querySelector("summary")!.textContent).toBe(
      "Not for you: 2 stopped chats, 1 blocked task, 1 result not ready, 2 questions between agents",
    );
    const rows = [...line.querySelectorAll("li")].map((row) => row.textContent);
    expect(rows).toContain("Demodev-9 stopped listening with 2 waitingstopped 5 hours ago · the master sees to it");
    expect(rows).toContain("DemoBlocked task: Parked (on purpose)the master unblocks it");
    expect(rows).toContain("DemoResult: Not yetfrom dev-2 · it cannot be approved yet");
    expect(line.querySelector("li a")!.getAttribute("href")).toBe("/p/demo/d1");
    expect(sentence(view)).toBe("1 decision waits for you; the oldest has waited 2 days.");
    expect(view.querySelector("#attention-heading")!.textContent).toBe("Waits for you (1)");
  });

  it("counts only the rows you act on, for the menu and the tab", () => {
    expect(waitingItems(model({ attention: [gate("One", 1)], not_for_you: ASIDE }))).toHaveLength(1);
  });

  it.each([
    [3, "Nothing needs you; 3 agents are working."],
    [1, "Nothing needs you; 1 agent is working."],
    [0, "Nothing needs you; no agent is working."],
  ])("says once that nothing waits, with %i agents working", (active, words) => {
    const view = show({ projects: [{ ...projects[0], agents_active: active }], not_for_you: ASIDE });

    expect(sentence(view)).toBe(words);
    expect(view.querySelector(".page-hint")).toBeNull();
    expect(view.querySelector("#attention-heading")).toBeNull();
    expect(view.textContent).not.toContain("Nothing needs you right now.");
    expect(fold(view, "Not for you")).toBeDefined();
  });

  it("says things when a row is not a decision, and when a chat stopped", () => {
    const stopped = {
      ...aside("d", "stopped_chat", "dev-9 stopped listening, and no master can be reached", ""),
      since: hoursAgo(5),
    };
    const view = show({ attention: [gate("One", 48), stopped] });

    expect(sentence(view)).toBe("2 things wait for you; the oldest has waited 2 days.");
    expect(view.querySelector(".page-hint")!.textContent).toBe("Start with the oldest one below.");
    const [, row] = [...view.querySelectorAll("[aria-labelledby=attention-heading] li")];
    expect(row!.textContent).toBe("Demodev-9 stopped listening, and no master can be reachedstopped 5 hours agoOpen");
  });

  it("keeps the projects table, the daemon and the search index off Home", () => {
    const view = show({ projects: [{ ...projects[0], indexed: false }], in_progress: [] });

    expect(view.textContent).not.toContain("Projects and daemon");
    expect(view.textContent).not.toContain("search index");
    expect(view.querySelector("table")).toBeNull();
    expect(view.textContent).not.toContain("No projects yet");
  });

  it("still says how to add the first project", () => {
    const view = show({ projects: [] });

    expect(view.textContent).toContain("No projects yet. Add a repository to start.");
    expect(view.textContent).toContain("agentplane init");
  });

  it("draws an answer that sends no closed rows", () => {
    const view = show({ attention: [gate("One", 1)] });

    expect(fold(view, "Not for you")).toBeUndefined();
    expect(view.querySelectorAll("[aria-labelledby=attention-heading] li")).toHaveLength(1);
  });

  it("keeps the block when a project cannot be read", () => {
    const view = show({ projects: [...projects, { id: "bad", name: "Bad", readable: false }] });

    expect(sentence(view)).toBe("A project could not be read, so this list may be incomplete.");
    expect(view.querySelector("#attention-heading")!.textContent).toBe("Waits for you (0)");
    expect(view.textContent).toContain("Project Bad could not be read");
  });

  it("keeps a project Home to its own closed rows", () => {
    const both = model({ not_for_you: [ASIDE[0], { ...ASIDE[2], project: "other" }] });

    expect(onlyProject(both, "demo")!.not_for_you!.map((item) => item.id)).toEqual(["d1"]);
  });

  it("folds approvals and lessons into one Master did line that stays open after Undo", () => {
    const did = {
      gate_id: "gate_1",
      task_id: "task_1",
      project: "demo",
      title: "Fix the count",
      what: "result",
      by: "boss",
      at: hoursAgo(20),
      can_send_back: true,
    };
    const lesson = (undone: boolean): HomeLessonDone => ({
      id: "act_1",
      action: "restore",
      by: "ap-master",
      at: hoursAgo(3),
      rule: "useful",
      reason: "",
      title: "A lesson",
      undone,
      project: "demo",
    });
    const body = { projects: [{ ...projects[0], master_did: [did] }] };
    const view = show(body, { masterDid: [lesson(false)] });

    const line = fold(view, "Master did")!;
    expect(line.open).toBe(false);
    expect(line.querySelector("summary")!.textContent).toBe("Master did: 2 things in the last 7 days");
    expect([...line.querySelectorAll("h2")].map((item) => item.textContent)).toEqual(["Approvals (1)", "Lessons"]);
    expect(line.textContent).toContain("Send back");
    expect(line.textContent).toContain("Restored by ap-master");

    line.open = true;
    mount(
      <HomeView phase="ready" model={model(body)} error={null} onRetry={() => {}} now={NOW} masterDid={[lesson(true)]} />,
      view,
    );
    expect(fold(view, "Master did")!.open).toBe(true);
    expect(view.textContent).toContain("Undone.");
  });

  it("says one thing and shows no line when the master did nothing", () => {
    const view = show({});

    expect(fold(view, "Master did")).toBeUndefined();
  });
});
