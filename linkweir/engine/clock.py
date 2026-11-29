from itertools import pairwise


def slices(window, *series):
    start, end = window['start'], window['end']
    boundaries = {start, end}
    for group in series:
        for row in group:
            boundaries.update(value for key in ('start', 'end') if start < (value := row[key]) < end)
    return pairwise(sorted(boundaries))
