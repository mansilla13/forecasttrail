"""Store-level checks reusable by every WP that writes to the graph.

`temporal_properties` discovers every stored property whose value is temporal (DATE, LOCAL
DATETIME, ZONED DATETIME, times, lists of those) on nodes and relationships;
`non_date_temporals` returns the ones that are not plain Cypher DATE. Dates must be DATE: a
LOCAL DATETIME compared with a `date` parameter (e.g. `$launch` in analog SEARCH filters)
silently matches nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

import relate

from forecasttrail.graph.queries import run_query

# Date properties the design doc defines; they must be DATE on every node of the label (checked
# only where the label has nodes: a base-only store has no Cycle). Later WPs append here.
DATE_PROPERTIES: tuple[tuple[str, str], ...] = (
    ("Product", "first_sale"),
    ("Product", "curve_complete"),
    ("Week", "start"),
    ("Cycle", "as_of"),
)
DATE_TYPE = "DATE NOT NULL"


@dataclass(frozen=True)
class PropertyType:
    kind: str  # "node" or "relationship"
    owner: str  # label or relationship type
    key: str
    value_type: str  # valueType() result, e.g. 'DATE NOT NULL'
    n: int


def _is_temporal(value_type: str) -> bool:
    t = value_type.upper()
    return ("DATE" in t or "TIME" in t) and "DURATION" not in t


def property_types(conn: relate.Connection) -> list[PropertyType]:
    """Every (label/type, key, stored value type) on nodes and relationships, with counts."""
    out = [
        PropertyType("node", r["label"], r["key"], r["value_type"], int(r["n"]))
        for r in run_query(conn, "meta/node_property_types")
    ]
    out += [
        PropertyType("relationship", r["type"], r["key"], r["value_type"], int(r["n"]))
        for r in run_query(conn, "meta/rel_property_types")
    ]
    return out


def temporal_properties(conn: relate.Connection) -> list[PropertyType]:
    return [p for p in property_types(conn) if _is_temporal(p.value_type)]


def non_date_temporals(conn: relate.Connection) -> list[PropertyType]:
    """Temporal properties stored as anything but a plain DATE (should be empty)."""
    return [p for p in temporal_properties(conn) if p.value_type != DATE_TYPE]
