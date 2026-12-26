from app import tracing
from app.model import ModelProvider


class Gemini(ModelProvider):
    async def generate(self, instruction, data, schema):
        from google import genai
        from google.genai import types

        options = types.HttpOptions(
            # Also sets Google's server deadline. Stay below the 90s graph timeout.
            timeout=80000,
            retry_options=types.HttpRetryOptions(attempts=1),
        )
        async with genai.Client(
            api_key=self.settings.gemini_api_key.get_secret_value(),
            http_options=options,
        ).aio as client:
            result = await client.models.generate_content(
                model=self.settings.gemini_model,
                contents=data,
                config=types.GenerateContentConfig(
                    system_instruction=instruction,
                    temperature=0,
                    response_mime_type="application/json",
                    response_json_schema=schema,
                ),
            )
            if info := getattr(result, "usage_metadata", None):
                output = getattr(info, "candidates_token_count", None)
                thoughts = getattr(info, "thoughts_token_count", None)
                if type(output) is int and type(thoughts) is int:
                    output += thoughts
                tracing.usage(
                    getattr(info, "prompt_token_count", None),
                    output,
                    getattr(info, "total_token_count", None),
                )
            return result.text
