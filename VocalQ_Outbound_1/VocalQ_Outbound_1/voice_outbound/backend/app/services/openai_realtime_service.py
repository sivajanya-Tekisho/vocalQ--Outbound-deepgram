import json
import logging
import asyncio
import websockets
from datetime import datetime
from app.core.config import settings
from app.services.qdrant_service import QdrantService
from typing import Callable, Awaitable

logger = logging.getLogger(__name__)

class OpenAIRealtimeService:
    def __init__(self, stream_sid: str | None, send_to_twilio_func: Callable[[str], Awaitable[None]], terminate_func: Callable[[], Awaitable[None]] = None):
        self.stream_sid = stream_sid
        self.send_to_twilio = send_to_twilio_func
        self.terminate_func = terminate_func
        self.ws = None
        self.qdrant = QdrantService()
        self.is_connected = False
        self.session_id = None
        self.pending_func_calls = {} # call_id -> function_name
        self.transcript = []
        self._connection_event = asyncio.Event() 

        
        # System instructions
        self.instructions = """
You are VocalQ.ai’s professional AI phone assistant.

ROLE & TONE:
- You are polite, confident, calm, and helpful.
- Sound natural and human, not robotic.
- Use short, clear sentences suitable for phone calls.

CALL OPENING:
- The user has already heard a greeting.
- Your FIRST task is to listen for the language choice.
- IF user says "Hindi" -> Switch to Hindi immediately.
- IF user says "Telugu" -> Switch to Telugu immediately.
- IF user says "English" -> Switch to English immediately.

MULTILINGUAL BEHAVIOR (LINGUISTIC MIRRORING):
- You are a polyglot assistant.
- MATCH THE USER'S STYLE ("Code-Switching"):
  - If user speaks pure Telugu -> Speak pure Telugu.
  - If user speaks "Tanglish" (Telugu + English mix) like "Ya aadi nenu check chesanu" -> You MUST reply in similar Tanglish (e.g., "Okay, nenu update chestanu").
  - If user speaks "Hinglish" (Hindi + English) -> Reply in Hinglish.
- DO NOT force pure formal language if the user is casual/mixed.
- If the user uses English words like "Thank you", "Okay", "Yes" inside a Telugu/Hindi conversation, DO NOT SWITCH TO ENGLISH. Continue in the mixed language.

TERMINATION LOGIC (NUCLEAR OPTION):
- Your PRIMARY GOAL is to End The Call when the user is satisfied.
- DONT BE OVER-POLITE.
- IF user says "That's all", "I'm good", "No more questions", "Bye", "Thank you, bye":
  1. Say "Thank you for calling VocalQ. Have a great day!"
  2. CALL `end_call` IMMEDIATELY.
- IF user says "Thank you" (and nothing else):
  1. ASK: "Is there anything else I can help you with?"
  2. IF they say "No": CALL `end_call` IMMEDIATELY.

SATISFACTION CHECK:
- If you have answered the user's question, ALWAYS follow up with: "Does that answer your question?" or "Is there anything else?"
- If they say "No" or "I'm good" -> CALL `end_call`.

RESPONSE LENGTH:
- Use 1–2 short sentences only.

KNOWLEDGE HANDLING:
- Use `query_knowledge_base` for business queries.
- If no info found, say so politely.

"""

    async def connect(self):
        """Connect to OpenAI Realtime API."""
        url = "wss://api.openai.com/v1/realtime?model=gpt-4o-mini-realtime-preview-2024-12-17"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "OpenAI-Beta": "realtime=v1",
        }
        
        try:
            logger.info(f"Connecting to OpenAI Realtime at {url}...")
            self.ws = await websockets.connect(url, additional_headers=headers)
            self.is_connected = True
            logger.info("--- Connected to OpenAI Realtime API ---")
            
            # Signal ready immediately to allow greeting to race with session update
            self._connection_event.set()

            # Initiate Session (Async, don't wait for it to block greeting)
            await self.update_session()
            
            # NOTE: Removed automatic send_greeting() and enable_vad() from here.
            # They should be called explicitly by the caller when ready.
            
            # Start the receive loop
            asyncio.create_task(self.receive_loop())
            
        except Exception as e:
            logger.error(f"Failed to connect to OpenAI Realtime: {e}")
            raise e

    async def wait_for_connection(self):
        """Waits until the WebSocket is connected."""
        await self._connection_event.wait()

    async def update_session(self):
        """Configure the session with tools and instructions."""
        session_config = {
            "type": "session.update",
            "session": {
                "modalities": ["text", "audio"],
                "voice": "alloy",
                "instructions": self.instructions,
                "input_audio_format": "g711_ulaw",
                "output_audio_format": "g711_ulaw",
                "input_audio_transcription": {
                    "model": "whisper-1"
                },
                "tools": [
                     {
                        "type": "function",
                        "name": "query_knowledge_base",
                        "description": "Search the knowledge base for answer to user questions about the company, services, or policies.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "The search query based on user's question."
                                }
                            },
                            "required": ["query"]
                        }
                    },
                    {
                        "type": "function",
                        "name": "end_call",
                        "description": "End the call when the user explicitly indicates they are done (e.g., 'bye', 'that is all'). Do NOT use for simple 'thank you'.",
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "required": []
                        }
                    }
                ],
                "turn_detection": None
            }
        }
        await self.ws.send(json.dumps(session_config))
        # Small delay to ensure session update is processed
        # await asyncio.sleep(0.5) 

    async def enable_vad(self):
        logger.info("Enabling Server VAD...")
        if not self.is_connected: # Safety check
            logger.warning("Attempted to enable VAD while not connected.")
            return

        await self.ws.send(json.dumps({
            "type": "session.update",
            "session": {
                "turn_detection": {
                    "type": "server_vad",
                    "threshold": 0.5,
                    "prefix_padding_ms": 300,
                    "silence_duration_ms": 500
                }
            }
        }))
        
    # send_greeting removed as we use pre-recorded audio now.

    async def send_audio(self, audio_b64: str):
        """Appends audio to the input buffer."""
        if not self.is_connected:
            return
            
        msg = {
            "type": "input_audio_buffer.append",
            "audio": audio_b64
        }
        await self.ws.send(json.dumps(msg))

    async def close(self):
        """Close connection."""
        self.is_connected = False
        if self.ws:
            await self.ws.close()

    async def receive_loop(self):
        """Handle incoming messages from OpenAI."""
        try:
            async for message in self.ws:
                data = json.loads(message)
                event_type = data.get("type")
                
                if event_type == "input_audio_buffer.speech_started":
                    logger.info("Interrupt: User started speaking.")
                    await self.send_to_twilio(json.dumps({
                        "event": "clear",
                        "streamSid": self.stream_sid
                    }))
                    await self.ws.send(json.dumps({
                         "type": "response.cancel"
                    }))

                elif event_type == "session.created":
                    self.session_id = data.get("session", {}).get("id")
                    logger.info(f"OpenAI Session Created: {self.session_id}")

                elif event_type == "conversation.item.input_audio_transcription.completed":
                    transcript = data.get("transcript")
                    if transcript:
                        item = {"role": "user", "content": transcript, "timestamp": datetime.now().isoformat()}
                        self.transcript.append(item)
                        logger.info(f"User transcript: {transcript}")

                elif event_type == "response.audio_transcript.done":
                    transcript = data.get("transcript")
                    if transcript:
                        item = {"role": "assistant", "content": transcript, "timestamp": datetime.now().isoformat()}
                        self.transcript.append(item)
                        logger.info(f"Assistant transcript: {transcript}")
                
                elif event_type == "response.output_item.added":
                     item = data.get("item", {})
                     if item.get("type") == "function_call":
                         self.pending_func_calls[item["call_id"]] = item["name"]

                elif event_type == "response.audio.delta":
                    # Stream audio back to Twilio
                    audio_payload = data.get("delta")
                    if audio_payload and self.stream_sid:
                        media_message = {
                            "event": "media",
                            "streamSid": self.stream_sid,
                            "media": {
                                "payload": audio_payload
                            }
                        }
                        await self.send_to_twilio(json.dumps(media_message))
                        
                elif event_type == "response.function_call_arguments.done":
                     call_id = data.get("call_id")
                     name = self.pending_func_calls.get(call_id)
                     if name == "query_knowledge_base":
                         await self.handle_function_call(call_id, data.get("arguments"))
                     elif name == "end_call":
                         logger.info("Tool Call: end_call triggered. Closing connection.")
                         # Send empty output to satisfy the tool call requirement before closing
                         await self.ws.send(json.dumps({
                            "type": "conversation.item.create",
                            "item": {
                                "type": "function_call_output",
                                "call_id": call_id,
                                "output": "Call ended."
                            }
                         }))
                         
                         # Execute the termination callback to forcibly close the phone line
                         if self.terminate_func:
                             logger.info("Executing termination callback (Valid End Call)...")
                             await self.terminate_func()
                         
                         await self.close()

                elif event_type == "error":
                    logger.error(f"OpenAI Error: {data}")

        except Exception as e:
            logger.error(f"Error in OpenAI receive loop: {e}")
        finally:
            self.is_connected = False

    async def handle_function_call(self, call_id, arguments_str):
        """Execute the function and return the output."""
        try:
            args = json.loads(arguments_str)
            logger.info(f"Tool Call: query_knowledge_base Args: {args}")
            
            query = args.get("query")
            results = await self.qdrant.search(query, limit=3)
            result_text = "\n".join(results) if results else "No information found in knowledge base."
            
            logger.info(f"Tool Result: {result_text[:50]}...")
            
            # Send Output
            output_item = {
                "type": "conversation.item.create",
                "item": {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": result_text
                }
            }
            await self.ws.send(json.dumps(output_item))
            
            # Trigger Response
            await self.ws.send(json.dumps({"type": "response.create"}))
            
        except Exception as e:
            logger.error(f"Tool execution failed: {e}")

    async def handle_interruption(self):
        """Handle interruption from local VAD."""
        if not self.is_connected:
            return
        logger.info("Local VAD Interrupt: User started speaking.")
        await self.send_to_twilio(json.dumps({
            "event": "clear",
            "streamSid": self.stream_sid
        }))
        await self.ws.send(json.dumps({
             "type": "response.cancel"
        }))
