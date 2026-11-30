import os
import re
import sys
import base64
import time
import io
import json
import inspect
import math
import struct
import urllib.request
import zipfile
import requests
import difflib
import threading
import cv2
import pygame
import sounddevice as sd
import numpy as np
from langdetect import detect

try:
    import RPi.GPIO as GPIO
    _GPIO_AVAILABLE = True
except ImportError:
    _GPIO_AVAILABLE = False
    print("RPi.GPIO module not found.")

try:
    from vosk import Model, KaldiRecognizer
    _VOSK_AVAILABLE = True
except ImportError:
    _VOSK_AVAILABLE = False

try:
    import pyttsx3
    _PYTTSX3_AVAILABLE = True
except ImportError:
    _PYTTSX3_AVAILABLE = False

try:
    pygame.mixer.init(frequency=44100, size=-16, channels=1)
    _MIXER_READY = True
except Exception:
    _MIXER_READY = False

PIN_BTN_A       = 17
PIN_BTN_B       = 27
PIN_BTN_C       = 22
PIN_BTN_D       = 23
PIN_BTN_PRINT   = 24
PIN_BTN_SCAN    = 25
PIN_RELAY_LIGHT = 18

def init_gpio_setup():
    if _GPIO_AVAILABLE:
        try:
            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)

            for pin in [PIN_BTN_A, PIN_BTN_B, PIN_BTN_C, PIN_BTN_D, PIN_BTN_PRINT, PIN_BTN_SCAN]:
                GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

            GPIO.setup(PIN_RELAY_LIGHT, GPIO.OUT)
            GPIO.output(PIN_RELAY_LIGHT, GPIO.LOW)
        except Exception as e:
            print(f"⚠️ GPIO Init warning: {e}")

init_gpio_setup()

def turn_on_light():
    if _GPIO_AVAILABLE:
        init_gpio_setup()
        GPIO.output(PIN_RELAY_LIGHT, GPIO.HIGH)
        print("💡 [LIGHT RELAY] Light Turned ON")

def turn_off_light():
    if _GPIO_AVAILABLE:
        init_gpio_setup()
        GPIO.output(PIN_RELAY_LIGHT, GPIO.LOW)
        print("💡 [LIGHT RELAY] Light Turned OFF")

def check_hardware_button():
    if not _GPIO_AVAILABLE:
        return None

    init_gpio_setup()

    try:
        if GPIO.input(PIN_BTN_SCAN) == GPIO.LOW:
            return "NEXT_PAGE"
        elif GPIO.input(PIN_BTN_A) == GPIO.LOW:
            return "A"
        elif GPIO.input(PIN_BTN_B) == GPIO.LOW:
            return "B"
        elif GPIO.input(PIN_BTN_C) == GPIO.LOW:
            return "C"
        elif GPIO.input(PIN_BTN_D) == GPIO.LOW:
            return "D"
        elif GPIO.input(PIN_BTN_PRINT) == GPIO.LOW:
            return "PRINT"
    except Exception as e:
        print(f"⚠️ GPIO Read error: {e}")

    return None

try:
    from thermal import print_to_thermal
    _THERMAL_AVAILABLE = True
except ImportError:
    _THERMAL_AVAILABLE = False
    print("⚠️ thermal module not found — printing disabled.")

CLOUD_VISION_API_KEY = os.getenv("CLOUD_VISION_API_KEY", "CLOUD_VISION_API_KEY")
GOOGLE_TTS_API_KEY   = os.getenv("GOOGLE_TTS_API_KEY", "GOOGLE_TTS_API_KEY")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXAM_BACKUP_FILE = os.path.join(BASE_DIR, "exam_backup_results.json")
VOSK_MODEL_PATH = os.path.join(BASE_DIR, "model")

WEBCAM_INDEX  = 0
WEBCAM_WIDTH  = 1920
WEBCAM_HEIGHT = 1080

CURRENT_SPEAKING_RATE = 0.68
_BOX_W = 62

tts_cache = {}
GLOBAL_CAP = None

