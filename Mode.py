#!/usr/bin/env python3
import os
import sys
import subprocess
import base64
import io
import time
import shutil
import tempfile
import struct
import requests
import speech_recognition as sr
import pygame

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

GOOGLE_TTS_API_KEY = os.getenv("GOOGLE_TTS_API_KEY", "YOUR_GOOGLE_TTS_API_KEY")
VOICE_COMMAND_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mode_voice_command.wav")
RECORD_SECONDS = 3
RECORD_SAMPLE_RATES = [48000, 44100, 16000]

def find_usb_alsa_device():
    try:
        result = subprocess.run(["arecord", "-l"], capture_output=True, text=True, check=False)
        for line in result.stdout.splitlines():
            if "card" in line.lower() and ("usb" in line.lower() or "headset" in line.lower()):
                parts = line.split(":")
                if parts:
                    card_num = parts[0].split()[1]
                    alsa_dev = f"plughw:{card_num},0"
                    print(f"✅ Dynamic ALSA Device Found: {alsa_dev}")
                    return alsa_dev
    except Exception as e:
        print(f"⚠️ Dynamic ALSA detection warning: {e}")

    return "plughw:3,0"

USB_MIC_ALSA_DEVICE     = find_usb_alsa_device()
USB_SPEAKER_ALSA_DEVICE = USB_MIC_ALSA_DEVICE

def play_earcon_beep(frequency=800, duration=0.1):
    if not _MIXER_READY:
        return
    try:
        sample_rate = 44100
        n_samples = int(sample_rate * duration)
        buf = bytearray()
        for i in range(n_samples):
            t = i / sample_rate
            val = int(16000.0 * 0.5 * (1 if (int(t * frequency * 2) % 2 == 0) else -1))
            buf += struct.pack("<h", val)

        sound = pygame.mixer.Sound(buffer=bytes(buf))
        sound.play()
        time.sleep(duration)
    except Exception as e:
        print(f"⚠️ Earcon beep warning: {e}")

def speak_offline(text, rate=150):
    if _PYTTSX3_AVAILABLE:
        try:
            engine = pyttsx3.init()
            engine.setProperty('rate', rate)
            engine.say(text)
            engine.runAndWait()
            return
        except Exception as e:
            print(f"pyttsx3 error: {e}")

    if shutil.which("espeak"):
        subprocess.run(["espeak", "-s", str(rate), text], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def speak(text):
    if not text or not text.strip():
        return

    url = (
        "https://texttospeech.googleapis.com/v1/text:synthesize"
        f"?key={GOOGLE_TTS_API_KEY}"
    )

    payload = {
        "input": {"text": text},
        "voice": {
            "languageCode": "en-US",
            "name": "en-US-Standard-C",
            "ssmlGender": "FEMALE"
        },
        "audioConfig": {
            "audioEncoding": "MP3",
            "speakingRate": 1.0,
            "pitch": 0.0,
        },
    }

    try:
        response = requests.post(url, json=payload, timeout=8)

        if response.status_code == 200:
            audio_bytes = base64.b64decode(response.json()["audioContent"])

            if shutil.which("mpg123"):
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                    tmp.write(audio_bytes)
                    tmp_path = tmp.name

                try:
                    subprocess.run(
                        ["mpg123", "-q", "-a", USB_SPEAKER_ALSA_DEVICE, tmp_path],
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL
                    )
                finally:
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
            elif _MIXER_READY:
                pygame.mixer.music.load(io.BytesIO(audio_bytes))
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)
                pygame.mixer.music.stop()
            return

    except Exception as e:
        print(f"⚠️ Google TTS Error/Offline: {e}. Falling back to Offline TTS...")

    speak_offline(text)

recognizer = sr.Recognizer()
recognizer.dynamic_energy_threshold = False
recognizer.energy_threshold = 300
recognizer.pause_threshold = 0.5
recognizer.phrase_threshold = 0.15
recognizer.non_speaking_duration = 0.2

def record_with_usb_headset():
    for rate in RECORD_SAMPLE_RATES:
        cmd = [
            "arecord",
            "-q",
            "-D", USB_MIC_ALSA_DEVICE,
            "-f", "S16_LE",
            "-r", str(rate),
            "-c", "1",
            "-d", str(RECORD_SECONDS),
            VOICE_COMMAND_FILE
        ]

        try:
            result = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True
            )

            if result.returncode == 0 and os.path.exists(VOICE_COMMAND_FILE):
                return True

        except Exception as e:
            print(f"❌ Recording error at {rate} Hz: {e}")

    return False

def recognize_voice_file():
    try:
        with sr.AudioFile(VOICE_COMMAND_FILE) as source:
            audio = recognizer.record(source)

        try:
            command = recognizer.recognize_google(audio, language="en-US")
            return command.lower().strip()
        except sr.UnknownValueError:
            try:
                command = recognizer.recognize_google(audio, language="fil-PH")
                return command.lower().strip()
            except sr.UnknownValueError:
                return None

    except Exception as e:
        print(f"❌ Audio recognition error: {e}")
        return None

def listen_for_command():
    print("\n🎙️ Listening through USB headset mic...")
    print("   Say clearly: reading / exam")

    play_earcon_beep(frequency=800, duration=0.1)

    ok = record_with_usb_headset()

    if not ok:
        print("❌ Could not record from USB headset mic.")
        return None

    command = recognize_voice_file()

    if command:
        print(f"✅ Heard: '{command}'")
        return command

    print("❓ Could not understand audio")
    return None

def select_mode():
    reading_keywords = ["reading", "read", "reading mode", "basahin", "basa", "mode reading", "rid", "red", "bidding", "moon", "weeding", "beeping"]
    exam_keywords    = ["exam", "exam mode", "test", "test mode", "examination", "quiz", "mode exam", "iksam", "egzam"]

    print("\n" + "=" * 40)
    print("         SELECT MODE")
    print("=" * 40)
    print("  📖 Say 'reading' → Reading Mode")
    print("  📝 Say 'exam'    → Exam Mode")
    print("=" * 40)

    speak("Please select a mode. Say reading for reading mode, or exam for exam mode.")

    while True:
        command = listen_for_command()

        if command is None:
            print("⏳ No valid command detected, try again...")
            speak("Please say reading or exam.")
            continue

        cmd = command.lower().strip()

        is_reading = any(kw in cmd for kw in reading_keywords)
        is_exam    = any(kw in cmd for kw in exam_keywords)

        if is_reading and not is_exam:
            print("\n✅ Reading Mode selected!")
            speak("Reading mode selected. Please wait.")
            return "reading"

        elif is_exam and not is_reading:
            print("\n✅ Exam Mode selected!")
            speak("Exam mode selected. Please wait.")
            return "exam"

        elif is_reading and is_exam:
            print(f"⚠️ Ambiguous: '{command}'")
            speak("Please say reading or exam clearly.")

        else:
            print(f"⚠️ Unknown: '{command}'")
            speak("Sorry, I did not understand. Say reading or exam.")

def launch_script(script_candidates):
    base_dir = os.path.dirname(os.path.abspath(__file__))

    for filename in script_candidates:
        script_path = os.path.join(base_dir, filename)

        if os.path.exists(script_path):
            print(f"\n▶ Launching: {filename}\n")
            subprocess.run([sys.executable, script_path])
            return True

    print("\n❌ Could not find script file.")
    speak("Selected mode script was not found.")
    return False

if __name__ == "__main__":
    while True:
        mode = select_mode()

        if mode == "reading":
            launch_script([
                "Readingmode.py"
            ])

        elif mode == "exam":
            launch_script([
                "Exammode.py"
            ])

        time.sleep(1)
