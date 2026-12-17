import math

import altair as alt
import pandas as pd
import streamlit as st

# =============================================================================
# UPSET: SET INTERSECTIONS OVER THE `prefixes` BITMASK
# `prefixes` = BIT_OR of prefix bits across the record's Graph C component, so
# each distinct value is one exact intersection of connected prefixes/sources.
# =============================================================================

UNLINKED = "(no Graph C component)"
UPSET_PREFS_KEY = "_upset_prefs"

DEFAULT_UPSET_PREFS = {
    "mode": "Prefix",
    "sort_by": "Size",
    "top_n": 25,
    "min_size": 1,
    "include_unlinked": False,
}


@st.cache_data(max_entries=16)
def query_intersections(_con, entity: str, filter_clause: str) -> pd.DataFrame:

    # entity keys the cache; filter_clause is built from validated widget state
    return _con.execute(
        f"""
        SELECT prefix, prefixes, COUNT(*) AS n
        FROM nc_data
        WHERE 1=1 {filter_clause}
        GROUP BY ALL
        """
    ).df()


def _labels_for(prefix_map: pd.DataFrame, source_names: dict, mode: str) -> dict:

    """bit -> set label, either per ID prefix or collapsed to its source."""

    if mode == "Source":
        return {
            int(r.bit): source_names.get(int(r.big_source), f"Source {r.big_source}")
            for r in prefix_map.itertuples()
        }
    return {int(r.bit): str(r.label) for r in prefix_map.itertuples()}


def _decode(mask, labels: dict) -> tuple[str, ...] | None:
    # Handle SQL NULLs across None, float NaN, and pandas nullable NA (e.g., pd.NA in pandas 3+).
    if pd.isna(mask):
        return None
    mask_int = int(mask)
    # Bitwise test per known bit; avoids materializing full bitmask integer arrays in pandas.
    return tuple(sorted({lab for bit, lab in labels.items() if mask_int & (1 << bit)}))


def build_upset_frames(
    raw: pd.DataFrame,
    prefix_map: pd.DataFrame,
    source_names: dict,
    mode: str,
    include_unlinked: bool,
    min_size: int,
    top_n: int,
    sort_by: str,
):

    labels = _labels_for(prefix_map, source_names, mode)

    df = raw.copy()
    df["members"] = df["prefixes"].map(lambda m: _decode(m, labels))
    own = df["prefix"].map(lambda m: _decode(m, labels))
    # Preserve "unknown" when a record has no own prefix bit set.
    df["own"] = own.map(lambda t: " / ".join(t) if t else "unknown")


    if include_unlinked:
        df["members"] = df["members"].map(lambda t: t if t is not None else (UNLINKED,))
    else:
        df = df[df["members"].notna()]
    # a component whose prefixes are all unknown decodes to an empty set
    df = df[df["members"].map(len) > 0]

    if df.empty:
        return None

    df["id"] = df["members"].map(lambda t: " ∩ ".join(t))
    df["degree"] = df["members"].map(lambda t: 0 if t == (UNLINKED,) else len(t))

    inter = df.groupby(["id", "degree"], as_index=False)["n"].sum().rename(columns={"n": "size"})
    total = int(inter["size"].sum())

    # set sizes count every record touching the set, before top-N truncation
    set_sizes = (
        df.explode("members").groupby("members", as_index=False)["n"].sum()
        .rename(columns={"members": "set", "n": "size"})
        .sort_values("size", ascending=False)
    )

    inter = inter[inter["size"] >= min_size]
    if sort_by == "Degree":
        inter = inter.sort_values(["degree", "size"], ascending=[False, False])
    else:
        inter = inter.sort_values("size", ascending=False)
    inter = inter.head(top_n)

    if inter.empty:
        return None

    order = inter["id"].tolist()
    stacked = df[df["id"].isin(order)].groupby(["id", "own"], as_index=False)["n"].sum()

    members_by_id = dict(zip(df["id"], df["members"]))
    set_order = set_sizes["set"].tolist()
    matrix = pd.DataFrame(
        [
            {"id": i, "set": s, "member": s in members_by_id[i]}
            for i in order
            for s in set_order
        ]
    )

    table = inter.assign(pct=100 * inter["size"] / total)

    return {
        "order": order,
        "set_order": set_order,
        "stacked": stacked,
        "matrix": matrix,
        "set_sizes": set_sizes,
        "table": table,
        "total": total,
    }


