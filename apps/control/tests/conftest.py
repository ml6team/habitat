"""The suite's store: `HABITAT_STORE` defaults to `postgres` (20 Nov 2026), and the
tests written before it play on the file store they were written for. A test that plays on
another store names it in its own settings or injects its stores (`shell.stores.injected`)."""

import os

os.environ["HABITAT_STORE"] = "files"
