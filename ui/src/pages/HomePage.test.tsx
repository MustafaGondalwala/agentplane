import { render } from "preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeHome } from "../api/normalize";
import { HomeView } from "./HomePage";

afterEach(() => {
  document.body.innerHTML = "";
});

describe("HomePage projects table", () => {
  it("omits the duplicate visible caption and spaces sections with stack", () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const model = normalizeHome(
      {
        projects: [{ id: "demo", name: "Demo", open_tasks: 1, has_master: true }],
      },
      null,
    );
    render(<HomeView phase="ready" error={null} onRetry={vi.fn()} model={model} />, container);

    const table = container.querySelector("table.data-table");
    expect(table).not.toBeNull();
    expect(table?.querySelector("caption")).toBeNull();
    expect(table?.getAttribute("aria-label")).toBe("Registered projects");
    expect(container.querySelector("details.home-fold > div.stack")).not.toBeNull();
  });
});
