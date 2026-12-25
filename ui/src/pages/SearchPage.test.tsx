import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { SearchView } from "./SearchPage";

afterEach(() => {
  document.body.innerHTML = "";
});

describe("SearchView", () => {
  it("names the terminal search commands in plain words without developer jargon", () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<SearchView projectName="Demo" />, container);

    const text = container.textContent ?? "";
    expect(text).toContain("Search works in the terminal for now.");
    expect(text).toContain("agentplane index");
    expect(text).toContain('agentplane search "<query>"');
    expect(text).not.toContain("lane D");
    expect(text).not.toContain("/v1/projects");
  });
});