def init_global_camera():
    global GLOBAL_CAP
    print("📷 [CAMERA] Initializing webcam stream (Always Ready Mode)...")
    GLOBAL_CAP = cv2.VideoCapture(WEBCAM_INDEX, cv2.CAP_DSHOW if sys.platform.startswith('win') else cv2.CAP_V4L2)
    if not GLOBAL_CAP.isOpened():
        print("❌ Error: Could not access web camera.")
        return False

    GLOBAL_CAP.set(cv2.CAP_PROP_FRAME_WIDTH, WEBCAM_WIDTH)
    GLOBAL_CAP.set(cv2.CAP_PROP_FRAME_HEIGHT, WEBCAM_HEIGHT)

    for _ in range(10):
        GLOBAL_CAP.grab()
        time.sleep(0.01)

    print("✅ [CAMERA] Webcam initialized and ready for live monitoring!")
    return True

def release_global_camera():
    global GLOBAL_CAP
    if GLOBAL_CAP is not None and GLOBAL_CAP.isOpened():
        GLOBAL_CAP.release()
        cv2.destroyAllWindows()
        print("📷 [CAMERA] Webcam released.")

def play_beep_sound(freq=800, duration=0.1):
    if not _MIXER_READY:
        return
    try:
        sample_rate = 44100
        num_samples = int(sample_rate * duration)
        buf = bytearray()
        for i in range(num_samples):
            t = float(i) / sample_rate
            val = int(12000.0 * math.sin(2.0 * math.pi * freq * t))
            buf.extend(struct.pack("<h", val))
        sound = pygame.mixer.Sound(buffer=bytes(buf))
        sound.play()
    except Exception:
        pass


COMMAND_MAP_GROUPS = {
    "start":        ["start", "begin", "go", "play", "simulan", "umpisa", "umpisahan", "let's go", "lets go"],
    "next":         ["next", "neks", "nex", "go", "continue", "sunod", "tuloy", "susunod", "next page"],
    "repeat":       ["repeat", "repeet", "again", "ulit", "ulitin", "pabasa", "pabasa uli", "read again", "ribbit"],
    "modeselector": ["modeselector", "mode selector", "selector", "menu", "exit", "back"],
    "skip":         ["skip", "pass", "laktaw", "lagpasan", "blanko", "blank"],
    "done":         ["finish exam", "finish test", "end exam", "tapos na exam", "done"],
    "flip":         ["flip", "turn page", "lipat", "susunod na page"]
}

WORD_TO_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "isa": 1, "dalawa": 2, "tatlo": 3, "apat": 4, "lima": 5,
    "anim": 6, "pito": 7, "walo": 8, "siyam": 9, "sampu": 10
}

ALL_KEYWORD_CANDIDATES = [kw for group in COMMAND_MAP_GROUPS.values() for kw in group]

def parse_voice_command(command_text):
    if not command_text:
        return None, None
    cleaned = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", command_text.lower().strip())).strip()
    if not cleaned:
        return None, None

    num_match = re.search(r'\b(?:jump|go|move|skip|point)?\s*(?:to|at)?\s*(?:question|number|num|no|tanong)?\s*(\d+)\b', cleaned)
    if num_match:
        found_num = int(num_match.group(1))
        if found_num > 0:
            return "jump", found_num

    for word, num in WORD_TO_NUM.items():
        if re.search(r'\b(?:jump|go|question|number|num|no|tanong)\s+(?:to\s+)?' + word + r'\b', cleaned):
            return "jump", num

    if cleaned.isdigit():
        return "jump", int(cleaned)

    for action, keywords in COMMAND_MAP_GROUPS.items():
        if any(kw == cleaned or f" {kw} " in f" {cleaned} " for kw in keywords):
            return action, None

    words = cleaned.split()
    for word in words:
        matches = difflib.get_close_matches(word, ALL_KEYWORD_CANDIDATES, n=1, cutoff=0.75)
        if matches:
            matched_kw = matches[0]
            for action, keywords in COMMAND_MAP_GROUPS.items():
                if matched_kw in keywords:
                    return action, None

    return None, None

def get_usb_mic_device_index():
    devices = sd.query_devices()
    for idx, dev in enumerate(devices):
        if dev['max_input_channels'] > 0:
            dev_name = dev['name'].lower()
            if "usb audio device" in dev_name or "usb" in dev_name:
                print(f"🎤 [Microphone Selected]: Index [{idx}] -> {dev['name']}")
                return idx

    try:
        default_in = sd.default.device[0]
        if default_in is not None and default_in >= 0 and devices[default_in]['max_input_channels'] > 0:
            print(f"🎤 [Microphone Fallback]: Index [{default_in}] -> {devices[default_in]['name']}")
            return default_in
    except Exception:
        pass

    return None

