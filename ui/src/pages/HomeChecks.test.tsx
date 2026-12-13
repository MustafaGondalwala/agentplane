import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import type { DaemonStatus, HomeModel } from "../api/types";
import { HomeView } from "./HomePage";

function home(daemon: DaemonStatus): HomeModel {
  return {
    attention: [],
    in_progress: [],
    projects: [],
    coordination: { agents_active: 0, tickets_open: 0, threads_open: 0 },
    daemon,
    as_of: "",
  };
}

function show(daemon: DaemonStatus): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  render(<HomeView phase="ready" model={home(daemon)} error={null} onRetry={() => {}} />, container);
  return container;
}

describe("Home daemon checks", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("says project databases when every check is a database check", () => {
    const view = show({
      state: "ok",
      version: "0.1.0",
      port: null,
      schema_version: null,
      doctor: [
        { check: "database of core", ok: true, detail: "Core" },
        { check: "database of demo", ok: false, detail: "Demo" },
      ],
    });
    expect(view.textContent).toContain("1 of 2 project databases ok");
    expect(view.textContent).not.toContain("checks ok");
  });

  it("says checks when the daemon reports its own checks", () => {
    const view = show({
      state: "ok",
      version: "0.1.0",
      port: 8766,
      schema_version: 3,
      doctor: [
        { check: "daemon", ok: true, detail: "running" },
        { check: "port", ok: false, detail: "closed" },
      ],
    });
    expect(view.textContent).toContain("1 of 2 checks ok");
    expect(view.textContent).not.toContain("project databases");
  });
});
