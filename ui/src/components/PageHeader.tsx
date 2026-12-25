import type { ComponentChildren } from "preact";

/**
 * The top of every page: its title, then one plain sentence that says what is happening, with an
 * optional line that says what you can do.
 */
export function PageHeader({
  title,
  sentence,
  hint,
  children,
}: {
  title: ComponentChildren;
  sentence: string;
  hint?: string;
  children?: ComponentChildren;
}) {
  return (
    <header class="page-header">
      <h1 class="page-title">{title}</h1>
      <div class="page-intro">
        <p class="page-sentence">{sentence}</p>
        {hint ? <p class="page-hint">{hint}</p> : null}
      </div>
      {children}
    </header>
  );
}
