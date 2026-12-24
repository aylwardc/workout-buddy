from . import personal_model as model, personal_phases


def decide(rounded, lifts, lowers):
    """Neither intervals may separate phases. Either direction can come first."""
    order = sorted((start, direction) for direction, runs in enumerate((lifts, lowers))
                   for start, _ in runs)
    paired = bool(lifts) and len(lifts) == len(lowers) and all(
        a[1] != b[1] for a, b in zip(order, order[1:]))
    count = len(lifts) if paired and abs(len(lifts) - rounded) == 1 else rounded
    return dict(count=count, rounded=rounded, lifts=len(lifts), lowers=len(lowers), paired=paired)


def predict(nets, example, expected=None):
    pred = model.predict(nets, example, True)
    timing = personal_phases.phases(nets, example, True)
    if expected is not None and (pred['estimate'] != expected['estimate']
                                 or pred['count'] != expected['count']
                                 or timing['lift'] != expected['lifts']):
        raise ValueError('original rich prediction changed')
    return dict(decide(pred['count'], timing['lift'], timing['lower']), estimate=pred['estimate'])
