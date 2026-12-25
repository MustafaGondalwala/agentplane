import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskFiles } from "../api/normalize";
import { Preview, sizeLabel, TaskFilesView } from "./TaskFiles";

function mount(node: preact.ComponentChild): HTMLDivElement {
  const view = document.body.appendChild(document.createElement("div"));
  render(node, view);
  return view;
}

describe("Task files", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("lists files and web links, and drops a link that is not a web address", () => {
    const data = normalizeTaskFiles({
      files: [{ name: "plan_v1.md", size: 2048, kind: "text" }],
      links: [
        { url: "https://example.com/d", title: "Design", by: "dev-1" },
        { url: "javascript:alert(1)", title: "Bad", by: "dev-1" },
      ],
    });
    const view = mount(
      <TaskFilesView data={data} read={() => Promise.reject(new Error())} attach={() => Promise.resolve()} />,
    );

    expect(view.textContent).toContain("plan_v1.md2 KB");
    expect([...view.querySelectorAll("a")].map((a) => a.textContent)).toEqual(["Design"]);
    expect(view.textContent).toContain("Pictures are not scanned for secrets.");
  });

  it("shows text as text and never as markup", () => {
    const view = mount(<Preview file={{ name: "a.md", kind: "text", text: "<img src=x>", truncated: true, base64: null }} />);

    expect(view.querySelector("img")).toBeNull();
    expect(view.textContent).toContain("Only the start of the file is shown.");
    expect(sizeLabel(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});
