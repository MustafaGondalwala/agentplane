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
      files: [{ name: "notes.md", size: 2048, kind: "text" }],
      links: [
        { url: "https://example.com/d", title: "Design", by: "dev-1" },
        { url: "javascript:alert(1)", title: "Bad", by: "dev-1" },
      ],
    });
    const view = mount(
      <TaskFilesView data={data} read={() => Promise.reject(new Error())} attach={() => Promise.resolve()} />,
    );

    expect(view.textContent).toContain("notes.md2 KB");
    expect(view.querySelector(".task-records")).toBeNull();
    expect([...view.querySelectorAll("a")].map((a) => a.textContent)).toEqual(["Design"]);
    expect(view.textContent).toContain("Pictures are not scanned for secrets.");
  });

  it("folds what the agents wrote under plain names, with no codes", () => {
    const file = (name: string, hour: number) => ({
      name,
      size: 10,
      kind: "text",
      modified: `2026-12-20T0${hour}:00:00Z`,
    });
    const data = normalizeTaskFiles({
      files: [
        file("code_review_rev_bbbb.md", 4),
        file("code_review_rev_aaaa.md", 2),
        file("plan_v1.md", 1),
        file("qa_test_rev_cccc.md", 3),
      ],
      links: [],
    });
    const view = mount(
      <TaskFilesView data={data} read={() => Promise.reject(new Error())} attach={() => Promise.resolve()} />,
    );

    const fold = view.querySelector<HTMLDetailsElement>(".task-records")!;
    expect(fold.open).toBe(false);
    expect(fold.querySelector("summary")?.textContent).toBe("Plans, reviews and tests the agents wrote (4)");
    expect([...fold.querySelectorAll("li .cluster > span:first-child")].map((s) => s.textContent)).toEqual([
      "Plan 1",
      "Review 1",
      "Test 1",
      "Review 2",
    ]);
    expect(view.textContent).not.toContain("rev_");
    expect(view.textContent).toContain("Nothing attached yet.");
  });

  const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
  const empty = normalizeTaskFiles({ files: [], links: [] });
  const noRead = () => Promise.reject(new Error());

  it("sends a Mac screenshot under a name the server takes", async () => {
    const sent: Array<string | undefined> = [];
    const view = mount(
      <TaskFilesView data={empty} read={noRead} attach={(body) => Promise.resolve(void sent.push(body.name))} />,
    );
    const input = view.querySelector<HTMLInputElement>('input[type="file"]')!;

    for (const name of ["Screenshot 2026-12-25 at 3.12.04\u202fPM.png", "(1) notes.md"]) {
      const file = { name, size: 1, arrayBuffer: () => Promise.resolve(new ArrayBuffer(1)) };
      Object.defineProperty(input, "files", { value: [file], configurable: true });
      input.dispatchEvent(new Event("change", { bubbles: true }));
      await tick();
    }

    expect(sent).toEqual(["Screenshot-2026-12-25-at-3.12.04-PM.png", "file-1--notes.md"]);
  });

  it("keeps a refused link in the form and clears an added one", async () => {
    let refuse = true;
    const attach = () => (refuse ? Promise.reject(new Error("refused")) : Promise.resolve());
    const view = mount(<TaskFilesView data={empty} read={noRead} attach={attach} />);
    const [url, title] = [...view.querySelectorAll<HTMLInputElement>("form input")];
    const submit = async () => {
      view.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
      await tick();
    };
    for (const [input, value] of [[url!, "https://example.com"], [title!, "Design"]] as const) {
      input.value = value;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }
    await tick();

    await submit();
    expect(view.textContent).toContain("refused");
    expect([url!.value, title!.value]).toEqual(["https://example.com", "Design"]);

    refuse = false;
    await submit();
    expect([url!.value, title!.value]).toEqual(["", ""]);
  });

  it("shows text as text and never as markup", () => {
    const view = mount(<Preview file={{ name: "a.md", kind: "text", text: "<img src=x>", truncated: true, base64: null }} />);

    expect(view.querySelector("img")).toBeNull();
    expect(view.textContent).toContain("Only the start of the file is shown.");
    expect(sizeLabel(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});
