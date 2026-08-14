"""Minimal verification of CogniSync's Gemini File API path using a generated non-speech WAV file."""
import json
from ai_service import GEMINI_TRANSCRIPTION_MODEL, transcribe_with_gemini

# Wait a moment to avoid rate limits from previous demo run
import time
print("Waiting 15s for quota reset...")
time.sleep(15)
result = transcribe_with_gemini('/tmp/cognisync_gemini_smoke.wav')
print(json.dumps({
    'success': result.get('success', False),
    'model': result.get('model', GEMINI_TRANSCRIPTION_MODEL),
    'has_text': bool(result.get('text', '').strip()),
    'error': result.get('error')
}, indent=2))
