import { useState } from "preact/hooks";
import { attachToTask, loadTaskFile, loadTaskFiles } from "../api/client";
import type { TaskFile, TaskFilePreview, TaskFiles } from "../api/types";
import { useRead } from "../api/useRead";
import { formatTime } from "../format";
import "../styles/files.css";

const MAX_BYTES = 5 * 1024 * 1024;
const TYPES = ".md,.txt,.png,.jpg,.pdf,.csv,.json";
/** A plan, review or test record that agentplane wrote itself; its name holds an internal code. */
const RECORD = /^(?:plan_v(\d+)|(code_review|qa_test)_rev_\w+)\.md$/;

/** The files people attached, and the records with a plain name each, oldest first. */
function sorted(files: TaskFile[]): { attached: TaskFile[]; records: Array<{ file: TaskFile; label: string }> } {
  const count = { code_review: 0, qa_test: 0 };
  const records = files
    .filter((file) => RECORD.test(file.name))
    .sort((a, b) => (a.modified ?? "").localeCompare(b.modified ?? ""))
    .map((file) => {
      const [, plan, kind] = RECORD.exec(file.name) ?? [];
      if (plan) return { file, label: `Plan ${plan}` };
      const of = kind === "qa_test" ? "qa_test" : "code_review";
      count[of] += 1;
      return { file, label: `${of === "qa_test" ? "Test" : "Review"} ${count[of]}` };
    });
  return { attached: files.filter((file) => !RECORD.test(file.name)), records };
}

export function sizeLabel(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** A name the server takes: a Mac screenshot has spaces in its name. */
function safeName(name: string): string {
  const safe = name.replace(/[^A-Za-z0-9._-]/g, "-");
  return /^[A-Za-z0-9]/.test(safe) ? safe : `file${safe}`;
}

async function base64Of(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = "";
  // In pieces: one call with millions of arguments overflows the stack.
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

export function Preview({ file }: { file: TaskFilePreview }) {
  if (file.text !== null) {
    return (
      <>
        <pre class="task-preview">{file.text}</pre>
        {file.truncated ? <p class="muted">Only the start of the file is shown.</p> : null}
      </>
    );
  }
  if (file.kind === "image" && file.base64) {
    const type = file.name.toLowerCase().endsWith(".png") ? "png" : "jpeg";
    return <img class="task-preview" src={`data:image/${type};base64,${file.base64}`} alt={file.name} />;
  }
  return <p class="muted">No preview for this type.</p>;
}

function FileRow({
  file,
  label,
  read,
}: {
  file: TaskFile;
  /** A plain name shown instead of the file name. */
  label?: string;
  read: (name: string) => Promise<TaskFilePreview>;
}) {
  const [shown, setShown] = useState<TaskFilePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  return (
    <li class="task-file">
      <div class="cluster">
        {label ? <span>{label}</span> : <span class="mono">{file.name}</span>}
        <span class="muted">
          {sizeLabel(file.size)}
          {file.modified ? ` · ${formatTime(file.modified)}` : ""}
        </span>
        {file.kind !== "other" ? (
          <button
            type="button"
            class="btn"
            aria-expanded={shown !== null}
            onClick={() => {
              setError(null);
              if (shown) setShown(null);
              else void read(file.name).then(setShown, () => setError("Could not open this file."));
            }}
          >
            {shown ? "Close" : "Open"}
          </button>
        ) : null}
      </div>
      {error ? <p class="banner banner--warn">{error}</p> : null}
      {shown ? <Preview file={shown} /> : null}
    </li>
  );
}

export function TaskFilesView({
  data,
  read,
  attach,
}: {
  data: TaskFiles;
  read: (name: string) => Promise<TaskFilePreview>;
  attach: (body: { name?: string; content_base64?: string; url?: string; title?: string }) => Promise<void>;
}) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  /** True when it was added. */
  const send = (body: Parameters<typeof attach>[0]) => {
    setError(null);
    return attach(body).then(
      () => true,
      (err: unknown) => {
        setError(err instanceof Error ? err.message : "Not added.");
        return false;
      },
    );
  };
  const { attached, records } = sorted(data.files);
  return (
    <section class="card task-files" aria-labelledby="files-heading">
      <h2 id="files-heading">Files and research</h2>
      {attached.length === 0 && data.links.length === 0 ? <p>Nothing attached yet.</p> : null}
      <ul>
        {data.links.map((link) => (
          <li key={`${link.url}-${link.at}`} class="task-file">
            <a href={link.url} target="_blank" rel="noreferrer noopener">{link.title}</a>
            <span class="muted">
              {" "}
              added by {link.by}
              {link.snapshot ? `, copy saved as ${link.snapshot}` : ""}
            </span>
          </li>
        ))}
        {attached.map((file) => (
          <FileRow key={file.name} file={file} read={read} />
        ))}
      </ul>
      {records.length > 0 ? (
        <details class="task-records">
          <summary>Plans, reviews and tests the agents wrote ({records.length})</summary>
          <ul>
            {records.map(({ file, label }) => (
              <FileRow key={file.name} file={file} label={label} read={read} />
            ))}
          </ul>
        </details>
      ) : null}
      <details>
        <summary>Add a file or a link</summary>
        <p class="muted">Up to 5 MB: md, txt, png, jpg, pdf, csv or json. Pictures are not scanned for secrets.</p>
        <label class="task-add">
          File
          <input
            type="file"
            accept={TYPES}
            onChange={(event) => {
              const input = event.currentTarget;
              const file = input.files?.[0];
              if (!file) return;
              input.value = "";
              if (file.size > MAX_BYTES) setError(`${file.name} is larger than 5 MB.`);
              else void base64Of(file).then((content) => send({ name: safeName(file.name), content_base64: content }));
            }}
          />
        </label>
        <form
          class="task-add"
          onSubmit={(event) => {
            event.preventDefault();
            void send({ url, title }).then((added) => {
              if (!added) return;
              setUrl("");
              setTitle("");
            });
          }}
        >
          <label>
            Link <input type="url" required value={url} onInput={(event) => setUrl(event.currentTarget.value)} />
          </label>
          <label>
            Title <input type="text" required value={title} onInput={(event) => setTitle(event.currentTarget.value)} />
          </label>
          <button type="submit" class="btn">Add link</button>
        </form>
        {error ? <p class="banner banner--warn" role="alert">{error}</p> : null}
      </details>
    </section>
  );
}

export function TaskFilesPanel({ projectId, taskId }: { projectId: string; taskId: string }) {
  const read = useRead(`task-files:${projectId}:${taskId}`, () => loadTaskFiles(projectId, taskId), () => null);
  if (!read.data) {
    return read.phase === "error" ? <p class="banner banner--warn">Could not load the files.</p> : null;
  }
  return (
    <TaskFilesView
      data={read.data}
      read={(name) => loadTaskFile(projectId, taskId, name)}
      attach={(body) => attachToTask(projectId, taskId, body).then(read.retry)}
    />
  );
}
