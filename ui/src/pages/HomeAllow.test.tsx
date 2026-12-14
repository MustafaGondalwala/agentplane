import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeHome } from "../api/normalize";
import type { HomeModel } from "../api/types";
import { HomeView } from "./HomePage";

const item = {
  id: "permission:demo:master-1",
  project: "demo",
  kind: "permission",
  severity: "warn",
  agent_id: "master-1",
  title: "master-1 needs your permission to lead: it cannot assign work yet",
  since: "",
  link: "",
};

function show(onRetry: () => void): HTMLDivElement {
  const model: HomeModel = normalizeHome({ attention: [item], projects: [] }, null);
  const container = document.body.appendChild(document.createElement("div"));
  render(<HomeView phase="ready" model={model} error={null} onRetry={onRetry} />, container);
  return container;
}

async function click(view: HTMLElement) {
  await act(async () => {
    view.querySelector<HTMLButtonElement>("button.btn--primary")!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe("Home Allow button", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("grants the master tier with the CSRF token and reloads", async () => {
    localStorage.setItem("ap_csrf", "token-1");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ agent: {} })));
    vi.stubGlobal("fetch", fetchMock);
    const onRetry = vi.fn();
    const view = show(onRetry);
    expect(view.textContent).toContain("Allow master-1 to lead");

    await click(view);

    const [path, init] = fetchMock.mock.calls[0]!;
    expect(path).toBe("/v1/projects/demo/agents/master-1/actions/grant");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ tier: "master" });
    expect(init.headers["X-AgentPlane-CSRF"]).toBe("token-1");
    expect(onRetry).toHaveBeenCalled();
  });

  it("says why when the daemon refuses", async () => {
    const body = JSON.stringify({ error: { code: "forbidden", message: "only the human can grant a tier" } });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status: 403 })));
    const onRetry = vi.fn();
    const view = show(onRetry);

    await click(view);

    expect(view.querySelector('[role="alert"]')!.textContent).toContain("only the human can grant a tier");
    expect(onRetry).not.toHaveBeenCalled();
  });
});
