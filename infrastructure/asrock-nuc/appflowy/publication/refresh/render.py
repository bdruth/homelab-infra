"""Convert a single visible AppFlowy document to the web snapshot body."""
import json
import sys


def check(ok):
    if not ok:
        raise ValueError("invalid or unsupported document structure")


def serialize(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def envelope(namespace, slug, view_id, name):
    """Build a v1 document snapshot from public identity fields only."""
    check(all(isinstance(x, str) and x for x in (namespace, slug, view_id)))
    check(isinstance(name, str))
    # No workspace tree, owner/editor IDs, private parent titles or custom metadata.
    view = dict(viewId=view_id, name=name, layout=0, icon=None, extra=None,
                ancestorViews=[], childViews=[], databaseRelations={}, visibleViewIds=[])
    return dict(schemaVersion=1, kind="document", namespace=namespace,
                publishName=slug, view=view)


# Do not pass arbitrary structured editor state, annotations or imported
# metadata through either the raw or the nested representation.
MARKS = {"bold", "italic", "underline", "strikethrough", "code", "href",
         "font_color", "background_color", "font_size", "font_family"}
FIELDS = {
    "heading": {"level"},
    "image": {"url", "image_type", "width", "height", "align", "caption"},
    "numbered_list": {"number"},
    "todo_list": {"checked"},
    "code": {"language"},
    "math_equation": {"formula"},
    "callout": {"icon"},
    "file": {"url", "name", "size", "file_type"},
    "link_preview": {"url", "title"},
}


def render(state, page_id=None):
    # The privileged caller imports envelope only. CRDT parsing is isolated
    # in the low-privilege decoder process with the pinned dependencies.
    import pycrdt as y

    doc = y.Doc()
    doc.apply_update(state)
    root = doc.get("data", type=y.Map)["document"]
    # A document's root block ID need not equal the published view UUID.
    if page_id is None:
        page_id = root["page_id"]
    check(isinstance(page_id, str) and page_id and root["page_id"] == page_id)
    meta = root["meta"]
    blocks, children, texts = {}, {}, {}

    def visit(key, parent, depth):
        check(depth < 80 and key not in blocks and len(blocks) < 20000)
        source = root["blocks"][key]
        check(source["id"] == key and source["parent"] == parent)
        kind, relation = source["ty"], source["children"]
        check((kind == "page") == (depth == 0) and relation not in children)
        attrs = json.loads(source.get("data") or "{}")
        check(isinstance(attrs, dict))
        data = {k: v for k, v in attrs.items()
                if k in FIELDS.get(kind, ()) and not isinstance(v, (dict, list))}
        text_id = source.get("external_id") or None
        text_type = source.get("external_type") or None
        check((text_type is None and text_id is None) or
              (text_type == "text" and text_id and text_id not in texts))
        blocks[key] = dict(id=key, ty=kind, data=data, parent=parent, children=relation,
                           external_id=text_id, external_type=text_type)
        # Publish only blocks reachable from the page. Never export the CRDT or
        # follow page references, database relations, or unrelated text records.
        nodes = []
        if text_id:
            delta, leaves = [], []
            # AppFlowy sometimes assigns an ID before creating the empty Y.Text.
            shared = meta["text_map"].get(text_id)
            for value, attributes in shared.diff() if shared is not None else ():
                check(isinstance(value, str))
                marks = {k: v for k, v in (attributes or {}).items()
                         if k in MARKS and isinstance(v, (str, bool, int, float))}
                delta.append(dict(insert=value, **({"attributes": marks} if marks else {})))
                leaves.append(dict(text=value, **marks))
            texts[text_id] = serialize(delta)
            nodes.append(dict(type="text", textId=text_id, children=leaves or [{"text": ""}]))
        relation_data = meta["children_map"].get(relation)
        check(depth > 0 or relation_data is not None)
        ids = list(relation_data or ())
        children[relation] = ids
        nodes.extend(visit(child, key, depth + 1) for child in ids)
        return dict(type=kind, blockId=key, data=data, relationId=relation,
                    children=nodes or [{"text": ""}])

    nodes = visit(page_id, "", 0)["children"]
    raw = dict(page_id=page_id, blocks=blocks, meta=dict(children_map=children, text_map=texts))
    return dict(raw=dict(data=raw), children=nodes)


if __name__ == "__main__":
    sys.stdout.buffer.write(serialize(render(sys.stdin.buffer.read(), *sys.argv[1:])).encode())
