def verdict(changes, expected_fp, expected_field, expected_new=None):
    """'verified' if the expected node/field changed (and to the expected value, if given),
    else 'delivered-unverified'."""
    for fp, field, old, new in changes:
        if tuple(fp) == tuple(expected_fp) and field == expected_field:
            if expected_new is None or new == expected_new:
                return "verified"
    return "delivered-unverified"


def verdict_title(title_change, expect_new=None):
    """'verified' if the window title changed (to expect_new, if given)."""
    if title_change and (expect_new is None or title_change[1] == expect_new):
        return "verified"
    return "delivered-unverified"