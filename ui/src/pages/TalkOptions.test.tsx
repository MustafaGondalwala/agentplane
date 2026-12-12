import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeThreadDetail } from "../api/normalize";
import { ThreadView } from "./TalkPage";

describe("ThreadView options", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("offers the ask options and sends the picked one with the reply", async () => {
    const detail = normalizeThreadDetail({
      thread: {
        thread_id: "ask_1",
        from_agent: "ap-ux",
        to_agent: "human",
        status: "open",
        options: ["blue", "green"],
        messages: [],
      },
    });
    const onReply = vi.fn(() => Promise.resolve());
    const container = document.body.appendChild(document.createElement("div"));
    const noop = () => Promise.resolve();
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
          onReply={onReply}
          onClose={noop}
          onExtend={noop}
        />
      </LocationProvider>,
      container,
    );
    expect(container.textContent).toContain("Options offered: blue, green");
    const select = container.querySelector<HTMLSelectElement>('select[name="choice"]');
    const reply = container.querySelector("textarea");
    if (!select || !reply) throw new Error("reply form is missing");
    select.value = "green";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    reply.value = "go green";
    reply.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    container.querySelector("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(onReply).toHaveBeenCalledWith(expect.objectContaining({ choice: "green" })));
  });
});
