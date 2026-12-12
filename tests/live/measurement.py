"""Independent receiver sampling; collapse reads belonging to one arrival burst."""


def steady_rate(timeline, duration):
    bursts = []
    for t, size in timeline:
        if bursts and t - bursts[-1][0] <= .02:
            bursts[-1] = (bursts[-1][0], t, size)
        else:
            bursts.append((t, t, size))
    warm = max(1.5, duration * .25)
    base = next(((end, size) for _, end, size in bursts if end >= warm), None)
    if not base or duration - base[0] <= .5:
        return None
    return (timeline[-1][1] - base[1]) * 8 / 1024 / (duration - base[0])
