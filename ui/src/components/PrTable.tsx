import { useState } from "preact/hooks";
import { formatTime, shortSha } from "../format";
import type { LoadPhase, PullRequestRecord, PullRequestRecords } from "../api/types";
import { blocked } from "../model/task";
import { Icon } from "./Icon";
import { ErrorState, LoadingState, StatusPill } from "./states";

const STATES = {
  draft: { label: "Draft", tone: "neutral" },
  ready: { label: "Open", tone: "info" },
  merged: { label: "Merged", tone: "ok" },
  closed: { label: "Closed", tone: "neutral" },
} as const;

/** Where the work is, and the automatic checks only when they stand in the way. */
function sentence(pr: PullRequestRecord, blockers: string[]): string {
  if (pr.state === "merged") return "This change is in your code now.";
  if (pr.state === "closed") return "It was closed without being added to your code.";
  const where = "The work is here. A pull request is the proposed change to your code.";
  if (pr.ci.status === "fail") return `${where} Its automatic checks failed.`;
  // The server says whether the project waits for checks: without them none is named.
  const waiting = [`#${pr.number} has pending CI`, `#${pr.number} has unknown CI`];
  return blockers.some((line) => waiting.includes(line)) ? `${where} Its automatic checks have not finished.` : where;
}

function checks(pr: PullRequestRecord): string {
  const word = pr.ci.status === "pass" ? "Passed" : pr.ci.status === "fail" ? "Failed" : "No result yet";
  return pr.ci.checks.length > 0 ? `${word}: ${pr.ci.checks.join(", ")}` : word;
}

function tested(pr: PullRequestRecord): string {
  if (!pr.qa || pr.qa.verdict === "none") return "Not tested yet";
  const result = pr.qa.verdict === "PASS" ? "Passed" : "Failed";
  return pr.stale ? `${result}, but it changed after that test` : `${result}, ${formatTime(pr.qa.at)}`;
}

/** One pull request: its number, state and link, one sentence, and the rest folded. */
function PullCard({ pr, headingId, blockers }: { pr: PullRequestRecord; headingId: string; blockers: string[] }) {
  const state = STATES[pr.state];
  return (
    <section class="pr-block" aria-labelledby={headingId}>
      <div class="pr-head">
        <Icon name="pull" />
        <h2 id={headingId}>Pull request #{pr.number}</h2>
        <StatusPill tone={state.tone}>{state.label}</StatusPill>
        {pr.url ? (
          <a class="btn pr-open" href={pr.url} target="_blank" rel="noreferrer noopener">
            Open on GitHub <Icon name="external" />
          </a>
        ) : null}
      </div>
      <p class="muted">{sentence(pr, blockers)}</p>
      <details>
        <summary>Details</summary>
        <dl class="pr-facts">
          <dt>Title</dt>
          <dd>{pr.title}</dd>
          <dt>Version</dt>
          <dd class="mono">{shortSha(pr.head_sha) || "not given"}</dd>
          <dt>Automatic checks</dt>
          <dd>{checks(pr)}</dd>
          <dt>Test of this pull request</dt>
          <dd>{tested(pr)}</dd>
        </dl>
      </details>
    </section>
  );
}

function LinkForm({ onLink }: { onLink: (number: number) => Promise<void> }) {
  const [prNumber, setPrNumber] = useState("");
  const [linkError, setLinkError] = useState<string | null>(null);
  return (
    <details class="pr-link">
      <summary>Link a pull request</summary>
      <form
        class="cluster"
        onSubmit={(event) => {
          event.preventDefault();
          const number = Number(prNumber);
          if (!Number.isInteger(number) || number <= 0) {
            setLinkError("Enter the pull request number.");
            return;
          }
          setLinkError(null);
          void onLink(number).catch((err: unknown) => {
            setLinkError(err instanceof Error ? err.message : "Could not link the pull request.");
          });
        }}
      >
        <label class="field">
          <span>Pull request number</span>
          <input inputMode="numeric" value={prNumber} onInput={(event) => setPrNumber(event.currentTarget.value)} />
        </label>
        <button type="submit" class="btn">
          Link pull request
        </button>
        {linkError ? <p class="field-error">{linkError}</p> : null}
      </form>
    </details>
  );
}

export function PrTable({
  phase,
  records,
  error,
  asOf,
  onRetry,
  onLink,
  sayWhy = true,
}: {
  phase: LoadPhase;
  records: PullRequestRecords | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  /** Absent on a finished task, where nothing is linked or approved any more. */
  onLink?: (number: number) => Promise<void>;
  /** False where the decision box already says why approval is blocked. */
  sayWhy?: boolean;
}) {
  const prs = records?.prs ?? [];
  const failed = (
    <ErrorState
      title={`Could not load the pull request${error ? ` (${error})` : ""}.`}
      message="You cannot decide until it loads."
      asOf={asOf}
      onRetry={onRetry}
    />
  );

  if (!records && (phase === "loading" || phase === "error")) {
    return (
      <section class="pr-block" aria-labelledby="pr-heading">
        <h2 id="pr-heading">Pull request</h2>
        {phase === "loading" ? <LoadingState label="Loading the pull request…" /> : failed}
      </section>
    );
  }

  const whys = blocked(records, "", "").map((item) => item.why);
  return (
    <div class="pr-list">
      {phase === "error" ? failed : null}
      {prs.length === 0 ? (
        <section class="pr-block" aria-labelledby="pr-heading">
          <div class="pr-head">
            <Icon name="pull" />
            <h2 id="pr-heading">Pull request</h2>
          </div>
          <p class="muted">
            No pull request is linked to this task.{onLink ? " You can approve the result without one." : ""}
          </p>
        </section>
      ) : (
        prs.map((pr, index) => (
          <PullCard
            key={pr.number}
            pr={pr}
            headingId={index === 0 ? "pr-heading" : `pr-heading-${pr.number}`}
            blockers={records?.gate2_blockers ?? []}
          />
        ))
      )}
      {sayWhy && onLink && whys.length > 0 ? (
        <p class="banner banner--warn">▲ You cannot approve the result yet: {whys.join("; ")}.</p>
      ) : null}
      {onLink ? <LinkForm onLink={onLink} /> : null}
    </div>
  );
}
