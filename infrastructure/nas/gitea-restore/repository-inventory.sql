WITH repository_paths AS (
    SELECT
        o.lower_name || '/' || r.lower_name || '.git' AS path,
        r.is_empty AS empty
    FROM repository AS r
    LEFT JOIN "user" AS o ON o.id = r.owner_id
),
fingerprints AS (
    SELECT
        encode(sha256(convert_to(path, 'UTF8')), 'hex') AS path_sha256,
        empty,
        path ~ '^[^/]+/[^/]+[.]git$' AND path !~ '[[:cntrl:]]' AS canonical
    FROM repository_paths
)
SELECT json_build_object(
    'schema', (SELECT version FROM version),
    'postgres', current_setting('server_version_num')::integer,
    'rows', coalesce(json_agg(fingerprints ORDER BY path_sha256), '[]'::json)
)
FROM fingerprints;
