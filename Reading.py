import os
import sys
import time
import re
import threading
import base64
import io
import json
import urllib.request
import zipfile
import requests
import difflib
import cv2
import pygame
import sounddevice as sd
import numpy as np
from langdetect import detect
from vosk import Model, KaldiRecognizer

try:
    import RPi.GPIO as GPIO
    _GPIO_AVAILABLE = True
except ImportError:
    _GPIO_AVAILABLE = False
    print("⚠️ RPi.GPIO not available. (If running on PC, keyboard will be used).")

try:
    pygame.mixer.init(frequency=44100, size=-16, channels=1)
    _MIXER_READY = True
except Exception:
    _MIXER_READY = False

PIN_BTN_SCAN    = 25
PIN_RELAY_LIGHT = 18

if _GPIO_AVAILABLE:
    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)

    GPIO.setup(PIN_BTN_SCAN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    GPIO.setup(PIN_RELAY_LIGHT, GPIO.OUT)
    GPIO.output(PIN_RELAY_LIGHT, GPIO.LOW)

def turn_on_light():
    if _GPIO_AVAILABLE:
        GPIO.output(PIN_RELAY_LIGHT, GPIO.HIGH)
        print("💡 [LIGHT RELAY] Light Turned ON")

def turn_off_light():
    if _GPIO_AVAILABLE:
        GPIO.output(PIN_RELAY_LIGHT, GPIO.LOW)
        print("💡 [LIGHT RELAY] Light Turned OFF")

CLOUD_VISION_API_KEY = os.getenv("CLOUD_VISION_API_KEY", "YOUR_GOOGLE_CLOUD_VISION_API_KEY")
GOOGLE_TTS_API_KEY   = os.getenv("GOOGLE_TTS_API_KEY", "YOUR_GOOGLE_TTS_API_KEY")

BASE_DIR        = os.path.dirname(os.path.abspath(__file__))
TEMP_IMAGE_PATH = os.path.join(BASE_DIR, "captured_reading_frame.jpg")
VOSK_MODEL_PATH = os.path.join(BASE_DIR, "model")

WEBCAM_INDEX  = 0
WEBCAM_WIDTH  = 1920
WEBCAM_HEIGHT = 1080
_BOX_W = 62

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

def ensure_vosk_model():
    if not os.path.exists(VOSK_MODEL_PATH):
        print("📦 Vosk offline model not found. Automatically downloading model...")
        model_url = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
        zip_path = os.path.join(BASE_DIR, "vosk_model.zip")

        try:
            print("⏳ Downloading (approx. 40MB)...")
            urllib.request.urlretrieve(model_url, zip_path)
            print("📦 Extracting model files...")

            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(BASE_DIR)

            extracted_folder = os.path.join(BASE_DIR, "vosk-model-small-en-us-0.15")
            os.rename(extracted_folder, VOSK_MODEL_PATH)

            if os.path.exists(zip_path):
                os.remove(zip_path)

            print("✅ Vosk model ready!")
        except Exception as e:
            print(f"❌ Failed to auto-download Vosk model: {e}")
            sys.exit(1)

ensure_vosk_model()
vosk_model = Model(VOSK_MODEL_PATH)

COMMAND_MAP_GROUPS = {
    "start": [
        "start", "begin", "play", "simulan", "umpisa", "umpisahan", "basa",
        "magbasa", "stein", "estart", "tart", "lets read", "read now", "basahin,"
    ],
    "stop": [
        "stop", "pause", "hinto", "tigil", "stuff", "tap", "hold", "wait",
        "saglit", "stopp", "puno", "parada"
    ],
    "go": [
        "go", "go ahead", "continue", "resume", "tuloy", "ipagpatuloy", "no",
        "lakad", "sige", "sige pa", "tuloy mo", "cge"
    ],
    "repeat": [
        "repeat", "again", "ulit", "ulitin", "pabasa uli", "read again",
        "rip it", "ribbit", "bit", "pakiulit", "isa pa", "pabasa ulit"
    ],
    "next": [
        "next", "scan", "another", "isa pa", "bagong papel", "susunod",
        "next page", "scan page", "ibang papel", "lipat"
    ],
    "modeselector": [
        "modeselector", "mode selector", "selector", "mode", "menu",
        "exit", "back", "labas", "bumalik", "pabalik", "main menu", "home", "mozilla", "mood"
    ]
}

ALL_KEYWORD_CANDIDATES = [kw for group in COMMAND_MAP_GROUPS.values() for kw in group]

def parse_voice_command(command_text):
    if not command_text:
        return None
    cleaned = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", command_text.lower().strip())).strip()
    if not cleaned:
        return None

    for action, keywords in COMMAND_MAP_GROUPS.items():
        if any(kw == cleaned or f" {kw} " in f" {cleaned} " for kw in keywords):
            return action

    words = cleaned.split()
    for word in words:
        matches = difflib.get_close_matches(word, ALL_KEYWORD_CANDIDATES, n=1, cutoff=0.70)
        if matches:
            matched_kw = matches[0]
            for action, keywords in COMMAND_MAP_GROUPS.items():
                if matched_kw in keywords:
                    return action

    return None

start_flag       = False
stop_flag        = False
repeat_flag      = False
go_flag          = False
post_choice      = None
listening_active = True

def apply_center_crop_zoom(frame, zoom_factor=1.28):
    h, w, _ = frame.shape
    new_h, new_w = int(h / zoom_factor), int(w / zoom_factor)
    top = (h - new_h) // 2
    left = (w - new_w) // 2
    cropped = frame[top:top + new_h, left:left + new_w]
    return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_CUBIC)

