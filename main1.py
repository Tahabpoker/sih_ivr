from flask import Flask, request, jsonify
from flask_cors import CORS, cross_origin
from twilio.twiml.voice_response import VoiceResponse, Gather
from flask_wtf.csrf import CSRFProtect
import requests
import json
import uuid
from datetime import datetime, timedelta
import re
import os
from dotenv import load_dotenv
try:
    import google.generativeai as genai  # Google Gemini Python SDK
except ImportError:
    genai = None

# Load environment variables
load_dotenv()

app = Flask(__name__)

# Configuration
app.config['SERVER_NAME'] = None
app.config['PREFERRED_URL_SCHEME'] = 'http'
CORS(app, resources={r"/*": {"origins": "*", "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"]}})
csrf = CSRFProtect(app)

# In-memory session storage
conversation_sessions = {}
appointment_sessions = {}

# API Base URL
API_BASE_URL = "http://127.0.0.1:5000"

# Gemini configuration
GOOGLE_API_KEY = "AIzaSyBWsHh9-U7OCXXDCB238IxL2i4uZG59XVQ"  
GEMINI_MODEL_CANDIDATES = [
    "gemini-2.5-flash",
    "gemini-2.0-flash-exp",
    "gemini-2.0-flash",
    "gemini-1.5-flash",
    "gemini-1.5-flash-8b"
]

# Google TTS removed; using Twilio's default Say

def generate_with_gemini(user_prompt, system_context=""):
    """Generate a response using Google Gemini with graceful fallbacks.

    Returns a string on success, or None on failure/unavailable.
    """
    if genai is None or not GOOGLE_API_KEY:
        return None
    try:
        genai.configure(api_key=GOOGLE_API_KEY)
    except Exception:
        return None

    last_error = None
    for model_name in GEMINI_MODEL_CANDIDATES:
        try:
            model = genai.GenerativeModel(
                model_name,
                system_instruction=(system_context or "You are a calm, concise first-aid assistant. Provide clear, safe guidance and disclaimers when needed.")
            )
            prompt = user_prompt.strip() if user_prompt else ""
            if not prompt:
                return None
            result = model.generate_content(prompt)
            # Extract text safely
            if hasattr(result, "text") and result.text:
                return result.text.strip()
            # Some SDK versions return candidates
            if hasattr(result, "candidates") and result.candidates:
                parts = []
                for c in result.candidates:
                    try:
                        parts.append(c.content.parts[0].text)
                    except Exception:
                        continue
                joined = "\n".join([p for p in parts if p])
                if joined:
                    return joined.strip()
        except Exception as e:
            last_error = e
            continue
    return None

# First Aid now uses PDF-based RAG instead of hardcoded steps

def tts_say(resp, text, language_code='hi-IN'):
    """Speak using Twilio's default Say (Polly Aditi for Hindi)."""
    # Twilio Gather and VoiceResponse both support say()
    resp.say(text, voice='Polly.Aditi', language=language_code)

def get_or_create_session(call_sid, session_type="conversation"):
    """Get existing session or create new one for the call."""
    if session_type == "appointment":
        storage = appointment_sessions
    else:
        storage = conversation_sessions
        
    if call_sid not in storage:
        storage[call_sid] = {
            'session_id': str(uuid.uuid4()),
            'created_at': datetime.now(),
            'current_step': 0,
            'current_scenario': None,
            'conversation_history': [],
            'patient_data': {},
            'appointment_stage': 'get_slots',  # for appointment sessions
            'language': 'hi-IN'
        }
    return storage[call_sid]

# ---------------- Multilingual helpers ----------------
SUPPORTED_LANGUAGES = ["hi-IN"]

def set_language(call_sid, session_type, lang_code):
    session = get_or_create_session(call_sid, session_type)
    session['language'] = 'hi-IN'
    return session['language']

def get_language(call_sid, session_type):
    session = get_or_create_session(call_sid, session_type)
    return 'hi-IN'

