import gc
import glob
import os
import pathlib
import tempfile

import duckdb
import streamlit as st

# =============================================================================
# CONFIGURATION & PATH RESOLUTION
# =============================================================================

# Per-type exports from in-SIGHT functions_scoring/<TYPE>/G_artifacts.py,
# published under <TYPE>/dashboard_export_<type>.parquet
HF_DATASET_ROOT = "hf://datasets/jacobmgreer/in-sound"
LOCAL_DATA_ROOT = os.environ.get("INSOUND_DATA_ROOT", "data")
MACRO_DIR = "macros"

ENTITIES = ("RELEASE", "MASTER", "ARTIST", "LABEL")

# (dimension key, dim table, mapping macro, numeric values)
DIMENSIONS = {
    "decades": ("dim_decade", "get_decade_mapping", True),
    "origins": ("dim_origin", "get_origin_mapping", False),
    "genres": ("dim_genre", "get_genre_mapping", False),
}

REQUIRED_COLUMNS = ["big_source", "comp", "prefix", "prefixes", *DIMENSIONS]


def find_local_dataset(entity: str) -> str | None:
    """Returns the local Parquet path if present on disk, otherwise None."""
    file_name = f"dashboard_export_{entity.lower()}.parquet"
    for local in (
        os.path.join(LOCAL_DATA_ROOT, entity, file_name),
        os.path.join(LOCAL_DATA_ROOT, file_name),
    ):
        if os.path.exists(local):
            return local
    return None


def resolve_dataset_location(entity: str) -> str:
    """
    Checks local disk for the per-type export first (data/<TYPE>/, then a flat
    data/ copy); falls back to Hugging Face.
    """
    local = find_local_dataset(entity)
    if local is not None:
        return local
    file_name = f"dashboard_export_{entity.lower()}.parquet"
    return f"{HF_DATASET_ROOT}/{entity}/{file_name}"


def is_local_dataset(entity: str) -> bool:
    """True when the entity is backed by a local Parquet file rather than HF."""
    return find_local_dataset(entity) is not None


# =============================================================================
# ENGINE INITIALIZATION & DATABASE SETUP
# =============================================================================

def _register_macros(con):
    for macro_file in sorted(glob.glob(os.path.join(MACRO_DIR, "*.sql"))):
        sql_text = pathlib.Path(macro_file).read_text(encoding="utf-8")
        if sql_text.strip():
            con.execute(sql_text)


def _load_bits(con, macro_name: str) -> dict:
    df = con.execute(f"SELECT bit, value FROM {macro_name}() ORDER BY bit DESC").df()
    return dict(zip(df["value"].astype(str), df["bit"].astype(int)))


def _close_engine(engine: dict):
    """Explicitly closes DuckDB and triggers GC when Streamlit evicts a cached entity."""
    if not engine:
        return
    con = engine.get("con")
    if con is not None:
        try:
            con.close()
        except Exception:
            pass
    engine.clear()
    gc.collect()


