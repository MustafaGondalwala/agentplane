import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

export function Dialog({
  title,
  description,
  confirmLabel,
  tone,
  note,
  error,
  pending,
  onCancel,
  onConfirm,
  children,
}: {
  title: string;
  description: string;
  confirmLabel: string;
  tone: "primary" | "danger";
  note: "required" | "optional" | "none";
  error: string | null;
  pending: boolean;
  onCancel: () => void;
  onConfirm: (note: string) => void;
  children?: ComponentChildren;
}) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const [text, setText] = useState("");
  const noteMissing = note === "required" && text.trim().length === 0;

  useEffect(() => {
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    cancelRef.current?.focus();
    return () => {
      openerRef.current?.focus();
    };
  }, []);

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      onCancel();
      return;
    }
    if (event.key !== "Tab") return;
    const root = dialogRef.current;
    if (!root) return;
    const items = Array.from(
      root.querySelectorAll<HTMLElement>("button, [href], input, select, textarea"),
    ).filter((el) => !el.hasAttribute("disabled"));
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return (
    <div class="dialog-backdrop">
      <div
        class="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="dialog-title"
        ref={dialogRef}
        onKeyDown={onKeyDown}
      >
        <h2 id="dialog-title">{title}</h2>
        <p>{description}</p>
        {children}
        {note !== "none" ? (
          <label class="field">
            <span>{note === "required" ? "Note (required)" : "Note (optional)"}</span>
            <textarea value={text} onInput={(event) => setText(event.currentTarget.value)} rows={3} />
          </label>
        ) : null}
        {error ? (
          <p class="field-error" role="alert">
            {error}
          </p>
        ) : null}
        <div class="dialog-actions">
          <button type="button" class="btn" ref={cancelRef} onClick={onCancel} disabled={pending}>
            Cancel
          </button>
          <button
            type="button"
            class={tone === "danger" ? "btn btn--danger" : "btn btn--primary"}
            disabled={pending || noteMissing}
            onClick={() => onConfirm(text.trim())}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
