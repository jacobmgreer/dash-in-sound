-- Single source of truth: constant value -> bit lookup (safe inside lambdas)
CREATE OR REPLACE MACRO get_genre_map() AS (
    map {
        'Rock':                      0,
        'Electronic':                1,
        'Pop':                       2,
        'Jazz':                      3,
        'Classical':                 4,
        'Folk, World, & Country':    5,
        'Hip Hop':                   6,
        'Funk / Soul':               7,
        'Latin':                     8,
        'Reggae':                    9,
        'Non-Music':                10,
        'Stage & Screen':           11,
        'Blues':                    12,
        'Children''s':              13,
        'Brass & Military':         14
    }
);

-- Derived table macro for parity with existing callers and tests/test_bitmask_infer.py
CREATE OR REPLACE MACRO get_genre_mapping() AS TABLE (
    SELECT
        entry.value::INTEGER AS bit,
        entry.key::VARCHAR   AS value
    FROM (
        SELECT UNNEST(map_entries(get_genre_map())) AS entry
    )
    ORDER BY bit
);

CREATE OR REPLACE MACRO infer_genre(arr) AS (
    CASE WHEN len(arr) = 0 THEN NULL ELSE
        list_reduce(
            list_transform(arr, lambda v: COALESCE(1::BIGINT << get_genre_map()[v], 0::BIGINT)),
            lambda a, b: a | b
        )
    END
);
