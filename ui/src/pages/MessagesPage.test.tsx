import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeThreadDetail, normalizeThreads } from "../api/normalize";
import { messagesSentence, splitMessages } from "../model/messages";
import { MessagesView } from "./MessagesPage";
import { ThreadView } from "./ThreadPage";

const NOW = Date.now();
const ago = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString();

function thread(id: string, extra: Record<string, unknown>) {
  return {
    thread_id: id,
    kind: "ask",
    from_agent: "dev",
    to_agent: "critic",
    subject: `About ${id}`,
    status: "answered",
    created_at: ago(0),
    updated_at: ago(0),
    ...extra,
  };
}

const THREADS = normalizeThreads({
  threads: [
    thread("mine", { to_agent: "human", status: "open" }),
    thread("late", { status: "open", deadline_at: ago(5) }),
    thread("order", { kind: "order", from_agent: "boss" }),
    thread("talk", {}),
    thread("old", { created_at: ago(3 * 24 * 60) }),
  ],
});

function mount(node: preact.VNode): HTMLElement {
  const container = document.body.appendChild(document.createElement("div"));
  void act(() => {
    render(node, container);
  });
  return container;
}

function list(overrides: Partial<Parameters<typeof MessagesView>[0]> = {}): HTMLElement {
  return mount(
    <MessagesView
      projectId="core"
      phase="ready"
      threads={THREADS}
      decisions={2}
      error={null}
      onRetry={() => {}}
      {...overrides}
    />,
  );
}

function one(extra: Record<string, unknown>): HTMLElement {
  const noop = () => Promise.resolve();
  return mount(
    <ThreadView
      projectId="core"
      phase="ready"
      detail={normalizeThreadDetail({ thread: thread("x", extra) })}
      error={null}
      asOf={null}
      onRetry={() => {}}
      onReply={noop}
    />,
  );
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("Messages", () => {
  it("puts each message in one section", () => {
    const found = splitMessages(THREADS, NOW);
    const ids = (rows: { thread_id: string }[]) => rows.map((row) => row.thread_id);
    expect(ids(found.forYou)).toEqual(["mine"]);
    expect(ids(found.late)).toEqual(["late"]);
    expect(ids(found.orders)).toEqual(["order"]);
    expect(ids(found.talk)).toEqual(["talk"]);
    expect(ids(found.earlier)).toEqual(["old"]);
  });

  it("says first what needs you, and who acts on a late one", () => {
    const view = list();
    expect(view.querySelectorAll(".page-sentence")).toHaveLength(1);
    expect(view.textContent).toContain("1 message waits for you. 2 decisions wait for you on Home.");
    expect(view.textContent).toContain("From the master, today");
    expect(view.textContent).toContain("Between agents today");
    expect(view.textContent).toContain("Earlier days");
    expect(view.textContent).toContain("Not answered since");
    expect(view.textContent).toContain("dev follows it up");
    expect(messagesSentence(0, null)).toBe("No message needs you.");
  });

  it("has no send or close control", () => {
    const view = list();
    expect(view.querySelectorAll("button, form, input, textarea, select")).toHaveLength(0);
  });

  it("says so while loading, when empty and when it cannot load", () => {
    expect(list({ phase: "loading", threads: null }).textContent).toContain("Loading messages…");
    document.body.innerHTML = "";
    expect(list({ threads: [] }).textContent).toContain("No agent has sent a message");
    document.body.innerHTML = "";
    expect(list({ phase: "error", threads: null, error: "down" }).textContent).toContain("Could not load the messages.");
  });
});

describe("One message", () => {
  it("has an answer box when it waits for you", () => {
    expect(one({ to_agent: "human", status: "open" }).textContent).toContain("Send reply");
    document.body.innerHTML = "";
    expect(one({ status: "escalated" }).textContent).toContain("Your answer goes to dev");
  });

  it("is read only otherwise", () => {
    const view = one({ status: "open" });
    expect(view.querySelectorAll("button, textarea")).toHaveLength(0);
    expect(view.textContent).toContain("Read only");
  });

  it("does not offer a reply on your own expired question", () => {
    const view = one({ from_agent: "human", status: "escalated" });
    expect(view.textContent).not.toContain("Send reply");
    expect(view.querySelectorAll("button, textarea")).toHaveLength(0);
  });
});
