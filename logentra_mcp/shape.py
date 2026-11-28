"""Allowlist response fields and bound the amount of data returned to the model."""

import json
import math

MAX_RESULT = 20_000
READING_FIELDS = "ts parameter value unit quality source min max out_of_range"
WORK_ORDER_FIELDS = "id title status priority tag due_at assignee created_at"


def text(value: str) -> str:
    return value if len(value) <= 400 else value[:399] + "…"


def scalar(value):
    if isinstance(value, str):
        return text(value) or None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (int, bool)):
        return value
    return None


def fields(row, keys):
    return {key: value for key in keys.split() if (value := scalar(row.get(key))) is not None}


def equipment_summary(row):
    return fields(row, "id tag name description category site_id area_id")


def equipment(row, labels, *, detail=False):
    result = equipment_summary(row)
    values = {}
    for field_id, value in (row.get("values") or {}).items():
        label, key = labels.get(field_id, (None, None))
        value = scalar(value)
        if value is not None and label:
            values[text(label)] = value
            if key in {"name", "description", "category"}:
                result.setdefault(key, value)
    if values:
        result["values"] = values
    if detail:
        params = [item for param in row.get("params") or []
                  if (item := fields(param, "key label unit min max"))]
        if params:
            result["params"] = params
    return result


def shift_entry(row):
    result = fields(row, "id event_at category severity title body equipment_id author_name")
    result["comment_count"] = len(row.get("comments") or [])
    names = [name for item in row.get("attachments") or [] if (name := filename(item.get("filename")))]
    if names:
        result["attachment_names"] = names
    return result


def work_order(row, *, detail=False):
    result = fields(row, WORK_ORDER_FIELDS + (" description" if detail else ""))
    if detail and row.get("comments"):
        newest = sorted(row["comments"], key=lambda comment: comment.get("created_at") or "", reverse=True)[:20]
        comments = [item for comment in newest if (item := fields(comment, "author body created_at"))]
        if comments:
            result["comments"] = comments
    return result


def filename(value):
    if isinstance(value, str):
        return text(value.replace("\\", "/").rsplit("/", 1)[-1])


def document(row):
    result = fields(row, "id title document_type status equipment_tag work_order_id updated_at")
    if version := row.get("current_version"):
        current = fields(version, "version_no mime size sha256")
        if name := filename(version.get("filename")):
            current["filename"] = name
        if current:
            result["current_version"] = current
    return result


def size(result):
    return len(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))


def trim(result, pages):
    """Drop trailing items from the largest page until the full result fits."""
    while size(result) > MAX_RESULT:
        page = max((page for page in pages if page["items"]), key=lambda p: size(p["items"]))
        page["items"].pop()
        page["has_more"] = True
    return result


def trim_detail(result, collections):
    while (result_size := size(result)) > MAX_RESULT:
        key = max((key for key in collections if result.get(key)), key=lambda key: size(result[key]))
        collection = result[key]
        drop = max(1, len(collection) * (result_size - MAX_RESULT) // size(collection))
        if isinstance(collection, dict):
            for _ in range(min(drop, len(collection))):
                collection.popitem()
        else:
            del collection[-drop:]
        if not collection:
            del result[key]
        result["has_more"] = True
    return result
