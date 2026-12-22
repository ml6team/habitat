// Workspace names as runs recorded them and as the page shows them, mirroring
// `habitat_core.names` (note 126, amendment of 22 Oct 2026). Pure.

const RETIRED_NAMES: Readonly<Record<string, string>> = { "tau-town": "commerce-demo" };

/** The workspace's current name for a name a run recorded. */
export function workspaceName(name: string): string {
  return RETIRED_NAMES[name] ?? name;
}
