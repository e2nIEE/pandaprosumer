"""Return temperature of a producer that cannot deliver all the mass flow its responders ask for."""

import logging

import numpy as np

from pandaprosumer.constants import TEMPERATURE_CONVERGENCE_THRESHOLD_C, MAX_RERUN

logger = logging.getLogger(__name__)


class ReturnTemperatureSolver:
    """
    Return temperature ``t`` a producer short of mass flow gets back: the fixed point of ``t = g(t)``.

    ``g(t)`` is the mix of its responders' returns for the flows it delivers when calculated with the
    return ``t`` (a warmer return lets a power-capped producer push more flow to the responder it serves
    last). The caller computes ``g`` for the return it tried and asks :meth:`next_guess` for the next one.
    The root of ``h(t) = g(t) - t`` lies between the coldest and the warmest responder return: each pass
    narrows that bracket and takes a secant step, replaced by a bisection when it leaves the bracket or the
    bracket stops halving. ``g`` may jump (a storage's discharge gates), hence the stop on the bracket width.

    :param threshold_c: Converged once ``|g(t) - t|``, or the bracket around the root, is at most this (°C)
    :param max_passes: After this many passes without convergence, keep the last return tried with a warning
        (default ``MAX_RERUN``, the limit of the producers' rerun loops, which then never raise because of it)
    """

    def __init__(self, threshold_c=TEMPERATURE_CONVERGENCE_THRESHOLD_C, max_passes=MAX_RERUN):
        self.threshold_c = threshold_c
        self.max_passes = max_passes
        self._passes = 0
        self.started = False
        self._previous = None
        self._below_c = -np.inf
        self._above_c = np.inf
        self._below_tried = self._above_tried = False
        self._widths_c = []

    def next_guess(self, t_tried_c, t_mixed_c, t_returns_c=()):
        """
        Next return temperature to try, or ``None`` once converged.

        :param t_tried_c: Return temperature the producer was calculated with (°C)
        :param t_mixed_c: Mix of the returns its responders give back for the flows it delivered (°C)
        :param t_returns_c: The responders' returns (°C): the mix lies between the lowest and the highest
        """
        h_c = t_mixed_c - t_tried_c
        if abs(h_c) <= self.threshold_c:
            return None
        self.started = True
        self._passes += 1
        if self._passes >= self.max_passes:
            logger.warning("Return temperature not converged after %d passes: keeping %.3f °C (the responders "
                           "give back %.3f °C)", self._passes, t_tried_c, t_mixed_c)
            return None
        if len(t_returns_c) > 0:
            # a mix can equal the coldest or the warmest return (all the flow to one responder):
            # those bounds are admissible guesses, unlike a bound already tried
            if np.min(t_returns_c) > self._below_c:
                self._below_c, self._below_tried = float(np.min(t_returns_c)), False
            if np.max(t_returns_c) < self._above_c:
                self._above_c, self._above_tried = float(np.max(t_returns_c)), False
        if h_c > 0 and t_tried_c >= self._below_c:
            self._below_c, self._below_tried = t_tried_c, True
        elif h_c < 0 and t_tried_c <= self._above_c:
            self._above_c, self._above_tried = t_tried_c, True
        bracketed = np.isfinite(self._below_c) and np.isfinite(self._above_c)
        if bracketed:
            width_c = self._above_c - self._below_c
            if width_c <= self.threshold_c and self._below_c - self.threshold_c <= t_tried_c <= self._above_c + self.threshold_c:
                return None
            self._widths_c.append(width_c)

        guess_c = t_mixed_c
        if self._previous is not None:
            t_previous_c, h_previous_c = self._previous
            if t_tried_c != t_previous_c and h_c != h_previous_c:
                guess_c = t_tried_c - h_c * (t_tried_c - t_previous_c) / (h_c - h_previous_c)
        stalled = len(self._widths_c) >= 3 and self._widths_c[-1] > self._widths_c[-3] / 2
        above_low = guess_c > self._below_c if self._below_tried else guess_c >= self._below_c
        below_high = guess_c < self._above_c if self._above_tried else guess_c <= self._above_c
        if stalled or not (above_low and below_high):
            if bracketed:
                guess_c = (self._below_c + self._above_c) / 2
            else:
                guess_c = t_mixed_c
        self._previous = (t_tried_c, h_c)
        return guess_c
