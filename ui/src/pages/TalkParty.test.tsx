import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeThreadDetail } from "../api/normalize";
import { ThreadView } from "./ThreadPage";

function mount(from: string, to: string): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const detail = normalizeThreadDetail({
    thread: { thread_id: "order_1", kind: "order", from_agent: from, to_agent: to, status: "open" },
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

describe("ThreadView reply form", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("is offered when the message waits for you", () => {
    expect(mount("ap-ux", "human").textContent).toContain("Send reply");
  });

  it("is absent for a message between agents", () => {
    const text = mount("ap-master", "ap-ux").textContent;
    expect(text).not.toContain("Send reply");
    expect(text).not.toContain("Close thread");
    expect(text).toContain("Read only");
  });
});
