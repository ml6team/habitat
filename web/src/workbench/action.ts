// Design note 147 §3 (B147.8, B147.24): an action in plain words. A call of a tool the
// workspace's policy names reads as the tool's title and its main arguments, and says "cannot
// be undone" exactly when the policy calls it an irreversible write. A tool the policy does
// not name reads as its own name and makes no claim. Pure.

export interface Called {
  readonly tool?: string | null;
  readonly title?: string | null;
  readonly arguments?: Readonly<Record<string, unknown>> | null;
  /** False for an irreversible write, true for other tools the policy names, none when it
   * names none (note 150 §6). */
  readonly undoable?: boolean | null;
  readonly failed?: boolean;
}

export interface ActionWords {
  /** The tool's title, else its own name. */
  readonly what: string;
  /** Its main arguments, or empty. */
  readonly with: string;
  /** "Cancel the whole reservation: 5BGGWZ". */
  readonly line: string;
  /** Whether the policy names the tool. */
  readonly named: boolean;
  readonly cannotBeUndone: boolean;
  readonly failed: boolean;
}

export const CANNOT_BE_UNDONE = "cannot be undone";

/** How many arguments a line names, and how long one may be. */
const MAIN_ARGUMENTS = 3;
const ARGUMENT_LENGTH = 48;

function scalar(value: unknown): string | null {
  if (typeof value === "string") return value.trim() === "" ? null : value.trim();
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return null;
}

/** A call's main arguments: its plain values in the order recorded, the first three, a long
 * one cut. A list or a record is no main argument: the trace shows it whole. */
export function mainArguments(given: Readonly<Record<string, unknown>> | null | undefined): string {
  const values = Object.values(given ?? {}).flatMap((value) => {
    const text = scalar(value);
    return text === null ? [] : [text];
  });
  return values
    .slice(0, MAIN_ARGUMENTS)
    .map((text) =>
      text.length > ARGUMENT_LENGTH ? `${text.slice(0, ARGUMENT_LENGTH - 1)}…` : text,
    )
    .join(", ");
}

export function actionWords(call: Called): ActionWords {
  const title = call.title?.trim() ?? "";
  const named = title !== "";
  const what = named ? title : (call.tool ?? "a tool");
  const withWords = mainArguments(call.arguments);
  return {
    what,
    with: withWords,
    line: withWords === "" ? what : `${what}: ${withWords}`,
    named,
    cannotBeUndone: named && call.undoable === false,
    failed: call.failed === true,
  };
}
