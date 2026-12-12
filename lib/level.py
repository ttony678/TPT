#!/usr/bin/env python3
"""Level sources for close-based trigger and exit evaluation.

A price trigger, a trend-line trigger, and a future indicator trigger
(for example, a close crossing a moving average) have the same shape:
compare a closed bar's close with the level for that bar.  This module
owns that level lookup so checker branches do not each compute their
own level.

Interface
---------
Every level answers two queries:

``value_at(bar, bars=())``
    The level for a closed/evaluated bar.  ``bars`` is the fetched bar
    series in chronological order (oldest first).  Fixed-price and
    trend-line levels do not need the series for their value, except
    that a counted/interpolated trend line uses it as its counting
    history.  An indicator level can use the closes in ``bars`` up to
    and including ``bar``.

``current_value(bar, bars=())``
    The level for the forming/current bar.  The default is
    ``value_at``; trend lines may use a different evaluation instant
    or bar index for the forming bar, preserving the checkers'
    existing coupled/decoupled conventions.

``bar`` is a mapping in one of the shapes the checkers already use:
``open_utc`` (datetime or ISO string), ``open_ts`` (epoch seconds), or
``start_et`` (datetime), plus ``close`` when available.  A query may
also carry ``instant`` when the existing convention evaluates the
level at a specific instant (for example, a decoupled line at the
trigger bar's close or at ``now``).  Series entries use the same bar
shapes and are supplied oldest first.

Only fixed-price and trend-line sources exist today.  A future SMA
level would implement the same interface by locating ``bar`` in
``bars`` and averaging the closes ending at that bar; callers already
pass the fetched series, so they would not change.
"""
import datetime as dt

import instrument


def _parse_instant(value):
    if isinstance(value, dt.datetime):
        instant = value
    elif isinstance(value, (int, float)):
        instant = dt.datetime.fromtimestamp(value, tz=dt.timezone.utc)
    else:
        instant = dt.datetime.fromisoformat(
            str(value).replace("Z", "+00:00"))
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=dt.timezone.utc)
    return instant


def bar_open(bar):
    """The open instant of a checker bar mapping, as an aware datetime."""
    if isinstance(bar, dt.datetime):
        return _parse_instant(bar)
    for key in ("open_utc", "open_ts", "start_et"):
        if bar.get(key) is not None:
            return _parse_instant(bar[key])
    raise KeyError("bar has no open_utc, open_ts, or start_et: %r" % (bar,))


def bar_instant(bar):
    """The instant at which a level is evaluated for ``bar``.

    Most bars evaluate at their open.  A caller whose existing
    convention evaluates at another instant (a decoupled trend line at
    the trigger bar's close, or the forming line at ``now``) supplies
    that instant explicitly as ``instant``.
    """
    if isinstance(bar, dt.datetime):
        return _parse_instant(bar)
    if bar.get("instant") is not None:
        return _parse_instant(bar["instant"])
    return bar_open(bar)


class Level:
    """A level source: the level for a bar, given the fetched series."""

    def value_at(self, bar, bars=()):
        raise NotImplementedError

    def current_value(self, bar, bars=()):
        return self.value_at(bar, bars)


class FixedPriceLevel(Level):
    """A constant level: a price trigger or a price exit.

    The configured value is returned exactly as supplied.  Callers that
    historically converted an exit price with ``float(...)`` construct
    the level with that float, preserving checker JSON types.
    """

    def __init__(self, price):
        self.price = price

    def value_at(self, bar, bars=()):
        return self.price


