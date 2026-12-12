import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTicketDetail } from "../api/normalize";
import { TicketView } from "./TicketsPage";

function mount(state: string): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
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
        onClose={noop}
        onReject={noop}
        onVerify={noop}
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
});
