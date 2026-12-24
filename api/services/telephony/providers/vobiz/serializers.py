"""Vobiz frame serializer with transfer and hangup strategy support."""

from typing import TYPE_CHECKING

from loguru import logger
from pipecat.frames.frames import CancelFrame, EndFrame, Frame
from pipecat.serializers.vobiz import VobizFrameSerializer as PipecatVobizFrameSerializer
from pipecat.utils.enums import EndTaskReason

if TYPE_CHECKING:
    from pipecat.serializers.call_strategies import HangupStrategy, TransferStrategy


class VobizFrameSerializer(PipecatVobizFrameSerializer):
    """Pipecat Vobiz serializer plus conference-transfer teardown."""

    def __init__(
        self,
        stream_id: str,
        call_id: str | None = None,
        auth_id: str | None = None,
        auth_token: str | None = None,
        transfer_strategy: "TransferStrategy | None" = None,
        hangup_strategy: "HangupStrategy | None" = None,
        params: PipecatVobizFrameSerializer.InputParams | None = None,
    ):
        super().__init__(
            stream_id=stream_id,
            call_id=call_id,
            auth_id=auth_id,
            auth_token=auth_token,
            params=params,
        )
        self._transfer_strategy = transfer_strategy
        self._hangup_strategy = hangup_strategy
        self._transfer_attempted = False

    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, (EndFrame, CancelFrame)):
            frame_reason = getattr(frame, "reason", None)
            context = {
                "call_id": self._call_id,
                "auth_id": self._auth_id,
                "auth_token": self._auth_token,
            }

            if (
                frame_reason == EndTaskReason.TRANSFER_CALL.value
                and not self._transfer_attempted
            ):
                self._transfer_attempted = True
                if self._transfer_strategy:
                    success = await self._transfer_strategy.execute_transfer(context)
                    if not success:
                        logger.error(
                            f"Transfer strategy failed for Vobiz call {self._call_id}"
                        )
                else:
                    logger.warning(
                        f"No transfer strategy configured for Vobiz call {self._call_id}"
                    )
                return None

            if self._params.auto_hang_up and not self._hangup_attempted:
                self._hangup_attempted = True
                if self._hangup_strategy:
                    success = await self._hangup_strategy.execute_hangup(context)
                    if not success:
                        logger.error(
                            f"Hangup strategy failed for Vobiz call {self._call_id}"
                        )
                else:
                    await self._hang_up_call()
            return None

        return await super().serialize(frame)


__all__ = ["VobizFrameSerializer"]
