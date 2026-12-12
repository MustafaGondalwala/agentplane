import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ThreadDetail } from "../api/types";
import { ThreadView } from "./TalkPage";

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

function button(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].filter((b) => b.textContent?.trim() === label);
  const last = found[found.length - 1];
  if (!last) throw new Error(`no button ${label}`);
  return last;
}

describe("ThreadView extend", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows why the thread could not be extended", async () => {
    const container = document.body.appendChild(document.createElement("div"));
    const noop = () => Promise.resolve();
    render(
      <LocationProvider>
        <ThreadView
          projectId="core"
          projectName="Core"
          phase="ready"
          detail={DETAIL}
          error={null}
          asOf={null}
          onRetry={() => {}}
          onReply={noop}
          onClose={noop}
          onExtend={() => Promise.reject(new Error("thread is not paused"))}
        />
      </LocationProvider>,
      container,
    );
    button("Extend thread").click();
    await vi.waitFor(() => expect(document.querySelector('[role="dialog"]')).not.toBeNull());
    button("Extend thread").click();
    await vi.waitFor(() =>
      expect(document.querySelector('[role="alert"]')?.textContent).toContain("thread is not paused"),
    );
  });
});