class VoiceListenerThread:
    def __init__(self):
        self.last_action = None
        self.last_value = None
        self.is_listening = True
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._listen_loop, daemon=True)

    def start(self):
        self.thread.start()

    def _listen_loop(self):
        device_idx = get_usb_mic_device_index()
        TARGET_SR = 16000

        if device_idx is not None:
            try:
                dev_info = sd.query_devices(device_idx)
                hw_sr = int(dev_info.get('default_samplerate', 16000))
            except Exception:
                hw_sr = 16000
        else:
            hw_sr = 16000

        rec = KaldiRecognizer(vosk_model, TARGET_SR)

        def audio_callback(indata, frames, time_info, status):
            if not self.is_listening:
                return

            audio_data = np.frombuffer(indata, dtype=np.int16)

            if hw_sr != TARGET_SR:
                num_target_samples = int(len(audio_data) * TARGET_SR / hw_sr)
                audio_data = np.interp(
                    np.linspace(0, len(audio_data), num_target_samples, endpoint=False),
                    np.arange(len(audio_data)),
                    audio_data
                ).astype(np.int16)

            bytes_data = audio_data.tobytes()
            if rec.AcceptWaveform(bytes_data):
                result = json.loads(rec.Result())
                text = result.get("text", "").lower().strip()
                if text:
                    print(f"\n🔊 [Voice Recognized]: \"{text}\"")
                    action, val = parse_voice_command(text)
                    if action:
                        print(f"  👉 Action Matched: {action.upper()} (Val: {val})")
                        with self.lock:
                            self.last_action = action
                            self.last_value = val

        try:
            with sd.RawInputStream(samplerate=hw_sr, blocksize=4000, device=device_idx,
                                   dtype='int16', channels=1, callback=audio_callback):
                while self.is_listening:
                    time.sleep(0.01)
        except Exception as e:
            print(f"⚠️ Continuous Voice Listener Exception: {e}")

    def pop_command(self):
        with self.lock:
            action, val = self.last_action, self.last_value
            self.last_action, self.last_value = None, None
            return action, val

voice_listener = VoiceListenerThread()
voice_listener.start()

def apply_center_crop_zoom(frame, zoom_factor=1.28):
    h, w, _ = frame.shape
    new_h, new_w = int(h / zoom_factor), int(w / zoom_factor)
    top = (h - new_h) // 2
    left = (w - new_w) // 2
    cropped = frame[top:top + new_h, left:left + new_w]
    return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_CUBIC)

