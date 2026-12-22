// Design note 145 §2f (B145.36): a department's title and a process's title come from data, the
// organisation the page loads and the departments the run records, never from a table in the
// code. The page remembers the titles it has read; a department it has not read reads as its id,
// a process as its id in words ("first_step" is "First step").

const remembered = new Map<string, string>();

export interface Titled {
  readonly id: string;
  readonly name?: string | null;
  readonly title?: string | null;
}

/** Remembers each department's title (its name when it has none). */
export function rememberTitles(departments: readonly Titled[]): void {
  for (const d of departments) {
    const title = d.title ?? d.name ?? null;
    if (title) remembered.set(d.id, title);
  }
}

/** The department's title as the organisation names it, else its id. */
export function departmentTitle(id: string): string {
  return remembered.get(id) ?? id;
}

/** An id in words: underscores as spaces, the first letter capital. */
export function idInWords(id: string): string {
  const spaced = id.replace(/[_-]+/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}
