import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { MessagesView } from "./MessagesPage";

describe("Messages list", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("has no status filters", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <MessagesView
        projectId="core"
        phase="ready"
        threads={[]}
        decisions={0}
        error={null}
        onRetry={() => {}}
      />,
      container,
    );
    expect(container.querySelectorAll(".filters, .chip")).toHaveLength(0);
    expect(container.textContent).not.toContain("Answered");
  });
});
