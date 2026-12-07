"""WP8 lean export: which stored properties does the project read? (`ft audit-properties`)

For every (label or relationship type, property) in a store, find the references:
- **Cypher** (queries/**/*.cypher, goldens excluded): accesses `v.key` and inline maps
  `(v:Label {key: ...})` / `[v:TYPE {key: ...}]`, resolved to the label/type bound to `v` in the
  same file. An access is a *write* when it is the target of `SET v.key =` or sits in a
  MERGE/CREATE pattern; everything else is a *read*. Accesses on a variable bound without a
  label (e.g. `-[:FOR]->(p)`) are *unresolved*: they count for every owner that has the key.
  Variables bound by `AS x` (UNWIND rows, WITH values) are not entities and are skipped.
- **Cypher in Python**: the same scan over the Cypher strings in tests/**/*.py (tests that read
  or check store contents) and src/forecasttrail/agent/**/*.py.
- **Mentions**: agent tools and viewer code quoting the key (`"key"` / `'key'`; code reads the
  store only through named queries, so a quoted key is a query column: it is attributed to the
  owners with a resolved Cypher read of that key, else to every owner of the key), and lines of
  docs/plan.md section 3 (the frozen query contracts) naming both the owner and the key.
  Goldens are not scanned: each golden is the output of a query whose reads are already
  resolved above, and the goldens are re-run on the lean export.

A property may be dropped from the export only if it has no Cypher read (resolved or unresolved)
and no mention. The drop list itself lives in settings.toml `[export] drop_properties`.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import relate

from forecasttrail.config import ROOT
from forecasttrail.graph.queries import run_query

_COMMENT = re.compile(r"//[^\n]*")
_NODE = re.compile(r"\(\s*(\w*)\s*:\s*`?(\w+)`?")
_REL = re.compile(r"\[\s*(\w*)\s*:\s*`?(\w+)`?")
_INLINE = re.compile(r"[(\[]\s*\w*\s*:\s*`?(\w+)`?[^{)\]]*\{([^}]*)\}")
_MAP_KEY = re.compile(r"(\w+)\s*:")
_ALIAS = re.compile(r"\bAS\s+(\w+)", re.IGNORECASE)
_ACCESS = re.compile(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)\b")
_CLAUSE = re.compile(
    r"\b(SET|WHERE|RETURN|WITH|OPTIONAL MATCH|MATCH|MERGE|CREATE|UNWIND|ORDER BY|REMOVE|DELETE|"
    r"SEARCH|FOR|ON)\b",
    re.IGNORECASE,
)

Owner = str  # label or relationship type
Prop = tuple[Owner, str]


@dataclass
class PropertyRefs:
    owner: Owner
    key: str
    kind: str  # "node" | "rel"
    value_type: str
    n: int
    reads: set[str] = field(default_factory=set)
    unresolved: set[str] = field(default_factory=set)
    writes: set[str] = field(default_factory=set)
    mentions: set[str] = field(default_factory=set)

    @property
    def name(self) -> str:
        return f"{self.owner}.{self.key}"

    @property
    def referenced(self) -> bool:
        return bool(self.reads or self.unresolved or self.mentions)

    @property
    def status(self) -> str:
        if self.reads or self.unresolved:
            return "read"
        return "mentioned" if self.mentions else "unreferenced"


@dataclass
class CypherRefs:
    reads: dict[Prop, set[str]] = field(default_factory=lambda: defaultdict(set))
    writes: dict[Prop, set[str]] = field(default_factory=lambda: defaultdict(set))
    unresolved: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )  # key -> files


def _clause_before(text: str, pos: int) -> str:
    last = ""
    for m in _CLAUSE.finditer(text, 0, pos):
        last = m.group(1).upper()
    return last


def scan_cypher(text: str, name: str, refs: CypherRefs) -> None:
    """Add the property references of one query file to `refs`."""
    text = _COMMENT.sub("", text)
    bound: dict[str, set[str]] = defaultdict(set)
    for rx in (_NODE, _REL):
        for m in rx.finditer(text):
            if m.group(1):
                bound[m.group(1)].add(m.group(2))
    for m in _INLINE.finditer(text):
        target = (
            refs.writes if _clause_before(text, m.start()) in {"MERGE", "CREATE"} else refs.reads
        )
        for key in _MAP_KEY.findall(m.group(2)):
            target[(m.group(1), key)].add(name)
    aliases = set(_ALIAS.findall(text)) - set(
        bound
    )  # UNWIND/WITH values (rows, maps), not entities
    for m in _ACCESS.finditer(text):
        var, key = m.groups()
        if var in aliases or text[m.start() - 1 : m.start()] == "$":
            continue
        is_write = _clause_before(text, m.start()) == "SET" and re.match(
            r"\s*=(?!=)", text[m.end() :]
        )
        if var in bound:
            target = refs.writes if is_write else refs.reads
            for owner in bound[var]:
                target[(owner, key)].add(name)
        elif not is_write:
            refs.unresolved[key].add(name)


def scan_queries(queries_dir: Path, root: Path = ROOT) -> CypherRefs:
    """Cypher files under queries/ plus the Cypher strings in tests and agent code."""
    refs = CypherRefs()
    files = sorted(queries_dir.rglob("*.cypher"))
    files += sorted((root / "tests").rglob("*.py"))
    files += sorted((root / "src" / "forecasttrail" / "agent").rglob("*.py"))
    for path in files:
        scan_cypher(path.read_text(encoding="utf-8"), _rel(path, root), refs)
    return refs


def _rel(path: Path, root: Path) -> str:
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def plan_contracts(root: Path = ROOT) -> str:
    """docs/plan.md section 3 (contracts frozen at the seam)."""
    text = (root / "docs" / "plan.md").read_text(encoding="utf-8")
    start = text.find("## 3.")
    end = text.find("\n## 4.", start)
    return text[start:end] if start >= 0 else ""


def find_mentions(
    props: Iterable[Prop], root: Path = ROOT, read_owners: dict[str, set[str]] | None = None
) -> dict[Prop, set[str]]:
    """Mentions per property. Code reaches the store only through named queries, so a quoted key
    in code is a query column: it counts for the owners with a resolved Cypher read of that key
    (`read_owners`), or, if no owner has one, for every owner of the key (conservative)."""
    read_owners = read_owners or {}
    src = root / "src" / "forecasttrail"
    code = sorted((src / "agent").rglob("*.py"))
    code += [src / "graph" / "viewer_json.py", root / "viewer" / "app.js"]
    texts = [(_rel(p, root), p.read_text(encoding="utf-8")) for p in code if p.is_file()]
    plan = plan_contracts(root).splitlines()
    out: dict[Prop, set[str]] = defaultdict(set)
    for owner, key in props:
        quoted = re.compile(rf"""["']{re.escape(key)}["']""")
        word_key = re.compile(rf"\b{re.escape(key)}\b")
        word_owner = re.compile(rf"\b{re.escape(owner)}\b")
        readers = read_owners.get(key)
        for name, text in texts:
            if quoted.search(text) and (not readers or owner in readers):
                out[(owner, key)].add(name)
        if any(word_key.search(ln) and word_owner.search(ln) for ln in plan):
            out[(owner, key)].add("docs/plan.md §3")
    return out


def audit(conn: relate.Connection, queries_dir: Path, root: Path = ROOT) -> list[PropertyRefs]:
    """Every stored property with its references, sorted by (kind, owner, key)."""
    found: dict[Prop, PropertyRefs] = {}
    for kind, query, col in (
        ("node", "meta/node_property_types", "label"),
        ("rel", "meta/rel_property_types", "type"),
    ):
        for r in run_query(conn, query):
            prop = (r[col], r["key"])
            if prop in found:  # several value types: keep the first, add counts
                found[prop].n += int(r["n"])
                continue
            found[prop] = PropertyRefs(r[col], r["key"], kind, r["value_type"], int(r["n"]))
    refs = scan_queries(queries_dir, root)
    read_owners: dict[str, set[str]] = defaultdict(set)
    for owner, key in refs.reads:
        read_owners[key].add(owner)
    mentions = find_mentions(found, root, read_owners)
    for prop, item in found.items():
        item.reads = set(refs.reads.get(prop, set()))
        item.writes = set(refs.writes.get(prop, set()))
        item.unresolved = set(refs.unresolved.get(prop[1], set()))
        item.mentions = mentions.get(prop, set())
    return sorted(found.values(), key=lambda p: (p.kind, p.owner, p.key))


def parse_drop_list(names: Iterable[str]) -> list[Prop]:
    out = []
    for name in names:
        owner, sep, key = name.partition(".")
        if not sep or not owner or not key:
            raise ValueError(f"drop_properties entries are 'Owner.key', got {name!r}")
        out.append((owner, key))
    return out


def drop_conflicts(items: Iterable[PropertyRefs], drop: Iterable[Prop]) -> list[str]:
    """Drop-list entries that are referenced (or not in the store): must be empty to export."""
    by_prop = {(i.owner, i.key): i for i in items}
    problems = []
    for prop in drop:
        item = by_prop.get(prop)
        if item is None:
            problems.append(f"{prop[0]}.{prop[1]} is not in the store")
        elif item.referenced:
            refs = sorted(item.reads | item.unresolved | item.mentions)
            problems.append(f"{item.name} is referenced by {', '.join(refs)}")
    return problems
