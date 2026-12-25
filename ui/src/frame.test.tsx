import axe from "axe-core";
import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SIGNED_OUT } from "./api/client";
import { App } from "./App";
import { Dialog } from "./components/Dialog";
import { ErrorState } from "./components/states";
import { TOKENS } from "./tokens/tokens";

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => new Promise(() => {})),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  window.history.pushState({}, "", "/");
});

async function open(path: string): Promise<HTMLElement> {
  window.history.pushState({}, "", path);
  const container = document.createElement("div");
  document.body.appendChild(container);
  await act(async () => {
    render(<App />, container);
  });
  return container;
}

const texts = (root: Element, selector: string): string[] =>
  Array.from(root.querySelectorAll(selector), (node) => node.textContent ?? "");

const PAGES = [
  "/",
  "/p/core",
  "/p/core/tasks",
  "/p/core/tasks/t1",
  "/p/core/tickets",
  "/p/core/health",
  "/p/core/listeners",
  "/p/core/join",
  "/p/core/knowledge",
  "/p/core/talk",
  "/p/core/gates",
];

describe("the frame", () => {
  it("has a menu of five pages and marks the one you are on", async () => {
    const page = await open("/p/core/tickets");

    expect(texts(page, ".shell-side .shell-nav-link")).toEqual([
      "Home",
      "Tasks",
      "Agents",
      "Lessons",
      "Messages",
    ]);
    expect(texts(page, ".shell-nav-link.is-current")).toEqual(["Tasks"]);
    expect(texts(page, ".tabs .tab")).toEqual(["Tasks", "Problems"]);
    expect(texts(page, ".tab.is-current")).toEqual(["Problems"]);
  });

  it.each(["health", "listeners", "join"])("opens Agents for the old %s address", async (old) => {
    const page = await open(`/p/core/${old}`);

    expect(texts(page, ".shell-nav-link.is-current")).toEqual(["Agents"]);
    expect(page.querySelector("h1")?.textContent).toBe("Agents");
    expect(texts(page, ".tabs .tab")).toEqual([]);
  });

  it.each(PAGES)("starts %s with one sentence and links to no removed page", async (path) => {
    const page = await open(path);

    const header = page.querySelector("main .page-header");
    expect(header?.querySelector("h1")).not.toBeNull();
    expect(header?.querySelectorAll(".page-sentence").length).toBe(1);
    const links = Array.from(page.querySelectorAll("a"), (link) => link.getAttribute("href") ?? "");
    expect(links.filter((href) => /\/(search|gates)(\/|\?|$)/.test(href))).toEqual([]);
  });

  it("opens a project's Home at the project's own address", async () => {
    const page = await open("/p/core");

    expect(window.location.pathname).toBe("/p/core");
    expect(page.querySelector("h1")?.textContent).toBe("Home");
    expect(page.querySelector(".shell-project-name")?.textContent).toBe("core");
  });

  it("says a project address is unknown instead of showing an empty Home", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ projects: [{ id: "core", name: "core" }] }))),
    );

    const page = await open("/p/nope");
    await act(async () => {
      await new Promise((done) => setTimeout(done, 0));
    });

    expect(page.querySelector("main")?.textContent).toContain("Unknown project nope.");
    expect(page.querySelector("main")?.textContent).not.toContain("Nothing needs you");
  });

  it("marks Home decide when something waits and calm when nothing does", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        if (String(path).includes("/v1/health")) {
          return new Response(JSON.stringify({ state: "ok", version: "0.1.0" }));
        }
        return new Response(
          JSON.stringify({
            projects: [],
            attention: [
              { id: "g1", project: "core", kind: "gate", severity: "warn", title: "Plan", since: "", link: "" },
            ],
            in_progress: [],
          }),
        );
      }),
    );

    const waiting = await open("/");
    await act(async () => {
      await new Promise((done) => setTimeout(done, 0));
    });
    expect(waiting.querySelector(".page-intro")?.className).toContain("page-intro--decide");

    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        if (String(path).includes("/v1/health")) {
          return new Response(JSON.stringify({ state: "ok", version: "0.1.0" }));
        }
        return new Response(JSON.stringify({ projects: [], attention: [], in_progress: [] }));
      }),
    );
    document.body.innerHTML = "";
    const calm = await open("/");
    await act(async () => {
      await new Promise((done) => setTimeout(done, 0));
    });
    expect(calm.querySelector(".page-intro")?.className).toContain("page-intro--calm");
  });

  it.each(["/no-such-page", "/p/core/nope", "/p/nope"])(
    "gives %s the frame, a heading and no version number",
    async (path) => {
      vi.stubGlobal(
        "fetch",
        vi.fn(async () => new Response(JSON.stringify({ projects: [{ id: "core", name: "core" }] }))),
      );

      const page = await open(path);
      await act(async () => {
        await new Promise((done) => setTimeout(done, 0));
      });

      expect(page.querySelector(".shell-side")).not.toBeNull();
      expect(page.querySelector("h1")).not.toBeNull();
      expect(page.querySelector(".page-sentence")).not.toBeNull();
      expect(page.textContent).not.toMatch(/v0\.1/);
    },
  );

  it("puts focus back on the button that opened a dialog after Escape", async () => {
    const opener = document.createElement("button");
    opener.textContent = "Open";
    document.body.appendChild(opener);
    opener.focus();
    const container = document.createElement("div");
    document.body.appendChild(container);
    const close = () => {
      render(null, container);
    };
    await act(async () => {
      render(
        <Dialog
          title="Confirm"
          description="Do this?"
          confirmLabel="Yes"
          tone="primary"
          note="none"
          error={null}
          pending={false}
          onCancel={close}
          onConfirm={close}
        />,
        container,
      );
    });

    await act(async () => {
      container.querySelector(".dialog")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });

    expect(document.activeElement).toBe(opener);
  });

  it.each(PAGES)("shows one signed-out box, under the header, on %s", async (path) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 401 })),
    );

    const page = await open(path);
    await act(async () => {
      await new Promise((done) => setTimeout(done, 0));
    });

    expect(page.querySelectorAll(".signed-out").length).toBe(1);
    expect(page.querySelector(".page-header + .signed-out")).not.toBeNull();
  });

  it("passes axe on a project page with tabs", async () => {
    const page = await open("/p/core/tickets");

    const results = await axe.run(page, { rules: { "color-contrast": { enabled: false } } });
    expect(results.violations).toEqual([]);
  });
});

describe("the colour values of the approved look", () => {
  it("has the tokens the pages name", () => {
    for (const name of ["--accent-pressed", "--surface-raised", "--message-bg", "--message-text"]) {
      expect(TOKENS.color.light).toHaveProperty(name);
      expect(TOKENS.color.dark).toHaveProperty(name);
    }
    expect(TOKENS.size["--content-max"]).toBe("980px");
  });
});

describe("signed out", () => {
  it("says so with the command that gives a new link", () => {
    const box = document.createElement("div");
    document.body.appendChild(box);
    render(<ErrorState title="Could not load." message={SIGNED_OUT} asOf="07:10" />, box);

    expect(box.querySelector("h2")?.textContent).toContain("You are signed out.");
    expect(box.querySelector("code")?.textContent).toBe("agentplane serve --detach --restart");
    expect(box.textContent).toContain("07:10");
  });
});
