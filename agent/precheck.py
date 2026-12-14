from ApplicationServices import (
    kAXRoleAttribute,
    kAXEnabledAttribute,
    kAXValueAttribute,
    kAXTitleAttribute,
    kAXDescriptionAttribute,
    kAXParentAttribute,
)

from agent.observe import (
    read_attr,
    same_ax_element,
    fingerprint,
    strength,
    ElementGone,
    AXFailure,
    AXUnavailable,
)


class Rejected(Exception):
    """The action must not run. str(e) is the message for the model."""


TEXT_ROLES = {"AXStaticText", "AXTextField", "AXCell"}
TEXT_ATTRIBUTES = (
    ("value", kAXValueAttribute),
    ("title", kAXTitleAttribute),
    ("desc", kAXDescriptionAttribute),
)
MAX_PARENT_HOPS = 12


def _valid_identity_text(value):
    if not isinstance(value, str):
        return False
    value = value.strip()
    if not value or value == "<unreadable>":
        return False
    if "...(+" in value:
        return False
    if value.startswith("<AXUIElement"):
        return False
    return True


def _witness_field_readable(snap, role, attribute):
    # An unreadable peer could have the same witness text.
    return not any(index >= 0 and snap.nodes[index].role == role and attribute in attrs
                   for index, attrs in snap.unreadable_fields.items())


def _unique_text_field_value(snap, node):
    """Allow a weak AXTextField only when its current value is unique."""
    if node.role != "AXTextField":
        return False
    value = node.value
    if not _valid_identity_text(value):
        return False
    matches = [
        n for n in snap.nodes
        if n.role == "AXTextField" and n.value == value
    ]
    return len(matches) == 1 and _witness_field_readable(snap, node.role, kAXValueAttribute)


def _is_snapshot_descendant(candidate, ancestor, by_id):
    current = by_id.get(candidate.parent)
    while current is not None:
        if current.id == ancestor.id:
            return True
        current = by_id.get(current.parent)
    return False


def _unique_descendant_text_identity(snap, node):
    """Return a unique text descendant which can identify a weak AXRow."""
    if node.role != "AXRow":
        return None

    by_id = {item.id: item for item in snap.nodes}
    descendants = [
        item for item in snap.nodes
        if item.role in TEXT_ROLES and _is_snapshot_descendant(item, node, by_id)
    ]
    if not descendants:
        return None

    occurrences = {}
    for candidate in snap.nodes:
        if candidate.role not in TEXT_ROLES:
            continue
        candidate_values = set()
        for attr_name, _attr_constant in TEXT_ATTRIBUTES:
            value = getattr(candidate, attr_name)
            if _valid_identity_text(value):
                candidate_values.add(value.strip())
        for value in candidate_values:
            occurrences.setdefault(value, set()).add(candidate.id)

    role_priority = {"AXStaticText": 0, "AXCell": 1, "AXTextField": 2}
    descendants.sort(key=lambda item: (role_priority.get(item.role, 99), item.depth))

    for candidate in descendants:
        for attr_name, attr_constant in TEXT_ATTRIBUTES:
            value = getattr(candidate, attr_name)
            if not _valid_identity_text(value):
                continue
            value = value.strip()
            if (occurrences.get(value) == {candidate.id}
                    and _witness_field_readable(snap, candidate.role, attr_constant)):
                return candidate, attr_name, attr_constant, value
    return None


def row_identity(snap, node):
    """Evidence that must still identify the selected row in the post-action tree."""
    path = tuple(fingerprint(snap, node.id))
    _, start = parse_id(node.id)
    texts = []
    for child in snap.nodes[start + 1:]:
        if child.depth <= node.depth:
            break
        if child.role in TEXT_ROLES:
            texts.append((child.depth - node.depth, child.role, child.identifier,
                          child.title, child.desc, child.value))
    return path, tuple(texts)


def _is_live_descendant(child_handle, ancestor_handle):
    """Verify via live AXParent links that child is still below ancestor."""
    current = child_handle
    for _ in range(MAX_PARENT_HOPS):
        parent = read_attr(current, kAXParentAttribute)
        if parent is None:
            return False
        if same_ax_element(parent, ancestor_handle):
            return True
        current = parent
    return False


