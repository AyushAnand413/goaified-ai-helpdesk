import logging

import httpx

from app import tracing
from app.model import ModelProvider

logger = logging.getLogger("helpdesk.sarvam")


class Sarvam(ModelProvider):
    async def generate(self, instruction, data, schema):
        from sarvamai import AsyncSarvamAI

        async with httpx.AsyncClient(timeout=60) as transport:
            client = AsyncSarvamAI(
                api_subscription_key=self.settings.sarvam_api_key.get_secret_value(),
                httpx_client=transport,
            )
            logger.info("sarvam request")
            response = await client.chat.completions_v2(
                model=self.settings.sarvam_model,
                messages=[
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": data},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "helpdesk",
                        "strict": True,
                        "schema": schema,
                    },
                },
                temperature=0,
                max_tokens=512 if "answer" in schema.get("properties", {}) else 128,
                request_options={"max_retries": 0},
            )
        if response.usage:
            tracing.usage(
                response.usage.prompt_tokens,
                response.usage.completion_tokens,
                getattr(response.usage, "total_tokens", None),
            )
            logger.info(
                "sarvam tokens input=%s output=%s",
                response.usage.prompt_tokens,
                response.usage.completion_tokens,
            )
        return response.choices[0].message.content
