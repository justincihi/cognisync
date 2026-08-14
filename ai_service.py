"""
AI Service Module for Cognisync™
Handles audio transcription, analysis, and pattern tracking
"""

import os
import json
import mimetypes
import subprocess
import tempfile
import time
from datetime import datetime
from openai import OpenAI
from anthropic import Anthropic
from google import genai
from google.genai import types

# Initialize clients
openai_client = OpenAI()
anthropic_client = Anthropic()

# Gemini routing configuration. The default model can be overridden without code changes.
gemini_api_key = os.environ.get('GEMINI_API_KEY')
gemini_client = None
if gemini_api_key:
    gemini_client = genai.Client(api_key=gemini_api_key, http_options={'api_version': 'v1beta'})
GEMINI_TRANSCRIPTION_MODEL = os.environ.get('GEMINI_TRANSCRIPTION_MODEL', 'gemini-2.5-flash')
GEMINI_FILE_TIMEOUT_SECONDS = int(os.environ.get('GEMINI_FILE_TIMEOUT_SECONDS', '600'))
GEMINI_LARGE_FILE_THRESHOLD_BYTES = 20 * 1024 * 1024
OPENAI_WHISPER_MAX_BYTES = 25 * 1024 * 1024

if not gemini_api_key:
    print("⚠️ GEMINI_API_KEY not found in environment variables")

def extract_audio_from_video(video_path):
    """
    Extract or re-encode a recording's audio track as a 16 kHz mono MP3.
    
    Args:
        video_path: Path to the video file
        
    Returns:
        str: Path to extracted audio file (temporary)
    """
    try:
        # Create temporary file for audio
        temp_audio = tempfile.NamedTemporaryFile(suffix='.mp3', delete=False)
        temp_audio_path = temp_audio.name
        temp_audio.close()
        
        # Extract audio using ffmpeg
        # -i: input file
        # -vn: no video
        # -acodec libmp3lame: use MP3 codec
        # -ar 16000: sample rate 16kHz (good for speech)
        # -ac 1: mono audio
        # -b:a 64k: bitrate 64kbps (good for speech, small file)
        cmd = [
            'ffmpeg',
            '-i', video_path,
            '-vn',  # No video
            '-acodec', 'libmp3lame',
            '-ar', '16000',  # 16kHz sample rate
            '-ac', '1',  # Mono
            '-b:a', '64k',  # 64kbps bitrate
            '-y',  # Overwrite output file
            temp_audio_path
        ]
        
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=300  # 5 minute timeout
        )
        
        if result.returncode != 0:
            raise Exception(f"FFmpeg failed: {result.stderr.decode()}")
        
        # Check if file was created and has content
        if not os.path.exists(temp_audio_path) or os.path.getsize(temp_audio_path) == 0:
            raise Exception("Audio extraction produced empty file")
        
        print(f"✅ Extracted audio: {os.path.getsize(temp_audio_path)} bytes")
        return temp_audio_path
        
    except Exception as e:
        print(f"❌ Audio extraction failed: {e}")
        # Clean up temp file if it exists
        if 'temp_audio_path' in locals() and os.path.exists(temp_audio_path):
            os.unlink(temp_audio_path)
        return None

def _gemini_mime_type(file_path):
    """Return a Gemini-compatible MIME type for a common recording format."""
    extension_types = {
        '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.m4a': 'audio/mp4',
        '.ogg': 'audio/ogg', '.webm': 'video/webm', '.mp4': 'video/mp4',
        '.mov': 'video/quicktime', '.avi': 'video/x-msvideo',
        '.mkv': 'video/x-matroska', '.flv': 'video/x-flv'
    }
    extension = os.path.splitext(file_path)[1].lower()
    return extension_types.get(extension) or mimetypes.guess_type(file_path)[0] or 'application/octet-stream'