def language_for_twilio(lang_code):
    return "hi-IN"

def t(key, lang="hi-IN", **kwargs):
    messages = {
        'welcome_menu': {
            'hi-IN': "स्वागत है। फर्स्ट एड के लिए 1 दबाएं। अपॉइंटमेंट के लिए 2 दबाएं।"
        },
        'no_input': {
            'hi-IN': "कोई इनपुट नहीं।"
        },
        'first_aid_selected': {
            'hi-IN': "आपने फर्स्ट एड चुना है। मैं आपको चरण-दर-चरण बताऊंगा।"
        },
        'describe_emergency': {
            'hi-IN': "कृपया संक्षेप में आपात स्थिति बताएं। जैसे: कुत्ते का काटना, कट, या जलना।"
        },
        'no_response_try_again': {
            'hi-IN': "कोई जवाब नहीं। फिर से कोशिश कर रहा हूँ।"
        },
        'appointment_selected': {
            'hi-IN': "आपने अपॉइंटमेंट बुकिंग चुनी है। मैं आपके लिए उपलब्ध स्लॉट्स देखता हूँ।"
        },
        'invalid_selection': {
            'hi-IN': "गलत चयन। कृपया फिर से कोशिश करें।"
        },
        'say_yes_no': {
            'hi-IN': "कृपया हाँ या नहीं कहें।"
        },
        'say_yes_done_no_repeat': {
            'hi-IN': "हो जाने पर हाँ कहें, या दोहराने के लिए नहीं कहें।"
        },
        'all_steps_done': {
            'hi-IN': "बहुत बढ़िया, सभी चरण पूरे हो गए। ज़रूरत हो तो चिकित्सा सहायता लें।"
        },
        'anything_else_first_aid': {
            'hi-IN': "फर्स्ट एड के लिए और कुछ?"
        },
        'available_slots': {
            'hi-IN': "उपलब्ध अपॉइंटमेंट: सुबह {m} स्लॉट, दोपहर {a} स्लॉट, शाम {e} स्लॉट।"
        },
        'ask_slot_speech_dtmf': {
            'hi-IN': "सुबह, दोपहर, शाम बोलें, या सुबह के लिए 1, दोपहर के लिए 2, शाम के लिए 3 दबाएँ। अपॉइंटमेंट जांचने के लिए 'चेक अपॉइंटमेंट' कहें।"
        },
        'ask_slot_repeat': {
            'hi-IN': "कृपया बोलें या दबाएँ: 1 सुबह, 2 दोपहर, 3 शाम, या 'चेक अपॉइंटमेंट' कहें।"
        },
        'slot_selected_booking': {
            'hi-IN': "{slot} चुना गया। मैं आपके फ़ोन नंबर से बुक कर रहा हूँ।"
        },
        'did_not_understand_slot': {
            'hi-IN': "मैं समझ नहीं पाया। सुबह, दोपहर, शाम बोलें, या 1, 2, 3 दबाएँ।"
        },
        'thank_you_first_aid': {
            'hi-IN': "हमारी फ़र्स्ट एड सेवा उपयोग करने के लिए धन्यवाद। सुरक्षित रहें!"
        },
        'be_more_specific': {
            'hi-IN': "कृपया थोड़ा और स्पष्ट बताएं।"
        },
        'booked_confirmation': {
            'hi-IN': "बुक हो गया। पेशेंट आईडी {pid}. समय {time}।"
        },
        'booking_failed': {
            'hi-IN': "क्षमा करें, बुकिंग असफल रही। बाद में प्रयास करें।"
        },
        'provide_patient_id': {
            'hi-IN': "कृपया अपना पेशेंट आईडी बताएं।"
        },
        'id_not_understood': {
            'hi-IN': "मैं आपका पेशेंट आईडी नहीं समझ पाया। कृपया केवल नंबरों के साथ फिर से बताएं।"
        },
        'did_not_hear': {
            'hi-IN': "मैंने आपको नहीं सुना।"
        }
    }
    lang_dict = messages.get(key, {})
    text = lang_dict.get('hi-IN') or ''
    if kwargs:
        try:
            text = text.format(**kwargs)
        except Exception:
            pass
    return text

