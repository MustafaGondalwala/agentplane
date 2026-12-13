import { Fragment } from "preact";
import { useState } from "preact/hooks";
import { formatTime, shortSha } from "../format";
import type { LoadPhase, PullRequestRecord, PullRequestRecords } from "../api/types";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "./states";

function ciLabel(status: PullRequestRecord["ci"]["status"]): string {
  if (status === "pass") return "✓ pass";
  if (status === "fail") return "▲ fail";
  return "● running";
}

function reviewLabel(pr: PullRequestRecord): string {
  const latest = pr.reviews[pr.reviews.length - 1];
  if (!latest) return "· waiting";
  const head = shortSha(latest.head_sha);
  if (latest.verdict === "approved") return `✓ approved on ${head}`;
  return `▲ changes on ${head}`;
}

function qaLabel(pr: PullRequestRecord): string {
  if (pr.stale && pr.qa && pr.qa.verdict !== "none") {
    return `▲ stale (${pr.qa.verdict} on ${shortSha(pr.qa.head_sha)}, head now ${shortSha(pr.head_sha)})`;
  }
  if (!pr.qa || pr.qa.verdict === "none") {
    return pr.state === "draft" ? "· waiting" : "▲ none";
  }
  const mark = pr.qa.verdict === "PASS" ? "✓" : "▲";
  return `${mark} ${pr.qa.verdict} on ${shortSha(pr.qa.head_sha)}`;
}

function toneFor(text: string): "ok" | "warn" | "danger" | "info" | "neutral" {
  if (text.startsWith("✓")) return "ok";
  if (text.startsWith("▲")) return "warn";
  if (text.startsWith("●")) return "info";
  return "neutral";
}

export function PrTable({
  phase,
  records,
  error,
  asOf,
  onRetry,
  onLink,
}: {
  phase: LoadPhase;
  records: PullRequestRecords | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  onLink?: (number: number) => Promise<void>;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const [prNumber, setPrNumber] = useState("");
  const [linkError, setLinkError] = useState<string | null>(null);
  const prs = records?.prs ?? [];
  const passCount = prs.filter((pr) => pr.qa?.verdict === "PASS" && !pr.stale).length;

  if (phase === "loading" && !records) {
    return (
      <section class="pr-block" aria-labelledby="pr-heading">
        <h2 id="pr-heading">Gate 2 · Pull requests</h2>
        <LoadingState label="Loading review records…" />
      </section>
    );
  }
  if (phase === "error" && !records) {
    return (
      <section class="pr-block" aria-labelledby="pr-heading">
        <h2 id="pr-heading">Gate 2 · Pull requests</h2>
        <ErrorState
          title={`Could not load review records${error ? ` (${error})` : ""}.`}
          message="Gate decision is disabled until the records load."
          asOf={asOf}
          onRetry={onRetry}
        />
      </section>
    );
  }

  return (
    <section class="pr-block" aria-labelledby="pr-heading">
      <h2 id="pr-heading">
        Gate 2 · Pull requests ({prs.length} linked, {passCount} with a current QA PASS)
      </h2>
      {phase === "error" ? (
        <ErrorState
          title={`Could not load review records${error ? ` (${error})` : ""}.`}
          message="Gate decision is disabled until the records load."
          asOf={asOf}
          onRetry={onRetry}
        />
      ) : null}
      {prs.length === 0 ? (
        <EmptyState title="No pull request is linked to this task. Link a PR with agentplane task link-pr or ask the author to open one. Gate 2 can be approved without one." />
      ) : (
        <div class="table-wrap">
          <table class="data-table">
            <caption>Pull request review records. Each verdict names the head SHA it belongs to.</caption>
            <thead>
              <tr>
                <th scope="col">PR</th>
                <th scope="col">Title</th>
                <th scope="col">State</th>
                <th scope="col">Head</th>
                <th scope="col">CI</th>
                <th scope="col">Review</th>
                <th scope="col">QA</th>
              </tr>
            </thead>
            <tbody>
              {prs.map((pr) => {
                const expanded = open === pr.number;
                const review = reviewLabel(pr);
                const qa = qaLabel(pr);
                const ci = ciLabel(pr.ci.status);
                return (
                  <Fragment key={pr.number}>
                    <tr>
                      <th scope="row">
                        <button
                          type="button"
                          class="btn btn--ghost"
                          aria-expanded={expanded}
                          onClick={() => setOpen(expanded ? null : pr.number)}
                        >
                          {expanded ? "▾" : "▸"} #{pr.number}
                        </button>
                      </th>
                      <td data-label="Title">{pr.title}</td>
                      <td data-label="State">{pr.state}</td>
                      <td data-label="Head" class="mono">
                        {shortSha(pr.head_sha)}
                      </td>
                      <td data-label="CI">
                        <StatusPill tone={toneFor(ci)}>{ci}</StatusPill>
                      </td>
                      <td data-label="Review">
                        <StatusPill tone={toneFor(review)}>{review}</StatusPill>
                      </td>
                      <td data-label="QA">
                        <StatusPill tone={toneFor(qa)}>{qa}</StatusPill>
                      </td>
                    </tr>
                    {expanded ? (
                      <tr key={`${pr.number}-detail`}>
                        <td colSpan={7}>
                          <p>
                            PR #{pr.number} {pr.title} · {pr.state} · head {pr.head_sha}
                          </p>
                          <h3>Code review</h3>
                          {pr.reviews.length === 0 ? (
                            <p>No review on this head yet.</p>
                          ) : (
                            <ul>
                              {pr.reviews.map((reviewRow) => (
                                <li key={`${reviewRow.reviewer}-${reviewRow.at}`}>
                                  {reviewRow.reviewer} · {reviewRow.verdict.replace("_", " ")} · {formatTime(reviewRow.at)} ·
                                  on head {reviewRow.head_sha}
                                </li>
                              ))}
                            </ul>
                          )}
                          <h3>QA</h3>
                          <p>
                            {pr.qa
                              ? `${pr.qa.verdict} on head ${pr.qa.head_sha} · ${formatTime(pr.qa.at)}`
                              : "No verdict on this head yet."}
                            {pr.stale ? " Marked stale because the head moved." : ""}
                          </p>
                          <h3>Checks</h3>
                          <p>{pr.ci.checks.length > 0 ? pr.ci.checks.join(" · ") : ci}</p>
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {records && records.gate2_blockers.length > 0 ? (
        <p class="banner banner--warn">▲ Gate 2 cannot be approved yet: {records.gate2_blockers.join("; ")}</p>
      ) : null}
      {onLink ? (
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
            <input
              inputMode="numeric"
              value={prNumber}
              onInput={(event) => setPrNumber(event.currentTarget.value)}
            />
          </label>
          <button type="submit" class="btn">
            Link pull request
          </button>
          {linkError ? <p class="field-error">{linkError}</p> : null}
        </form>
      ) : null}
    </section>
  );
}
