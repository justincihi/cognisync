import os
import time
from google import genai
from google.genai import types

def run_demo():
    api_key = os.environ.get('GEMINI_API_KEY')
    if not api_key:
        print("❌ Error: GEMINI_API_KEY not found.")
        return

    # Initialize the new client
    client = genai.Client(api_key=api_key, http_options={'api_version': 'v1beta'})
    model_id = "gemini-2.5-flash"

    print("--- 1. Basic Text Generation ---")
    response = client.models.generate_content(
        model=model_id,
        contents="Explain the benefits of AI in clinical documentation in 2 sentences."
    )
    print(f"Response: {response.text}\n")

    print("--- 2. Structured Output (JSON) ---")
    # Using a dictionary schema for better compatibility
    schema = {
        "type": "OBJECT",
        "properties": {
            "subjective": {"type": "STRING"},
            "objective": {"type": "STRING"},
            "assessment": {"type": "STRING"},
            "plan": {"type": "STRING"}
        },
        "required": ["subjective", "objective", "assessment", "plan"]
    }

    response = client.models.generate_content(
        model=model_id,
        contents="Create a sample SOAP note for a patient with mild anxiety.",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
        ),
    )
    print(f"Structured Response: {response.text}\n")

    print("--- 3. File API (Transcription Smoke Test) ---")
    # Generate a tiny silent wav for testing
    test_file = "/tmp/gemini_demo_smoke.wav"
    os.system(f"ffmpeg -f lavfi -i anullsrc=r=16000:cl=mono -t 1 -c:a pcm_s16le -y {test_file} >/dev/null 2>&1")
    
    print(f"Uploading {test_file}...")
    # The new SDK uses 'path' as a positional argument or 'file' for bytes
    file_upload = client.files.upload(file=test_file)
    print(f"Uploaded file: {file_upload.name}")

    # Wait for processing
    while file_upload.state == "PROCESSING":
        print("Processing...")
        time.sleep(2)
        file_upload = client.files.get(name=file_upload.name)

    if file_upload.state == "FAILED":
        print("❌ File processing failed.")
        return

    print("Requesting transcription...")
    response = client.models.generate_content(
        model=model_id,
        contents=[
            file_upload,
            "Transcribe this audio. If silent, just say 'Silent'."
        ]
    )
    print(f"Transcription Result: {response.text}\n")

    # Cleanup
    client.files.delete(name=file_upload.name)
    print("🧹 Cleanup complete.")

if __name__ == "__main__":
    run_demo()
