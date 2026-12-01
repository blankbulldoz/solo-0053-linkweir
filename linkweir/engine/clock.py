from itertools import pairwise


def slices(window, *series, moments=None):
    start, end = window['start'], window['end']
    boundaries = {start, end}
    for group in series:
        for row in group:
            boundaries.update(value for key in ('start', 'end') if start < (value := row[key]) < end)
    if moments:
        boundaries.update(value for value in moments if start < value < end)
    return pairwise(sorted(boundaries))
