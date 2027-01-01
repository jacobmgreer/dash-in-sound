import pandas as pd
import streamlit as st

from scripts.engine import DIMENSIONS, get_engine_state, is_local_dataset
from scripts.upset import render_upset_tab

# dimension key -> (tab label, column label, subheader)
TAB_LABELS = {
    "decades": ("By Decade", "Decade", "Records by Decade(s)"),
    "origins": ("By Origin", "Origin", "Records by Origin(s)"),
    "genres": ("By Genre", "Genre", "Records by Genre(s)"),
}

# graph label -> comp mapping name
GRAPHS = {
    "Artifact": "artifact",
    "Base": "crowd",
    "Proposed": "discovery",
}

DIM_KEYS = ("origins", "genres")
PREFS_STATE_KEY = "_sidebar_prefs"


# =============================================================================
# BITMASK SQL BUILDERS
# =============================================================================

def build_bitmask_clause(selected_values: list, bitmask_col: str, bits_dict: dict) -> str:
    """Generates bitwise AND filtering clause for multi-select bitmask values."""
    positions = [bits_dict[str(v)] for v in selected_values if str(v) in bits_dict]

    if not positions:
        return ""

    mask_val = sum(1 << pos for pos in positions)

    return f" AND ((COALESCE({bitmask_col}, 0)::BIGINT & {mask_val}::BIGINT) <> 0)"


def build_filter_clauses(engine: dict, filters: dict) -> str:
    """Translates UI widget states into SQL predicates (values come from mapping tables)."""
    clauses = []
    choices = engine["choices"]
    bits = engine["bits"]

    selected_sources = filters["sources"]
    if not selected_sources:
        clauses.append(" AND 1=0")
    elif len(selected_sources) < len(choices["sources"]):
        src_list = ", ".join(str(int(s)) for s in selected_sources)
        clauses.append(f" AND big_source IN ({src_list})")

    dec_from, dec_to = filters.get("decade_from"), filters.get("decade_to")
    if dec_from and dec_to:
        if dec_from > dec_to:
            dec_from, dec_to = dec_to, dec_from
        selected_decs = [d for d in choices["decades"] if dec_from <= d <= dec_to]
        clauses.append(build_bitmask_clause(selected_decs, "decades", bits["decades"]))

    for key in DIM_KEYS:
        clauses.append(build_bitmask_clause(filters.get(key, []), key, bits[key]))

    return " ".join(clauses)


def graph_counts_sql(engine: dict, alias: str = "f") -> str:
    exprs = []
    for label, name in GRAPHS.items():
        bit = engine["graph_bits"][name]
        exprs.append(
            f"COUNT(*) FILTER (WHERE (COALESCE({alias}.comp, 0)::BIGINT & (1::BIGINT << {bit})) <> 0) AS {name}_matched"
        )
    disc_bit = engine["graph_bits"]["discovery"]
    exprs.append(
        f"COUNT(*) FILTER (WHERE (COALESCE({alias}.comp, 0)::BIGINT & (1::BIGINT << {disc_bit})) = 0) AS unmatched"
    )
    exprs.append("COUNT(*) AS total")
    return ",\n            ".join(exprs)


# =============================================================================
# DATA ANALYSIS & QUERY PIPELINES
# =============================================================================

@st.cache_data(max_entries=32)
def query_overview(_engine, entity: str, filter_clause: str) -> pd.DataFrame:
    return _engine["con"].execute(
        f"""
        SELECT {graph_counts_sql(_engine)}
        FROM nc_data f
        WHERE 1=1 {filter_clause}
        """
    ).df()


@st.cache_data(max_entries=32)
def query_dimension(_engine, entity: str, dim_key: str, filter_clause: str) -> pd.DataFrame:
    dim_table = DIMENSIONS[dim_key][0]
    return _engine["con"].execute(
        f"""
        SELECT
            d.value AS grouping,
            {graph_counts_sql(_engine)}
        FROM nc_data f
        JOIN {dim_table} d ON (COALESCE(f.{dim_key}, 0)::BIGINT & (1::BIGINT << d.bit)) <> 0
        WHERE 1=1 {filter_clause}
        GROUP BY d.value
        ORDER BY total DESC
        """
    ).df()