def translate_slot_name(slot_key, lang):
    mapping = {
        'morning': {'hi-IN': 'सुबह'},
        'afternoon': {'hi-IN': 'दोपहर'},
        'evening': {'hi-IN': 'शाम'}
    }
    return mapping.get(slot_key, {}).get(lang, slot_key)

def get_local_llm_response(query, context=""):
    """RAG over first_aid.pdf with concise Hindi output."""
    # Lazy import and simple PDF RAG implementation
    pdf_path = os.path.join(os.getcwd(), "first_aid.pdf")
    def read_pdf_text(path):
        text = ""
        try:
            import PyPDF2  # type: ignore
        except Exception:
            PyPDF2 = None
        try:
            if PyPDF2 is not None and os.path.exists(path):
                with open(path, "rb") as f:
                    reader = PyPDF2.PdfReader(f)
                    for page in reader.pages:
                        try:
                            text += (page.extract_text() or "") + "\n"
                        except Exception:
                            continue
        except Exception:
            pass
        return text
    def build_chunks(text, max_chars=800):
        if not text:
            return []
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
        chunks, current = [], ""
        for para in paragraphs:
            if len(current) + len(para) + 1 <= max_chars:
                current = (current + "\n" + para).strip()
            else:
                if current:
                    chunks.append(current)
                if len(para) <= max_chars:
                    current = para
                else:
                    for i in range(0, len(para), max_chars):
                        sub = para[i:i+max_chars]
                        if len(sub) == max_chars:
                            chunks.append(sub)
                        else:
                            current = sub
        if current:
            chunks.append(current)
        return chunks
    def score(a, b):
        at = set(re.findall(r"[\w\-]+", a.lower()))
        bt = set(re.findall(r"[\w\-]+", b.lower()))
        if not at or not bt:
            return 0.0
        inter = len(at & bt)
        union = len(at | bt)
        return inter / union
    pdf_text = read_pdf_text(pdf_path)
    chunks = build_chunks(pdf_text)
    if not chunks:
        return "माफ़ कीजिए, फिलहाल दिशानिर्देश उपलब्ध नहीं हैं। कृपया आपात स्थिति का संक्षेप बताएँ।"
    ranked = sorted(((c, score(query, c)) for c in chunks), key=lambda x: x[1], reverse=True)
    top = [c for c, s in ranked[:3] if s > 0]
    if not top and ranked:
        top = [ranked[0][0]]
    answer = " \n".join([t.strip() for t in top])[:700]
    return ("आपकी बताई स्थिति के अनुसार, कृपया ये सुरक्षित प्राथमिक उपाय अपनाएँ: " + answer + " यदि स्थिति गंभीर लगे, तो तुरंत आपातकालीन सेवाओं से संपर्क करें।").strip()

def make_api_request(endpoint, method="GET", data=None):
    """Make API request to the backend."""
    url = f"{API_BASE_URL}{endpoint}"
    
    try:
        if method == "GET":
            response = requests.get(url, timeout=5)
        elif method == "POST":
            response = requests.post(url, json=data, timeout=5)
        
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        print(f"API request error: {str(e)}")
        return None

@app.after_request
def after_request(response):
    response.headers.add('Access-Control-Allow-Origin', '*')
    response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization,X-Requested-With')
    response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
    return response

@app.route("/voice", methods=['GET', 'POST'])
@csrf.exempt
def voice():
    """Main IVR entry point with menu options."""
    resp = VoiceResponse()
    
    call_sid = request.form.get('CallSid', 'unknown')
    lang = get_language(call_sid, 'conversation')

    # Prefetch appointments immediately to warm cache/latency
    try:
        _ = make_api_request("/ivr/get-all-slots")
    except Exception:
        pass

    # Welcome message and menu (Hindi-only)
    gather = Gather(num_digits=1, action="/menu-choice", method="POST", timeout=3)
    tts_say(gather, t('welcome_menu', lang))
    resp.append(gather)
    
    # If no input, repeat the menu
    tts_say(resp, t('no_input', lang))
    resp.redirect('/voice')
    
    return str(resp)

