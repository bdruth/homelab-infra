BEGIN READ ONLY;

SELECT json_build_object(
    'attachments', (
        SELECT coalesce(json_agg(json_build_array(uuid, size)), '[]'::json)
        FROM attachment
    ),
    'lfs', (
        SELECT coalesce(json_agg(json_build_array(oid, size)), '[]'::json)
        FROM lfs_meta_object
    )
);

COMMIT;
