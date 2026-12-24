import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeTicketDetail } from "../api/normalize";
import { TicketView } from "./TicketsPage";

function mount(state: string, onDone: () => Promise<void> = () => Promise.resolve()): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const detail = normalizeTicketDetail({ ticket: { ticket_id: "tkt_1", short_id: "T-3", state } });
  render(
    <LocationProvider>
      <TicketView
        projectId="core"
        projectName="Core"
        phase="ready"
        detail={detail}
        error={null}
        asOf={null}
        onRetry={() => {}}
        onClose={onDone}
        onReject={onDone}
        onVerify={onDone}
      />
    </LocationProvider>,
    container,
  );
  return container;
}

function buttons(root: HTMLElement): string[] {
  return [...root.querySelectorAll("button")].map((button) => button.textContent ?? "");
}

describe("TicketView actions", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("offers Close only once verified and shows the short id", () => {
    const fixed = mount("fixed");
    expect(buttons(fixed)).not.toContain("Close");
    expect(fixed.textContent).toContain("T-3");
    expect(buttons(mount("verified"))).toContain("Close");
  });

  it.each([
    ["verified", "Close", "Close ticket", "Close T-3"],
    ["fixed", "Verify", "Record verification", "Verify T-3"],
    ["fixed", "Reject", "Reject ticket", "Reject T-3"],
  ])("on a %s ticket runs %s from its dialog", async (state, open, confirm, title) => {
    const onDone = vi.fn(() => Promise.resolve());
    const view = mount(state, onDone);
    const click = (label: string) => [...view.querySelectorAll("button")].find((b) => b.textContent === label)?.click();
    click(open);
    await vi.waitFor(() => expect(view.querySelector('[role="dialog"]')?.textContent).toContain(title));
    const note = view.querySelector("textarea");
    if (!note) throw new Error("dialog has no note field");
    note.value = "checked";
    note.dispatchEvent(new Event("input", { bubbles: true }));
    await vi.waitFor(() => {
      click(confirm);
      expect(onDone).toHaveBeenCalled();
    });
  });
});

describe("TicketView deferred", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the reason the ticket waits, from its latest history entry", () => {
    const detail = normalizeTicketDetail({
      ticket: { ticket_id: "tkt_1", short_id: "T-4", state: "deferred" },
      timeline: [{ at: "2026-12-13T10:00:00Z", summary: "after 1.1" }],
    });
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <LocationProvider>
        <TicketView
          projectId="core"
          projectName="Core"
          phase="ready"
          detail={detail}
          error={null}
          asOf={null}
          onRetry={() => {}}
          onClose={() => Promise.resolve()}
          onReject={() => Promise.resolve()}
          onVerify={() => Promise.resolve()}
        />
      </LocationProvider>,
      container,
    );
    expect(container.textContent).toContain("Reason: after 1.1");
    expect(container.textContent).toContain("sends no reminders");
  });
});

describe("TicketView task", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the linked task and its state", () => {
    const detail = normalizeTicketDetail({
      ticket: { ticket_id: "tkt_7de40b5fac", short_id: "T-66", state: "assigned", task_id: "task_af4542dbab", task_state: "planning" },
    });
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <LocationProvider>
        <TicketView
          projectId="core"
          projectName="Core"
          phase="ready"
          detail={detail}
          error={null}
          asOf={null}
          onRetry={() => {}}
          onClose={() => Promise.resolve()}
          onReject={() => Promise.resolve()}
          onVerify={() => Promise.resolve()}
        />
      </LocationProvider>,
      container,
    );
    expect(container.textContent).toContain("Task task_af4542dbab · planning");
    expect(container.querySelector('a[href*="task_af4542dbab"]')).not.toBeNull();
  });

  it("shows no task line for a ticket without a task", () => {
    const detail = normalizeTicketDetail({ ticket: { ticket_id: "tkt_1", short_id: "T-5", state: "reported" } });
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <LocationProvider>
        <TicketView
          projectId="core"
          projectName="Core"
          phase="ready"
          detail={detail}
          error={null}
          asOf={null}
          onRetry={() => {}}
          onClose={() => Promise.resolve()}
          onReject={() => Promise.resolve()}
          onVerify={() => Promise.resolve()}
        />
      </LocationProvider>,
      container,
    );
    expect(container.textContent).not.toContain("Task ");
  });
});
