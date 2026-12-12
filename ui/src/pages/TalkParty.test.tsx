import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeThreadDetail } from "../api/normalize";
import { ThreadView } from "./TalkPage";

function mount(from: string, to: string): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
  const detail = normalizeThreadDetail({
    thread: { thread_id: "order_1", kind: "order", from_agent: from, to_agent: to, status: "open" },
  });
  render(
    <LocationProvider>
      <ThreadView
        projectId="core"
        projectName="Core"
        phase="ready"
        detail={detail}
        error={null}
        asOf={null}
        onRetry={() => {}}
        onReply={noop}
        onClose={noop}
        onExtend={noop}
      />
    </LocationProvider>,
    container,
  );
  return container;
}

describe("ThreadView reply form", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("is offered when the human is a party", () => {
    expect(mount("ap-ux", "human").textContent).toContain("Send reply");
  });

  it("is replaced by close and extend for a thread between agents", () => {
    const text = mount("ap-master", "ap-ux").textContent;
    expect(text).not.toContain("Send reply");
    expect(text).toContain("Close thread");
    expect(text).toContain("Extend thread");
  });
});
