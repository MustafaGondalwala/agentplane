import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeHome } from "../api/normalize";
import { MasterDid } from "../components/MasterDid";
import { HomeView } from "./HomePage";

function model(extra: Record<string, unknown> = {}) {
  const did = {
    gate_id: "gate_1",
    task_id: "task_1",
    project: "demo",
    title: "Fix the count",
    what: "result",
    by: "boss",
    at: "2026-12-25T08:00:00Z",
    sent_back: false,
    can_send_back: true,
    ...extra,
  };
  return normalizeHome(
    {
      attention: [{ id: "gate_2", project: "demo", kind: "gate", title: "Plan", master_refusal: "Big: 9 files." }],
      projects: [{ id: "demo", name: "Demo", master_did: [did] }],
    },
    null,
  );
}

function mount(node: preact.VNode): HTMLElement {
  const container = document.body.appendChild(document.createElement("div"));
  void act(() => {
    render(node, container);
  });
  return container;
}

function button(view: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...view.querySelectorAll("button")].find((item) => item.textContent?.trim() === label);
}

async function click(view: HTMLElement, label: string) {
  await act(async () => {
    button(view, label)!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function sendBack(view: HTMLElement, why: string) {
  await click(view, "Send back");
  const note = view.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea, [role="alertdialog"] textarea')!;
  await act(async () => {
    note.value = why;
    note.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => {
    const confirm = [...view.querySelectorAll("button")].filter((item) => item.textContent?.trim() === "Send back");
    confirm.at(-1)!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("Master did", () => {
  it("lists the approval and reads why a gate is still yours", () => {
    const home = model();
    const view = mount(<MasterDid projects={home.projects!} onDone={() => {}} />);

    expect(view.textContent).toContain("Approved the result: Fix the count");
    expect(home.attention?.[0]?.master_refusal).toBe("Big: 9 files.");
  });

  it("shows both on Home", () => {
    const view = mount(<HomeView phase="ready" model={model()} error={null} onRetry={() => {}} />);

    expect(view.textContent).toContain("yours because: Big: 9 files.");
    expect(view.textContent).toContain("Master did: 1 thing in the last 7 days");
    expect(view.textContent).toContain("Approvals (1)");
  });

  it("sends an approval back with a note", async () => {
    const send = vi.fn(async () => {});
    const onDone = vi.fn();
    const view = mount(<MasterDid projects={model().projects!} onDone={onDone} send={send} />);

    await sendBack(view, "check again");

    expect(send).toHaveBeenCalledWith("demo", "gate_1", "check again");
    expect(onDone).toHaveBeenCalled();
  });

  it("lists a merge with the reviewer and the tester", () => {
    const home = model({
      what: "merge",
      files: 2,
      reviewed_by: "critic-1",
      tested_by: "tester-1",
    });
    const view = mount(<MasterDid projects={home.projects!} onDone={() => {}} />);

    expect(view.textContent).toContain(
      "Merged: Fix the count (2 files). Reviewed by critic-1, tested by tester-1.",
    );
    expect(view.querySelector("h2")?.textContent).toBe("Approvals and merges (1)");
    expect(button(view, "Send back")).toBeDefined();
  });

  it("shows that no revert opened, and the revert link when one did", async () => {
    const none = vi.fn(async () => ({ revert_note: "No revert pull request was opened." }));
    const view = mount(
      <MasterDid projects={model({ what: "merge" }).projects!} onDone={() => {}} send={none} />,
    );
    await sendBack(view, "undo");
    expect(view.textContent).toContain("No revert pull request was opened.");

    document.body.innerHTML = "";
    const unchecked = vi.fn(async () => ({
      revert_note:
        "Main could not be checked: the remote or GitHub could not be read. If this work was merged, revert it by hand.",
    }));
    const uncheckedView = mount(
      <MasterDid projects={model().projects!} onDone={() => {}} send={unchecked} />,
    );
    await sendBack(uncheckedView, "undo");
    expect(uncheckedView.textContent).toContain(
      "Main could not be checked: the remote or GitHub could not be read. If this work was merged, revert it by hand.",
    );

    document.body.innerHTML = "";
    const opened = vi.fn(async () => ({ revert: { url: "https://example.test/pull/2" } }));
    const linked = mount(
      <MasterDid projects={model({ what: "merge" }).projects!} onDone={() => {}} send={opened} />,
    );
    await sendBack(linked, "undo");
    const link = linked.querySelector("a[href='https://example.test/pull/2']");
    expect(link?.textContent).toBe("Revert pull request");
  });

  it("says why it could not be sent back, and offers nothing once sent back", async () => {
    const send = async () => {
      throw new Error("this work is already merged");
    };
    const view = mount(<MasterDid projects={model().projects!} onDone={() => {}} send={send} />);
    await sendBack(view, "late");
    expect(view.textContent).toContain("this work is already merged");

    document.body.innerHTML = "";
    const done = mount(
      <MasterDid projects={model({ sent_back: true, can_send_back: false }).projects!} onDone={() => {}} />,
    );
    expect(done.textContent).toContain("sent back");
    expect(button(done, "Send back")).toBeUndefined();
  });

  it("keeps the could-not-check note after the list is loaded again", () => {
    const view = mount(
      <MasterDid
        projects={
          model({
            sent_back: true,
            can_send_back: false,
            revert_note:
              "Main could not be checked: the remote or GitHub could not be read. If this work was merged, revert it by hand.",
          }).projects!
        }
        onDone={() => {}}
      />,
    );
    expect(view.textContent).toContain(
      "Main could not be checked: the remote or GitHub could not be read. If this work was merged, revert it by hand.",
    );
    expect(button(view, "Send back")).toBeUndefined();
  });
});