@app.route("/menu-choice", methods=['POST'])
@csrf.exempt
def handle_menu_choice():
    """Handle menu choice selection."""
    digit_pressed = request.form.get('Digits')
    call_sid = request.form.get('CallSid', 'unknown')
    
    resp = VoiceResponse()
    lang = get_language(call_sid, 'conversation')
    
    if digit_pressed == '1':
        # First Aid Option
        tts_say(resp, t('first_aid_selected', lang))
        
        # Initialize first aid session
        session = get_or_create_session(call_sid, "conversation")
        
        # Start speech gathering for first aid (Hindi)
        gather = Gather(
            input="speech",
            action="/first-aid",
            method="POST",
            timeout=4,
            language=language_for_twilio(lang),
            speechTimeout="endSilence",
            hints="कुत्ते का काटना,बिल्ली का काटना,कट,जलना,खून,चोट,मदद,आपातकाल"
        )
        tts_say(gather, t('describe_emergency', lang))
        resp.append(gather)
        
        tts_say(resp, t('no_response_try_again', lang))
        resp.redirect('/first-aid')
        
    elif digit_pressed == '2':
        # Appointment Option
        tts_say(resp, t('appointment_selected', lang))
        resp.redirect('/appointments')
        
    else:
        # Invalid option
        tts_say(resp, t('invalid_selection', lang))
        resp.redirect('/voice')
    
    return str(resp)

@app.route("/first-aid", methods=['POST'])
@csrf.exempt
def handle_first_aid():
    """Handle first aid conversation with step-by-step guidance."""
    call_sid = request.form.get('CallSid', 'unknown')
    speech_result = request.form.get("SpeechResult", "").strip()
    
    session = get_or_create_session(call_sid, "conversation")
    resp = VoiceResponse()
    lang = get_language(call_sid, 'conversation')
    
    if not speech_result:
        tts_say(resp, t('did_not_hear', lang) + ' ' + t('describe_emergency', lang))
        gather = Gather(input="speech", action="/first-aid", method="POST", timeout=4, language=language_for_twilio(lang))
        resp.append(gather)
        return str(resp)
    
    # Check for exit commands
    if any(word in speech_result.lower() for word in ['goodbye', 'exit', 'quit', 'end', 'bye']):
        tts_say(resp, t('thank_you_first_aid', lang))
        resp.hangup()
        return str(resp)
    
    # Use RAG-based first aid guidance in Hindi
    llm_response = get_local_llm_response(speech_result)
    tts_say(resp, llm_response)
    
    gather = Gather(input="speech", action="/first-aid", method="POST", timeout=4, language=language_for_twilio(lang))
    tts_say(gather, t('be_more_specific', lang))
    resp.append(gather)
    
    return str(resp)

@app.route("/first-aid-step", methods=['POST'])
@csrf.exempt
def handle_first_aid_step():
    # Deprecated route after RAG switch; redirect to /first-aid
    resp = VoiceResponse()
    resp.redirect('/first-aid')
    return str(resp)

