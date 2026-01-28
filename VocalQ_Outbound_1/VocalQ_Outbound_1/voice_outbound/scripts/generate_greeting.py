
import os
import sys
from pathlib import Path
from openai import OpenAI
import audioop
import wave

# Add backend to path to get settings
BACKEND_DIR = Path(__file__).parent.parent / "backend"
sys.path.append(str(BACKEND_DIR))

from app.core.config import settings

# Initialize client with key from settings
client = OpenAI(api_key=settings.OPENAI_API_KEY)

OUTPUT_DIR = Path(__file__).parent.parent / "backend/app/assets"
OUTPUT_FILE = OUTPUT_DIR / "greeting_ulaw.bin"

GREETING_TEXT = (
    "Thank you for using the LeadQ app. I am the VocalQ voice agent. "
    "How can I help you? Before that, which language do you prefer talking with?"
)

def generate_greeting():
    print(f"Generating greeting: '{GREETING_TEXT}'")
    
    # 1. Generate TTS (pcm_16 requires response_format='pcm')
    response = client.audio.speech.create(
        model="tts-1",
        voice="alloy",
        input=GREETING_TEXT,
        response_format="pcm"
    )
    
    # OpenAI PCM is 24kHz usually for TTS-1? Or 22050?
    # Actually checking docs: "The default response format is 'mp3'... 'pcm' is raw 16-bit signed little-endian PCM without a header... 24kHz".
    # We need 8000Hz for Twilio.
    
    raw_audio = response.content
    
    # Save temp wav to check or convert using simple rate conversion
    # We can use audioop.ratecv to downsample
    
    # 2. Downsample 24000 -> 8000
    # audioop.ratecv(fragment, width, nchannels, inrate, outrate, state[, weightA[, weightB]])
    # width=2 (16-bit)
    
    print("Converting audio...")
    converted_audio, _ = audioop.ratecv(raw_audio, 2, 1, 24000, 8000, None)
    
    # 3. Convert PCM 16-bit -> u-law
    ulaw_audio = audioop.lin2ulaw(converted_audio, 2)
    
    if not OUTPUT_DIR.exists():
        OUTPUT_DIR.mkdir(parents=True)
        
    with open(OUTPUT_FILE, "wb") as f:
        f.write(ulaw_audio)
        
    print(f"Saved {len(ulaw_audio)} bytes to {OUTPUT_FILE}")

if __name__ == "__main__":
    generate_greeting()
