import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeThreadDetail } from "../api/normalize";
import { ThreadView } from "./ThreadPage";

function mount(from: string, to: string): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const detail = normalizeThreadDetail({
    thread: { thread_id: "ask_1", kind: "ask", from_agent: from, to_agent: to, status: "escalated" },
  });
  render(
    <ThreadView
      projectId="core"
      phase="ready"
      detail={detail}
      error={null}
      asOf={null}
      onRetry={() => {}}
      onReply={() => Promise.resolve()}
    />,
    container,
  );
  return container;
}

describe("ThreadView on an expired question", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("lets the human answer one between agents, with answers only", () => {
    const view = mount("worker-1", "master-1");
    expect(view.textContent).toContain("Your answer goes to worker-1");
    expect(view.textContent).toContain("Send reply");
    const offered = [...view.querySelectorAll("option")].map((option) => option.value);
    expect(offered).toEqual(["answered", "done", "declined"]);
  });

  it("lets the human close or ask again on their own expired question", () => {
    const view = mount("human", "worker-1");
    expect(view.textContent).not.toContain("Send reply");
    expect(view.textContent).toContain("expired without an answer");
    expect(view.textContent).toContain("Close");
    expect(view.textContent).toContain("Ask again");
  });
});
