"""Times are minutes after midnight on one day. Each order ID is unique."""
from collections import Counter


def accepts(original, plan):
    # Each row holds (order_id, reported_window, arrival).
    rows = list(plan)
    if Counter(row[0] for row in rows) != Counter(original.keys()):
        return False
    for key, window, eta in rows:
        start, end = original[key]
        if window != original[key] or not start <= eta <= end:
            return False
    return True