def preprocess_image_opencv(image_path):
    try:
        img = cv2.imread(image_path)
        if img is None:
            return False

        denoised = cv2.bilateralFilter(img, 9, 75, 75)
        gray = cv2.cvtColor(denoised, cv2.COLOR_BGR2GRAY)
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        balanced = clahe.apply(gray)
        processed = cv2.adaptiveThreshold(
            balanced, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, 6
        )

        cv2.imwrite(image_path, processed)
        return True
    except Exception as e:
        print(f"⚠️ OpenCV pre-processing warning: {e}")
        return False

def capture_from_webcam(output_path=TEMP_IMAGE_PATH):
    global GLOBAL_CAP
    cam_voice = get_voice("en-US")

    print("\n" + "=" * _BOX_W)
    print("  👁  LIVE CAMERA MONITORING ACTIVE: Align reading material...")
    print("  🔘 Press GPIO Scan Button (GPIO 25 or SPACEBAR) to Capture instantly.")
    print("=" * _BOX_W + "\n")

    speak_sentence("Please align reading material and press the scan button.", cam_voice)

    if GLOBAL_CAP is None or not GLOBAL_CAP.isOpened():
        if not init_global_camera():
            return None

    captured_frame = None
    window_name = "Reading Mode - Live Monitoring Camera"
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
        cv2.putText(display_frame, "ALIGN PAPER HERE & PRESS SCAN BUTTON", (35, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)

        cv2.imshow(window_name, display_frame)

        button_pressed = False

        if _GPIO_AVAILABLE:
            if GPIO.input(PIN_BTN_SCAN) == GPIO.LOW:
                button_pressed = True

        key = cv2.waitKey(1) & 0xFF
        if key in (32, 13):
            button_pressed = True

        if button_pressed:
            print("\n📸 [SCAN BUTTON PRESSED] Capturing frame!")
            speak_sentence("Scanning paper, please wait.", cam_voice)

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
            break

    cv2.destroyWindow(window_name)

    if captured_frame is not None:
        cv2.imwrite(output_path, captured_frame)
        preprocess_image_opencv(output_path)
        print(f"✅ Image captured and saved: {output_path}")
        return output_path
    else:
        print("❌ Camera capture failed.")
        return None

def get_usb_mic_device_index():
    devices = sd.query_devices()
    for idx, dev in enumerate(devices):
        if dev['max_input_channels'] > 0:
            dev_name = dev['name'].lower()
            if "usb audio device" in dev_name or "usb" in dev_name:
                return idx

    try:
        default_in = sd.default.device[0]
        if default_in is not None and default_in >= 0 and devices[default_in]['max_input_channels'] > 0:
            return default_in
    except Exception:
        pass

    return None

def listen_for_commands():
    global start_flag, stop_flag, repeat_flag, go_flag, post_choice, listening_active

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
                detected = parse_voice_command(text)
                if detected:
                    process_command(detected)

    try:
        with sd.RawInputStream(samplerate=hw_sr, blocksize=4000, device=device_idx,
                               dtype='int16', channels=1, callback=audio_callback):
            while listening_active:
                time.sleep(0.01)
    except Exception as e:
        print(f"⚠️ Vosk Listener Exception: {e}")

def process_command(detected):
    global start_flag, stop_flag, repeat_flag, go_flag, post_choice

    if detected == "start":
        if not start_flag:
            print("[!] 'Start' command received! — Starting reading process...")
            start_flag = True

    elif detected == "stop":
        print("[!] 'Stop' command received! — Stopping...")
        stop_flag   = True
        repeat_flag = False
        go_flag     = False
        if pygame.mixer.get_init():
            pygame.mixer.music.stop()

    elif detected == "go":
        if stop_flag:
            print("[!] 'Go' command received! — Resuming reading...")
            go_flag   = True
            stop_flag = False

    elif detected == "repeat":
        print("[!] 'Repeat' command received! — Restarting from beginning...")
        repeat_flag = True
        stop_flag   = False
        go_flag     = False
        if pygame.mixer.get_init():
            pygame.mixer.music.stop()

    elif detected in ("next", "modeselector"):
        print(f"[!] '{detected.upper()}' command received!")
        post_choice = detected

def detect_language(text):
    try:
        lang = detect(text)
        return "fil-PH" if lang == "tl" else "en-US"
    except Exception:
        return "en-US"

def get_voice(language_code):
    voices = {
        "fil-PH": {"languageCode": "fil-PH", "name": "fil-PH-Standard-A", "ssmlGender": "FEMALE"},
        "en-US":  {"languageCode": "en-US",  "name": "en-US-Standard-C",  "ssmlGender": "FEMALE"},
    }
    return voices.get(language_code, voices["en-US"])

def image_to_text(image_path):
    print(f"\n🔍 Processing image via Google Vision API: {image_path}")

    with open(image_path, "rb") as f:
        image_data = base64.b64encode(f.read()).decode("utf-8")

    url = f"https://vision.googleapis.com/v1/images:annotate?key={CLOUD_VISION_API_KEY}"
    payload = {
        "requests": [{
            "image": {"content": image_data},
            "features": [{"type": "DOCUMENT_TEXT_DETECTION"}]
        }]
    }

    try:
        response = requests.post(url, json=payload, timeout=12)
        if response.status_code == 200:
            result = response.json()
            text = result["responses"][0]["fullTextAnnotation"]["text"]
            print("✅ Text extracted successfully")
            return text
    except Exception as e:
        print(f"❌ Vision API Error: {e}")
    return ""

def speak_sentence(sentence, voice=None):
    global stop_flag, repeat_flag

    if voice is None:
        voice = get_voice("en-US")

    url = f"https://texttospeech.googleapis.com/v1/text:synthesize?key={GOOGLE_TTS_API_KEY}"
    payload = {
        "input": {"text": sentence},
        "voice": voice,
        "audioConfig": {"audioEncoding": "OGG_OPUS", "speakingRate": 0.85, "pitch": 0.0, "volumeGainDb": 2.0}
    }

    try:
        response = requests.post(url, json=payload, timeout=8)
        if response.status_code == 200:
            audio_content = base64.b64decode(response.json()["audioContent"])
            audio_stream  = io.BytesIO(audio_content)

            if not pygame.mixer.get_init():
                pygame.mixer.init()

            pygame.mixer.music.load(audio_stream)
            pygame.mixer.music.play()

            while pygame.mixer.music.get_busy():
                if stop_flag or repeat_flag:
                    pygame.mixer.music.stop()
                    break
                time.sleep(0.02)

            pygame.mixer.music.stop()
    except Exception as e:
        print(f"❌ TTS Error: {e}")

def speak_text_with_pauses(text, pause_seconds=2):
    global stop_flag, repeat_flag, go_flag

    language_code = detect_language(text)
    voice         = get_voice(language_code)

    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]
    print(f"Found {len(paragraphs)} paragraph(s)\n")

    i = 0
    sentence_start = 0

    while i < len(paragraphs):
        paragraph = paragraphs[i]
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', paragraph.strip()) if s.strip()]

        print(f"\n[Paragraph {i + 1}]")
        print("-" * 40)

        for j in range(sentence_start, len(sentences)):
            sentence = sentences[j]

            if stop_flag or repeat_flag:
                sentence_start = j
                break

            print(f"  >> {sentence}")
            speak_sentence(sentence, voice)

            if stop_flag or repeat_flag:
                sentence_start = j
                break

        if repeat_flag:
            print("\n[Repeating] Restarting from the beginning...\n")
            repeat_flag = stop_flag = go_flag = False
            i = sentence_start = 0
            continue

        if stop_flag:
            print("\n[Stopped] Say 'go' to continue | Say 'repeat' to restart...\n")
            speak_sentence("Stopped. Say go to continue, or repeat to restart.", voice)
            while True:
                time.sleep(0.05)
                if repeat_flag:
                    print("\n[Repeating] Restarting from the beginning...\n")
                    repeat_flag = stop_flag = go_flag = False
                    i = sentence_start = 0
                    break

                if go_flag:
                    print("\n[Resuming] Continuing from where it stopped...\n")
                    go_flag = stop_flag = False
                    break
            continue

        sentence_start = 0

        if i < len(paragraphs) - 1:
            print(f"\n  (pausing {pause_seconds} seconds...)\n")
            for _ in range(pause_seconds * 2):
                if stop_flag or repeat_flag:
                    break
                time.sleep(0.5)

        i += 1

    print("\n✅ Done reading current paper!")