# Keep only 1 entity in memory at a time so switching tabs doesn't stack datasets in RAM
@st.cache_resource(
    max_entries=1,
    on_release=_close_engine,
    show_spinner="Loading export…",
)
def get_engine_state(entity: str):
    """
    Initializes a memory-bounded DuckDB connection for one record type, registers
    SQL macros, materializes dimension tables, validates the export schema, and
    loads only required columns into RAM (with disk spillover enabled).
    """
    local_path = find_local_dataset(entity)
    is_local = local_path is not None
    data_loc = local_path or resolve_dataset_location(entity)

    # Tighter memory cap on Streamlit Cloud (1 GB container limit) vs local laptop
    memory_limit = os.environ.get("DUCKDB_MEMORY_LIMIT", "4GB" if is_local else "450MB")
    threads = int(os.environ.get("DUCKDB_THREADS", "6" if is_local else "2"))
    spill_dir = os.path.join(tempfile.gettempdir(), f"insight_duckdb_{entity.lower()}")
    os.makedirs(spill_dir, exist_ok=True)

    con = duckdb.connect(database=":memory:", read_only=False)
    con.execute(f"SET memory_limit = '{memory_limit}';")
    con.execute(f"SET temp_directory = '{spill_dir}';")
    con.execute("SET preserve_insertion_order = false;")
    con.execute(f"PRAGMA threads={threads};")

    if not is_local:
        con.execute("INSTALL httpfs; LOAD httpfs;")
        con.execute("SET http_timeout = 120000;")
        con.execute("SET http_retries = 5;")
        con.execute("SET http_retry_backoff = 2.0;")
        # Avoid caching remote parquet metadata/blocks twice in memory
        con.execute("SET enable_http_metadata_cache = false;")

    _register_macros(con)

    bits = {key: _load_bits(con, macro) for key, (_, macro, _) in DIMENSIONS.items()}
    graph_bits = _load_bits(con, "get_comp_mapping")

    for key, (table, macro, _) in DIMENSIONS.items():
        con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT bit, value FROM {macro}()")

    con.execute("CREATE OR REPLACE TABLE dim_source AS SELECT bit, value FROM get_source_mapping()")
    con.execute("CREATE OR REPLACE TABLE dim_prefix AS FROM get_prefix_mapping()")

    try:
        cols = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{data_loc}')").df()["column_name"].tolist()
    except (duckdb.IOException, duckdb.HTTPException) as exc:
        con.close()
        raise FileNotFoundError(
            f"No {entity} dashboard export found locally in {LOCAL_DATA_ROOT}/{entity}/ or {LOCAL_DATA_ROOT}/, "
            f"and {data_loc} could not be read ({exc.__class__.__name__}). "
            "Run in-SOUND scripts/sync_dashboard.py --data, or publish with scripts/publish_hf.py."
        ) from exc

    missing = [c for c in REQUIRED_COLUMNS if c not in cols]
    if missing:
        con.close()
        raise ValueError(
            f"{data_loc} is missing columns {missing}; "
            "re-run the in-SOUND G_artifacts export (comp/big_source were added to dashboard_export_*)."
        )

    # Prune to REQUIRED_COLUMNS and narrow integer types to shrink in-RAM footprint
    col_exprs = [
        "CAST(big_source AS SMALLINT) AS big_source",
        "CAST(comp AS BIGINT) AS comp",
        "CAST(prefix AS BIGINT) AS prefix",
        "CAST(prefixes AS BIGINT) AS prefixes",
        *[f"CAST({dim} AS BIGINT) AS {dim}" for dim in DIMENSIONS],
    ]
    con.execute(
        f"""
        CREATE TABLE nc_data AS
        SELECT {", ".join(col_exprs)}
        FROM read_parquet('{data_loc}');
        """
    )

    # Distinct filter choices; dimensions with no populated bits are hidden for this type
    choices = {}
    for key, (table, _, numeric) in DIMENSIONS.items():
        vals = con.execute(
            f"""
            SELECT DISTINCT d.value AS val
            FROM nc_data p
            JOIN {table} d ON (COALESCE(p.{key}, 0)::BIGINT & (1::BIGINT << d.bit)) <> 0
            ORDER BY val
            """
        ).df()["val"].tolist()
        choices[key] = [int(v) for v in vals] if numeric else [str(v) for v in vals]

    sources_df = con.execute(
        """
        SELECT DISTINCT p.big_source AS source_id,
               COALESCE(d.value, 'Source ' || CAST(p.big_source AS VARCHAR)) AS source_name
        FROM nc_data p
        LEFT JOIN dim_source d ON p.big_source = d.bit
        WHERE p.big_source IS NOT NULL
        ORDER BY source_name
        """
    ).df()
    choices["sources"] = dict(zip(sources_df["source_name"], sources_df["source_id"].astype(int)))

    prefixes = con.execute("SELECT bit, value, label, big_source FROM dim_prefix ORDER BY bit").df()
    source_names = dict(con.execute("SELECT bit, value FROM dim_source").fetchall())

    gc.collect()

    return {
        "con": con,
        "entity": entity,
        "is_local": is_local,
        "bits": bits,
        "graph_bits": graph_bits,
        "choices": choices,
        "prefixes": prefixes,
        "source_names": source_names,
        "data_location": data_loc,
    }