def upset_chart(frames: dict, own_title: str) -> alt.VConcatChart:

    order = frames["order"]
    set_order = frames["set_order"]

    width = max(360, 32 * len(order))
    matrix_height = max(80, 26 * len(set_order))

    x = alt.X("id:N", sort=order, axis=None)

    bars = (
        alt.Chart(frames["stacked"])
        .mark_bar()
        .encode(
            x=x,
            y=alt.Y("sum(n):Q", title="Records"),
            color=alt.Color("own:N", title=own_title),
            tooltip=[
                alt.Tooltip("id:N", title="Intersection"),
                alt.Tooltip("own:N", title=own_title),
                alt.Tooltip("sum(n):Q", title="Records", format=","),
            ],
        )
        .properties(width=width, height=240)
    )

    y_set = alt.Y("set:N", sort=set_order, title=None)

    dots = (
        alt.Chart(frames["matrix"])
        .mark_circle(size=140)
        .encode(
            x=x,
            y=y_set,
            opacity=alt.condition("datum.member", alt.value(1.0), alt.value(0.12)),
            tooltip=[alt.Tooltip("id:N", title="Intersection")],
        )
    )

    links = (
        alt.Chart(frames["matrix"])
        .transform_filter("datum.member")
        .mark_line(strokeWidth=2)
        .encode(x=x, y=y_set, detail="id:N")
    )

    matrix = (dots + links).properties(width=width, height=matrix_height)

    set_bars = (
        alt.Chart(frames["set_sizes"])
        .mark_bar()
        .encode(
            y=alt.Y("set:N", sort=set_order, axis=None),
            x=alt.X("size:Q", title="Set size"),
            tooltip=[alt.Tooltip("set:N", title="Set"), alt.Tooltip("size:Q", format=",")],
        )
        .properties(width=160, height=matrix_height)
    )

    return alt.vconcat(
        bars,
        alt.hconcat(matrix, set_bars, spacing=6),
        spacing=4,
    )


def _get_upset_prefs() -> dict:
    if UPSET_PREFS_KEY not in st.session_state:
        st.session_state[UPSET_PREFS_KEY] = dict(DEFAULT_UPSET_PREFS)
    prefs = st.session_state[UPSET_PREFS_KEY]
    for k, default_val in DEFAULT_UPSET_PREFS.items():
        prefs.setdefault(k, default_val)
    return prefs


def _seed_widget_value(widget_key: str, value):
    if widget_key not in st.session_state:
        st.session_state[widget_key] = value


def render_upset_tab(engine: dict, filter_clause: str):

    st.subheader("Connected Prefix Intersections (Graph C)")
    st.caption(
        "Each bar is an exact combination of ID prefixes found in a record's Graph C "
        "(discovery) component, from the `prefixes` bitmask. Bars are stacked by the "
        "record's own prefix."
    )

    prefs = _get_upset_prefs()
    key = engine["entity"]

    mode_key = f"_w_{key}_upset_mode"
    sort_key = f"_w_{key}_upset_sort"
    top_key = f"_w_{key}_upset_top"
    min_key = f"_w_{key}_upset_min"
    unlinked_key = f"_w_{key}_upset_unlinked"

    _seed_widget_value(mode_key, prefs["mode"] if prefs["mode"] in ("Prefix", "Source") else "Prefix")
    _seed_widget_value(sort_key, prefs["sort_by"] if prefs["sort_by"] in ("Size", "Degree") else "Size")
    _seed_widget_value(top_key, max(1, min(200, int(prefs["top_n"]))))
    _seed_widget_value(min_key, max(1, int(prefs["min_size"])))
    _seed_widget_value(unlinked_key, bool(prefs["include_unlinked"]))

    c1, c2, c3, c4, c5 = st.columns([1.2, 1, 1, 1, 1.4])
    mode = c1.segmented_control("Sets", ["Prefix", "Source"], key=mode_key) or "Prefix"
    sort_by = c2.selectbox("Sort", ["Size", "Degree"], key=sort_key)
    top_n = c3.number_input("Top N", min_value=1, max_value=200, key=top_key)
    min_size = c4.number_input("Min size", min_value=1, key=min_key)
    include_unlinked = c5.toggle("Show unlinked records", key=unlinked_key)

    prefs["mode"] = mode
    prefs["sort_by"] = sort_by
    prefs["top_n"] = int(top_n)
    prefs["min_size"] = int(min_size)
    prefs["include_unlinked"] = bool(include_unlinked)

    raw = query_intersections(engine["con"], key, filter_clause)

    frames = build_upset_frames(
        raw,
        engine["prefixes"],
        engine["source_names"],
        mode,
        include_unlinked,
        int(min_size),
        int(top_n),
        sort_by,
    )

    if frames is None:
        st.info("No intersections for the current filter selection.")
        return

    st.altair_chart(upset_chart(frames, f"Record {mode.lower()}"), width="content")

    table = frames["table"]
    st.dataframe(
        pd.DataFrame({
            "Intersection": table["id"],
            "Degree": table["degree"],
            "Records": table["size"].map("{:,}".format),
            "% of Records": table["pct"].map("{:.1f}%".format),
        }),
        width="stretch",
        hide_index=True,
    )
