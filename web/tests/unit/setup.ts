// The unit tests read the commerce demo's results; its departments' titles come from the
// organisation the page would load (design note 145, B145.36), here the fixture's.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { rememberTitles, type Titled } from "../../src/domain/titles";

const organisation = JSON.parse(
  readFileSync(join(__dirname, "..", "fixtures", "scenarios", "organisation.json"), "utf8"),
) as { readonly departments: readonly Titled[] };
rememberTitles(organisation.departments);
