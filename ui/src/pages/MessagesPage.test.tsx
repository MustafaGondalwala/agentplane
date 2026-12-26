import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeController, normalizeThreadDetail, normalizeThreads } from "../api/normalize";
import { isLate, messagesSentence, splitMessages, statusWord, waitsForYou, whoActs } from "../model/messages";
import { ProjectProvider } from "../project-context";
import { MessagesPage, MessagesView } from "./MessagesPage";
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

async function showsMinePastBusy(status: "open" | "escalated"): Promise<void> {
  const busy = Array.from({ length: 205 }, (_, i) =>
    thread(`busy-${i}`, { status, deadline_at: status === "open" ? ago(5) : ago(5) }),
  );
  const mine = thread("mine-old", {
    to_agent: "human",
    status: "open",
    created_at: ago(3 * 24 * 60),
    subject: "Need your answer",
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      const url = String(path);
      const body = url.includes("agent=human")
        ? { threads: [mine] }
        : url.includes("status=open")
          ? { threads: status === "open" ? busy : [] }
          : url.includes("status=escalated")
            ? { threads: status === "escalated" ? busy : [] }
            : url.includes("/threads")
              ? { threads: busy.slice(0, 200) }
              : url.includes("/controller")
                ? { controller: { agents: [] } }
                : url.includes("/v1/projects")
                  ? { projects: [] }
                  : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  const container = document.body.appendChild(document.createElement("div"));
  await act(async () => {
    render(
      <ProjectProvider id="core" name="Core">
        <MessagesPage />
      </ProjectProvider>,
      container,
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  await vi.waitFor(() => expect(container.textContent).toContain("Need your answer"));
  expect(container.textContent).toContain("Waiting for you");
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
  vi.unstubAllGlobals();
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
    expect(view.querySelector(".messages-late a")?.getAttribute("href")).toBe("/p/core/messages/late");
    expect(view.querySelector(".messages-late a")?.textContent).toBe("About late");
    expect(messagesSentence(0, null)).toBe("No message needs you.");
  });

  it("has no send or close control", () => {
    const view = list();
    expect(view.querySelectorAll("button, form, input, textarea, select")).toHaveLength(0);
    expect(view.textContent).not.toContain("Ask again");
  });

  it("says so while loading, when empty and when it cannot load", () => {
    const loading = list({ phase: "loading", threads: null });
    expect(loading.textContent).toContain("Loading messages…");
    expect(loading.textContent).not.toContain("No message needs you");
    document.body.innerHTML = "";
    expect(list({ threads: [] }).textContent).toContain("No agent has sent a message");
    document.body.innerHTML = "";
    const failed = list({ phase: "error", threads: null, error: "down" });
    expect(failed.textContent).toContain("Could not load the messages.");
    expect(failed.textContent).toContain("The messages could not be loaded.");
    expect(failed.textContent).not.toContain("No message needs you");
  });

  it("does not call a working agent with an ETA still ahead late", () => {
    const working = normalizeThreads({
      threads: [
        thread("busy", {
          status: "open",
          deadline_at: ago(5),
          eta_at: new Date(NOW + 10 * 60_000).toISOString(),
          eta_late: false,
        }),
      ],
    })[0]!;
    expect(isLate(working, NOW)).toBe(false);
    expect(splitMessages([working], NOW).late).toEqual([]);
  });

  it("does not say Working on an open message nobody has answered", () => {
    const open = normalizeThreads({ threads: [thread("quiet", { status: "open" })] })[0]!;
    expect(statusWord(open).word).toBe("Waiting");
  });

  it("tells the human what they can do on their own late question", () => {
    const asked = normalizeThreads({
      threads: [thread("mine-late", { from_agent: "human", to_agent: "dev", status: "open", deadline_at: ago(5) })],
    })[0]!;
    expect(isLate(asked, NOW)).toBe(true);
    expect(whoActs(asked)).toContain("You asked this");
    expect(whoActs(asked)).not.toContain("human follows it up; you need do nothing");
  });

  it("names the master of today when the asker is gone", () => {
    const late = normalizeThreads({
      threads: [thread("old-master", { from_agent: "master-2", to_agent: "dev-9", status: "open", deadline_at: ago(5) })],
    })[0]!;
    const agents = normalizeController({
      controller: {
        agents: [
          { agent_id: "master-2", tier: "master", agent_status: "gone" },
          { agent_id: "master-1", tier: "master", agent_status: "waiting" },
          { agent_id: "dev-9", tier: "worker", agent_status: "working" },
        ],
      },
    }).rows;
    expect(whoActs(late, agents)).toContain("master-1 follows it up");
    expect(whoActs(late, agents)).not.toContain("master-2 follows it up");
  });

  it("still shows a question to the human that is missing from the newest 200", async () => {
    const recent = thread("recent", { status: "answered" });
    const old = thread("old-ask", {
      to_agent: "human",
      status: "open",
      created_at: ago(3 * 24 * 60),
      subject: "Need your answer",
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        const url = String(path);
        const body = url.includes("status=open")
          ? { threads: [old] }
          : url.includes("status=escalated")
            ? { threads: [] }
            : url.includes("/threads")
              ? { threads: [recent] }
              : url.includes("/controller")
                ? { controller: { agents: [] } }
                : url.includes("/v1/projects")
                  ? { projects: [] }
                  : {};
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const container = document.body.appendChild(document.createElement("div"));
    await act(async () => {
      render(
        <ProjectProvider id="core" name="Core">
          <MessagesPage />
        </ProjectProvider>,
        container,
      );
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    await vi.waitFor(() => expect(container.textContent).toContain("Need your answer"));
    expect(container.textContent).toContain("1 message waits for you.");
  });

  it("links the subject in every late warning to its message", () => {
    const view = list();
    const links = [...view.querySelectorAll(".messages-late a")];
    expect(links).toHaveLength(1);
    expect(links[0]?.getAttribute("href")).toBe("/p/core/messages/late");
    expect(links[0]?.textContent).toBe("About late");
  });

  it("does not count a waiting message again as a Home decision", async () => {
    const mine = thread("mine", { to_agent: "human", status: "open", subject: "Need your answer" });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        const url = String(path);
        const body = url.includes("/threads")
          ? { threads: [mine] }
          : url.includes("/controller")
            ? { controller: { agents: [] } }
            : url.includes("/v1/projects")
              ? {
                  projects: [{ id: "core", name: "Core" }],
                  attention: [
                    { id: "mine", project: "core", kind: "thread", severity: "warn", title: "Need your answer", since: "", link: "" },
                    { id: "gate_1", project: "core", kind: "gate", severity: "warn", title: "Plan", since: "", link: "" },
                  ],
                }
              : {};
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const container = document.body.appendChild(document.createElement("div"));
    await act(async () => {
      render(
        <ProjectProvider id="core" name="Core">
          <MessagesPage />
        </ProjectProvider>,
        container,
      );
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    await vi.waitFor(() => expect(container.textContent).toContain("1 message waits for you."));
    expect(container.textContent).toContain("1 decision waits for you on Home.");
    expect(container.textContent).not.toContain("2 decisions wait for you on Home.");
  });

  it("puts a blocked reply on your question under Waiting for you", () => {
    const blocked = normalizeThreads({
      threads: [
        thread("blocked", {
          from_agent: "human",
          to_agent: "dev",
          status: "open",
          last_author: "dev",
          last_status: "blocked",
          eta_at: new Date(NOW + 10 * 60_000).toISOString(),
          deadline_at: ago(5),
        }),
      ],
    })[0]!;
    expect(waitsForYou(blocked)).toBe(true);
    expect(isLate(blocked, NOW)).toBe(false);
    expect(splitMessages([blocked], NOW).forYou.map((row) => row.thread_id)).toEqual(["blocked"]);
  });

  it("does not wait for you when the worker answered working", () => {
    const working = normalizeThreads({
      threads: [
        thread("busy-ask", {
          from_agent: "human",
          to_agent: "dev",
          status: "open",
          last_author: "dev",
          last_status: "working",
          eta_at: new Date(NOW + 10 * 60_000).toISOString(),
        }),
      ],
    })[0]!;
    expect(waitsForYou(working)).toBe(false);
    expect(splitMessages([working], NOW).forYou).toEqual([]);
  });

  it("stops waiting after the human answers a blocked reply", () => {
    const answered = normalizeThreads({
      threads: [
        thread("answered-ask", {
          from_agent: "human",
          to_agent: "dev",
          status: "open",
          last_author: "human",
          last_status: "answered",
        }),
      ],
    })[0]!;
    expect(waitsForYou(answered)).toBe(false);
    expect(splitMessages([answered], NOW).forYou).toEqual([]);
  });

  it("still shows your question when 205 newer open messages hide it", async () => {
    await showsMinePastBusy("open");
  });

  it("still shows your question when 205 newer expired messages hide it", async () => {
    await showsMinePastBusy("escalated");
  });

  it("folds late warnings past three into one count", () => {
    const late = normalizeThreads({
      threads: [1, 2, 3, 4].map((n) => thread(`late-${n}`, { status: "open", deadline_at: ago(5) })),
    });
    const view = list({ threads: late, decisions: null });
    expect(view.textContent).toContain("4 messages are not answered");
    expect(view.querySelectorAll(".messages-late")).toHaveLength(5);
    expect(view.querySelector("details.messages-card summary")?.textContent).toContain("The late messages (4)");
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
    expect(view.textContent?.split("Read only: this message does not wait for you.").length).toBe(2);
  });

  it("lets you close or ask again on your own expired question", () => {
    const view = one({ from_agent: "human", status: "escalated" });
    expect(view.textContent).not.toContain("Send reply");
    expect(view.textContent).toContain("Close");
    expect(view.textContent).toContain("Ask again");
    expect(view.querySelectorAll("textarea")).toHaveLength(0);
  });

  it("has an answer box when a worker blocked on your question", () => {
    const noop = () => Promise.resolve();
    const view = mount(
      <ThreadView
        projectId="core"
        phase="ready"
        detail={normalizeThreadDetail({
          thread: thread("blocked", {
            from_agent: "human",
            to_agent: "dev",
            status: "open",
            eta_at: new Date(NOW + 10 * 60_000).toISOString(),
          }),
          messages: [
            {
              msg_id: 1,
              author: "human",
              role: "question",
              status_line: "",
              body: "CSV or JSON?",
              created_at: ago(2),
              eta_at: null,
              choice: null,
            },
            {
              msg_id: 2,
              author: "dev",
              role: "reply",
              status_line: "blocked",
              body: "CSV or JSON",
              created_at: ago(1),
              eta_at: null,
              choice: null,
            },
          ],
        })}
        error={null}
        asOf={null}
        onRetry={() => {}}
        onReply={noop}
      />,
    );
    expect(view.textContent).toContain("Send reply");
    expect(view.textContent).toContain("This message waits for you");
  });
});
