import { describe, expect, it } from "vitest";
import { oldestFirst, waitingFor } from "./format";

const NOW = Date.parse("2026-12-24T12:00:00Z");
const ago = (ms: number) => new Date(NOW - ms).toISOString();
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

describe("waitingFor", () => {
  it("says minutes, hours and days in plain words", () => {
    expect(waitingFor(ago(3 * MINUTE), NOW)).toBe("waiting 3 minutes");
    expect(waitingFor(ago(5 * HOUR), NOW)).toBe("waiting 5 hours");
    expect(waitingFor(ago(4 * DAY), NOW)).toBe("waiting 4 days");
  });

  it("rounds down to whole units", () => {
    expect(waitingFor(ago(59 * MINUTE + 59_000), NOW)).toBe("waiting 59 minutes");
    expect(waitingFor(ago(91 * HOUR + 47 * MINUTE), NOW)).toBe("waiting 3 days");
  });

  it("uses one without an s", () => {
    expect(waitingFor(ago(MINUTE), NOW)).toBe("waiting 1 minute");
    expect(waitingFor(ago(HOUR), NOW)).toBe("waiting 1 hour");
    expect(waitingFor(ago(DAY), NOW)).toBe("waiting 1 day");
  });

  it("says less than a minute, also for a clock a little ahead", () => {
    expect(waitingFor(ago(20_000), NOW)).toBe("waiting less than a minute");
    expect(waitingFor(ago(-5_000), NOW)).toBe("waiting less than a minute");
  });

  it("says nothing for a missing or bad time", () => {
    expect(waitingFor(null, NOW)).toBeNull();
    expect(waitingFor("", NOW)).toBeNull();
    expect(waitingFor("not a time", NOW)).toBeNull();
  });
});

describe("oldestFirst", () => {
  it("sorts oldest first, keeps ties in order and puts a bad time last", () => {
    const rows = [
      { id: "new", at: ago(MINUTE) },
      { id: "bad", at: "" },
      { id: "old", at: ago(DAY) },
      { id: "tie-a", at: ago(HOUR) },
      { id: "tie-b", at: ago(HOUR) },
    ];
    expect(oldestFirst(rows, (row) => row.at).map((row) => row.id)).toEqual(["old", "tie-a", "tie-b", "new", "bad"]);
    expect(rows[0]!.id).toBe("new");
  });
});