@app.route("/appointments", methods=['GET', 'POST'])
@csrf.exempt
def handle_appointments():
    """Handle appointment booking."""
    call_sid = request.form.get('CallSid', 'unknown')
    session = get_or_create_session(call_sid, "appointment")
    
    resp = VoiceResponse()
    lang = get_language(call_sid, 'appointment')
    
    # Get available slots from API
    slots_data = make_api_request("/ivr/get-all-slots")
    
    if not slots_data:
        tts_say(resp, 'Sorry, I cannot access appointment information right now. Please try again later.')
        resp.hangup()
        return str(resp)
    
    # Announce available slots
    slots_message = t('available_slots', lang, m=slots_data.get('morning', 0), a=slots_data.get('afternoon', 0), e=slots_data.get('evening', 0))
    tts_say(resp, slots_message)
    
    # Ask for slot preference (speech + DTMF, Hindi)
    gather = Gather(
        input="speech dtmf",
        num_digits=1,
        action="/appointment-slot",
        method="POST",
        timeout=7,
        language=language_for_twilio(lang),
        hints=(
            "सुबह,दोपहर,शाम,चेक,अपॉइंटमेंट,आईडी,subah,dopahar,shaam,ek,do,teen,one,two,three"
        )
    )
    tts_say(gather, t('ask_slot_speech_dtmf', lang))
    resp.append(gather)
    
    tts_say(resp, t('ask_slot_repeat', lang))
    resp.redirect('/appointments')
    
    return str(resp)

@app.route("/appointment-slot", methods=['POST'])
@csrf.exempt
def handle_appointment_slot():
    """Handle slot selection and booking."""
    call_sid = request.form.get('CallSid', 'unknown')
    speech_result = request.form.get("SpeechResult", "").strip().lower()
    digit_pressed = request.form.get('Digits')
    
    session = get_or_create_session(call_sid, "appointment")
    lang = get_language(call_sid, 'appointment')
    resp = VoiceResponse()
    
    # Check if user wants to check existing appointment
    if ('check' in speech_result and 'appointment' in speech_result) or (digit_pressed == '0'):
        tts_say(resp, t('provide_patient_id', lang))
        gather = Gather(input="speech", action="/check-appointment", method="POST", timeout=8, language=language_for_twilio(lang))
        resp.append(gather)
        return str(resp)
    
    # Determine slot choice
    slot = None
    # Map Hindi synonyms
    hindi_morning = ['subah', 'सुबह']
    hindi_afternoon = ['dopahar', 'dupehar', 'दोपहर']
    hindi_evening = ['shaam', 'sandhya', 'शाम']

    if digit_pressed == '1' or 'morning' in speech_result or any(w in speech_result for w in hindi_morning) or 'one' in speech_result or 'ek' in speech_result:
        slot = 'morning'
    elif digit_pressed == '2' or 'afternoon' in speech_result or any(w in speech_result for w in hindi_afternoon) or 'two' in speech_result or 'do' in speech_result:
        slot = 'afternoon'
    elif digit_pressed == '3' or 'evening' in speech_result or any(w in speech_result for w in hindi_evening) or 'three' in speech_result or 'teen' in speech_result:
        slot = 'evening'
    
    if slot:
        session['patient_data']['slot'] = slot
        tts_say(resp, t('slot_selected_booking', lang, slot=translate_slot_name(slot, lang)))
        # Book using caller phone number
        caller_number = request.values.get("From", None)
        booking_data = {
            "phone": caller_number,
            "slot": session['patient_data']['slot']
        }
        result = make_api_request("/ivr/set-appointment-slot", method="POST", data=booking_data)
        if result:
            patient_id = result.get('patient_id')
            appointment_time = result.get('time')
            tts_say(resp, t('booked_confirmation', lang, pid=patient_id, time=appointment_time))
        else:
            tts_say(resp, t('booking_failed', lang))
        resp.hangup()
    else:
        tts_say(resp, t('did_not_understand_slot', lang))
        resp.redirect('/appointments')

    return str(resp)

@app.route("/appointment-fullname", methods=['POST'])
@csrf.exempt
def handle_full_name():
    # Deprecated after switching to phone-number-based booking
    resp = VoiceResponse()
    resp.redirect('/appointments')
    return str(resp)

