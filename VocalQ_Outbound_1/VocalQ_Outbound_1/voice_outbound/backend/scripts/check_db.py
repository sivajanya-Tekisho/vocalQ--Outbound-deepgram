
import asyncio
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from supabase import create_client, Client

# Load env from backend dir
backend_dir = Path(__file__).parent.parent
env_path = backend_dir / ".env"
load_dotenv(dotenv_path=env_path)

url: str = os.environ.get("SUPABASE_URL")
key: str = os.environ.get("SUPABASE_KEY")

supabase: Client = create_client(url, key)

async def check_history():
    print("--- Checking recent call queue items (Limit 10) ---")
    try:
        res = supabase.table("call_queue").select("*, contacts(phone_number)").order("created_at", desc=True).limit(10).execute()
        for item in res.data:
            print(f"ID: {item['id']}")
            print(f"  Status: {item['status']}")
            print(f"  Phone: {item.get('contacts', {}).get('phone_number')}")
            print(f"  Error: {item.get('error_reason')}")
            print(f"  Created: {item['created_at']}")
            print("-" * 30)
    except Exception as e:
        print(f"Error checking history: {e}")

if __name__ == "__main__":
    asyncio.run(check_history())