@st.cache_data(max_entries=32)
def query_by_source(_engine, entity: str, filter_clause: str) -> pd.DataFrame:
    return _engine["con"].execute(
        f"""
        SELECT
            COALESCE(s.value, 'Source ' || CAST(f.big_source AS VARCHAR)) AS grouping,
            {graph_counts_sql(_engine)}
        FROM nc_data f
        LEFT JOIN dim_source s ON f.big_source = s.bit
        WHERE 1=1 {filter_clause}
        GROUP BY 1
        ORDER BY total DESC
        """
    ).df()


# =============================================================================
# FORMATTING & PRESENTATION HELPERS
# =============================================================================

def format_summary_dataframe(df: pd.DataFrame, group_col_name: str) -> pd.DataFrame:
    """Formats raw count dataframes with percentage calculations and clean schema names."""
    if df.empty:
        return pd.DataFrame()

    out = pd.DataFrame()
    out[group_col_name] = df["grouping"]

    for label, name in GRAPHS.items():
        out[f"{label} %"] = (100 * df[f"{name}_matched"] / df["total"]).map("{:.1f}%".format)
        out[label] = df[f"{name}_matched"].map("{:,}".format)

    out["Unmatched"] = df["unmatched"].map("{:,}".format)
    out["Total"] = df["total"].map("{:,}".format)

    return out


def render_overview_cards(df_ov: pd.DataFrame):
    """Renders match rates for Graph A (artifact), B (crowd/base), C (discovery/proposed)."""
    if df_ov.empty or df_ov["total"].iloc[0] == 0:
        st.warning("No data available for current filter selection.")
        return

    total = int(df_ov["total"].iloc[0])
    cols = st.columns(len(GRAPHS))

    for col, (label, name) in zip(cols, GRAPHS.items()):
        matched = int(df_ov[f"{name}_matched"].iloc[0])
        col.metric(
            label=f"{label} Graph",
            value=f"{(100 * matched / total):.1f}%",
            delta=f"{matched:,} connected / {total - matched:,} unmatched",
            delta_color="off",
        )


# =============================================================================
# SIDEBAR CONTROLS & FILTER WIDGETS
# =============================================================================

def _get_prefs(valid_source_ids: list[int]) -> dict:
    """Returns canonical filter preferences stored outside widget keys."""
    if PREFS_STATE_KEY not in st.session_state:
        st.session_state[PREFS_STATE_KEY] = {
            "decade_from": None,
            "decade_to": None,
            "sources": list(valid_source_ids),
            "sources_initialized": True,
            **{k: [] for k in DIM_KEYS},
        }
    prefs = st.session_state[PREFS_STATE_KEY]
    if not prefs.get("sources_initialized"):
        prefs["sources"] = list(valid_source_ids)
        prefs["sources_initialized"] = True
    for k in DIM_KEYS:
        prefs.setdefault(k, [])
    prefs.setdefault("decade_from", None)
    prefs.setdefault("decade_to", None)
    return prefs


def _seed_widget_value(widget_key: str, value):
    """Initializes a page-scoped widget state value only when not yet present."""
    if widget_key not in st.session_state:
        st.session_state[widget_key] = value


