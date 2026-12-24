import httpx

from app import tracing
from app.model import ModelProvider


class Ollama(ModelProvider):
    async def generate(self, instruction, data, schema):
        async with httpx.AsyncClient(
            base_url=self.settings.ollama_url, timeout=85
        ) as client:
            response = await client.post(
                "/api/chat",
                json={
                    "model": self.settings.ollama_model,
                    "stream": False,
                    "think": False,
                    "format": schema,
                    "options": {
                        "temperature": 0,
                        "num_predict": 512
                        if "answer" in schema.get("properties", {})
                        else 100,
                    },
                    "messages": [
                        {"role": "system", "content": instruction},
                        {"role": "user", "content": data},
                    ],
                },
            )
            body = response.raise_for_status().json()
            tracing.usage(body.get("prompt_eval_count"), body.get("eval_count"))
            return body["message"]["content"]
