import type { ComponentChildren } from "preact";
import { useContext } from "preact/hooks";
import { SignedOutBox, SignedOutContext } from "./states";

/**
 * The top of every page: its title, then one plain sentence that says what is happening, with an
 * optional line that says what you can do.
 */
export function PageHeader({
  title,
  sentence,
  hint,
  tone = "calm",
  children,
}: {
  title: ComponentChildren;
  sentence: string;
  hint?: string;
  tone?: "decide" | "wait" | "calm" | "done";
  children?: ComponentChildren;
}) {
  const signedOut = useContext(SignedOutContext)?.signedOut;
  return (
    <>
      <header class="page-header">
        <h1 class="page-title">{title}</h1>
        <div class={`page-intro page-intro--${tone}`}>
          <p class="page-sentence">{sentence}</p>
          {hint ? <p class="page-hint">{hint}</p> : null}
        </div>
        {children}
      </header>
      {signedOut ? <SignedOutBox asOf={signedOut.asOf} /> : null}
    </>
  );
}
