import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeKnowledge } from "../api/normalize";
import { KnowledgeView } from "./KnowledgePage";

function mount(body: unknown): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  render(
    <KnowledgeView
      projectName="Core"
      phase="ready"
      model={normalizeKnowledge(body)}
      error={null}
      asOf={null}
      onRetry={() => {}}
    />,
    container,
  );
  return container;
}

describe("KnowledgeView", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows entries and candidates with status, totals and warnings", () => {
    const view = mount({
      entries: [{ id: "k1", kind: "gotcha", scopes: ["api"], title: "Entry one", status: "active" }],
      candidates: [{ kind: "gotcha", title: "Idea one", summary: "s" }],
      total_entries: 3,
      total_candidates: 1,
      warnings: ["entries.jsonl could not be read"],
    });
    expect(view.textContent).toContain("Entry one");
    expect(view.textContent).toContain("Idea one");
    expect(view.textContent).toContain("proposed");
    expect(view.textContent).toContain("Showing the newest 1 of 3.");
    expect(view.textContent).toContain("entries.jsonl could not be read");
    expect(view.textContent).not.toContain("reader API");
  });

  it("shows candidate text as text, never as markup or a link", () => {
    const view = mount({
      candidates: [
        {
          title: "<img src=x onerror=alert(1)>",
          summary: "see http://example.invalid <a href=//e>here</a>",
          evidence: [{ path: "javascript:alert(1)" }],
        },
      ],
    });
    expect(view.textContent).toContain("<img src=x onerror=alert(1)>");
    expect(view.querySelector("img")).toBeNull();
    expect(view.querySelector("a")).toBeNull();
  });
});
