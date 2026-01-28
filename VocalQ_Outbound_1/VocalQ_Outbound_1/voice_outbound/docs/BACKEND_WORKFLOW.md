# VocalQ.ai - Outbound Voice Agent Backend Workflow

## Overview

This document provides a detailed explanation of how the backend processes outbound voice calls using OpenAI's Realtime API with Silero VAD. It covers the complete journey from call initiation to call completion.

---

## Table of Contents

1. [System Startup](#1-system-startup)
2. [Outbound Call Initiation](#2-outbound-call-initiation)
3. [Twilio Webhook Handling](#3-twilio-webhook-handling)
4. [WebSocket Audio Streaming](#4-websocket-audio-streaming)
5. [OpenAI Realtime Integration](#5-openai-realtime-integration)
6. [Voice Activity Detection (VAD)](#6-voice-activity-detection-vad)
7. [Real-Time Conversation Loop](#7-real-time-conversation-loop)
8. [Knowledge Base (RAG) Integration](#8-knowledge-base-rag-integration)
9. [Call Completion & Cleanup](#9-call-completion--cleanup)
10. [Retry Logic](#10-retry-logic)
11. [Services Reference](#11-services-reference)

---

## 1. System Startup

### 1.1 Server Initialization Flow

When you run `python run_server.py`, the following sequence occurs:

```
┌─────────────────────────────────────────────────────────────────┐
│                    SYSTEM STARTUP SEQUENCE                      │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  run_server.py                                                  │
│       │                                                         │
│       ▼                                                         │
│  Load .env file (dotenv)                                        │
│       │                                                         │
│       ▼                                                         │
│  Start Uvicorn Server (port 8000)                               │
│       │                                                         │
│       ▼                                                         │
│  FastAPI App Initialization (main.py)                           │
│       │                                                         │
│       ├──▶ Configure CORS middleware                            │
│       │                                                         │
│       ├──▶ Register API routers                                 │
│       │    • /api/v1/calls                                      │
│       │    • /api/v1/admin                                      │
│       │    • /api/v1/stream (WebSocket)                         │
│       │    • /api/v1/admin/knowledge                            │
│       │    • /api/v1/outbound                                   │
│       │                                                         │
│       └──▶ Startup Event Handler                                │
│                 │                                               │
│                 ▼                                                │
│       Launch OutboundService.process_queue()                    │
│       (Background Task - runs continuously)                     │
│                 │                                               │
│                 ▼                                                │
│       Load Silero VAD Model (~3MB PyTorch model)                │
│                 │                                               │
│                 ▼                                                │
│       Initialize Qdrant Service (Vector DB connection)         │
│                 │                                               │
│                 ▼                                                │
│       ✓ SERVER READY (http://0.0.0.0:8000)                      │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 1.2 Startup Code Reference

**Entry Point** - [run_server.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/run_server.py):
```python
load_dotenv(dotenv_path=env_path, override=True)
uvicorn.run("app.main:app", host="0.0.0.0", port=8000, log_level="debug", reload=True)
```

**FastAPI App** - [main.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/app/main.py):
```python
@app.on_event("startup")
async def startup_event():
    from app.api.endpoints.outbound import outbound_service
    if not outbound_service.is_running:
        asyncio.create_task(outbound_service.process_queue())
```

---

## 2. Outbound Call Initiation

### 2.1 API Request Flow

Users initiate outbound calls via the REST API or frontend dashboard:

```
┌─────────────────────────────────────────────────────────────────┐
│                    CALL INITIATION FLOW                         │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Frontend Dashboard                                             │
│       │                                                         │
│       │  User enters phone numbers:                             │
│       │  "+1234567890, +1987654321"                             │
│       │                                                         │
│       ▼                                                         │
│  POST /api/v1/outbound/start                                    │
│  {                                                              │
│      "phone_numbers": ["+1234567890", "+1987654321"]            │
│  }                                                              │
│       │                                                         │
│       ▼                                                         │
│  OutboundService.add_to_queue()                                 │
│       │                                                         │
│       ├──▶ For each phone number:                               │
│       │         │                                               │
│       │         ▼                                               │
│       │    Check if contact exists in DB                        │
│       │         │                                               │
│       │         ├── YES: Get contact_id                         │
│       │         │                                               │
│       │         └── NO: Create new contact                      │
│       │                  Insert into 'contacts' table           │
│       │                                                         │
│       │         │                                               │
│       │         ▼                                               │
│       │    Insert into 'call_queue' table                       │
│       │    {                                                    │
│       │        contact_id: uuid,                                │
│       │        scheduled_time: now,                             │
│       │        status: "pending",                               │
│       │        attempt_count: 0                                 │
│       │    }                                                    │
│       │                                                         │
│       ▼                                                         │
│  Response: "Added 2 numbers to queue"                           │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 2.2 Queue Processing

The background queue processor continuously polls the database:

```python
# outbound_service.py - process_queue()

async def process_queue(self):
    self.is_running = True
    
    while True:  # Infinite loop
        # 1. Fetch one pending call from database
        prospect = supabase.table("call_queue")
            .select("*, contacts(phone_number)")
            .eq("status", "pending")
            .limit(1)
            .execute()
        
        if not prospect.data:
            # Also check retry_scheduled items
            prospect = supabase.table("call_queue")
                .select("*, contacts(phone_number)")
                .eq("status", "retry_scheduled")
                .lte("next_retry_at", now_iso)
                .limit(1)
                .execute()
        
        if not prospect.data:
            await asyncio.sleep(5)  # No work, wait 5 seconds
            continue
        
        # 2. Get ngrok public URL for webhook
        public_url = await self.get_ngrok_url()
        
        # 3. Trigger Twilio call
        webhook_url = f"{public_url}/api/v1/calls/twilio?queue_id={queue_id}"
        
        call = self.client.calls.create(
            to=phone_number,
            from_=settings.TWILIO_PHONE_NUMBER,
            url=webhook_url
        )
        
        # 4. Update database with call SID
        supabase.table("call_queue").update({
            "call_sid": call.sid,
            "status": "calling"
        }).eq("id", queue_id).execute()
        
        # 5. Wait for call to complete
        final_status = await self.wait_for_call_completion(call.sid)
        
        # 6. Handle result (answered or retry)
        await asyncio.sleep(10)  # Delay between calls
```

### 2.3 ngrok URL Detection

For local development, the system auto-detects the ngrok tunnel:

```python
async def get_ngrok_url(self):
    async with httpx.AsyncClient() as client:
        response = await client.get("http://127.0.0.1:4040/api/tunnels")
        data = response.json()
        for tunnel in data.get("tunnels", []):
            if tunnel.get("proto") == "https":
                return tunnel.get("public_url")
    return None
```

---

## 3. Twilio Webhook Handling

### 3.1 Webhook Request Flow

When a call connects, Twilio sends a webhook request to our server:

```
┌─────────────────────────────────────────────────────────────────┐
│                    TWILIO WEBHOOK FLOW                          │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Twilio (Call Connected)                                        │
│       │                                                         │
│       ▼                                                         │
│  POST /api/v1/calls/twilio                                      │
│       │                                                         │
│       │  Query Params:                                          │
│       │    queue_id=uuid                                        │
│       │    attempt_count=1                                      │
│       │                                                         │
│       │  Form Data (from Twilio):                               │
│       │    From=+1234567890                                     │
│       │    To=+1TWILIONUMBER                                    │
│       │    CallSid=CA...                                        │
│       │                                                         │
│       ▼                                                         │
│  calls.py - twilio_webhook()                                    │
│       │                                                         │
│       ├──▶ Extract caller number from form data                 │
│       │                                                         │
│       ├──▶ Determine WebSocket protocol (ws/wss)                │
│       │                                                         │
│       ├──▶ Build WebSocket URL                                  │
│       │    "wss://your-ngrok.io/api/v1/stream"                  │
│       │                                                         │
│       ▼                                                         │
│  Return TwiML Response                                          │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 3.2 TwiML Response Structure

The webhook returns TwiML (Twilio Markup Language) that instructs Twilio to stream audio:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Connect>
        <Stream url="wss://your-ngrok.io/api/v1/stream">
            <Parameter name="callerNumber" value="+1234567890" />
            <Parameter name="queueId" value="uuid-here" />
            <Parameter name="attemptCount" value="1" />
        </Stream>
    </Connect>
</Response>
```

**What this does:**
- `<Connect>` - Keeps the call connected
- `<Stream>` - Opens a WebSocket to the specified URL
- `<Parameter>` - Passes metadata to the WebSocket handler

---

## 4. WebSocket Audio Streaming

### 4.1 Connection Establishment

Once Twilio receives the TwiML, it opens a WebSocket connection:

```
┌─────────────────────────────────────────────────────────────────┐
│                 WEBSOCKET CONNECTION FLOW                       │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Twilio                          Our Server                     │
│    │                                  │                         │
│    │  WebSocket Connect               │                         │
│    │─────────────────────────────────▶│                         │
│    │                                  │                         │
│    │                    websocket.accept()                      │
│    │                                  │                         │
│    │  {"event": "connected"}          │                         │
│    │─────────────────────────────────▶│                         │
│    │                                  │                         │
│    │                    Create OpenAIRealtimeService            │
│    │                    Start connecting to OpenAI              │
│    │                                  │                         │
│    │  {"event": "start",              │                         │
│    │   "start": {                     │                         │
│    │     "streamSid": "MZ...",        │                         │
│    │     "customParameters": {...}    │                         │
│    │   }}                             │                         │
│    │─────────────────────────────────▶│                         │
│    │                                  │                         │
│    │                    Extract stream_sid                      │
│    │                    Log call to database                    │
│    │                    Wait for OpenAI connection              │
│    │                    Send greeting                           │
│    │                    Enable VAD                              │
│    │                                  │                         │
│    │  {"event": "media", ...}         │                         │
│    │─────────────────────────────────▶│  (Audio streaming       │
│    │◀─────────────────────────────────│   begins)               │
│    │  {"event": "media", ...}         │                         │
│    │                                  │                         │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 4.2 WebSocket Message Types

**Incoming from Twilio:**

| Event | Description | Action |
|-------|-------------|--------|
| `connected` | WebSocket connected | Log connection |
| `start` | Stream metadata received | Extract stream_sid, init services |
| `media` | Audio chunk received | Process with VAD, forward to OpenAI |
| `stop` | Stream stopping | Close connections |

**Outgoing to Twilio:**

| Event | Description | Purpose |
|-------|-------------|---------|
| `media` | Audio response | Play AI audio to caller |
| `clear` | Clear audio buffer | Stop current playback (for interruption) |

### 4.3 WebSocket Handler Code

[websocket.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/app/api/endpoints/websocket.py):

```python
@router.websocket("/stream")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    
    # Pre-initialize OpenAI connection
    realtime_service = OpenAIRealtimeService(
        stream_sid=None, 
        send_to_twilio_func=send_to_twilio
    )
    init_task = asyncio.create_task(realtime_service.connect())
    
    while True:
        message = await websocket.receive_text()
        data = json.loads(message)
        event = data.get("event")
        
        if event == "start":
            # Extract stream_sid and metadata
            stream_sid = data["start"]["streamSid"]
            realtime_service.stream_sid = stream_sid
            
            # Wait for OpenAI to be ready
            await realtime_service.wait_for_connection()
            
            # Start the conversation
            await realtime_service.send_greeting()
            await realtime_service.enable_vad()
            
        elif event == "media":
            # Process incoming audio
            payload = data['media']['payload']
            
            # VAD check for interruption
            chunk_bytes = base64.b64decode(payload)
            speech_prob = vad_service.is_speech(chunk_bytes)
            
            if speech_prob > 0.5 and not vad_active:
                vad_active = True
                await realtime_service.handle_interruption()
            
            # Forward to OpenAI
            await realtime_service.send_audio(payload)
```

---

## 5. OpenAI Realtime Integration

### 5.1 Connecting to OpenAI Realtime API

[openai_realtime_service.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/app/services/openai_realtime_service.py):

```
┌─────────────────────────────────────────────────────────────────┐
│               OPENAI REALTIME CONNECTION                        │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  connect()                                                      │
│       │                                                         │
│       ▼                                                         │
│  WebSocket Connect to OpenAI                                    │
│  "wss://api.openai.com/v1/realtime                              │
│   ?model=gpt-4o-mini-realtime-preview-2024-12-17"               │
│       │                                                         │
│       │  Headers:                                               │
│       │    Authorization: Bearer {OPENAI_API_KEY}               │
│       │    OpenAI-Beta: realtime=v1                             │
│       │                                                         │
│       ▼                                                         │
│  Connection Established                                         │
│       │                                                         │
│       ▼                                                         │
│  update_session()  ─────▶  Configure AI behavior                │
│       │                                                         │
│       ▼                                                         │
│  Start receive_loop()  ──▶  Background task for responses       │
│       │                                                         │
│       ▼                                                         │
│  ✓ Ready for conversation                                       │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 5.2 Session Configuration

The session is configured with voice, audio formats, and tools:

```python
async def update_session(self):
    session_config = {
        "type": "session.update",
        "session": {
            # Modalities
            "modalities": ["text", "audio"],
            
            # Voice selection
            "voice": "alloy",
            
            # Audio format (matches Twilio)
            "input_audio_format": "g711_ulaw",
            "output_audio_format": "g711_ulaw",
            
            # Transcription
            "input_audio_transcription": {
                "model": "whisper-1"
            },
            
            # AI personality and instructions
            "instructions": """
                You are VocalQ.ai's professional AI phone assistant.
                - Be polite, confident, calm, and helpful
                - Use short, clear sentences
                - Greet immediately when call connects
                - Support multiple languages dynamically
                - Stop speaking if interrupted
                ...
            """,
            
            # RAG tool definition
            "tools": [{
                "type": "function",
                "name": "query_knowledge_base",
                "description": "Search the knowledge base...",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"}
                    },
                    "required": ["query"]
                }
            }],
            
            # VAD initially disabled (enabled after greeting)
            "turn_detection": None
        }
    }
    await self.ws.send(json.dumps(session_config))
```

### 5.3 Greeting and VAD Enabling

```python
async def send_greeting(self):
    """Trigger the AI to speak the greeting immediately."""
    await self.ws.send(json.dumps({
        "type": "response.create",
        "response": {
            "modalities": ["text", "audio"],
            "instructions": "Hello, thank you for calling VocalQ support. How can I help you today?"
        }
    }))

async def enable_vad(self):
    """Enable server-side voice activity detection."""
    await self.ws.send(json.dumps({
        "type": "session.update",
        "session": {
            "turn_detection": {
                "type": "server_vad",
                "threshold": 0.5,           # Speech probability threshold
                "prefix_padding_ms": 300,   # Buffer before speech start
                "silence_duration_ms": 500  # Silence to mark end of turn
            }
        }
    }))
```

---

## 6. Voice Activity Detection (VAD)

### 6.1 Dual VAD Architecture

The system uses two VAD systems for optimal turn-taking:

```
┌─────────────────────────────────────────────────────────────────┐
│                    DUAL VAD ARCHITECTURE                        │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Audio from Twilio                                              │
│       │                                                         │
│       ├──────────────────────┬──────────────────────────────┐   │
│       │                      │                              │   │
│       ▼                      ▼                              │   │
│  ┌──────────────┐     ┌──────────────────┐                  │   │
│  │ Silero VAD   │     │ OpenAI Server    │                  │   │
│  │ (Local)      │     │ VAD              │                  │   │
│  ├──────────────┤     ├──────────────────┤                  │   │
│  │ Latency: 10ms│     │ Latency: 200ms   │                  │   │
│  │ Purpose:     │     │ Purpose:         │                  │   │
│  │ Immediate    │     │ Semantic turn    │                  │   │
│  │ interruption │     │ detection        │                  │   │
│  └──────┬───────┘     └────────┬─────────┘                  │   │
│         │                      │                              │   │
│         │ Speech > 0.5?        │ End of turn?                │   │
│         │                      │                              │   │
│         ▼                      ▼                              │   │
│  Cancel current        Wait for complete                     │   │
│  AI response           user utterance                        │   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 6.2 Silero VAD Implementation

[vad_service.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/app/services/vad_service.py):

```python
class VadService:
    _instance = None  # Singleton pattern

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._load_model()
        return cls._instance

    def _load_model(self):
        # Load Silero VAD from PyTorch Hub
        self.model, utils = torch.hub.load(
            repo_or_dir='snakers4/silero-vad',
            model='silero_vad',
            force_reload=False,
            trust_repo=True
        )
        self.sampling_rate = 8000  # Twilio standard

    def is_speech(self, audio_chunk_bytes: bytes) -> float:
        """
        Input:  G.711 μ-law audio bytes
        Output: Speech probability (0.0 to 1.0)
        """
        # Step 1: G.711 μ-law → PCM 16-bit
        pcm_data = audioop.ulaw2lin(audio_chunk_bytes, 2)
        
        # Step 2: Bytes → NumPy array
        audio_int16 = np.frombuffer(pcm_data, dtype=np.int16)
        
        # Step 3: Normalize to float32 [-1, 1]
        audio_float32 = audio_int16.astype(np.float32) / 32768.0
        
        # Step 4: NumPy → PyTorch tensor
        tensor = torch.from_numpy(audio_float32)
        
        # Step 5: Run inference
        with torch.no_grad():
            speech_prob = self.model(tensor, self.sampling_rate).item()
        
        return speech_prob
```

### 6.3 Interruption Handling

When local VAD detects speech during AI output:

```python
async def handle_interruption(self):
    """Handle interruption from local VAD."""
    if not self.is_connected:
        return
    
    logger.info("Local VAD Interrupt: User started speaking.")
    
    # 1. Clear Twilio's audio buffer (stop playback immediately)
    await self.send_to_twilio(json.dumps({
        "event": "clear",
        "streamSid": self.stream_sid
    }))
    
    # 2. Cancel OpenAI's ongoing response
    await self.ws.send(json.dumps({
        "type": "response.cancel"
    }))
```

---

## 7. Real-Time Conversation Loop

### 7.1 Complete Audio Flow

```
┌─────────────────────────────────────────────────────────────────┐
│                 CONVERSATION LOOP (BIDIRECTIONAL)               │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ═══════════════ USER SPEAKS → AI LISTENS ═══════════════       │
│                                                                 │
│  User's Phone                                                   │
│       │                                                         │
│       │  Voice signal (analog)                                  │
│       ▼                                                         │
│  Twilio PSTN Gateway                                            │
│       │                                                         │
│       │  G.711 μ-law encoded (8kHz, 8-bit)                      │
│       ▼                                                         │
│  WebSocket → /api/v1/stream                                     │
│       │                                                         │
│       │  Base64 encoded audio chunks                            │
│       ▼                                                         │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │  audio_chunk = base64.decode(payload)                   │    │
│  │                                                         │    │
│  │  # Parallel processing:                                 │    │
│  │  ┌──────────────────┐   ┌──────────────────────────┐    │    │
│  │  │ Silero VAD       │   │ Forward to OpenAI        │    │    │
│  │  │ speech_prob=0.8  │   │ input_audio_buffer.append│    │    │
│  │  │ → Interrupt!     │   │                          │    │    │
│  │  └──────────────────┘   └──────────────────────────┘    │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                    │                            │
│                                    ▼                            │
│                           OpenAI Realtime API                   │
│                                    │                            │
│                    ┌───────────────┼───────────────┐            │
│                    │               │               │            │
│                    ▼               ▼               ▼            │
│               Whisper-1       GPT-4o-mini     Alloy TTS         │
│               (STT)           (LLM)           (Voice)           │
│                    │               │               │            │
│                    └───────────────┼───────────────┘            │
│                                    │                            │
│                                    ▼                            │
│  ═══════════════ AI SPEAKS → USER LISTENS ═══════════════       │
│                                                                 │
│                           OpenAI sends:                         │
│                           response.audio.delta                  │
│                                    │                            │
│                                    │  G.711 μ-law, Base64       │
│                                    ▼                            │
│  receive_loop() handles event                                   │
│       │                                                         │
│       │  Forward audio to Twilio                                │
│       ▼                                                         │
│  send_to_twilio({                                               │
│      "event": "media",                                          │
│      "streamSid": "MZ...",                                      │
│      "media": {"payload": base64_audio}                         │
│  })                                                             │
│       │                                                         │
│       ▼                                                         │
│  Twilio → PSTN → User's Phone Speaker                          │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 7.2 OpenAI Event Handling

The `receive_loop()` processes various events from OpenAI:

```python
async def receive_loop(self):
    async for message in self.ws:
        data = json.loads(message)
        event_type = data.get("type")
        
        # User started speaking (server VAD detected)
        if event_type == "input_audio_buffer.speech_started":
            logger.info("Interrupt: User started speaking.")
            await self.send_to_twilio({"event": "clear", ...})
            await self.ws.send({"type": "response.cancel"})
        
        # Session created
        elif event_type == "session.created":
            self.session_id = data["session"]["id"]
        
        # User transcript ready
        elif event_type == "conversation.item.input_audio_transcription.completed":
            transcript = data.get("transcript")
            self.transcript.append({
                "role": "user",
                "content": transcript,
                "timestamp": datetime.now().isoformat()
            })
        
        # AI transcript ready
        elif event_type == "response.audio_transcript.done":
            transcript = data.get("transcript")
            self.transcript.append({
                "role": "assistant",
                "content": transcript,
                "timestamp": datetime.now().isoformat()
            })
        
        # AI audio chunk (stream to caller)
        elif event_type == "response.audio.delta":
            audio_payload = data.get("delta")
            await self.send_to_twilio({
                "event": "media",
                "streamSid": self.stream_sid,
                "media": {"payload": audio_payload}
            })
        
        # Function call (RAG)
        elif event_type == "response.function_call_arguments.done":
            call_id = data.get("call_id")
            await self.handle_function_call(call_id, data.get("arguments"))
        
        # Error
        elif event_type == "error":
            logger.error(f"OpenAI Error: {data}")
```

---

## 8. Knowledge Base (RAG) Integration

### 8.1 RAG Flow

When the AI needs information from the knowledge base:

```
┌─────────────────────────────────────────────────────────────────┐
│                      RAG (RETRIEVAL) FLOW                       │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  User asks: "What are your pricing plans?"                      │
│       │                                                         │
│       ▼                                                         │
│  OpenAI decides to call function                                │
│       │                                                         │
│       │  Event: response.function_call_arguments.done           │
│       │  {                                                      │
│       │      "call_id": "call_abc123",                          │
│       │      "name": "query_knowledge_base",                    │
│       │      "arguments": "{\"query\": \"pricing plans\"}"      │
│       │  }                                                      │
│       │                                                         │
│       ▼                                                         │
│  handle_function_call()                                         │
│       │                                                         │
│       ▼                                                         │
│  QdrantService.search("pricing plans", limit=3)                 │
│       │                                                         │
│       │  Generate query embedding (OpenAI text-embedding-3-small)│
│       │  Search Qdrant vector database                          │
│       │  Return top 3 matching chunks                           │
│       │                                                         │
│       ▼                                                         │
│  Results: [                                                     │
│      "VocalQ offers three tiers: Starter $99/mo...",            │
│      "Enterprise pricing includes custom SLAs...",              │
│      "Annual plans receive 20% discount..."                     │
│  ]                                                              │
│       │                                                         │
│       ▼                                                         │
│  Send function output to OpenAI                                 │
│  {                                                              │
│      "type": "conversation.item.create",                        │
│      "item": {                                                  │
│          "type": "function_call_output",                        │
│          "call_id": "call_abc123",                              │
│          "output": "VocalQ offers three tiers..."               │
│      }                                                          │
│  }                                                              │
│       │                                                         │
│       ▼                                                         │
│  Trigger AI response                                            │
│  {"type": "response.create"}                                    │
│       │                                                         │
│       ▼                                                         │
│  AI speaks: "We have three pricing tiers. Our Starter           │
│  plan is $99 per month..."                                      │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 8.2 Qdrant Search Implementation

[qdrant_service.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/app/services/qdrant_service.py):

```python
async def search(self, query_text: str, limit: int = 3):
    # Generate embedding for query
    query_vector = await self.get_embedding(query_text)
    
    # Search Qdrant
    search_result = await self.client.query_points(
        collection_name="knowledge_base",
        query=query_vector,
        limit=limit,
        with_payload=True
    )
    
    # Extract text from results
    results = [hit.payload.get("text", "") for hit in search_result.points]
    return results

async def get_embedding(self, text: str) -> list:
    response = await self.openai.embeddings.create(
        input=text,
        model="text-embedding-3-small"
    )
    return response.data[0].embedding
```

---

## 9. Call Completion & Cleanup

### 9.1 End-of-Call Processing

When the call ends (user hangs up or natural completion):

```
┌─────────────────────────────────────────────────────────────────┐
│                   CALL COMPLETION FLOW                          │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Call ends (stop/close event or exception)                      │
│       │                                                         │
│       ▼                                                         │
│  finally: block in websocket_endpoint()                         │
│       │                                                         │
│       ├──▶ Calculate call duration                              │
│       │    duration = (end_time - start_time).total_seconds()   │
│       │                                                         │
│       ├──▶ Generate AI summary                                  │
│       │    summary = await LLMService.summarize_call(transcript)│
│       │                                                         │
│       ├──▶ Update 'calls' table in Supabase                     │
│       │    {                                                    │
│       │        call_status: "completed",                        │
│       │        end_time: now,                                   │
│       │        call_duration: 180 (seconds),                    │
│       │        transcript: [{role, content, timestamp}, ...],   │
│       │        summary: "Customer inquired about pricing...",   │
│       │        intent: "General Inquiry"                        │
│       │    }                                                    │
│       │                                                         │
│       ├──▶ Insert into 'call_summaries' table                   │
│       │    {call_id, summary_text}                              │
│       │                                                         │
│       ├──▶ Update 'call_attempts' table                         │
│       │    {status: "completed", ended_at: now}                 │
│       │                                                         │
│       ├──▶ Close OpenAI connection                              │
│       │    await realtime_service.close()                       │
│       │                                                         │
│       └──▶ Close WebSocket                                      │
│            await websocket.close()                              │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 9.2 Summary Generation

[llm_service.py](file:///Users/shubhamsai/updated_outbound/realtime_api/voice_outbound/backend/app/services/llm_service.py):

```python
@classmethod
async def summarize_call(cls, transcript: list) -> str:
    if not transcript:
        return "No transcript available."
    
    # Format transcript for prompt
    conversation_text = ""
    for turn in transcript:
        role = turn.get("role", "unknown")
        content = turn.get("content", "")
        conversation_text += f"{role.upper()}: {content}\n"
    
    system_prompt = (
        "You are an expert AI call analyst. Summarize the following "
        "phone conversation concisely. Identify the main topic, "
        "the user's intent, and the outcome."
    )
    
    response = await aclient.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Transcript:\n\n{conversation_text}"}
        ],
        max_tokens=150
    )
    
    return response.choices[0].message.content.strip()
```

---

## 10. Retry Logic

### 10.1 Retry Flow

When a call fails (busy, no-answer, etc.):

```
┌─────────────────────────────────────────────────────────────────┐
│                      RETRY LOGIC FLOW                           │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  wait_for_call_completion() returns status                      │
│       │                                                         │
│       │  Possible statuses:                                     │
│       │  • completed ✓                                          │
│       │  • busy                                                 │
│       │  • failed                                               │
│       │  • no-answer                                            │
│       │  • canceled                                             │
│       │                                                         │
│       ▼                                                         │
│  if status == 'completed':                                      │
│       │                                                         │
│       └──▶ Update queue: status = "answered"                    │
│            Done ✓                                               │
│                                                                 │
│  else (failed):                                                 │
│       │                                                         │
│       ▼                                                         │
│  Increment attempt_count                                        │
│       │                                                         │
│       ▼                                                         │
│  if attempt_count >= max_attempts (default 3):                  │
│       │                                                         │
│       └──▶ Update queue:                                        │
│            status = "failed_final"                              │
│            error_reason = "no-answer"                           │
│            Done (give up)                                       │
│                                                                 │
│  else:                                                          │
│       │                                                         │
│       └──▶ Update queue:                                        │
│            status = "retry_scheduled"                           │
│            next_retry_at = now + 5 minutes                      │
│            error_reason = "no-answer"                           │
│                                                                 │
│            Queue processor will pick this up                    │
│            when next_retry_at <= current_time                   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 10.2 Retry Code

```python
if final_status != 'completed':
    current_attempts = prospect.get("attempt_count", 0) + 1
    max_attempts = prospect.get("max_attempts", 3)
    
    if current_attempts >= max_attempts:
        # Give up after max retries
        supabase.table("call_queue").update({
            "status": "failed_final",
            "attempt_count": current_attempts,
            "error_reason": final_status
        }).eq("id", queue_id).execute()
    else:
        # Schedule retry in 5 minutes
        next_retry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        supabase.table("call_queue").update({
            "status": "retry_scheduled",
            "attempt_count": current_attempts,
            "next_retry_at": next_retry,
            "error_reason": final_status
        }).eq("id", queue_id).execute()
```

---

## 11. Services Reference

### 11.1 Service Summary Table

| Service | File | Responsibility |
|---------|------|----------------|
| **OutboundService** | `outbound_service.py` | Queue management, Twilio call initiation, retry logic |
| **OpenAIRealtimeService** | `openai_realtime_service.py` | OpenAI WebSocket, session management, audio streaming, RAG |
| **VadService** | `vad_service.py` | Silero VAD model, speech detection |
| **QdrantService** | `qdrant_service.py` | Vector search, embeddings, document storage |
| **LLMService** | `llm_service.py` | Call summarization, greeting management |
| **DocumentIngestionService** | `document_ingestion_service.py` | Document parsing, chunking, embedding |

### 11.2 Database Tables

| Table | Purpose |
|-------|---------|
| `calls` | Call records with transcripts and summaries |
| `call_queue` | Pending/active/completed call queue |
| `contacts` | Phone number contacts |
| `call_summaries` | AI-generated call summaries |
| `call_attempts` | Individual attempt tracking |

### 11.3 Complete Flow Summary

```
┌─────────────────────────────────────────────────────────────────┐
│                    COMPLETE BACKEND FLOW                        │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  1. POST /outbound/start         Queue phone numbers            │
│         │                                                       │
│         ▼                                                       │
│  2. Database                     Insert into call_queue         │
│         │                                                       │
│         ▼                                                       │
│  3. Queue Processor              Pick pending → call Twilio     │
│         │                                                       │
│         ▼                                                       │
│  4. Twilio                       Dial phone, caller answers     │
│         │                                                       │
│         ▼                                                       │
│  5. POST /calls/twilio           Return TwiML <Stream>          │
│         │                                                       │
│         ▼                                                       │
│  6. WebSocket /stream            Bidirectional audio stream     │
│         │                                                       │
│         ▼                                                       │
│  7. OpenAI Realtime              Speech-to-speech AI            │
│         │                                                       │
│         ▼                                                       │
│  8. Conversation Loop            Audio in → VAD → AI → Audio out│
│         │                                                       │
│         ▼                                                       │
│  9. Call Ends                    Save transcript + summary      │
│         │                                                       │
│         ▼                                                       │
│  10. Queue Update                Mark answered OR retry         │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

*VocalQ.ai Outbound Voice Agent - Backend Workflow Documentation*
*Last Updated: January 2026*