@app.route("/check-appointment", methods=['POST'])
@csrf.exempt
def check_appointment():
    """Check existing appointment by patient ID."""
    call_sid = request.form.get('CallSid', 'unknown')
    speech_result = request.form.get("SpeechResult", "").strip()
    
    resp = VoiceResponse()
    # Use appointment language context where possible
    call_sid = request.form.get('CallSid', 'unknown')
    lang = get_language(call_sid, 'appointment')
    
    if speech_result:
        # Extract patient ID from speech (assuming it's spoken as numbers)
        patient_id = ''.join(filter(str.isdigit, speech_result))
        
        if patient_id:
            # Check appointment via API
            result = make_api_request(f"/ivr/get-my-appointment/{patient_id}")
            
            if result:
                appointment_time = result.get('time')
                tts_say(resp, f"Your appointment for patient ID {patient_id} is scheduled for {appointment_time}.")
            else:
                tts_say(resp, f"No appointment found for patient ID {patient_id}. Please check your ID or book a new appointment.")
        else:
            tts_say(resp, t('id_not_understood', lang))
            gather = Gather(input="speech", action="/check-appointment", method="POST", timeout=10, language=language_for_twilio(lang))
            resp.append(gather)
            return str(resp)
    else:
        tts_say(resp, t('did_not_hear', lang))
        gather = Gather(input="speech", action="/check-appointment", method="POST", timeout=10, language=language_for_twilio(lang))
        resp.append(gather)
        return str(resp)
    
    tts_say(resp, 'Is there anything else I can help you with?')
    resp.redirect('/voice')
    
    return str(resp)

@app.route("/test", methods=['GET'])
@csrf.exempt
def test_route():
    """Test route to verify the service is running."""
    return jsonify({
        "message": "Enhanced IVR System is working!",
        "features": [
            "Emergency First Aid Assistant",
            "Appointment Booking System",
            "Patient ID Lookup"
        ],
        "active_conversation_sessions": len(conversation_sessions),
        "active_appointment_sessions": len(appointment_sessions)
    })

@app.route("/test-api", methods=['GET'])
@csrf.exempt
def test_api():
    """Test API connectivity."""
    slots_data = make_api_request("/ivr/get-all-slots")
   
   
    booking_data = {
        "first_name": "grok",
        "last_name": "wiwo",
        "slot": "afternoon"
    }
        
    result = make_api_request("/ivr/set-appointment-slot", method="POST", data=booking_data)
   
   
    return jsonify({
        "api_url": API_BASE_URL,
        "api_accessible": slots_data is not None,   
        "sample_data": slots_data,
        "appointment_sessions_slots" : booking_data,
        "resukt": result
    })

@app.route("/ai", methods=['GET', 'POST'])
@csrf.exempt
def ai_generate():
    """Simple endpoint to generate text with Gemini.

    Body JSON: {"prompt": "text"}
    """
    if request.method == 'GET':
        return jsonify({
            "message": "POST a JSON body with {'prompt': '...'} to generate text.",
            "status": "ok"
        })

    try:
        body = request.get_json(silent=True) or {}
    except Exception:
        body = {}
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return jsonify({"error": "Missing 'prompt' in request body."}), 400

    system_context = (
        "You are a concise first-aid assistant for an IVR system. "
        "Provide short, safe guidance and ask one clarifying question if needed."
    )
    output = generate_with_gemini(prompt, system_context)
    if not output:
        # Fallback to the same behavior as our local helper
        output = get_local_llm_response(prompt)
    return jsonify({"text": output})

@app.route("/static/audio/<filename>")
@csrf.exempt
def serve_audio(filename):
    """Serve TTS audio files."""
    try:
        audio_path = os.path.join('static', 'audio', filename)
        if os.path.exists(audio_path):
            from flask import send_file
            return send_file(audio_path, mimetype='audio/mpeg')
        else:
            return "Audio file not found", 404
    except Exception as e:
        print(f"Audio serve error: {str(e)}")
        return "Error serving audio", 500

@app.route("/", methods=['GET'])
@csrf.exempt
def root():
    return jsonify({"service": "Enhanced IVR", "routes": ["/voice", "/test", "/test-api", "/ai"]})

if __name__ == "__main__":
    app.run(host='0.0.0.0', port=8000, debug=True)