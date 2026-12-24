"""Voice42 wrapper around Pipecat's DTMF aggregator.

Pipecat's constructor always expects a keypad terminator. An empty agent
setting means "no end key", which this subclass implements without writing
to the aggregator's private attributes after construction.
"""

from __future__ import annotations

from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.frames.frames import InputDTMFFrame
from pipecat.processors.aggregators.dtmf_aggregator import DTMFAggregator


class Voice42DTMFAggregator(DTMFAggregator):
    """Aggregate DTMF digits, optionally without an end key."""

    def __init__(
        self,
        timeout: float = 2.0,
        termination_digit: KeypadEntry | None = KeypadEntry.POUND,
        prefix: str = "DTMF: ",
        **kwargs,
    ):
        self._flush_on_terminator = termination_digit is not None
        super().__init__(
            timeout=timeout,
            termination_digit=termination_digit or KeypadEntry.POUND,
            prefix=prefix,
            **kwargs,
        )

    async def _handle_dtmf_frame(self, frame: InputDTMFFrame):
        is_first_digit = not self._aggregation
        self._aggregation += frame.button.value

        if is_first_digit:
            await self.broadcast_interruption()

        if self._flush_on_terminator and frame.button == self._termination_digit:
            await self._flush_aggregation()
        else:
            self._digit_event.set()