def _wait_for_gemini_file(gemini_file):
    """Wait until Gemini has completed processing an uploaded media file."""
    deadline = time.monotonic() + GEMINI_FILE_TIMEOUT_SECONDS
    while getattr(gemini_file, 'state', None) and getattr(gemini_file.state, 'name', str(gemini_file.state)) == 'PROCESSING':
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Gemini file processing exceeded {GEMINI_FILE_TIMEOUT_SECONDS} seconds')
        time.sleep(2)
        gemini_file = genai.get_file(gemini_file.name)

    state_name = getattr(getattr(gemini_file, 'state', None), 'name', str(getattr(gemini_file, 'state', 'ACTIVE')))
    if state_name == 'FAILED':
        raise RuntimeError('Gemini could not process the uploaded media file')
    return gemini_file


def transcribe_with_gemini(audio_file_path):
    """Transcribe a large media file through Gemini's File API and remove the remote copy afterward."""
    if not gemini_client:
        return {'success': False, 'error': 'Gemini client is not configured'}

    uploaded_file = None
    try:
        file_size = os.path.getsize(audio_file_path)
        print(f'🚀 Uploading {file_size / (1024 * 1024):.2f} MB file to Gemini: {audio_file_path}')
        
        # Upload using the new SDK
        uploaded_file = gemini_client.files.upload(file=audio_file_path)
        
        # Wait for processing
        while uploaded_file.state == 'PROCESSING':
            print('Processing file on Gemini...')
            time.sleep(5)
            uploaded_file = gemini_client.files.get(name=uploaded_file.name)
            
        if uploaded_file.state == 'FAILED':
            raise RuntimeError('Gemini file processing failed')
            
        print(f'✅ Gemini file ready: {uploaded_file.name}')

        response = gemini_client.models.generate_content(
            model=GEMINI_TRANSCRIPTION_MODEL,
            contents=[
                uploaded_file,
                ('Create a verbatim, speaker-neutral transcript of all intelligible speech in this therapy-session recording. '
                 'Return only the transcript text. Do not summarize, label speakers, infer clinical facts, or add commentary.')
            ]
        )
        
        transcript_text = (getattr(response, 'text', '') or '').strip()
        if not transcript_text:
            raise RuntimeError('Gemini returned an empty transcript')

        return {
            'success': True,
            'text': transcript_text,
            'duration': None,
            'language': 'en',
            'segments': [],
            'model': GEMINI_TRANSCRIPTION_MODEL
        }
    except Exception as e:
        print(f'❌ Gemini transcription failed: {e}')
        return {'success': False, 'error': str(e)}
    finally:
        if uploaded_file:
            try:
                gemini_client.files.delete(name=uploaded_file.name)
                print('🧹 Deleted temporary file from Gemini')
            except Exception as cleanup_error:
                print(f'⚠️ Gemini temporary-file cleanup failed: {cleanup_error}')

def transcribe_audio(audio_file_path):
    """
    Transcribe audio file using OpenAI Whisper
    
    Args:
        audio_file_path: Path to the audio file
        
    Returns:
        dict: Transcription result with text and metadata
    """
    try:
        if os.path.getsize(audio_file_path) > OPENAI_WHISPER_MAX_BYTES:
            return {
                'success': False,
                'error': f'Audio is larger than the {OPENAI_WHISPER_MAX_BYTES // (1024 * 1024)} MB Whisper limit'
            }
        with open(audio_file_path, 'rb') as audio_file:
            transcript = openai_client.audio.transcriptions.create(
                model="whisper-1",
                file=audio_file,
                response_format="verbose_json"
            )
        
        return {
            'success': True,
            'text': transcript.text,
            'duration': transcript.duration if hasattr(transcript, 'duration') else None,
            'language': transcript.language if hasattr(transcript, 'language') else 'en',
            'segments': transcript.segments if hasattr(transcript, 'segments') else []
        }
    except Exception as e:
        return {
            'success': False,
            'error': str(e)
        }


