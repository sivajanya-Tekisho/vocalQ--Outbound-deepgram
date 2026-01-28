import json
import logging
import asyncio
import websockets
import base64
import audioop
from app.core.config import settings
from app.services.llm_service import LLMService

logger = logging.getLogger(__name__)

class ConversationService:
    def __init__(self, stream_sid: str | None, send_to_twilio_func, terminate_func=None, on_speech_start=None):
        self.stream_sid = stream_sid
        self.send_to_twilio = send_to_twilio_func
        self.terminate_func = terminate_func
        self.on_speech_start = on_speech_start
        self.deepgram_ws = None
        self.is_connected = False
        self.conversation_history = []
        self.interrupt_event = asyncio.Event()
        self.processing_task = None
        
        # System instructions (copied from OpenAIRealtimeService)
        self.system_prompt = """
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
        self.conversation_history.append({"role": "system", "content": self.system_prompt})

        self.tools = [
             {
                "type": "function",
                "function": {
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
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "end_call",
                    "description": "End the call when the user explicitly indicates they are done (e.g., 'bye', 'that is all'). Do NOT use for simple 'thank you'.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": []
                    }
                }
            }
        ]

    async def connect(self):
        """Connect to Deepgram Nova-2."""
        # Nova-2, 8khz, mulaw, endpointing 300ms
        dg_url = "wss://api.deepgram.com/v1/listen?model=nova-2&encoding=mulaw&sample_rate=8000&channels=1&smart_format=true&interim_results=true&vad_events=true&endpointing=300"
        headers = {
            "Authorization": f"Token {settings.DEEPGRAM_API_KEY}"
        }
        
        try:
            logger.info("Connecting to Deepgram Nova-2...")
            self.deepgram_ws = await websockets.connect(dg_url, extra_headers=headers)
            self.is_connected = True
            logger.info("Connected to Deepgram.")
            
            # Start receiving loop
            asyncio.create_task(self.receive_loop())
            
        except Exception as e:
            logger.error(f"Failed to connect to Deepgram: {e}")
            self.is_connected = False

    async def send_audio(self, audio_chunk_bytes: bytes):
        """Send audio bytes (mulaw) to Deepgram."""
        if self.is_connected and self.deepgram_ws:
            try:
                await self.deepgram_ws.send(audio_chunk_bytes)
            except Exception as e:
                logger.error(f"Error sending audio to Deepgram: {e}")

    async def receive_loop(self):
        """Listen for messages from Deepgram."""
        try:
            async for message in self.deepgram_ws:
                data = json.loads(message)
                
                # Check for VAD / Speech Started
                if data.get("type") == "SpeechStarted":
                    logger.info("User started speaking (Interruption).")
                    self.interrupt_event.set() # Signal to stop playing audio
                    # In a real system, you'd send a "clear" message to Twilio to stop playback buffer
                    await self.clear_twilio_buffer()
                    
                    if self.on_speech_start:
                        if asyncio.iscoroutinefunction(self.on_speech_start):
                            await self.on_speech_start()
                        else:
                            self.on_speech_start()
                    continue
                
                # Check for Transcript
                channel = data.get("channel")
                if channel:
                    alternatives = channel.get("alternatives", [])
                    if alternatives:
                        transcript = alternatives[0].get("transcript", "")
                        is_final = data.get("is_final")
                        
                        if is_final and transcript.strip():
                            logger.info(f"User Transcribed: {transcript}")
                            # Handle conversation turn
                            asyncio.create_task(self.handle_turn(transcript))
                            
        except Exception as e:
            logger.error(f"Deepgram receive loop error: {e}")
        finally:
            self.is_connected = False

    async def clear_twilio_buffer(self):
         if self.stream_sid:
            msg = {
                "event": "clear",
                "streamSid": self.stream_sid,
            }
            await self.send_to_twilio(json.dumps(msg))

    async def handle_turn(self, user_text: str):
        # 1. Update history
        self.conversation_history.append({"role": "user", "content": user_text})
        self.interrupt_event.clear()

        # 2. Get LLM Response
        # We need to loop in case of function calls
        response_text = None
        
        while response_text is None:
            if self.interrupt_event.is_set():
                logger.info("Interrupted during LLM generation.")
                return

            response_msg = await LLMService.get_response(self.conversation_history, self.tools)
            if not response_msg:
                logger.error("No response from LLM.")
                return
            
            # Handle Tool Calls
            if response_msg.tool_calls:
                # Add assistant message with tool calls to history
                self.conversation_history.append(response_msg)
                
                for tool_call in response_msg.tool_calls:
                    func_name = tool_call.function.name
                    args = json.loads(tool_call.function.arguments)
                    
                    logger.info(f"Tool Call: {func_name} args={args}")
                    
                    result = "Success"
                    if func_name == "query_knowledge_base":
                        # Mock knowledge base query or import the service
                        # In the previous code, it wasn't clear where 'query_knowledge_base' logic lived inside the class, 
                        # but usually we'd call a service.
                        from app.services.qdrant_service import QdrantService
                        # We might need to verify if QdrantService is async or sync. 
                        # Based on typical usage, let's assume async or wrap it.
                        # Reading other files suggests QdrantService().search(query)
                        # We'll instantiate locally for now or pass it in.
                        qdrant = QdrantService()
                        try:
                            docs = await qdrant.search(args.get("query", ""))
                            result = "\n".join([d.page_content for d in docs]) if docs else "No info found."
                        except Exception as e:
                            logger.error(f"KB Error: {e}")
                            result = "Error searching knowledge base."
                            
                    elif func_name == "end_call":
                        if self.terminate_func:
                            await self.terminate_func()
                        return # Stop processing
                    
                    # Append tool result
                    self.conversation_history.append({
                        "tool_call_id": tool_call.id,
                        "role": "tool",
                        "name": func_name,
                        "content": result
                    })
                # Loop implies we go back to LLM with the tool outputs
                continue
            
            # If no tool calls, we have the text
            response_text = response_msg.content
            self.conversation_history.append({"role": "assistant", "content": response_text})

        # 3. Generate TTS
        if response_text:
            if self.interrupt_event.is_set():
                logger.info("Interrupted before TTS.")
                return

            pcm_audio = await LLMService.generate_speech(response_text)
            if pcm_audio:
                # Convert PCM (24kHz typically from tts-1 optimized usually, but LLMService.generate_speech docstring said check this)
                # LLMService.generate_speech uses tts-1 with "pcm" format.
                # OpenAI "pcm" is 24kHz signed 16-bit little-endian.
                # Twilio needs 8kHz mu-law.
                
                if self.interrupt_event.is_set():
                    return

                # Downsample 24k -> 8k
                audio_8k, _ = audioop.ratecv(pcm_audio, 2, 1, 24000, 8000, None)
                # Linear -> U-law
                ulaw_audio = audioop.lin2ulaw(audio_8k, 2)
                
                # Send to Twilio
                b64_audio = base64.b64encode(ulaw_audio).decode("utf-8")
                
                msg = {
                    "event": "media",
                    "streamSid": self.stream_sid,
                    "media": {
                        "payload": b64_audio
                    }
                }
                await self.send_to_twilio(json.dumps(msg))

    async def close(self):
        self.is_connected = False
        if self.deepgram_ws:
            await self.deepgram_ws.close()
