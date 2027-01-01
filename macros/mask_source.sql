-- Display names for big_source ids assigned in macros/config/config_source_attach.sql
CREATE OR REPLACE MACRO get_source_mapping() AS TABLE (
    SELECT * FROM (VALUES 
        (0,  'Discogs'),
        (1,  'Musicbrainz'),
        (2,  'What.CD'),
        (3,  'Wikidata'),
        (4,  'Billboard')
    ) AS t(bit, value)
);
