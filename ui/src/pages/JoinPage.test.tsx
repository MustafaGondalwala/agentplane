import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import type { JoinView } from "../api/types";
import { JoinText } from "./JoinPage";

function view(warning: string | null): JoinView {
  return {
    role: "worker",
    agent_id: "worker-2",
    module: null,
    prompt: "You are joining agentplane project `demo`.",
    warning,
    context: { text: "pack", tokens: 3, omitted: [] },
  };
}

describe("JoinText", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the warning above the prompt when the API gives one", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(<JoinText view={view("worker-1 is already registered. Going on takes over its name.")} />, container);

    const banner = container.querySelector(".banner--warn");
    expect(banner?.textContent).toContain("worker-1 is already registered");
    expect(container.querySelector("#prompt-heading")?.textContent).toContain("as worker-2");
  });

  it("shows no warning line when there is no warning", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(<JoinText view={view(null)} />, container);

    expect(container.querySelector(".banner--warn")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("You are joining");
  });
});
