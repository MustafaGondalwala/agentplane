import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import type { ThreadDetail } from "../api/types";
import { ThreadView } from "./ThreadPage";

const DETAIL: ThreadDetail = {
  as_of: "",
  seq: 0,
  project_id: "core",
  project_name: "Core",
  thread: {
    thread_id: "ask_1",
    kind: "ask",
    from_agent: "ap-ux",
    to_agent: "human",
    subject: "Colour?",
    status: "open",
    eta_at: null,
    eta_late: false,
    round: 0,
    max_rounds: 20,
    updated_at: "",
  },
  options: [],
  messages: [],
};

describe("ThreadView", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the answer box on a question that waits for you", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <ThreadView
        projectId="core"
        phase="ready"
        detail={DETAIL}
        error={null}
        asOf={null}
        onRetry={() => {}}
        onReply={() => Promise.resolve()}
      />,
      container,
    );
    expect(container.textContent).toContain("Colour?");
    expect(container.textContent).toContain("Send reply");
    expect(container.textContent).not.toContain("ask_1");
  });
});