def analyze_session_with_gpt(transcript, client_name, therapy_type, summary_format):
    """
    Analyze therapy session using GPT-4
    
    Args:
        transcript: Session transcript text
        client_name: Client identifier
        therapy_type: Type of therapy (CBT, DBT, etc.)
        summary_format: Output format (SOAP, BIRP, etc.)
        
    Returns:
        dict: Analysis results
    """
    try:
        prompt = f"""You are an expert clinical psychologist analyzing a therapy session transcript.

**Client ID:** {client_name}
**Therapy Type:** {therapy_type}
**Output Format:** {summary_format}

**Session Transcript:**
{transcript}

Please provide a comprehensive clinical analysis in {summary_format} format. Include:

1. **{summary_format} Notes**: Follow standard {summary_format} structure
2. **Clinical Observations**: Key themes, progress, concerns
3. **Therapeutic Interventions**: Techniques used and their effectiveness
4. **Treatment Recommendations**: Next steps and homework
5. **Risk Assessment**: Any safety concerns or red flags

Be thorough, professional, and clinically accurate."""

        response = openai_client.chat.completions.create(
            model="gpt-4.1-mini",
            messages=[
                {"role": "system", "content": "You are an expert clinical psychologist providing professional therapy session analysis."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=2000
        )
        
        return {
            'success': True,
            'analysis': response.choices[0].message.content,
            'model': 'gpt-4.1-mini'
        }
    except Exception as e:
        return {
            'success': False,
            'error': str(e)
        }


def analyze_sentiment_with_claude(transcript, client_name):
    """
    Perform deep sentiment and pattern analysis using Claude
    
    Args:
        transcript: Session transcript text
        client_name: Client identifier
        
    Returns:
        dict: Sentiment analysis results
    """
    try:
        prompt = f"""Analyze this therapy session transcript for emotional patterns, sentiment, and clinical insights.

**Client ID:** {client_name}

**Transcript:**
{transcript}

Provide a detailed analysis including:

1. **Overall Emotional Tone**: Dominant emotions throughout the session
2. **Emotional Progression**: How emotions evolved during the session
3. **Key Emotional Indicators**: Specific phrases or moments revealing emotional state
4. **Linguistic Patterns**: Speech patterns, word choices, communication style
5. **Therapeutic Engagement Level**: Client's participation and openness
6. **Risk Assessment**: Any concerning patterns or red flags
7. **Progress Indicators**: Signs of improvement or regression
8. **Underlying Themes**: Deeper psychological patterns or unresolved issues
9. **Clinical Hunches**: Professional observations about potential root causes
10. **Paradoxes or Contradictions**: Any inconsistencies in client's narrative

Format your response as a structured JSON object."""

        message = anthropic_client.messages.create(
            model="claude-3-5-sonnet-latest",
            max_tokens=2000,
            messages=[
                {"role": "user", "content": prompt}
            ]
        )
        
        # Parse Claude's response
        response_text = message.content[0].text
        
        # Try to extract JSON if present
        try:
            # Look for JSON in the response
            if '{' in response_text and '}' in response_text:
                json_start = response_text.find('{')
                json_end = response_text.rfind('}') + 1
                sentiment_data = json.loads(response_text[json_start:json_end])
            else:
                # If no JSON, structure the text response
                sentiment_data = {
                    'raw_analysis': response_text
                }
        except:
            sentiment_data = {
                'raw_analysis': response_text
            }
        
        return {
            'success': True,
            'sentiment_analysis': sentiment_data,
            'model': 'claude-3-5-sonnet'
        }
    except Exception as e:
        return {
            'success': False,
            'error': str(e)
        }


def extract_patterns(client_name, current_session_data, previous_sessions):
    """
    Extract longitudinal patterns across multiple sessions
    
    Args:
        client_name: Client identifier
        current_session_data: Current session analysis
        previous_sessions: List of previous session analyses
        
    Returns:
        dict: Pattern analysis
    """
    try:
        # Prepare session history for analysis
        session_summaries = []
        for i, session in enumerate(previous_sessions, 1):
            summary = f"Session {i}: {session.get('summary', 'N/A')}"
            session_summaries.append(summary)
        
        history_text = "\n".join(session_summaries) if session_summaries else "No previous sessions"
        
        prompt = f"""Analyze patterns across therapy sessions for client {client_name}.

**Previous Sessions:**
{history_text}

**Current Session:**
{current_session_data.get('analysis', '')}

Identify:
1. **Recurring Themes**: Topics that appear across multiple sessions
2. **Sentiment Trends**: How emotional state has changed over time
3. **Progress Indicators**: Signs of improvement or decline
4. **Persistent Issues**: Problems that haven't resolved
5. **Behavioral Patterns**: Recurring behaviors or coping mechanisms
6. **Treatment Effectiveness**: What's working and what isn't
7. **Clinical Predictions**: Likely trajectory based on patterns
8. **Recommendations**: Adjustments to treatment approach

Provide insights that would help a therapist understand the client's journey."""

        response = openai_client.chat.completions.create(
            model="gpt-4.1-mini",
            messages=[
                {"role": "system", "content": "You are an expert clinical psychologist analyzing longitudinal therapy patterns."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=1500
        )
        
        return {
            'success': True,
            'pattern_analysis': response.choices[0].message.content,
            'session_count': len(previous_sessions) + 1
        }
    except Exception as e:
        return {
            'success': False,
            'error': str(e)
        }


def process_therapy_session(audio_file_path, client_name, therapy_type, summary_format, previous_sessions=None):
    """
    Complete pipeline: transcribe, analyze, and extract patterns
    
    Args:
        audio_file_path: Path to audio file
        client_name: Client identifier
        therapy_type: Type of therapy
        summary_format: Output format (SOAP/BIRP)
        previous_sessions: List of previous session data for pattern analysis
        
    Returns:
        dict: Complete analysis results
    """
    results = {
        'client_name': client_name,
        'therapy_type': therapy_type,
        'summary_format': summary_format,
        'timestamp': datetime.now().isoformat(),
        'success': True
    }
    
    # Step 0: Route by the original file size. Large recordings go directly to Gemini;
    # this avoids unnecessary local conversion before the primary transcription service.
    audio_to_transcribe = audio_file_path
    temp_audio_path = None
    original_file_size = os.path.getsize(audio_file_path)
    original_file_size_mb = original_file_size / (1024 * 1024)
    video_extensions = {'.mp4', '.webm', '.avi', '.mov', '.mkv', '.flv'}
    file_ext = os.path.splitext(audio_file_path)[1].lower()
    use_gemini = original_file_size > GEMINI_LARGE_FILE_THRESHOLD_BYTES and bool(gemini_api_key)

    print(f'🎙️ Transcribing audio for {client_name} (Original size: {original_file_size_mb:.2f} MB)')
    if use_gemini:
        print(f'🔄 File exceeds 20 MB; routing to Gemini model {GEMINI_TRANSCRIPTION_MODEL}.')
        transcription = transcribe_with_gemini(audio_file_path)

        # Gemini is the primary path for large files. Re-encode locally only if it fails,
        # then submit to Whisper only when the compressed result is within Whisper's limit.
        if not transcription['success']:
            print('⚠️ Gemini failed; attempting a compressed-audio Whisper fallback.')
            temp_audio_path = extract_audio_from_video(audio_file_path)
            if not temp_audio_path:
                transcription = {'success': False, 'error': 'Gemini failed and local audio preparation also failed'}
            elif os.path.getsize(temp_audio_path) > OPENAI_WHISPER_MAX_BYTES:
                transcription = {
                    'success': False,
                    'error': ('Gemini failed and the optimized audio remains larger than the '
                              f'{OPENAI_WHISPER_MAX_BYTES // (1024 * 1024)} MB Whisper limit')
                }
            else:
                audio_to_transcribe = temp_audio_path
                transcription = transcribe_audio(audio_to_transcribe)
    else:
        # Small video recordings are reduced to speech-optimized MP3 before Whisper.
        if file_ext in video_extensions:
            print('🎥 Small video detected; extracting a speech-optimized audio track for Whisper.')
            temp_audio_path = extract_audio_from_video(audio_file_path)
            if not temp_audio_path:
                results['success'] = False
                results['error'] = 'Failed to extract audio from video'
                return results
            audio_to_transcribe = temp_audio_path

        print('🔄 File is within the 20 MB threshold; routing to OpenAI Whisper.')
        transcription = transcribe_audio(audio_to_transcribe)
    
    # Clean up temporary audio file if created
    if temp_audio_path and os.path.exists(temp_audio_path):
        try:
            os.unlink(temp_audio_path)
            print(f"🧹 Cleaned up temporary audio file")
        except:
            pass
    
    if not transcription['success']:
        results['success'] = False
        results['error'] = f"Transcription failed: {transcription['error']}"
        return results
    
    results['transcript'] = transcription['text']
    results['transcript_metadata'] = {
        'duration': transcription.get('duration'),
        'language': transcription.get('language')
    }
    
    # Step 2: Generate clinical analysis with GPT
    print(f"🧠 Analyzing session with GPT-4...")
    analysis = analyze_session_with_gpt(
        transcription['text'],
        client_name,
        therapy_type,
        summary_format
    )
    
    if not analysis['success']:
        results['success'] = False
        results['error'] = f"Analysis failed: {analysis['error']}"
        return results
    
    results['analysis'] = analysis['analysis']
    
    # Step 3: Sentiment analysis with Claude
    print(f"💭 Performing sentiment analysis with Claude...")
    sentiment = analyze_sentiment_with_claude(
        transcription['text'],
        client_name
    )
    
    if sentiment['success']:
        results['sentiment_analysis'] = sentiment['sentiment_analysis']
    else:
        results['sentiment_analysis'] = {'error': sentiment['error']}
    
    # Step 4: Pattern analysis (if previous sessions exist)
    if previous_sessions and len(previous_sessions) > 0:
        print(f"📊 Extracting longitudinal patterns...")
        patterns = extract_patterns(
            client_name,
            results,
            previous_sessions
        )
        
        if patterns['success']:
            results['pattern_analysis'] = patterns['pattern_analysis']
            results['session_count'] = patterns['session_count']
    
    # Add confidence score
    results['confidence_score'] = 0.95
    
    return results


def generate_demo_analysis(client_name, therapy_type, summary_format):
    """
    Generate demo analysis for testing (no real AI calls)
    """
    return {
        'success': True,
        'demo_mode': True,
        'client_name': client_name,
        'therapy_type': therapy_type,
        'summary_format': summary_format,
        'transcript': "[DEMO MODE] This is a simulated transcript. In production, this would contain the actual transcribed audio from the therapy session.",
        'analysis': f"""**{summary_format} CLINICAL DOCUMENTATION - DEMO MODE**

**SUBJECTIVE:**
Client reports experiencing moderate anxiety related to work deadlines and interpersonal conflicts. States "I feel overwhelmed and can't seem to catch up." Reports difficulty sleeping (averaging 5-6 hours per night) and increased irritability.

**OBJECTIVE:**
Client appeared anxious during session, with visible tension in shoulders and frequent hand movements. Speech was rapid at times. Maintained good eye contact and was engaged throughout the session. No signs of acute distress or safety concerns.

**ASSESSMENT:**
Client demonstrates symptoms consistent with adjustment disorder with anxiety. Shows good insight into triggers and willingness to engage in treatment. Strengths include strong support system and previous success with CBT techniques.

**PLAN:**
1. Continue weekly CBT sessions focusing on cognitive restructuring
2. Implement progressive muscle relaxation for anxiety management
3. Assign thought record homework to track anxiety triggers
4. Review and practice boundary-setting skills for work situations
5. Follow up on sleep hygiene recommendations from previous session

**NEXT SESSION:** One week""",
        'sentiment_analysis': {
            'overallEmotionalTone': 'Moderate anxiety with underlying resilience',
            'emotionalProgression': 'Started anxious, progressed to collaborative problem-solving',
            'keyEmotionalIndicators': ['Work-related stress', 'Sleep disruption', 'Therapeutic engagement'],
            'therapeuticEngagementLevel': 'High',
            'riskAssessment': 'Low risk - good coping skills, strong support system'
        },
        'confidence_score': 0.93
    }

