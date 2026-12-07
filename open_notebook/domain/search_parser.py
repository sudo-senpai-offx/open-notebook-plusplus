"""
Query parser for Batch A search — phrase search, boolean operators, wildcards.

Parses user-entered search queries into SurrealDB @@-compatible full-text
queries. SurrealDB's @@ operator supports AND/OR inside the match string
(@AND@, @OR@) and bare AND/OR outside. Quoted phrases are treated as
exact-match substrings. Wildcard (*) prefixes/suffixes map to SurrealDB
contains/regex matching where supported.

Grammar (simple, left-to-right):

    query   := term (operator term)*
    term    := PHRASE | WORD | WORD* | *WORD | *WORD*
    operator:= AND | OR (default AND)

Examples:
  "machine learning" AND neural    -> phrase + AND
  python OR javascript             -> OR
  deep*                            -> prefix wildcard
  *network                         -> suffix wildcard
  "large language model"           -> exact phrase
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class QueryTerm:
    """One parsed search term."""

    raw: str
    kind: str  # "phrase" | "word" | "prefix_wildcard" | "suffix_wildcard" | "contains_wildcard"
    value: str  # the searchable text (without quotes/wildcards)
    negated: bool = False


@dataclass
class ParsedQuery:
    """Result of parsing a raw user query."""

    terms: List[QueryTerm] = field(default_factory=list)
    operators: List[str] = field(default_factory=list)  # between terms: "AND"/"OR"
    is_phrase_only: bool = False


# ── Tokenizer ──────────────────────────────────────────────────────────────

# Matches: quoted phrases "..." | operators AND/OR | words | wildcards *
_TOKEN_RE = re.compile(
    r'''(?P<phrase>"[^"]*")          # double-quoted phrase
       |(?P<and>\bAND\b)             # AND operator (uppercase)
       |(?P<or>\bOR\b)               # OR operator (uppercase)
       |(?P<word>[^\s"&|]+)          # any non-whitespace, non-quote run
    ''',
    re.IGNORECASE | re.VERBOSE,
)


def parse_query(raw: str) -> ParsedQuery:
    """
    Parse a raw user query into a ParsedQuery.

    Args:
        raw: User-entered search string.

    Returns:
        ParsedQuery with terms and operators. Empty input yields an empty
        ParsedQuery (caller should treat as no-op).
    """
    raw = raw.strip()
    if not raw:
        return ParsedQuery()

    tokens = _TOKEN_RE.findall(raw)
    terms: List[QueryTerm] = []
    operators: List[str] = []
    last_was_operator = False

    for match in tokens:
        phrase, and_op, or_op, word = match

        if phrase:
            # Strip surrounding quotes
            value = phrase[1:-1]
            if not value:
                continue
            terms.append(QueryTerm(raw=phrase, kind="phrase", value=value))
            last_was_operator = False
        elif and_op:
            operators.append("AND")
            last_was_operator = True
        elif or_op:
            operators.append("OR")
            last_was_operator = True
        elif word:
            # Detect wildcard patterns
            kind, value = _classify_word(word)
            terms.append(QueryTerm(raw=word, kind=kind, value=value))
            last_was_operator = False
        # ignore empty matches

    # If operators list is longer than terms-1, trailing operators are dropped.
    # If terms outnumber operators+1, default operator is AND.
    while len(operators) < max(0, len(terms) - 1):
        operators.append("AND")

    return ParsedQuery(terms=terms, operators=operators[: max(0, len(terms) - 1)])


def _classify_word(word: str) -> tuple[str, str]:
    """
    Classify a word token and extract its searchable value.

    Returns (kind, value):
      - "prefix_wildcard": word starts with *, value = rest
      - "suffix_wildcard": word ends with *, value = rest
      - "contains_wildcard": word has * in middle, value = parts joined
      - "word": no wildcard, value = word
    """
    has_star = "*" in word

    if not has_star:
        return "word", word

    if word.startswith("*") and word.endswith("*") and len(word) > 2:
        return "contains_wildcard", word[1:-1]
    if word.startswith("*") and len(word) > 1:
        return "suffix_wildcard", word[1:]
    if word.endswith("*") and len(word) > 1:
        return "prefix_wildcard", word[:-1]

    # Lone * or ** — treat as plain word
    return "word", word


# ── SurrealQL query builders ──────────────────────────────────────────────

def to_surreal_fts(parsed: ParsedQuery, field: str = "text") -> str:
    """
    Convert a ParsedQuery into a SurrealDB WHERE clause fragment for @@.

    Supports:
      - phrase terms -> exact quoted match (wrapped in @@)
      - word terms -> @@ match
      - prefix wildcard -> regex / .* suffix
      - suffix wildcard -> regex prefix .*
      - contains wildcard -> regex .* mid .*
      - AND/OR operators between terms

    SurrealDB @@ supports AND/OR inside the match string via @AND@/@OR@,
    but mixing quoted phrases and wildcards in a single @@ is unreliable.
    We build one @@ per term and combine with SQL AND/OR outside.

    Returns a SQL fragment like:
      (text @@ "machine learning") AND (text @@ "neural")
    """
    if not parsed.terms:
        return f"{field} @@ ''"

    clauses: List[str] = []
    for term in parsed.terms:
        clauses.append(_term_to_fts(term, field))

    if not clauses:
        return f"{field} @@ ''"

    # Combine with operators (default AND between terms)
    result = clauses[0]
    for i, op in enumerate(parsed.operators):
        if i + 1 < len(clauses):
            result = f"({result}) {op} ({clauses[i + 1]})"

    return result


def _term_to_fts(term: QueryTerm, field: str) -> str:
    """Build a single @@ clause for a QueryTerm.

    Values are escaped for safe inclusion in SurrealQL string literals
    (single quotes doubled) and regex patterns (forward slashes escaped).
    """
    value = term.value

    if term.kind == "phrase":
        # Exact phrase match — escape single quotes for SurrealQL string literal
        safe = value.replace("'", "''")
        return f"{field} @@ '{safe}'"

    if term.kind == "word":
        safe = value.replace("'", "''")
        return f"{field} @@ '{safe}'"

    if term.kind == "prefix_wildcard":
        # value*  -> regex: ^value  (escape / for regex, ' for string)
        safe = value.replace("/", "\\/")
        return f"{field} ~ /^{safe}/"

    if term.kind == "suffix_wildcard":
        # *value  -> regex: value$
        safe = value.replace("/", "\\/")
        return f"{field} ~ /{safe}$/"

    if term.kind == "contains_wildcard":
        # *value* -> regex: .*value.*
        safe = value.replace("/", "\\/")
        return f"{field} ~ /.*{safe}.*/"

    # Fallback
    safe = value.replace("'", "''")
    return f"{field} @@ '{safe}'"


def to_search_hint(parsed: ParsedQuery) -> str:
    """Return a human-readable description of the parsed query for logging."""
    if not parsed.terms:
        return "empty"
    parts = []
    for i, term in enumerate(parsed.terms):
        if i > 0:
            op = parsed.operators[i - 1] if i - 1 < len(parsed.operators) else "AND"
            parts.append(f" {op} ")
        parts.append(f"{term.kind}:{term.value}")
    return "".join(parts)
