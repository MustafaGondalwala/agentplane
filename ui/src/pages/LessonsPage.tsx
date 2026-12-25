import { useState } from "preact/hooks";
import { decideLesson, loadLessons, setMasterLessons } from "../api/client";
import type { KeptLesson, LessonsModel, LessonWaiting, LoadPhase } from "../api/types";
import { useRead } from "../api/useRead";
import { LessonsDone, ruleWords } from "../components/LessonsDone";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, LoadingState } from "../components/states";
import { useProject } from "../project-context";
import "../styles/lessons.css";

export interface LessonActions {
  onKeep: (id: string) => void;
  onDrop: (id: string, rule: string) => void;
  onUndo: (actionId: string) => void;
  onSwitch: (value: "on" | "off") => void;
}

function Waiting({
  lesson,
  dropRules,
  busy,
  onKeep,
  onDrop,
}: {
  lesson: LessonWaiting;
  dropRules: string[];
  busy: boolean;
  onKeep: (id: string) => void;
  onDrop: (id: string, rule: string) => void;
}) {
  const [rule, setRule] = useState("");
  return (
    <li class="card">
      <p class="lessons-title">{lesson.title}</p>
      {lesson.summary ? <p>{lesson.summary}</p> : null}
      <p class="muted">
        {lesson.yours ? "Only you can decide this one. " : ""}
        {lesson.status === "needs_review" ? "Its proof changed; check it again. " : ""}
        {lesson.evidence.length > 0 ? (
          <>
            Proof: <span class="mono">{lesson.evidence.join(", ")}</span>
          </>
        ) : (
          "No proof named."
        )}
      </p>
      <div class="lessons-actions">
        <button type="button" class="btn" disabled={busy} onClick={() => onKeep(lesson.id)}>
          Keep
        </button>
        <label>
          Drop because{" "}
          <select value={rule} onChange={(event) => setRule(event.currentTarget.value)}>
            <option value="">choose a reason</option>
            {dropRules.map((value) => (
              <option key={value} value={value}>
                {ruleWords(value)}
              </option>
            ))}
          </select>
        </label>
        <button type="button" class="btn btn--ghost" disabled={busy || !rule} onClick={() => onDrop(lesson.id, rule)}>
          Drop
        </button>
      </div>
    </li>
  );
}

function waitingForYou(model: LessonsModel): LessonWaiting[] {
  return model.master === "on" ? model.waiting.filter((lesson) => lesson.yours) : model.waiting;
}

function waitingForMaster(model: LessonsModel): LessonWaiting[] {
  return model.master === "on" ? model.waiting.filter((lesson) => !lesson.yours) : [];
}

function lessonsIntro(model: LessonsModel | null): { sentence: string; hint?: string } {
  if (!model) return { sentence: "These are the lessons your agents follow." };
  const count = waitingForYou(model).length;
  const sentence =
    count === 0
      ? "No lesson waits for you."
      : count === 1
        ? "1 lesson waits for you."
        : `${count} lessons wait for you.`;
  return {
    sentence,
    hint:
      model.master === "on"
        ? "The master keeps, merges and drops lessons. You see each one below."
        : "The master's lesson work is off. Only you decide.",
  };
}

function byModule(kept: KeptLesson[]): [string, KeptLesson[]][] {
  const groups = new Map<string, KeptLesson[]>();
  for (const lesson of kept) {
    const name = lesson.modules[0] ?? "general";
    groups.set(name, [...(groups.get(name) ?? []), lesson]);
  }
  return [...groups].sort(([a], [b]) => a.localeCompare(b));
}

export function LessonsView({
  phase,
  model,
  error,
  asOf,
  onRetry,
  busy,
  failed,
  onKeep,
  onDrop,
  onUndo,
  onSwitch,
}: {
  projectName: string;
  phase: LoadPhase;
  model: LessonsModel | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  busy: boolean;
  failed: string | null;
} & LessonActions) {
  return (
    <div class="stack lessons">
      <PageHeader title="Lessons" {...lessonsIntro(model)}>
        {model ? (
          <button
            type="button"
            class="btn btn--ghost"
            disabled={busy}
            onClick={() => onSwitch(model.master === "on" ? "off" : "on")}
          >
            {model.master === "on" ? "Stop the master sorting lessons" : "Let the master sort lessons"}
          </button>
        ) : null}
      </PageHeader>
      {phase === "loading" && !model ? <LoadingState label="Reading lessons" /> : null}
      {phase === "error" ? (
        <ErrorState title="Lessons could not be read." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {failed ? <p role="alert">Not changed: {failed}</p> : null}
      {model ? (
        <>
          <section aria-labelledby="lessons-waiting-heading">
            <h2 id="lessons-waiting-heading">Waits for you</h2>
            {waitingForYou(model).length === 0 ? (
              <p class="muted">No lesson waits.</p>
            ) : (
              <ul class="lessons-list">
                {waitingForYou(model).map((lesson) => (
                  <Waiting
                    key={lesson.id}
                    lesson={lesson}
                    dropRules={model.drop_rules}
                    busy={busy}
                    onKeep={onKeep}
                    onDrop={onDrop}
                  />
                ))}
              </ul>
            )}
          </section>
          {waitingForMaster(model).length > 0 ? (
            <section aria-labelledby="lessons-master-heading">
              <h2 id="lessons-master-heading">The master will sort these</h2>
              <ul class="lessons-list">
                {waitingForMaster(model).map((lesson) => (
                  <Waiting
                    key={lesson.id}
                    lesson={lesson}
                    dropRules={model.drop_rules}
                    busy={busy}
                    onKeep={onKeep}
                    onDrop={onDrop}
                  />
                ))}
              </ul>
            </section>
          ) : null}
          <LessonsDone title="Done in the last 7 days" done={model.done} busy={busy} onUndo={onUndo} />
          <section aria-labelledby="lessons-kept-heading">
            <h2 id="lessons-kept-heading">Kept</h2>
            {model.kept.length === 0 ? <p class="muted">No lesson is kept yet.</p> : null}
            {byModule(model.kept).map(([name, lessons]) => (
              <div key={name}>
                <h3>{name}</h3>
                <ul class="lessons-list">
                  {lessons.map((lesson) => (
                    <li key={lesson.id} class="card">
                      <p class="lessons-title">{lesson.title}</p>
                      <p class="muted">{lesson.summary}</p>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </section>
        </>
      ) : null}
    </div>
  );
}

export function LessonsPage() {
  const project = useProject();
  const read = useRead(`lessons:${project.id}`, () => loadLessons(project.id));
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  async function run(change: () => Promise<void>) {
    setBusy(true);
    setFailed(null);
    try {
      await change();
    } catch (err) {
      setFailed(err instanceof Error ? err.message : "Request failed");
    }
    setBusy(false);
    read.retry();
  }

  return (
    <LessonsView
      projectName={project.name}
      phase={read.phase}
      model={read.data}
      error={read.error}
      asOf={read.asOf}
      onRetry={read.retry}
      busy={busy}
      failed={failed}
      onKeep={(id) =>
        run(() => decideLesson(project.id, "keep", { id, rule: "useful", reason: "Kept on the dashboard." }))
      }
      onDrop={(id, rule) =>
        run(() => decideLesson(project.id, "drop", { id, rule, reason: "Dropped on the dashboard." }))
      }
      onUndo={(action_id) =>
        run(() => decideLesson(project.id, "undo", { action_id, reason: "Undone on the dashboard." }))
      }
      onSwitch={(value) => run(() => setMasterLessons(project.id, value))}
    />
  );
}
