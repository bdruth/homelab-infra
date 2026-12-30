"""Convert a single visible AppFlowy document to the web snapshot body."""
import json
import sys

import pycrdt as y


def check(ok):
    if not ok:
        raise ValueError("invalid or unsupported document structure")


def serialize(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def render(state, page_id):
    doc = y.Doc()
    doc.apply_update(state)
    root = doc.get("data", type=y.Map)["document"]
    check(root["page_id"] == page_id)
    meta = root["meta"]
    blocks, children, texts = {}, {}, {}

    def visit(key, parent, depth):
        check(depth < 80 and key not in blocks and len(blocks) < 20000)
        source = root["blocks"][key]
        check(source["id"] == key and source["parent"] == parent)
        kind, relation = source["ty"], source["children"]
        check((kind == "page") == (depth == 0) and relation not in children)
        data = json.loads(source.get("data") or "{}")
        check(isinstance(data, dict))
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
            for value, attributes in meta["text_map"][text_id].diff():
                check(isinstance(value, str))
                marks = {k: v for k, v in (attributes or {}).items() if v is not None}
                check(not ({"text", "children", "type", "mention", "formula"} & marks.keys()))
                delta.append(dict(insert=value, **({"attributes": marks} if marks else {})))
                leaves.append(dict(text=value, **marks))
            texts[text_id] = serialize(delta)
            nodes.append(dict(type="text", textId=text_id, children=leaves or [{"text": ""}]))
        ids = list(meta["children_map"][relation])
        children[relation] = ids
        nodes.extend(visit(child, key, depth + 1) for child in ids)
        return dict(type=kind, blockId=key, data=data, relationId=relation,
                    children=nodes or [{"text": ""}])

    nodes = visit(page_id, "", 0)["children"]
    raw = dict(page_id=page_id, blocks=blocks, meta=dict(children_map=children, text_map=texts))
    return dict(raw=dict(data=raw), children=nodes)


if __name__ == "__main__":
    sys.stdout.buffer.write(serialize(render(sys.stdin.buffer.read(), sys.argv[1])).encode())
