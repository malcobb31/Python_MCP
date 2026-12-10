from collections import defaultdict

from agent.observe import fingerprint


def _groups(snap):
    """Map each fingerprint to every node carrying it."""
    groups = defaultdict(list)
    for node in snap.nodes:
        groups[tuple(fingerprint(snap, node.id))].append(node)
    return groups


def _unique_nodes(groups):
    """Return only fingerprints that identify exactly one node in this snapshot."""
    return {fp: nodes[0] for fp, nodes in groups.items() if len(nodes) == 1}


def has_weak_pairs(before, after):
    """True when either snapshot contains duplicate fingerprints.

    Ambiguous duplicates are intentionally not paired by walk order. Callers should
    disclose that some nodes could not be compared safely.
    """
    return any(len(nodes) > 1 for groups in (_groups(before), _groups(after))
               for nodes in groups.values())


def diff_nodes(before, after):
    """Return (added, removed) using only unambiguous fingerprints.

    Nodes in a duplicate-fingerprint group are omitted from identity-based added/
    removed reports. This avoids reporting an arbitrary row as removed or added
    merely because the accessibility tree reordered repeated elements.
    """
    gb, ga = _groups(before), _groups(after)
    kb, ka = _unique_nodes(gb), _unique_nodes(ga)

    added = [node for fp, node in ka.items()
             if fp not in gb]
    removed = [node for fp, node in kb.items()
               if fp not in ga]
    return added, removed


STATE_FIELDS = ("value", "enabled", "focused", "selected")


def diff_changes(before, after):
    """Return changes for uniquely matched nodes and an optional title change.

    Duplicate fingerprints in either snapshot are never paired by occurrence or
    walk order. Their state changes remain unverified rather than guessed.
    """
    gb, ga = _groups(before), _groups(after)
    kb, ka = _unique_nodes(gb), _unique_nodes(ga)
    changes = []
    for fp, old_node in kb.items():
        new_node = ka.get(fp)
        if new_node is None:
            continue
        for field in STATE_FIELDS:
            old, new = getattr(old_node, field), getattr(new_node, field)
            if old != new:
                changes.append((fp, field, old, new))

    title = None
    if before.window_title != after.window_title:
        title = (before.window_title, after.window_title)
    return changes, title
