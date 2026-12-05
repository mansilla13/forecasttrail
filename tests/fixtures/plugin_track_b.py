"""pytest plugin (loaded by tests/conftest.py): Track B (WP6) fixtures.

- `leak_graph`: a hand-made store for leakage rules L-a and L-b (see LEAK_* below).
- `analog_slice`: a small real store (parquet slice, hashed embeddings) with validation and test
  launches plus older products they can match, for tuning-isolation and method tests.
"""

from __future__ import annotations

import zlib
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import numpy as np
import pytest
import relate

from forecasttrail.analog.method import Launch, iso_week_id, iso_week_plus
from forecasttrail.config import get_config, get_themes
from forecasttrail.graph import apply_schema, open_store, run_query, transaction
from forecasttrail.graph.build import BaseFrames, build_base, slice_frames

# ---------------------------------------------------------------- leakage fixture (L-a, L-b)

LEAK_DIMS = 4
LEAK_LAUNCH = date(2011, 3, 2)  # Wednesday of 2011-W09
LEAK_WEEK = iso_week_id(LEAK_LAUNCH)
LEAK_NEW = "N1"
# sku -> (description, launch_price, first_sale). curve_complete = first_sale + 8 weeks.
LEAK_PRODUCTS = {
    "N1": ("RED HEART MUG", 2.0, LEAK_LAUNCH),
    "A1": ("RED HEART CUP", 2.2, LEAK_LAUNCH - timedelta(weeks=8, days=1)),  # cc = launch - 1 d
    "E1": ("RED HEART JUG", 4.0, LEAK_LAUNCH - timedelta(weeks=8)),  # cc = launch (eligible)
    "L1": ("RED HEART BOWL", 2.0, LEAK_LAUNCH - timedelta(weeks=8) + timedelta(days=1)),  # late
}
# (customer, sku, first_week). c2 buys A1 the week after launch and c3 two weeks after: both are
# late for A1 and must change neither shared_customers nor p_customers. c4 buys N1 in week 2,
# so it is not a launch-week customer of N1. c1 also bought L1 and E1 before the launch.
LEAK_BOUGHT = [
    ("c1", "N1", LEAK_WEEK),
    ("c1", "A1", "2010-W40"),
    ("c1", "E1", "2010-W40"),
    ("c1", "L1", "2010-W40"),
    ("c2", "N1", LEAK_WEEK),
    ("c2", "A1", iso_week_plus(LEAK_WEEK, 1)),
    ("c3", "A1", iso_week_plus(LEAK_WEEK, 3)),
    ("c4", "N1", iso_week_plus(LEAK_WEEK, 1)),
    ("c4", "A1", "2010-W45"),
    ("c5", "A1", "2010-W45"),
]
# Expected week-1 evidence for N1 under L-a / L-b.
LEAK_EXPECTED = {"A1": (1, 3), "E1": (1, 1)}  # sku -> (shared_customers, p_customers)
LEAK_WEEKS = [iso_week_plus("2010-W52", i) for i in range(20)]  # 2010-W52 .. 2011-W19


def _leak_embed(text: str) -> list[float]:
    out = [1e-3] * LEAK_DIMS
    for word in text.split():
        out[zlib.crc32(word.encode()) % LEAK_DIMS] += 1.0
    return out


def _monday(iso: str) -> date:
    y, w = iso.split("-W")
    return date.fromisocalendar(int(y), int(w), 1)


def leak_rows() -> dict[str, list[dict[str, Any]]]:
    products = [
        {
            "sku": sku,
            "description": desc,
            "price_band": 1,
            "launch_price": price,
            "first_sale": first,
            "curve_complete": first + timedelta(weeks=8),
            "is_launch": sku == LEAK_NEW,
        }
        for sku, (desc, price, first) in LEAK_PRODUCTS.items()
    ]
    sold = []
    for sku, (_, price, first) in LEAK_PRODUCTS.items():
        w0 = iso_week_id(first)
        for h in range(8):
            iso = iso_week_plus(w0, h)
            qty = (10 - h) * (2 if sku == "A1" else 1)
            sold.append({"sku": sku, "week_iso": iso, "qty": qty, "revenue": qty * price,
                         "price": price})  # fmt: skip
    customers = sorted({c for c, _, _ in LEAK_BOUGHT})
    return {
        "load/products": products,
        "load/product_embeddings": [
            {"sku": p["sku"], "emb": _leak_embed(p["description"])} for p in products
        ],
        "load/themes": [{"name": "HEART", "keywords": ["HEART"]}],
        "load/has_theme": [{"sku": s, "theme": "HEART"} for s in LEAK_PRODUCTS],
        "load/weeks": [{"iso": iso, "start": _monday(iso)} for iso in LEAK_WEEKS],
        "load/customers": [{"id": c, "country": "United Kingdom"} for c in customers],
        "load/sold": sold,
        "load/bought": [
            {"customer_id": c, "sku": s, "first_week": w, "qty": 1, "n_orders": 1}
            for c, s, w in LEAK_BOUGHT
        ],
    }