def parse_id(node_id):
    # "s3:17" -> (3, 17)
    try:
        snap_part, idx = node_id.split(":")
        version = int(snap_part.lstrip("s"))
        index = int(idx)
        if version <= 0 or index < 0:
            raise ValueError("snapshot version and element index must be non-negative")
        return version, index
    except (ValueError, AttributeError):
        raise Rejected(
            f"REJECTED: '{node_id}' is not a valid element id. Nothing was done."
        )


def precheck(node_id, latest_snap):
    version, _ = parse_id(node_id)
    if version != latest_snap.version:
        raise Rejected(
            f"REJECTED: {node_id} is from snapshot s{version}, but the current "
            f"snapshot is s{latest_snap.version}. Nothing was done. Observe again."
        )

    handle = latest_snap.handles.get(node_id)
    node = next((item for item in latest_snap.nodes if item.id == node_id), None)
    if handle is None or node is None:
        raise Rejected(
            f"REJECTED: {node_id} does not exist in s{version}. Nothing was done."
        )

    is_strong = strength(latest_snap, node_id) == "strong"
    use_value_identity = not is_strong and _unique_text_field_value(latest_snap, node)
    descendant_identity = None
    if not is_strong and not use_value_identity:
        descendant_identity = _unique_descendant_text_identity(latest_snap, node)
    use_descendant_identity = descendant_identity is not None

    if not is_strong and not use_value_identity and not use_descendant_identity:
        raise Rejected(
            f"REJECTED: {node_id} cannot be told apart from other elements "
            "(same role and path, no unique label or unique descendant). "
            "Nothing was done."
        )

    try:
        live_role = read_attr(handle, kAXRoleAttribute)
        live_enabled = read_attr(handle, kAXEnabledAttribute)

        live_value = None
        if use_value_identity:
            live_value = read_attr(handle, kAXValueAttribute)

        if use_descendant_identity:
            witness_node, _witness_attr_name, witness_attr_constant, witness_value = descendant_identity
            witness_handle = latest_snap.handles.get(witness_node.id)
            if witness_handle is None:
                raise Rejected(
                    f"REJECTED: identity witness for {node_id} is unavailable. "
                    "Nothing was done. Observe again."
                )
            live_witness_role = read_attr(witness_handle, kAXRoleAttribute)
            live_witness_value = read_attr(witness_handle, witness_attr_constant)
            live_descendant = _is_live_descendant(witness_handle, handle)

    except ElementGone:
        raise Rejected(
            f"REJECTED: {node_id} or its identity witness no longer exists. "
            "Nothing was done. Observe again."
        )
    except AXFailure:
        raise Rejected(
            f"REJECTED: could not revalidate {node_id} right now. "
            "Nothing was done. Observe again."
        )
    except AXUnavailable:
        raise Rejected(
            f"REJECTED: accessibility is temporarily unavailable for {node_id}. "
            "Nothing was done. Observe again."
        )

    if str(live_role) != node.role:
        raise Rejected(
            f"REJECTED: {node_id} was {node.role} but is now {live_role}. "
            "Nothing was done. Observe again."
        )

    if use_value_identity and (
        live_value is None or str(live_value) != str(node.value)
    ):
        raise Rejected(
            f"REJECTED: the value of {node_id} changed since observation. "
            "Nothing was done. Observe again."
        )

    if use_descendant_identity:
        if str(live_witness_role) != witness_node.role:
            raise Rejected(
                f"REJECTED: the identity witness beneath {node_id} changed role. "
                "Nothing was done. Observe again."
            )
        if live_witness_value is None or str(live_witness_value).strip() != witness_value:
            raise Rejected(
                f"REJECTED: the unique descendant text beneath {node_id} changed "
                "since observation. Nothing was done. Observe again."
            )
        if not live_descendant:
            raise Rejected(
                f"REJECTED: the unique text witness is no longer inside {node_id}. "
                "Nothing was done. Observe again."
            )

    if live_enabled is False:
        raise Rejected(f"REJECTED: {node_id} is disabled. Nothing was done.")

    return node
