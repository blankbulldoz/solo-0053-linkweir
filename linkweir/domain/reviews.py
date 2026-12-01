from .interval import interval
from .validation import InputError, code, entries, record, unique


def read_reviews(value, window, default=True):
    """Normalize the review windows an approval covers.

    A review is a half-open interval inside the plan window.  Reviews may
    overlap or touch; their minutes are unioned when assessed.
    """
    if value is None:
        if not default:
            return []
        return [{'id': 'window', 'window': {'start': window['start'], 'end': window['end']}}]
    reviews = []
    for row in entries(value, '复查窗口', 48):
        record(row, '复查窗口')
        ident = code(row.get('id'), '复查 ID')
        reviews.append({'id': ident, 'window': interval(row.get('window'), f'复查 {ident} 窗口',
                                                        (window['start'], window['end']))})
    unique(reviews, '复查')
    return sorted(reviews, key=lambda item: (item['window']['start'], item['window']['end'], item['id']))


def append_reviews(existing, extra):
    """Append follow-up reviews; one review ID can never change its window."""
    merged = {item['id']: item for item in existing}
    for item in extra:
        if item['id'] in merged and merged[item['id']] != item:
            raise InputError(f"复查 ID {item['id']} 已指向另一个窗口")
        merged[item['id']] = item
    return sorted(merged.values(), key=lambda item: (item['window']['start'], item['window']['end'], item['id']))
