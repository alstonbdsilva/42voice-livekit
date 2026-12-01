"""Azure authentication and transport with Voice42's OpenAI realtime behavior."""

from api.services.pipecat.realtime.openai_realtime import Voice42OpenAIRealtimeLLMService
from pipecat.services.azure.realtime.llm import AzureRealtimeLLMService


class Voice42AzureRealtimeLLMService(
    Voice42OpenAIRealtimeLLMService, AzureRealtimeLLMService
):
    """Share OpenAI conversation handling while retaining Azure's constructor."""

    async def _connect(self):
        await AzureRealtimeLLMService._connect(self)
