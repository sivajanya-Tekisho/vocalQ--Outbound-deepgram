import logging
import json
from openai import AsyncOpenAI
from pathlib import Path
from app.core.config import settings

logger = logging.getLogger(__name__)

aclient = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

class LLMService:
    _greeting = "Hello, thank you for calling VocalQ.ai support. How can I help you today?"

    @classmethod
    async def get_response(cls, messages: list, tools: list = None) -> dict:
        """
        Get response from GPT-4o-mini using Chat Completions API.
        """
        try:
            params = {
                "model": "gpt-4o-mini",
                "messages": messages,
                "temperature": 0.7,
            }
            if tools:
                params["tools"] = tools
                params["tool_choice"] = "auto"
                
            response = await aclient.chat.completions.create(**params)
            return response.choices[0].message
        except Exception as e:
            logger.error(f"LLM Completion error: {e}")
            return None

    @classmethod
    async def generate_speech(cls, text: str) -> bytes:
        """
        Generate speech using OpenAI TTS-1.
        Returns raw PCM data that needs conversion to u-law 8k for Twilio.
        """
        try:
            logger.info(f"Generating TTS for: {text[:50]}...")
            response = await aclient.audio.speech.create(
                model="tts-1",
                voice="alloy",
                input=text,
                response_format="pcm"
            )
            return response.content
        except Exception as e:
            logger.error(f"TTS Generation error: {e}")
            return None

    @classmethod
    def get_greeting(cls):
        # Try to read from file first
        try:
            greeting_path = Path(__file__).parent.parent / "assets/greeting.txt"
            if greeting_path.exists():
                return greeting_path.read_text().strip()
        except:
            pass
        return cls._greeting
                                                 
    @classmethod
    async def set_greeting(cls, text: str):
        # 1. Update memory
        cls._greeting = text
        
        # 2. Persist to file
        try:
            assets_dir = Path(__file__).parent.parent / "assets"
            assets_dir.mkdir(exist_ok=True)
            (assets_dir / "greeting.txt").write_text(text)
        except Exception as e:
            logger.error(f"Failed to save greeting text: {e}")

        # 3. Regenerate Audio
        await cls.regenerate_greeting_audio(text)
        logger.info(f"AI Greeting updated and audio regenerated: {text}")

    @classmethod
    async def regenerate_greeting_audio(cls, text: str):
        """
        Regenerates the greeting_ulaw.bin file using OpenAI TTS.
        """
        import audioop
        from pathlib import Path
        
        try:
            # Append language question to ensure it's always asked
            full_text = text.strip()
            if not full_text.endswith((".", "!", "?")):
                full_text += "."
            full_text += " Before we start, which language do you prefer talking with?"
            
            logger.info(f"Regenerating TTS for: {full_text}")
            
            # Generate TTS (pcm output is raw 24kHz 16-bit signed)
            response = await aclient.audio.speech.create(
                model="tts-1",
                voice="alloy",
                input=full_text,
                response_format="pcm"
            )
            raw_audio = response.content # Binary content

            # Downsample 24000 -> 8000
            # audioop.ratecv(fragment, width, nchannels, inrate, outrate, state[, weightA[, weightB]])
            converted_audio, _ = audioop.ratecv(raw_audio, 2, 1, 24000, 8000, None)
            
            # Convert PCM 16-bit -> u-law
            ulaw_audio = audioop.lin2ulaw(converted_audio, 2)
            
            # Save
            output_path = Path(__file__).parent.parent / "assets/greeting_ulaw.bin"
            output_path.write_bytes(ulaw_audio)
            
            logger.info(f"Successfully saved new greeting audio ({len(ulaw_audio)} bytes)")
            
        except Exception as e:
            logger.error(f"Failed to regenerate greeting audio: {e}")

    @classmethod
    async def summarize_call(cls, transcript: list) -> str:
        """
        Generates a summary of the call transcript using an LLM.
        Transcript is expected to be a list of dicts: [{"role": "user/assistant", "content": "..."}]
        """
        if not transcript:
            return "No transcript available."

        try:
            # Format transcript for prompt
            conversation_text = ""
            for turn in transcript:
                role = turn.get("role", "unknown")
                content = turn.get("content", "")
                conversation_text += f"{role.upper()}: {content}\n"
            
            system_prompt = (
                "You are an expert AI call analyst. Summarize the following phone conversation concisely. "
                "Identify the main topic, the user's intent, and the outcome."
            )
            
            response = await aclient.chat.completions.create(
                model="gpt-4o-mini", # or gpt-3.5-turbo
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Here is the transcript:\n\n{conversation_text}"}
                ],
                max_tokens=150
            )
            
            summary = response.choices[0].message.content.strip()
            return summary
            
        except Exception as e:
            logger.error(f"Error generating summary: {e}")
            return "Summary generation failed."
