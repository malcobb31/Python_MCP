def verdict_title(title_change, expect_new=None):
    """'verified' if the window title changed (to expect_new, if given)."""
    if title_change and (expect_new is None or title_change[1] == expect_new):
        return "verified"
    return "delivered-unverified"
