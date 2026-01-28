from fastapi import APIRouter, WebSocket, WebSocketDisconnect
import logging
import json
import asyncio
import sys
import uuid
from datetime import datetime, timezone
from app.services.conversation_service import ConversationService
from app.services.llm_service import LLMService
from app.core.supabase_client import supabase
import base64

router = APIRouter()
logger = logging.getLogger(__name__)

@router.websocket("/stream")
async def websocket_endpoint(websocket: WebSocket):
    logger.info("\n[TELEPHONY] --- NEW INBOUND WEBSOCKET CONNECTION (REALTIME API) ---")
    sys.stdout.flush()
    await websocket.accept()
    
    # Pre-initialize service to reduce latency
    async def send_to_twilio(text_data):
        try:
            await websocket.send_text(text_data)
        except Exception as e:
            logger.error(f"Failed to send to Twilio: {e}")

    async def terminate_connection():
        """Callback to forcibly close the WebSocket connection."""
        logger.info("Termination callback triggered: Closing WebSocket connection.")
        try:
            await websocket.close()
        except Exception as e:
            logger.error(f"Error closing websocket in terminate_connection: {e}")

    # Define callback for speech interruption (Deepgram VAD)
    greeting_task = None
    async def handle_speech_start():
        logger.info("Speech detected (Deepgram) - Interrupting greeting...")
        if greeting_task and not greeting_task.done():
            greeting_task.cancel()
            await send_to_twilio(json.dumps({
                "event": "clear",
                "streamSid": stream_sid
            }))

    conversation_service = ConversationService(stream_sid=None, send_to_twilio_func=send_to_twilio, terminate_func=terminate_connection, on_speech_start=handle_speech_start)
    init_task = asyncio.create_task(conversation_service.connect())

    call_id = str(uuid.uuid4())
    stream_sid = None
    
    # Metric for warmup
    call_start_timestamp = datetime.now()

    try:
        while True:
            message = await websocket.receive_text()
            data = json.loads(message)
            event = data.get("event")

            if event == "connected":
                logger.info("Twilio connected")
                
            elif event == "start":
                start_data = data.get("start", {})
                stream_sid = start_data.get("streamSid")
                conversation_service.stream_sid = stream_sid # Set SID now

                custom_params = start_data.get("customParameters", {})
                queue_id = custom_params.get("queueId")
                caller_number = custom_params.get("callerNumber")
                attempt_str = custom_params.get("attemptCount", "1")
                try:
                    attempt_count = int(attempt_str)
                except:
                    attempt_count = 1
                
                logger.info(f"Stream started: {stream_sid}, QueueID: {queue_id}, Attempt: {attempt_count}")
                
                # Reset warmup timer on start
                call_start_timestamp = datetime.now()

                # Run Supabase logging in background to reduce latency
                def log_call_start_sync(cid, qid, sid, cnum, attempts):
                    try:
                        start_ts = datetime.now(timezone.utc).isoformat()
                        supabase.table("calls").insert({
                            "id": cid,
                            "call_queue_id": qid if qid else None,
                            "twilio_call_sid": sid,
                            "start_time": start_ts,
                            "call_status": "active",
                            "caller_number": cnum
                        }).execute()
                        
                        supabase.table("call_attempts").insert({
                            "call_id": cid,
                            "attempt_number": attempts,
                            "status": "initiated",
                            "started_at": start_ts
                        }).execute()
                    except Exception as e:
                        logger.error(f"Failed to insert call/attempt record: {e}")

                asyncio.get_running_loop().run_in_executor(
                    None, 
                    log_call_start_sync, 
                    call_id, queue_id, stream_sid, caller_number, attempt_count
                )

                # --- ZERO LATENCY GREETING STREAMING ---
                # Load audio asset
                from pathlib import Path
                asset_path = Path(__file__).parent.parent.parent / "assets/greeting_ulaw.bin"
                
                async def stream_greeting_task():
                    try:
                        if not asset_path.exists():
                            logger.error(f"Greeting asset not found at {asset_path}")
                            return
                            
                        with open(asset_path, "rb") as f:
                            audio_data = f.read()
                            
                        chunk_size = 160 # 20ms for 8000Hz ulaw
                        offset = 0
                        logger.info("Starting Zero-Latency Greeting Stream...")
                        
                        while offset < len(audio_data):
                            chunk = audio_data[offset:offset+chunk_size]
                            offset += chunk_size
                            
                            media_msg = {
                                "event": "media",
                                "streamSid": stream_sid,
                                "media": {"payload": base64.b64encode(chunk).decode("utf-8")}
                            }
                            await send_to_twilio(json.dumps(media_msg))
                            await asyncio.sleep(0.02) # Real-time pacing
                            
                        logger.info("Greeting Stream Complete.")
                    except asyncio.CancelledError:
                        logger.info("Greeting Stream Interrupted/Cancelled.")
                        # Send clear message to stop any buffered audio on Twilio side
                        await send_to_twilio(json.dumps({
                            "event": "clear",
                            "streamSid": stream_sid
                        }))
                    except Exception as e:
                        logger.error(f"Greeting stream error: {e}")

                # Start streaming immediately
                greeting_task = asyncio.create_task(stream_greeting_task())
                
            elif event == "media":
                if conversation_service and conversation_service.is_connected:
                    payload = data['media']['payload']
                    
                    # Deepgram expects raw bytes (mulaw)
                    try:
                        chunk_bytes = base64.b64decode(payload)
                        await conversation_service.send_audio(chunk_bytes)
                    except Exception as e:
                        logger.error(f"Error handling media: {e}")
                    
            elif event == "stop":
                logger.info("Stream stopped")
                if conversation_service:
                    await conversation_service.close()
                break
                
            elif event == "close":
                logger.info("Stream closed")
                if conversation_service:
                    await conversation_service.close()
                break

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        # Update Call Status and Process After-Call Work
        if call_id and conversation_service:
             try:
                # 1. Update 'calls' table
                end_time = datetime.now(timezone.utc)
                end_time_iso = end_time.isoformat()
                
                res = supabase.table("calls").select("start_time").eq("id", call_id).single().execute()
                duration = 0
                if res.data and res.data.get("start_time"):
                    start_time = datetime.fromisoformat(res.data["start_time"].replace("Z", "+00:00"))
                    duration = int((end_time - start_time).total_seconds())

                # Prepare Transcript
                transcript_list = conversation_service.conversation_history
                transcript_json = json.dumps(transcript_list)

                # Generate Summary
                summary_text = await LLMService.summarize_call(transcript_list)
                
                intent = "General Inquiry" 

                # Update 'calls'
                supabase.table("calls").update({
                    "call_status": "completed",
                    "end_time": end_time_iso,
                    "call_duration": duration,
                    "transcript": transcript_list, 
                    "summary": summary_text,
                    "intent": intent
                }).eq("id", call_id).execute()

                # 2. Insert into 'call_summaries'
                supabase.table("call_summaries").insert({
                    "call_id": call_id,
                    "summary_text": summary_text
                }).execute()

                # 3. Update 'call_attempts'
                supabase.table("call_attempts").update({
                    "status": "completed", 
                    "ended_at": end_time_iso
                }).eq("call_id", call_id).execute()

                logger.info(f"Call {call_id} updated successfully.")
                
             except Exception as e:
                 logger.error(f"Failed to update call record: {e}")

        if conversation_service:
            await conversation_service.close()
        try:
            await websocket.close()
        except:
            pass

