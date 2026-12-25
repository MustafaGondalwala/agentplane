import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeController, normalizeHealth } from "../api/normalize";
import { AgentsView } from "./AgentsPage";

afterEach(() => {
  document.body.innerHTML = "";
});

describe("inbox and database check labels", () => {
  it("names each project check after its database", () => {
    expect(normalizeHealth({ projects: [{ id: "core", db_exists: false }] }).doctor[0]?.check).toBe("database of core");
  });

  it("shows how much waits for an agent", () => {
    const model = normalizeController({ controller: { agents: [{ agent_id: "ap-qa", inbox: 2 }] } });
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <AgentsView phase="ready" model={model} tasks={[]} error={null} onRetry={() => {}} onAction={async () => {}} />,
      container,
    );
    expect(container.textContent).toContain("2 waiting for it");
  });
});