if __name__ == "__main__":
    print("=" * 40)
    print("   READING MODE WITH LIVE CAMERA FEED")
    print("=" * 40)

    init_global_camera()

    listener_thread = threading.Thread(target=listen_for_commands, daemon=True)
    listener_thread.start()

    try:
        while True:
            start_flag  = False
            stop_flag   = False
            repeat_flag = False
            go_flag     = False
            post_choice = None

            captured_file = capture_from_webcam(output_path=TEMP_IMAGE_PATH)

            if not captured_file or not os.path.exists(captured_file):
                print("❌ Camera capture failed. Exiting.")
                break

            extracted_text = image_to_text(captured_file)

            if not extracted_text.strip():
                print("❌ No text found in captured image.")
                speak_sentence("No text found in captured image. Please try again.")
                continue

            print("\n--- Extracted Text ---")
            print(extracted_text)
            print("----------------------\n")

            prompt_message = "Say start to begin reading."
            print(f"📢 System: {prompt_message}")
            speak_sentence(prompt_message)

            print("\n⏳ Waiting for voice command: 'start'...")
            while not start_flag:
                time.sleep(0.05)

            speak_text_with_pauses(extracted_text, pause_seconds=2)

            end_prompt = "Finished reading. Say next to scan another paper, or say mode selector to return to mode selector."
            print(f"\n📢 System: {end_prompt}")
            speak_sentence(end_prompt)

            print("\n⏳ Waiting for decision: 'next' or 'mode selector'...")
            while post_choice is None:
                time.sleep(0.05)

            if post_choice == "next":
                print("\n🔄 'Next' command received! Preparing next paper...\n")
                speak_sentence("Preparing next scan. Please align your paper.")
                continue

            elif post_choice == "modeselector":
                print("\n🚪 'Mode Selector' command received! Returning to Mode Selector...\n")
                speak_sentence("Returning to mode selector. Please wait.")

                listening_active = False
                release_global_camera()
                if _GPIO_AVAILABLE:
                    turn_off_light()
                    GPIO.cleanup()

                os.system("python3 /home/break198/Desktop/Break/Modeselector.py")
                sys.exit(0)

    finally:
        listening_active = False
        release_global_camera()
        if _GPIO_AVAILABLE:
            turn_off_light()
            GPIO.cleanup()
        sys.exit(0)