def load_leak_graph(conn: relate.Connection) -> None:
    apply_schema(conn, dims=LEAK_DIMS)
    for query, rows in leak_rows().items():
        with transaction(conn) as tx:
            run_query(tx, query, {"rows": rows, "dims": LEAK_DIMS})


@pytest.fixture
def leak_graph() -> Iterator[relate.Connection]:
    """Function-scoped: tests may write cold-start forecasts into it."""
    conn = open_store()
    load_leak_graph(conn)
    yield conn
    conn.close()


@pytest.fixture
def leak_launch() -> Launch:
    return Launch(LEAK_NEW, LEAK_LAUNCH, "test")


# ---------------------------------------------------------------- real-data slice

SLICE_DIMS = 16
SLICE_VALIDATION = 20
SLICE_TEST = 12
SLICE_OLD = 160


def _hash_embed(descriptions: list[str]) -> np.ndarray:
    out = np.full((len(descriptions), SLICE_DIMS), 1e-3, dtype=np.float32)
    for i, desc in enumerate(descriptions):
        for word in desc.upper().split():
            out[i, zlib.crc32(word.encode()) % SLICE_DIMS] += 1.0
    return out


def slice_launches(frames: BaseFrames) -> list[Launch]:
    ls = frames.launch_set.sort_values("sku")
    out: list[Launch] = []
    for split, n in (("validation", SLICE_VALIDATION), ("test", SLICE_TEST)):
        sub = ls[ls["split"] == split].head(n)
        out += [
            Launch(str(s), d.date(), split)
            for s, d in zip(sub["sku"], sub["first_sale"], strict=True)
        ]
    return out


@pytest.fixture(scope="session")
def analog_slice(full_frames: BaseFrames) -> Iterator[tuple[relate.Connection, list[Launch]]]:
    """In-memory store from a parquet slice: validation + test launches and older products."""
    launches = slice_launches(full_frames)
    products = full_frames.products.sort_values(["first_sale", "sku"], kind="stable")
    old = products[~products["is_launch"]]["sku"].astype(str).tolist()
    step = max(1, len(old) // SLICE_OLD)
    skus = [lc.sku for lc in launches] + old[::step][:SLICE_OLD]
    frames = slice_frames(full_frames, skus)
    conn = open_store()
    apply_schema(conn, dims=SLICE_DIMS)
    build_base(conn, frames, themes=get_themes(), embed=_hash_embed, dims=SLICE_DIMS,
               batch_size=get_config().build.batch_size)  # fmt: skip
    yield conn, launches
    conn.close()


# ---------------------------------------------------------------- score-scale fixture

ORTHO_LAUNCH = date(2011, 3, 2)


@pytest.fixture
def ortho_graph() -> Iterator[relate.Connection]:
    """New product O0 = [1, 0]; analog SAME = [1, 0] (identical), OTHER = [0, 1] (orthogonal).
    No themes, equal launch prices: the day-0 score is Relate's raw SEARCH score."""
    conn = open_store()
    apply_schema(conn, dims=2)
    first_old = ORTHO_LAUNCH - timedelta(weeks=10)
    specs = {"O0": ([1.0, 0.0], ORTHO_LAUNCH), "SAME": ([1.0, 0.0], first_old),
             "OTHER": ([0.0, 1.0], first_old)}  # fmt: skip
    weeks = [iso_week_plus(iso_week_id(first_old), i) for i in range(12)]
    rows: dict[str, list[dict[str, Any]]] = {
        "load/products": [
            {
                "sku": s,
                "description": s,
                "price_band": 1,
                "launch_price": 1.0,
                "first_sale": d,
                "curve_complete": d + timedelta(weeks=8),
                "is_launch": s == "O0",
            }
            for s, (_, d) in specs.items()
        ],
        "load/product_embeddings": [{"sku": s, "emb": e} for s, (e, _) in specs.items()],
        "load/weeks": [{"iso": w, "start": _monday(w)} for w in weeks],
        "load/sold": [
            {"sku": s, "week_iso": w, "qty": 5, "revenue": 5.0, "price": 1.0}
            for s in ("SAME", "OTHER")
            for w in weeks[:8]
        ],
    }
    for query, batch in rows.items():
        with transaction(conn) as tx:
            run_query(tx, query, {"rows": batch, "dims": 2})
    yield conn
    conn.close()
