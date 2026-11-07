def convert_fields(data, field_map):
    """
    Convert fields in data based on a field mapping.
    
    Args:
        data: List of dictionaries representing rows of data
        field_map: Dictionary mapping new field names to original field names
        
    Returns:
        List of dictionaries with converted field names
    """
    output = []
    for row in data:
        obj = {}
        for key, value in field_map.items():
            if value is None:
                obj[key] = None
            elif value in row:
                obj[key] = row[value]
            else:
                obj[key] = None
        output.append(obj)
    return output 

# The names ``POST /infer_columns`` answers with (what a person sees in the
# CSV preview's column picker) → the processor-schema names every door,
# ``convert_fields`` and the v2 ``build_deliveries`` read. The web UI and
# the MCP client translate before posting; a hand-rolled SDK / agent call
# that forwards the inference verbatim used to lose its image and link
# columns silently (the identity loop in ``upload_sheet`` saw the column
# already "mapped" under the concept key and never mapped it under the
# canonical one), so the dataset built with no tiles and no links.
CANONICAL_FIELDS = ("title", "text", "date", "group", "image", "link")
CONCEPT_TO_CANONICAL = {
    "embedding": "text",
    "color_assignment": "group",
    "image_url": "image",
    "link_url": "link",
}


def normalize_field_map(field_map):
    """Return ``field_map`` in the processor vocabulary.

    - a concept key (``embedding`` / ``color_assignment`` / ``image_url`` /
      ``link_url``) is renamed to its canonical field unless the canonical
      key is already mapped (an explicit canonical mapping wins);
    - a ``None`` / empty value — ``/infer_columns`` answers ``null`` for a
      field with no match — is dropped, so a column that happens to carry
      the canonical name (``image``, ``link``, …) is still picked up by the
      caller's identity pass instead of being pinned to nothing;
    - every other key passes through untouched (extra columns map to
      themselves and ride along as metadata).

    Pure: the input dict is not modified. The second value lists what
    changed, as ``(kind, key, canonical_or_None)`` tuples, for the door's
    log line.
    """
    source = dict(field_map or {})
    out = {}
    changes = []
    for key, value in source.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            changes.append(("dropped", key, None))
            continue
        out[key] = value
    for concept, canonical in CONCEPT_TO_CANONICAL.items():
        if concept not in out:
            continue
        value = out.pop(concept)
        if canonical in out:
            changes.append(("ignored", concept, canonical))
            continue
        out[canonical] = value
        changes.append(("renamed", concept, canonical))
    return out, changes