def capture_from_webcam(output_path, page_num=1):
    global GLOBAL_CAP
    cam_voice = get_voice("en-US")

    print("\n" + "=" * _BOX_W)
    print(f"  👁  LIVE CAMERA MONITORING: Position Page {page_num}...")
    print(f"  🔘 Press Scan Button to Capture instantly.")
    print("=" * _BOX_W + "\n")

    speak(f"Please position page {page_num} and press the scan button.", cam_voice)

    if GLOBAL_CAP is None or not GLOBAL_CAP.isOpened():
        if not init_global_camera():
            return False

    captured_frame = None
    window_name = f"Exam Mode - Live Camera Page {page_num}"
    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(window_name, 800, 600)

    print("⏳ Displaying live preview window...")

    while True:
        ret, live_frame = GLOBAL_CAP.read()
        if not ret or live_frame is None:
            continue

        display_frame = live_frame.copy()
        h_disp, w_disp, _ = display_frame.shape
        cv2.rectangle(display_frame, (25, 30), (w_disp - 25, h_disp - 30), (0, 255, 0), 2)
        cv2.putText(display_frame, f"EXAM PAGE {page_num} - PRESS SCAN BUTTON", (35, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)

        cv2.imshow(window_name, display_frame)

        button_pressed = False

        if _GPIO_AVAILABLE:
            init_gpio_setup()
            if GPIO.input(PIN_BTN_SCAN) == GPIO.LOW:
                button_pressed = True

        key = cv2.waitKey(1) & 0xFF
        if key in (32, 13):
            button_pressed = True

        if button_pressed:
            print("\n [SCAN BUTTON PRESSED] Frame captured!")
            speak("Scanning paper, please wait.", cam_voice)

            turn_on_light()
            time.sleep(0.3)

            for _ in range(3):
                ret, fresh_frame = GLOBAL_CAP.read()

            if ret and fresh_frame is not None:
                zoomed_fresh = apply_center_crop_zoom(fresh_frame, zoom_factor=1.28)
                h, w, _ = zoomed_fresh.shape
                box_x1, box_y1, box_x2, box_y2 = 25, 30, w - 25, h - 30
                captured_frame = zoomed_fresh[box_y1:box_y2, box_x1:box_x2]

            turn_off_light()
            play_beep_sound(freq=1200, duration=0.15)
            break

    cv2.destroyWindow(window_name)

    if captured_frame is not None:
        cv2.imwrite(output_path, captured_frame)
        print(f"  ✅ Image captured from webcam and saved: {output_path}")
        return True
    else:
        print("Scan canceled or camera capture failed.")
        return False

def detect_language(text):
    try:
        lang = detect(text)
        if lang == "tl":
            return "fil-PH"
        return "en-US"
    except Exception:
        return "en-US"

def get_voice(language_code):
    voices = {
        "fil-PH": {"languageCode": "fil-PH", "name": "fil-PH-Standard-A", "ssmlGender": "FEMALE"},
        "en-US":  {"languageCode": "en-US",  "name": "en-US-Standard-C",  "ssmlGender": "FEMALE"},
    }
    return voices.get(language_code, voices["en-US"])

def speak_offline(text):
    if _PYTTSX3_AVAILABLE:
        try:
            engine = pyttsx3.init()
            engine.setProperty('rate', int(120 * (CURRENT_SPEAKING_RATE / 0.68)))
            voices = engine.getProperty('voices')
            for v in voices:
                if "female" in v.name.lower() or "zira" in v.name.lower():
                    engine.setProperty('voice', v.id)
                    break
            engine.say(text)
            engine.runAndWait()
            return
        except Exception:
            pass

def prefetch_tts(text, voice, cache_key):
    global tts_cache
    if not text or not text.strip():
        return
    if voice is None:
        voice = get_voice("en-US")

    url = f"https://texttospeech.googleapis.com/v1/text:synthesize?key={GOOGLE_TTS_API_KEY}"
    payload = {
        "input": {"text": text},
        "voice": voice,
        "audioConfig": {
            "audioEncoding": "OGG_OPUS",
            "speakingRate": CURRENT_SPEAKING_RATE,
            "pitch": 0.0,
            "volumeGainDb": 2.0
        },
    }
    try:
        response = requests.post(url, json=payload, timeout=3.0)
        if response.status_code == 200:
            audio_bytes = base64.b64decode(response.json()["audioContent"])
            tts_cache[cache_key] = io.BytesIO(audio_bytes)
    except Exception:
        pass

def speak(text, voice=None, cache_key=None):
    global tts_cache
    if not text or not text.strip():
        return
    if voice is None:
        voice = get_voice("en-US")

    if cache_key and cache_key in tts_cache:
        audio_stream = tts_cache.pop(cache_key)
        if _MIXER_READY:
            pygame.mixer.music.load(audio_stream)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                time.sleep(0.02)
            pygame.mixer.music.stop()
            return

    url = f"https://texttospeech.googleapis.com/v1/text:synthesize?key={GOOGLE_TTS_API_KEY}"
    payload = {
        "input": {"text": text},
        "voice": voice,
        "audioConfig": {
            "audioEncoding": "OGG_OPUS",
            "speakingRate": CURRENT_SPEAKING_RATE,
            "pitch": 0.0,
            "volumeGainDb": 2.0
        },
    }
    try:
        response = requests.post(url, json=payload, timeout=3.0)
        if response.status_code == 200:
            audio_bytes = base64.b64decode(response.json()["audioContent"])
            audio_stream = io.BytesIO(audio_bytes)
            if _MIXER_READY:
                pygame.mixer.music.load(audio_stream)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    time.sleep(0.02)
                pygame.mixer.music.stop()
        else:
            raise requests.RequestException("Google TTS non-200")
    except Exception:
        speak_offline(text)

def image_to_text(image_path):
    try:
        with open(image_path, "rb") as f:
            image_data = base64.b64encode(f.read()).decode("utf-8")
    except FileNotFoundError:
        return "", None, None

    url  = f"https://vision.googleapis.com/v1/images:annotate?key={CLOUD_VISION_API_KEY}"
    body = {"requests": [{"image": {"content": image_data}, "features": [{"type": "DOCUMENT_TEXT_DETECTION"}]}]}

    extracted_name = None
    extracted_section = None

    try:
        response = requests.post(url, json=body, timeout=12)
        if response.status_code == 200:
            result = response.json()
            text = result["responses"][0].get("fullTextAnnotation", {}).get("text", "")
            if text.strip():
                name_match = re.search(
                    r'(?:Name|Pangalan|Student|Pupil|Mag-aaral|Estudyante)\s*[:\-]\s*([A-Za-z0-9\s\.\,\_\-]+)',
                    text, re.IGNORECASE
                )
                section_match = re.search(
                    r'(?:Section|Seksyon|Seksyun|Class|Grade|Baitang|Strand|Track)\s*[:\-]\s*([A-Za-z0-9\-\s\.\_]+)',
                    text, re.IGNORECASE
                )

                if name_match:
                    raw_n = name_match.group(1).strip()
                    cleaned_n = re.sub(r'^[_\s\.\:\-]+|[_\s\.\:\-]+$', '', raw_n)
                    extracted_name = cleaned_n if cleaned_n else "BLANK / NO NAME"
                else:
                    if re.search(r'\b(?:Name|Pangalan|Student)\b', text, re.IGNORECASE):
                        extracted_name = "BLANK / NO NAME"

                if section_match:
                    raw_s = section_match.group(1).strip()
                    cleaned_s = re.sub(r'^[_\s\.\:\-]+|[_\s\.\:\-]+$', '', raw_s)
                    extracted_section = cleaned_s if cleaned_s else "BLANK / NO SECTION"
                else:
                    if re.search(r'\b(?:Section|Seksyon|Class|Grade)\b', text, re.IGNORECASE):
                        extracted_section = "BLANK / NO SECTION"

                return text, extracted_name, extracted_section
    except Exception as e:
        print(f"⚠️ Vision API Error: {e}")

    return "", None, None

def normalize_ocr(text):
    replacements = {'¢': 'c', '©': 'c', '’': "'", '‘': "'", '“': '"', '”': '"', '—': '-', '–': '-', '•': '-'}
    for bad, good in replacements.items():
        text = text.replace(bad, good)
    return text

def clean_blanks(text):
    text = re.sub(r'\.{2,}', ' [BLANK] ', text)
    text = re.sub(r'_{1,}',  ' [BLANK] ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()

def parse_ocr_text(raw_text):
    text = normalize_ocr(raw_text)
    clean_raw = " ".join([ln.strip() for ln in text.split('\n') if ln.strip()])
    q_splits = re.split(r'(?:\s+|\b)(\d{1,3})\s*[\.\:\)]\s*', clean_raw)

    blocks_dict = {}

    if len(q_splits) > 1:
        for i in range(1, len(q_splits), 2):
            q_num = int(q_splits[i])
            q_content = q_splits[i+1].strip()

            choices_found = {'A': '', 'B': '', 'C': '', 'D': ''}

            choice_pattern = re.compile(
                r'^(.*?)'
                r'(?:\b|\s+)A\s*[\.\:\)]\s*(.*?)'
                r'(?:\b|\s+)B\s*[\.\:\)]\s*(.*?)'
                r'(?:\b|\s+)C\s*[\.\:\)]\s*(.*?)'
                r'(?:\b|\s+)D\s*[\.\:\)]\s*(.*)$',
                re.IGNORECASE
            )

            m = choice_pattern.search(q_content)
            if m:
                q_text = clean_blanks(m.group(1))
                choices_found['A'] = clean_blanks(m.group(2))
                choices_found['B'] = clean_blanks(m.group(3))
                choices_found['C'] = clean_blanks(m.group(4))
                choices_found['D'] = clean_blanks(m.group(5))
            else:
                tokens = re.split(r'(?:\s+|\b)([A-D])\s*[\.\:\)]\s*', q_content, flags=re.IGNORECASE)
                q_text = clean_blanks(tokens[0])
                for j in range(1, len(tokens), 2):
                    ltr = tokens[j].upper()
                    val = tokens[j+1].strip() if j+1 < len(tokens) else ""
                    if ltr in choices_found:
                        choices_found[ltr] = clean_blanks(val)

            final_choices = {ltr: (choices_found[ltr] if choices_found[ltr] else "(unreadable)") for ltr in ['A', 'B', 'C', 'D']}

            if q_text:
                blocks_dict[q_num] = {
                    'number': q_num,
                    'question': q_text,
                    'choices': final_choices
                }

    sorted_blocks = [blocks_dict[k] for k in sorted(blocks_dict.keys())]
    return sorted_blocks

def save_answer_to_backup_json(question_num, answer_letter, student_name="", student_section=""):
    try:
        data = {}
        if os.path.exists(EXAM_BACKUP_FILE):
            with open(EXAM_BACKUP_FILE, "r") as f:
                try:
                    data = json.load(f)
                except Exception:
                    data = {}

        if "answers" not in data:
            data["answers"] = {}
        if student_name:
            data["student_name"] = student_name
        if student_section:
            data["student_section"] = student_section

        data["answers"][str(question_num)] = answer_letter

        with open(EXAM_BACKUP_FILE, "w") as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print(f"⚠️ Error saving answer backup: {e}")

def display_block(block, user_answer=None):
    num = block['number']
    print("\n" + "=" * _BOX_W)
    print(f"  Question No. {num}".ljust(_BOX_W))
    print("=" * _BOX_W)
    print(f"  {block['question']}")
    print("-" * _BOX_W)
    for letter, choice in block['choices'].items():
        marker = "  ◀ YOUR ANSWER" if (user_answer and letter == user_answer.upper()) else ""
        print(f"  {letter}. {choice if choice else '(unreadable)'}{marker}")
    print("=" * _BOX_W)

def build_tts_text(block):
    question = block['question'].replace('[BLANK]', 'blank')
    parts    = [f"Question number {block['number']}.", f"{question}."]
    for letter, choice in block['choices'].items():
        choice_text = choice.strip().replace('[BLANK]', 'blank') if choice else 'unreadable'
        parts.append(f"{letter}. {choice_text}.")
    return "  ".join(parts)

def wait_for_trigger_silent(voice):
    print("\n⏳ Say 'start' or press Scan Button to begin reading...\n")
    speak("Please say start to begin reading.", voice)
    voice_listener.pop_command()
    play_beep_sound(freq=1000, duration=0.1)

    last_beep_time = time.time()

    while True:
        btn = check_hardware_button()
        if btn in ("NEXT_PAGE", "START"):
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak("Starting.", voice)
            return

        action, _ = voice_listener.pop_command()
        if action in ("start", "next"):
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak("Starting.", voice)
            return

        if time.time() - last_beep_time >= 3.0:
            play_beep_sound(freq=800, duration=0.08)
            last_beep_time = time.time()

        time.sleep(0.01)

def get_user_answer(block, voice):
    valid_options = [k.upper() for k, v in block['choices'].items() if v and v != "(unreadable)"]
    if not valid_options:
        valid_options = ['A', 'B', 'C', 'D']

    time.sleep(0.3)

    choices_str = ", ".join(valid_options)
    speak(f"Please press your answer, say repeat, skip, or jump to another number.", voice)
    voice_listener.pop_command()

    play_beep_sound(freq=1000, duration=0.1)
    last_beep_time = time.time()

    while True:
        btn = check_hardware_button()
        if btn and btn.upper() in valid_options:
            print(f"👁️ [MONITOR] User pressed valid GPIO button: {btn.upper()}.")
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak(f"You selected {btn.upper()}.", voice)
            return btn.upper(), None, None
        elif btn and btn not in ("NEXT_PAGE", "PRINT"):
            print(f"⚠️ [RESTRICTION] Button {btn} pressed but not in question choices ({valid_options}).")
            speak(f"Option {btn} is not in the choices. Please select from {choices_str}.", voice)

        action, val = voice_listener.pop_command()

        if action == "jump" and val is not None:
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak(f"Jumping to question {val}.", voice)
            return None, "jump", val
        elif action == "skip":
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak("Question skipped.", voice)
            return None, "skip", None
        elif action == "repeat":
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak("Repeating question.", voice)
            return None, "repeat", None
        elif action in ("done", "finish", "modeselector", "menu", "next", "start"):
            print(f"🚫 [RESTRICTION BLOCKED] Command '{action}' is not allowed while answering a question.")
            if _MIXER_READY:
                pygame.mixer.music.stop()
            speak(f"Command not allowed. Please choose an answer from {choices_str}, or say repeat, skip, or jump.", voice)
            voice_listener.pop_command()

        if time.time() - last_beep_time >= 3.0:
            play_beep_sound(freq=800, duration=0.08)
            last_beep_time = time.time()

        time.sleep(0.01)

def read_blocks_with_voice(blocks, voice, student_name="", student_section="", existing_answers=None):
    blocks = sorted(blocks, key=lambda x: x['number'])
    total = len(blocks)
    index = 0
    answers = existing_answers if existing_answers is not None else {}

    q_number_to_index = {b['number']: i for i, b in enumerate(blocks)}

    while index < total:
        block = blocks[index]
        num   = block['number']

        tts_text = build_tts_text(block)
        display_block(block, answers.get(num))

        if index + 1 < total:
            next_block = blocks[index + 1]
            next_tts_text = build_tts_text(next_block)
            threading.Thread(
                target=prefetch_tts,
                args=(next_tts_text, voice, f"q_{next_block['number']}"),
                daemon=True
            ).start()

        speak(tts_text, voice, cache_key=f"q_{num}")

        answer, answer_action, target_q = get_user_answer(block, voice)

        if answer_action == "jump" and target_q is not None:
            if target_q in q_number_to_index:
                index = q_number_to_index[target_q]
                continue
            else:
                speak(f"Question number {target_q} not found on this page.", voice)
                continue

        if answer_action == "repeat":
            continue
        if answer_action == "skip":
            answers[num] = "BLANK"
            save_answer_to_backup_json(num, "BLANK", student_name, student_section)
            display_block(block, "BLANK")
            index += 1
            continue

        answers[num] = answer
        save_answer_to_backup_json(num, answer, student_name, student_section)
        display_block(block, answer)

        index += 1

    return answers, "page_end"

def ask_flip_or_done(voice):
    speak("End of page. Say next page to scan the next paper, or done to finish the exam.", voice)
    voice_listener.pop_command()
    play_beep_sound(freq=1000, duration=0.1)

    last_beep_time = time.time()

    while True:
        btn = check_hardware_button()
        if btn == "NEXT_PAGE":
            speak("Scanning next page.", voice)
            return "next"
        if btn == "PRINT":
            speak("Finishing exam.", voice)
            return "done"

        action, _ = voice_listener.pop_command()
        if action in ("flip", "next"):
            speak("Scanning next page.", voice)
            return "next"
        if action == "done":
            speak("Finishing exam.", voice)
            return "done"

        if time.time() - last_beep_time >= 3.0:
            play_beep_sound(freq=800, duration=0.08)
            last_beep_time = time.time()

        time.sleep(0.01)

def show_and_read_summary(blocks, answers, voice=None, student_name=None, student_section=None):
    W = _BOX_W
    print("\n" + "=" * W)
    print("ANSWER SUMMARY".center(W))

    disp_name = student_name.strip() if student_name and student_name.strip() else "BLANK / NO NAME"
    disp_section = student_section.strip() if student_section and student_section.strip() else "BLANK / NO SECTION"

    print(f"  Name    : {disp_name}")
    print(f"  Section : {disp_section}")

    print("=" * W)

    spoken_parts = ["Exam finished. Here is your answer summary."]

    for block in blocks:
        num = block['number']
        ans = answers.get(num)
        if ans and ans != "BLANK":
            print(f"  Question {num} {ans}")
            spoken_parts.append(f"Question {num} {ans}.")
        else:
            print(f"  Question {num} No Answer")
            spoken_parts.append(f"Question {num} No Answer.")

    print("=" * W)

    full_summary_text = " ".join(spoken_parts)
    if voice:
        speak(full_summary_text, voice)

def scan_page_and_get_blocks(image_path, existing_numbers):
    text, _, _ = image_to_text(image_path)
    if not text.strip():
        return []
    blocks = parse_ocr_text(text)

    filtered_blocks = []
    for b in blocks:
        if b['number'] in existing_numbers:
            continue
        filtered_blocks.append(b)

    return filtered_blocks

if __name__ == "__main__":
    if os.path.exists(EXAM_BACKUP_FILE):
        try:
            os.remove(EXAM_BACKUP_FILE)
        except Exception:
            pass

    print("\n┌" + "─" * _BOX_W + "┐")
    print("│" + "  🖨  OCR QUESTION READER v10 (Live Camera Mode)".ljust(_BOX_W) + "│")
    print("└" + "─" * _BOX_W + "┘")

    init_global_camera()

    early_voice = get_voice("en-US")

    try:
        page1_path = os.path.join(BASE_DIR, "captured_page1.jpg")
        captured = capture_from_webcam(page1_path, page_num=1)
        if not captured:
            print("❌ Could not capture page 1 image from webcam. Exiting.")
            sys.exit(1)

        text_p1, student_name, student_section = image_to_text(page1_path)
        if not text_p1.strip():
            print("❌ No text found in page 1 image. Exiting.")
            sys.exit(1)

        language_code = detect_language(text_p1)
        voice         = get_voice(language_code)
        blocks_p1     = parse_ocr_text(text_p1)

        if not blocks_p1:
            print("❌ No questions parsed from page 1.")
            sys.exit(1)

        wait_for_trigger_silent(voice)

        all_blocks     = list(blocks_p1)
        all_answers    = {}
        current_blocks = blocks_p1
        current_page   = 1

        while True:
            all_blocks.sort(key=lambda x: x['number'])

            page_answers, status = read_blocks_with_voice(
                current_blocks, voice, student_name or "", student_section or "", existing_answers=all_answers
            )
            all_answers.update(page_answers)

            decision = ask_flip_or_done(voice)
            if decision == "done":
                break

            current_page += 1
            next_path = os.path.join(BASE_DIR, f"captured_page{current_page}.jpg")

            if not capture_from_webcam(next_path, page_num=current_page):
                break

            scanned_numbers = {b['number'] for b in all_blocks}
            next_blocks = scan_page_and_get_blocks(next_path, scanned_numbers)
            if not next_blocks:
                speak("No new questions found on this page.", voice)
                break

            all_blocks.extend(next_blocks)
            all_blocks.sort(key=lambda x: x['number'])
            current_blocks = next_blocks

    except KeyboardInterrupt:
        print("\n  ⛔ Exam interrupted by user.")
    finally:
        release_global_camera()

    all_blocks.sort(key=lambda x: x['number'])

    show_and_read_summary(all_blocks, all_answers, voice=voice, student_name=student_name, student_section=student_section)

    voice_listener.pop_command()
    time.sleep(0.5)

    print("\n  🖨  EXAM FINISHED: Executing initial print...")
    speak("Press the print button to print the exam summary.", voice)

    if _THERMAL_AVAILABLE:
        try:
            sig_params = len(inspect.signature(print_to_thermal).parameters)
            if sig_params >= 4:
                print_to_thermal(student_name or "", all_answers, all_blocks, student_section or "")
            else:
                print_to_thermal(student_name or "", all_answers, all_blocks)
        except Exception as e:
            print(f"⚠️ Thermal Print Error: {e}")
    else:
        print("⚠️ Thermal module unavailable — Simulated Print executed.")

    reprint_prompt = "Press the print button to reprint, or say mode selector to return to mode selector."
    print(f"\n📢 System: {reprint_prompt}")
    speak(reprint_prompt, voice)
    voice_listener.pop_command()
    play_beep_sound(freq=1000, duration=0.1)

    listen_start_time = time.time()
    REPRINT_TIMEOUT_SECONDS = 15.0

    while True:
        btn = check_hardware_button()
        action, _ = voice_listener.pop_command()

        if btn == "PRINT" or action == "reprint":
            print("\n🖨️ [PRINT BUTTON PRESSED AGAIN] Re-printing receipt...\n")
            speak("Re-printing exam summary. Please wait.", voice)
            if _THERMAL_AVAILABLE:
                try:
                    print_to_thermal(
                        student_name or "",
                        all_answers,
                        all_blocks,
                        student_section or "",
                        skip_button_wait=True
                    )
                except Exception as e:
                    print(f"⚠️ Thermal Printer Error: {e}")

            listen_start_time = time.time()
            speak(reprint_prompt, voice)
            voice_listener.pop_command()
            continue

        elif action in ("modeselector", "menu", "exit") or (time.time() - listen_start_time > REPRINT_TIMEOUT_SECONDS):
            print("\n🚪 Returning to Mode Selector...\n")
            speak("Returning to mode selector. Please wait.", voice)

            voice_listener.is_listening = False
            time.sleep(0.2)

            if _MIXER_READY:
                pygame.mixer.music.stop()
                pygame.mixer.quit()

            if _GPIO_AVAILABLE:
                turn_off_light()
                GPIO.cleanup()

            os.system("python3 /home/break198/Desktop/Break/Modeselector.py")
            sys.exit(0)

        time.sleep(0.02)

    if _GPIO_AVAILABLE:
        turn_off_light()
        GPIO.cleanup()

    sys.exit(0)
