"""Key velocity curve settings, calibration, and the engine's lookup tables."""

from bisect import bisect_right

VELOCITY_MODES = ("off", "split")
VELOCITY_INPUTS = (40, 79, 104)
VELOCITY_ENDPOINTS = ((1, 1), (127, 127))
VELOCITY_DEFAULT_POINTS = [[value, value] for value in VELOCITY_INPUTS]

# The three captured passages target piano, mezzo-forte, and forte. These
# velocities form a roughly geometric sequence, so each dynamic step has a
# similar perceived loudness change. They also leave headroom below piano and
# above forte, so expressive playing still has room to reach 1 and 127 instead
# of crowding every firm note into the top of the range.
VELOCITY_DYNAMICS = ("soft", "medium", "firm")
VELOCITY_TARGETS = VELOCITY_INPUTS
VELOCITY_MIN_NOTES = 5


def defaults():
    return {
        "mode": "off",
        "white": [list(point) for point in VELOCITY_DEFAULT_POINTS],
        "black": [list(point) for point in VELOCITY_DEFAULT_POINTS],
        "bass_treble": 0,
    }


def valid_controls(value):
    """Return the three fixed-input curve points, or None when invalid."""
    return _valid_anchors(value, VELOCITY_INPUTS)


def _valid_anchors(value, anchors):
    if not isinstance(value, list) or len(value) != len(anchors):
        return None
    points = []
    for pair, anchor in zip(value, anchors):
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(type(number) is not int for number in pair)
                or pair[0] != anchor or not 1 <= pair[1] <= 127):
            return None
        points.append([pair[0], pair[1]])
    if any(first[1] > second[1] for first, second in zip(points, points[1:])):
        return None
    return points


def normalize(value):
    loaded = value if isinstance(value, dict) else {}
    mode = loaded.get("mode")
    if mode not in VELOCITY_MODES:
        mode = "off"
    white = valid_controls(loaded.get("white"))
    if white is None:
        white = [list(point) for point in VELOCITY_DEFAULT_POINTS]
    black = valid_controls(loaded.get("black"))
    if black is None:
        black = [list(point) for point in VELOCITY_DEFAULT_POINTS]
    amount = loaded.get("bass_treble")
    if type(amount) is not int or not 0 <= amount <= 100:
        amount = 0
    return {"mode": mode, "white": white, "black": black, "bass_treble": amount}


def calibration(samples, color=None):
    """Build curve points from the three captured passages.

    Each key color is calibrated from the median velocity of the soft, medium,
    and firm passages. Using the median keeps a few accidental loud or quiet
    notes from moving the center of the passage. The measured centers are
    connected to the dynamic targets, then sampled at the fixed editor anchors
    so manual adjustments keep the same three inputs for every keyboard.
    """
    if color is not None and color not in ("white", "black"):
        raise ValueError("Choose white or black keys.")
    if samples is None:
        raise ValueError("Play all three rounds first.")
    if not isinstance(samples, dict):
        raise ValueError(
            "The calibration notes weren’t received. Try again.")
    colors = (color,) if color else ("white", "black")
    centers = {name: [] for name in colors}
    for name in VELOCITY_DYNAMICS:
        passage = samples.get(name)
        if not isinstance(passage, dict):
            raise ValueError(_passage_error(name, colors))
        for key in colors:
            values = passage.get(key)
            if not isinstance(values, list) or len(values) < VELOCITY_MIN_NOTES:
                raise ValueError(
                    f"Play at least {VELOCITY_MIN_NOTES} {key} keys during the "
                    f"{name} round.")
            if any(type(value) is not int or not 1 <= value <= 127 for value in values):
                raise ValueError("One of the notes had an invalid velocity. Try again.")
            centers[key].append(median(values))

    curves = {}
    for key in colors:
        soft, medium, firm = centers[key]
        if not soft < medium < firm:
            raise ValueError(
                f"Play the {key}-key rounds from soft to firm, with a clear "
                "change in touch.")
        curves[key] = calibrated_points([soft, medium, firm])
    return curves


def _passage_error(name, colors):
    if len(colors) == 2:
        return f"Play the {name} round on white and black keys."
    return f"Play the {name} round on {colors[0]} keys."


def calibrated_points(centers):
    """Fit the measured passages, then read the response at fixed anchors."""
    measured = []
    count = len(centers)
    for index, (center, target) in enumerate(zip(centers, VELOCITY_TARGETS)):
        # Leave one free input step for every later anchor and for 127 itself.
        highest = 127 - (count - index)
        value = min(max(center, 2), highest)
        if measured:
            value = max(value, measured[-1][0] + 1)
        measured.append([value, target])
    table = curve_values(_full_points(measured))
    return [[anchor, table[anchor]] for anchor in VELOCITY_INPUTS]


def median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle] + 1) // 2


_curve_cache = {}


def curve_table(points):
    """Return the 128-entry lookup table used by the engine.

    ``points`` are the three fixed-input control points. The table follows a
    monotone cubic (PCHIP) through those points and the fixed endpoints.
    Unlike linear segments, this keeps the response smooth as the player
    crosses between the calibrated soft, medium, and firm regions without
    overshooting or introducing new dynamic bumps.
    """
    key = tuple(tuple(point) for point in points)
    table = _curve_cache.get(key)
    if table is None:
        table = curve_values(_full_points(points))
        if len(_curve_cache) > 64:
            _curve_cache.clear()
        _curve_cache[key] = table
    return list(table)


def _full_points(points):
    return [list(VELOCITY_ENDPOINTS[0]), *points, list(VELOCITY_ENDPOINTS[1])]


def curve_values(points):
    """Return the 128-entry table for a full curve with both endpoints."""
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    slopes = _slopes(xs, ys)
    table = []
    for key in range(128):
        value = _evaluate(xs, ys, slopes, float(key))
        table.append(max(1, min(127, int(value + 0.5))))
    return table


def _slopes(xs, ys):
    count = len(xs)
    intervals = [xs[index + 1] - xs[index] for index in range(count - 1)]
    deltas = [(ys[index + 1] - ys[index]) / intervals[index]
              for index in range(count - 1)]
    if count == 2:
        return [deltas[0], deltas[0]]
    slopes = [0.0] * count
    slopes[0] = _edge_slope(intervals[0], intervals[1], deltas[0], deltas[1])
    slopes[-1] = _edge_slope(intervals[-1], intervals[-2], deltas[-1], deltas[-2])
    for index in range(1, count - 1):
        if deltas[index - 1] == 0 or deltas[index] == 0:
            slopes[index] = 0.0
        else:
            first = 2 * intervals[index] + intervals[index - 1]
            second = intervals[index] + 2 * intervals[index - 1]
            slopes[index] = ((first + second) /
                             (first / deltas[index - 1] + second / deltas[index]))
    return slopes


def _edge_slope(first, second, first_delta, second_delta):
    slope = ((2 * first + second) * first_delta - first * second_delta) / (first + second)
    return max(0.0, slope)


def _evaluate(xs, ys, slopes, value):
    if value <= xs[0]:
        return ys[0]
    if value >= xs[-1]:
        return ys[-1]
    index = bisect_right(xs, value) - 1
    width = xs[index + 1] - xs[index]
    position = (value - xs[index]) / width
    squared = position * position
    cubed = squared * position
    return ((2 * cubed - 3 * squared + 1) * ys[index]
            + (cubed - 2 * squared + position) * width * slopes[index]
            + (-2 * cubed + 3 * squared) * ys[index + 1]
            + (cubed - squared) * width * slopes[index + 1])