def render_sidebar(engine: dict) -> dict:
    entity = engine["entity"]
    choices = engine["choices"]
    sources = choices["sources"]
    valid_source_ids = [int(v) for v in sources.values()]

    prefs = _get_prefs(valid_source_ids)

    st.sidebar.title("Cross-Filters")

    if st.sidebar.button("Reset Filters", key=f"_w_{entity}_reset"):
        st.session_state[PREFS_STATE_KEY] = {
            "decade_from": None,
            "decade_to": None,
            "sources": list(valid_source_ids),
            "sources_initialized": True,
            **{k: [] for k in DIM_KEYS},
        }
        for k in list(st.session_state.keys()):
            if k.startswith("_w_"):
                st.session_state.pop(k, None)
        st.rerun()

    filters = {}

    # Decades
    if choices["decades"]:
        decade_options = [None] + choices["decades"]
        from_key = f"_w_{entity}_dec_from"
        to_key = f"_w_{entity}_dec_to"

        saved_from = prefs["decade_from"] if prefs["decade_from"] in decade_options else None
        saved_to = prefs["decade_to"] if prefs["decade_to"] in decade_options else None
        _seed_widget_value(from_key, saved_from)
        _seed_widget_value(to_key, saved_to)

        fmt = lambda x: "All" if x is None else f"{x}s"
        dec_from = st.sidebar.selectbox("From Decade", decade_options, format_func=fmt, key=from_key)
        dec_to = st.sidebar.selectbox("To Decade", decade_options, format_func=fmt, key=to_key)

        prefs["decade_from"] = dec_from
        prefs["decade_to"] = dec_to
        filters["decade_from"] = dec_from
        filters["decade_to"] = dec_to
    else:
        filters["decade_from"] = None
        filters["decade_to"] = None

    # Dimension multiselects (keep saved prefs intact even if absent on current entity)
    for dim_key, label in [
        ("origins", "Origin(s)"),
        ("genres", "Genre(s)"),
    ]:
        if choices[dim_key]:
            w_key = f"_w_{entity}_{dim_key}"
            valid_set = set(choices[dim_key])
            seeded_val = [v for v in prefs.get(dim_key, []) if v in valid_set]
            _seed_widget_value(w_key, seeded_val)

            selected = st.sidebar.multiselect(label, choices[dim_key], key=w_key)
            # Update persisted preference while retaining any selections from other entities
            other_entity_vals = [v for v in prefs.get(dim_key, []) if v not in valid_set]
            prefs[dim_key] = [*other_entity_vals, *selected]
            filters[dim_key] = selected
        else:
            filters[dim_key] = []

    # Sources multiselect
    src_key = f"_w_{entity}_sources"
    valid_src_set = set(valid_source_ids)
    current_saved_srcs = prefs.get("sources", list(valid_source_ids))
    seeded_srcs = [s for s in current_saved_srcs if s in valid_src_set]
    if current_saved_srcs and not seeded_srcs and valid_source_ids:
        seeded_srcs = list(valid_source_ids)
    _seed_widget_value(src_key, seeded_srcs)

    names = {int(v): k for k, v in sources.items()}
    selected_srcs = st.sidebar.multiselect(
        "Select Sources",
        options=valid_source_ids,
        placeholder="SELECT SOURCES",
        format_func=lambda src_id: names[int(src_id)],
        key=src_key,
    )
    other_entity_srcs = [s for s in current_saved_srcs if s not in valid_src_set]
    prefs["sources"] = [*other_entity_srcs, *selected_srcs]
    filters["sources"] = selected_srcs

    return filters


# =============================================================================
# DASHBOARD
# =============================================================================

def render_dashboard(entity: str):
    if entity == "RELEASE" and not is_local_dataset("RELEASES"):
        st.info("The Company view is only available when running locally with local Parquet exports.")
        st.stop()

    engine = get_engine_state(entity)

    filters = render_sidebar(engine)
    filter_sql = build_filter_clauses(engine, filters)

    st.title(f"🪬 SEER in-SOUNDS · {entity}")
    st.caption(f"Data: `{engine['data_location']}`")

    render_overview_cards(query_overview(engine, entity, filter_sql))

    st.space()

    # only show dimension tabs that are populated for this record type
    dims = [k for k in TAB_LABELS if engine["choices"][k]]
    tabs = st.tabs(["By Source", *[TAB_LABELS[k][0] for k in dims], "Prefix Overlap"])

    with tabs[0]:
        st.subheader("Records by Source(s)")
        st.dataframe(format_summary_dataframe(query_by_source(engine, entity, filter_sql), "Source"), width="stretch")

    for tab, dim_key in zip(tabs[1:-1], dims):
        _, col_label, subheader = TAB_LABELS[dim_key]
        with tab:
            st.subheader(subheader)
            st.dataframe(
                format_summary_dataframe(query_dimension(engine, entity, dim_key, filter_sql), col_label),
                width="stretch",
            )

    with tabs[-1]:
        render_upset_tab(engine, filter_sql)
