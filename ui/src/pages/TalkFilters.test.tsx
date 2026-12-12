import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TalkView } from "./TalkPage";

describe("TalkView filters", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("can ask for answered threads", () => {
    const onFilter = vi.fn();
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <LocationProvider>
        <TalkView
          projectId="core"
          projectName="Core"
          phase="ready"
          threads={[]}
          error={null}
          asOf={null}
          onRetry={() => {}}
          filter="open"
          onFilter={onFilter}
          agents={[]}
          agentsError={null}
          onSend={() => Promise.resolve()}
        />
      </LocationProvider>,
      container,
    );
    [...container.querySelectorAll("button")].find((b) => b.textContent === "Answered")?.click();
    expect(onFilter).toHaveBeenCalledWith("answered");
  });
});
