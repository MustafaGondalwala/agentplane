import { useState } from "preact/hooks";
import { sendBackApproval } from "../api/client";
import type { MasterDidItem, ProjectSummary, SendBackResult } from "../api/types";
import { formatTime, projectHref } from "../format";
import "../styles/master-did.css";
import { Dialog } from "./Dialog";

/** What the master approved in the last week, each with a way to take it back. */
export function MasterDid({
  projects,
  onDone,
  send = sendBackApproval,
}: {
  projects: ProjectSummary[];
  onDone: () => void;
  send?: (projectId: string, gateId: string, note: string) => Promise<SendBackResult | void>;
}) {
  const [asked, setAsked] = useState<MasterDidItem | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [revertUrl, setRevertUrl] = useState<string | null>(null);
  const items = projects
    .flatMap((project) => project.master_did ?? [])
    .sort((a, b) => b.at.localeCompare(a.at));
  if (items.length === 0) return null;

  async function sendBack(item: MasterDidItem, note: string) {
    setFailed(null);
    try {
      const answer = await send(item.project, item.gate_id, note);
      setAsked(null);
      setNotice(answer?.revert_note ?? null);
      setRevertUrl(answer?.revert?.url ?? null);
      onDone();
    } catch (err) {
      setFailed(err instanceof Error ? err.message : "Could not send it back.");
    }
  }

  return (
    <section aria-labelledby="master-did-heading">
      <h2 id="master-did-heading">
        {items.some((item) => item.what === "merge") ? "Approvals and merges" : "Approvals"} ({items.length})
      </h2>
      {notice ? <p role="status">{notice}</p> : null}
      {revertUrl ? (
        <p role="status">
          <a href={revertUrl}>Revert pull request</a>
        </p>
      ) : null}
      <ul class="master-did">
        {items.map((item) => (
          <li key={`${item.gate_id}-${item.what}`}>
            <span>
              {item.what === "merge" ? (
                <>
                  Merged: <a href={projectHref(item.project, "tasks", item.task_id)}>{item.title}</a>
                  {item.files ? ` (${item.files} ${item.files === 1 ? "file" : "files"})` : ""}.
                  {item.reviewed_by ? ` Reviewed by ${item.reviewed_by}` : ""}
                  {item.tested_by ? `, tested by ${item.tested_by}` : ""}.
                </>
              ) : (
                <>
                  Approved the {item.what}:{" "}
                  <a href={projectHref(item.project, "tasks", item.task_id)}>{item.title}</a>
                </>
              )}{" "}
              · project {item.project} · {item.by} · {formatTime(item.at)}
              {item.sent_back ? " · sent back" : ""}
              {item.revert_note ? ` · ${item.revert_note}` : ""}
            </span>
            {item.can_send_back ? (
              <button
                type="button"
                class="btn"
                aria-label={`Send back ${item.title}`}
                onClick={() => {
                  setFailed(null);
                  setAsked(item);
                }}
              >
                Send back
              </button>
            ) : null}
          </li>
        ))}
      </ul>
      {asked ? (
        <Dialog
          title={`Send back the ${asked.what}`}
          description={
            asked.what === "plan"
              ? `${asked.title} goes back to planning. Say why.`
              : asked.what === "merge"
                ? `A revert pull request will open for ${asked.title}. Main is not rewritten. Say why.`
                : `${asked.title} goes back to its worker. Say why.`
          }
          confirmLabel="Send back"
          tone="danger"
          note="required"
          error={failed}
          pending={false}
          onCancel={() => setAsked(null)}
          onConfirm={(note) => void sendBack(asked, note)}
        />
      ) : null}
    </section>
  );
}
