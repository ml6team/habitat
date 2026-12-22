"""The checks on `traces.query` (design note 159 §4, B159.25): exactly one SELECT.

The check reads the statement's words outside its literals, quoted names and comments. It is
the first of three walls: the servers also run every statement in a read-only transaction,
as a role that may select from the contract's views and nothing else.
"""

import re
from dataclasses import dataclass

# A statement that writes inside a SELECT: a data-changing WITH, SELECT INTO, a row lock.
WRITES = ("insert", "update", "delete", "merge", "truncate", "into")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DOLLAR = re.compile(r"\$[A-Za-z_]*\$")


@dataclass(frozen=True)
class Refused:
    """Why a request is not answered."""

    reason: str


def bare(sql: str) -> str:
    """The statement with every literal, quoted name and comment replaced by a space, so only
    its own words and punctuation are left."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        two = sql[i : i + 2]
        tag = _DOLLAR.match(sql, i)
        if two == "--":
            end = sql.find("\n", i)
            i = n if end < 0 else end
        elif two == "/*":
            end = sql.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif sql[i] in "'\"":
            # A backslash is no escape here (standard strings): reading one as an escape
            # could hide the end of a literal, and with it a second statement.
            quote = sql[i]
            i += 1
            while i < n:
                if sql[i] == quote and sql[i + 1 : i + 2] == quote:
                    i += 2
                elif sql[i] == quote:
                    break
                else:
                    i += 1
            i += 1
        elif tag is not None:
            end = sql.find(tag.group(), tag.end())
            i = n if end < 0 else end + len(tag.group())
        else:
            out.append(sql[i])
            i += 1
            continue
        out.append(" ")
    return "".join(out)


def one_select(sql: str) -> str | Refused:
    """B159.25: the statement, without its closing semicolon, when it is exactly one SELECT
    (a WITH that only reads is one); otherwise why it is refused."""
    text = sql.strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    plain = bare(text).strip()
    if not plain:
        return Refused("the query is empty")
    if ";" in plain:
        return Refused("a query is one statement; this holds more than one")
    words = [w.lower() for w in _WORD.findall(plain)]
    if not words or words[0] not in ("select", "with"):
        return Refused("a query is one SELECT (or a WITH that ends in one)")
    for word in WRITES:
        if word in words:
            return Refused(f"a query only reads; this one holds {word.upper()}")
    return text
