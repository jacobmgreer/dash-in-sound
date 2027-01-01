CREATE OR REPLACE MACRO get_origin_map() AS (
    map {
        'english':             0,
        'germanic':            1,
        'francophone':         2,
        'hispanophone':        3,
        'subcontinental':      4,
        'japanese':            5,
        'nordic':              6,
        'sinophone':           7,
        'italophone':          8,
        'slavic_w':            9,
        'lusophone':          10,
        'slavic_e':           11,
        'korean':             12,
        'arabic':             13,
        'se_asia':            14,
        'turkic':             15,
        'hellenic':           16,
        'iranic':             17,
        'hebrew':             18,
        'ugric':              19,
        'baltic':             20,
        'latin_europe_e':     21,
        'caucasian':          22,
        'mongolic':           23,
        'afroasiatic':        24
    }
);

CREATE OR REPLACE MACRO get_origin_mapping() AS TABLE (
    SELECT
        entry.value::INTEGER AS bit,
        entry.key::VARCHAR   AS value
    FROM (
        SELECT UNNEST(map_entries(get_origin_map())) AS entry
    )
    ORDER BY bit
);

CREATE OR REPLACE MACRO infer_origin(arr) AS (
    CASE WHEN len(arr) = 0 THEN NULL ELSE
        list_transform(arr, lambda v: COALESCE(1::BIGINT << get_origin_map()[v], 0::BIGINT))
    END
);
