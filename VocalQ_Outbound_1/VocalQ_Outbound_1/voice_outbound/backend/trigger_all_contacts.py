
import os
import requests
import json
from pathlib import Path
from dotenv import load_dotenv
from supabase import create_client, Client

# Load env
backend_dir = Path(__file__).parent
env_path = backend_dir / ".env"
load_dotenv(dotenv_path=env_path)

url: str = os.environ.get("SUPABASE_URL")
key: str = os.environ.get("SUPABASE_KEY")

if not url or not key:
    print("Error: SUPABASE_URL or SUPABASE_KEY not found in .env")
    exit(1)

supabase: Client = create_client(url, key)

API_URL = "http://localhost:8002/api/v1/outbound/start"

def normalize_number(phone: str) -> str:
    phone = str(phone).strip()
    # Simple Indian number normalization
    if len(phone) == 10 and phone.isdigit():
        return f"+91{phone}"
    return phone

def trigger_all():
    print("--- Fetching all contacts ---")
    try:
        # Fetch all contacts (limit 1000 for safety)
        res = supabase.table("contacts").select("phone_number, name").limit(1000).execute()
        contacts = res.data
        
        if not contacts:
            print("No contacts found.")
            return

        print(f"Found {len(contacts)} contacts.")
        
        phone_numbers = []
        for c in contacts:
            raw_num = c.get("phone_number")
            name = c.get("name", "Unknown")
            if raw_num:
                norm_num = normalize_number(raw_num)
                phone_numbers.append(norm_num)
                print(f"  - {name}: {raw_num} -> {norm_num}")
        
        if not phone_numbers:
            print("No valid phone numbers found.")
            return

        payload = {
            "phone_numbers": phone_numbers
        }
        
        print(f"\nSending batch request for {len(phone_numbers)} numbers to {API_URL}...")
        response = requests.post(API_URL, json=payload, headers={"Content-Type": "application/json"})
        
        if response.status_code == 200:
            print("Success! Response:", response.json())
        else:
            print(f"Failed! Status: {response.status_code}")
            print(response.text)

    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    trigger_all()