# Nominal bar-to-bar spacing in seconds, for the interpolation fraction
# when the next line bar has not been fetched yet (IBKR decoupled line).
LINE_TF_SECONDS = {"30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}


class TrendLineLevel(Level):
    """A trend-line level, using the shared ``instrument.Line`` ray math.

    The venue/grid convention is selected by the factory used:

    - ``timestamp``: crypto's gapless grid.  The fractional bar index
      is elapsed time divided by the line timeframe.  ``instant_offset``
      preserves the decoupled convention (evaluate a closed trigger
      bar at its close); ``current_instant_offset`` preserves the
      forming-bar convention separately.
    - ``counted``: CME bar-index counting.  ``counter`` is the
      checker's existing printed-bar counter
      (``count_bars_between`` / ``count_4h_between``), called with the
      chronological ``bars`` series supplied to the query.  The
      forming bar's existing ``+1`` index convention is
      ``current_index_offset``.
    - ``interpolated``: a decoupled CME line.  The fractional index is
      whole printed line bars to the bar containing the evaluation
      instant, plus the elapsed fraction of that bar.

    Construction parses the line config immediately, at the same point
    the checkers previously parsed their ray, so malformed-config
    errors keep their existing precedence.
    """

    def __init__(self, line_cfg, mode, tf_secs=None,
                 instant_offset_secs=0, current_instant_offset_secs=None,
                 counter=None, current_index_offset=0, line_tf=None):
        self.line = instrument.Line.from_cfg(line_cfg)
        self.mode = mode
        self.tf_secs = tf_secs
        self.instant_offset_secs = instant_offset_secs
        self.current_instant_offset_secs = (
            instant_offset_secs if current_instant_offset_secs is None
            else current_instant_offset_secs)
        self.counter = counter
        self.current_index_offset = current_index_offset
        self.line_tf = line_tf

    @classmethod
    def timestamp(cls, line_cfg, tf_secs, instant_offset_secs=0,
                  current_instant_offset_secs=None):
        return cls(line_cfg, "timestamp", tf_secs=tf_secs,
                   instant_offset_secs=instant_offset_secs,
                   current_instant_offset_secs=current_instant_offset_secs)

    @classmethod
    def counted(cls, line_cfg, counter, current_index_offset=0):
        return cls(line_cfg, "counted", counter=counter,
                   current_index_offset=current_index_offset)

    @classmethod
    def interpolated(cls, line_cfg, line_tf):
        return cls(line_cfg, "interpolated", line_tf=line_tf)

    def _interpolated_index(self, instant, bars):
        # The ray is a straight line in log-price vs bar index: whole
        # printed bars from the anchor to the line bar containing the
        # instant, plus the fraction of that bar elapsed at the
        # instant.  This is the IBKR checker's existing decoupled
        # interpolation, moved unchanged.
        a2_time = self.line.a2_ts
        t_ts = int(instant.timestamp())
        idx = None
        for i, b in enumerate(bars):
            if b["open_ts"] <= t_ts:
                idx = i
            else:
                break
        if idx is None:
            raise RuntimeError("no line bar at or before target instant")
        whole = instrument.count_bars_between(
            bars, a2_time, bars[idx]["open_ts"])
        bar_open_ts = bars[idx]["open_ts"]
        if idx + 1 < len(bars):
            next_open_ts = bars[idx + 1]["open_ts"]
        else:
            # Next bar not fetched (forming); use the nominal spacing.
            next_open_ts = bar_open_ts + LINE_TF_SECONDS[self.line_tf]
        if next_open_ts > bar_open_ts:
            fraction = (t_ts - bar_open_ts) / (next_open_ts - bar_open_ts)
        else:
            fraction = 0.0
        fraction = max(0.0, min(1.0, fraction))
        return whole + fraction

    def _value(self, bar, bars, current):
        if self.mode == "timestamp":
            offset = (self.current_instant_offset_secs if current
                      else self.instant_offset_secs)
            instant = bar_instant(bar) + dt.timedelta(seconds=offset)
            return self.line.value_at(self.tf_secs, instant)
        if self.mode == "counted":
            target_ts = int(bar_open(bar).timestamp())
            bars_n = self.counter(bars, self.line.a2_ts, target_ts)
            if current:
                bars_n += self.current_index_offset
            return self.line.value_at_bars(bars_n)
        if self.mode == "interpolated":
            return self.line.value_at_bars(
                self._interpolated_index(bar_instant(bar), bars))
        raise ValueError("unknown trend-line level mode %r" % (self.mode,))

    def value_at(self, bar, bars=()):
        return self._value(bar, bars, current=False)

    def current_value(self, bar, bars=()):
        return self._value(bar, bars, current=True)
