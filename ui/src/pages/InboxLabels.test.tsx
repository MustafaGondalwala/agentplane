import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeController, normalizeHealth } from "../api/normalize";
import { ListenersView } from "./ListenersPage";

afterEach(() => {
  document.body.innerHTML = "";
});

describe("inbox and database check labels", () => {
  it("names each project check after its database", () => {
    expect(normalizeHealth({ projects: [{ id: "core", db_exists: false }] }).doctor[0]?.check).toBe("database of core");
  });

  it("shows only the count when the oldest inbox item is unknown", () => {
    const model = normalizeController({ controller: { agents: [{ agent_id: "ap-qa", inbox: 2 }] } });
    const container = document.body.appendChild(document.createElement("div"));
    const noop = () => {};
    const done = async () => {};
    render(
      <LocationProvider>
        <ListenersView projectName="Core" model={model} phase="ready" error={null} asOf={null} actionsDisabledReason={null}
          onRetry={noop} onNudge={done} onAlert={done} onEscalate={done} onQuarantine={done} onRelease={done} />
      </LocationProvider>,
      container,
    );
    expect(container.querySelector('[data-label="Inbox"]')?.textContent).toBe("2");
  });
});
