CREATE OR REPLACE MACRO get_prefix_mapping() AS TABLE (
    SELECT * FROM (VALUES
        (0, 'P1953', 0, 'discogs artist'),
        (1, 'P1954', 0, 'discogs master'),
        (2, 'P1955', 0, 'discogs label'),
        (3, 'P2206', 0, 'discogs release'),

        (4, 'P434', 1, 'musicbrainz artist'),
        (5, 'P436', 1, 'musicbrainz release-group'),
        (6, 'P966', 1, 'musicbrainz label'),
        (7, 'P5813', 1, 'musicbrainz release'),

        (8, 'WHAT_A', 2, 'what.cd artist'),
        (9, 'WHAT_M', 2, 'what.cd release-group'),
        (10, 'VWHAT_L', 2, 'what.cd label'),
        (11, 'VWHAT_R', 2, 'what.cd release'),

        (12, 'P1629', 3, 'wikidata'),

        (13, 'VBILL', 4, 'billboard artist')
    ) AS t(bit, value, big_source, label)
);

-- Unknown or NULL prefixes resolve to 0 so bitmask aggregations stay non-null by default.
CREATE OR REPLACE MACRO get_prefix_bit(pass_prefix) AS (
    COALESCE(
        (
            SELECT 1::BIGINT << m.bit
            FROM get_prefix_mapping() m
            WHERE m.value = pass_prefix
        ),
        0::BIGINT
    )
);

-- Return NULL when ':' is missing instead of slicing from the end of the string.
CREATE OR REPLACE MACRO get_id_prefix(id) AS (
    CASE
        WHEN strpos(id, ':') > 0 THEN id[:strpos(id, ':') - 1]
        ELSE NULL
    END
);
