import io
import queue
import re
import threading
import time
import wave
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

try:
    from piper_tts import PiperVoice      # new package name
except ImportError:
    from piper import PiperVoice          # older versions

from jarvis import chat_stream, normalize, warm_up, last_timing

try:
    from jarvis_tasks import run_task
except Exception as e:                      # tasks are optional
    run_task = None
    print(f"(multi-step tasks disabled: {e})")

# ---------- Settings (speed and tuning knobs) ----------
SAMPLE_RATE = 16000           # Whisper expects 16 kHz audio
DEVICE = None                 # None = Windows default microphone
FRAME = 1280                  # 80 ms of audio per read
FRAME_SEC = FRAME / SAMPLE_RATE
VOICE_PATH = Path(__file__).parent / "voices" / "en_US-lessac-medium.onnx"

WHISPER_MODEL = "small.en"    # English-only: faster and a bit more accurate than "small"
WHISPER_BEAM = 2              # 1 = fastest; raise to 3 or 5 if it mishears
WHISPER_THREADS = 8           # CPU threads for Whisper
MAX_SPOKEN_CHARS = 900        # long answers are printed in full, spoken up to this length

# Hint words so Whisper spells names and topics correctly. Edit freely.
HINT = ("Jarvis, Hey Jarvis, Vicky, Claude, Spotify, Chrome, WhatsApp, Wikipedia, LinkedIn, "
        "Flipkart, Amazon, Netflix, LeetCode, CodeChef, AtCoder, GitHub, Reddit, IMDb, open, "
        "close, play, pause, resume, research, tab, YouTube, video, song, Gmail, email, remember, football.tabs, WhatsApp")

# Wake word
WAKE_THRESHOLD = 0.4          # higher = fewer false triggers, lower = easier to trigger
WAKE_GAIN = 4.0               # makes quiet audio louder for the wake word detector only
WARMUP_FRAMES = 10            # ignore wake word for ~0.8 s after the mic opens
STATUS_EVERY_FRAMES = 125     # print a status line about every 10 seconds

# Conversation mode (after the wake word)
MIN_SPEECH_RMS = 0.0015       # lowest level ever counted as speech
SPEECH_FACTOR = 3.0           # speech must be this many times louder than the room
START_FRAMES = 2              # this many loud frames in a row = speech started
PREROLL_FRAMES = 4            # keep ~0.3 s before speech so the first word isn't cut
END_SILENCE_SEC = 0.7         # silence this long ends your sentence (lower = faster replies)
MIN_SPEECH_SEC = 0.3          # shorter sounds (clicks, coughs) are ignored
MAX_RECORD_SEC = 30.0         # hard limit for one sentence
IDLE_TIMEOUT_SEC = 300.0      # no speech for this long = go back to sleep
LISTEN_TICK = True            # quiet tick when Jarvis is ready to listen again
LISTEN_DELAY_SEC = 0.2        # short pause after speaking before the mic opens

# Background-chatter filter. After a reply you can talk freely for FOLLOWUP_WINDOW_SEC.
# After that, Jarvis only reacts to sentences that start like a command or a question.
REQUIRE_COMMAND_WORD = True
FOLLOWUP_WINDOW_SEC = 45.0
FREE_TALK_MIN_WORDS = 6
PERSONAL_STARTS = {"i", "i'm", "im", "i've", "ive", "i'd", "my", "me", "we", "she", "she's",
                   "he", "he's", "yes", "yeah", "help", "jarvis", "actually", "because",
                   "but", "so", "should", "need", "feeling", "feel"}
COMMAND_WORDS = {
    "open", "launch", "start", "play", "watch", "search", "find", "look", "check", "read",
    "show", "tell", "give", "list", "write", "save", "remember", "explain", "calculate",
    "add", "summarize", "summarise", "what", "what's", "whats", "who", "who's", "when",
    "where", "why", "how", "which", "can", "could", "would", "will", "is", "are", "do",
    "does", "did", "should", "task", "news", "weather", "set", "goodbye", "bye", "stop",
    "exit", "quit", "close", "pause", "resume", "skip", "next", "previous", "mute", "volume", "type", "now",
    "please", "remind", "navigate", "directions", "google", "screenshot", "lock", "shutdown",
    "shut", "restart", "reboot", "sleep", "hibernate", "minimize", "minimise", "maximize",
    "maximise", "switch", "new", "reopen", "refresh", "reload", "zoom", "scroll", "copy",
    "paste", "undo", "select", "snap", "battery", "full", "fullscreen", "press", "run",
    "activate", "begin", "take", "ask", "snip", "look", "forward", "rewind", "unpause",
    "continue", "captions", "subtitles", "go", "research", "put","focus", "kill", "list",
}

# Whisper sometimes "hears" these in pure noise; they are ignored in conversation mode
JUNK = {"you", "thank you", "thanks for watching", "thank you for watching",
        "bye", "okay", "ok", "uh", "um", "hmm"}

whisper = None
whisper_lock = threading.Lock()
voice = None
speech_on = True
noise_floor = 0.002           # running estimate of background loudness


# ---------- Small helpers ----------
def is_exit(text: str) -> bool:
    """True for short goodbye phrases like 'goodbye Jarvis'."""
    words = re.sub(r"[^a-z ]", " ", text.lower()).split()
    if not words or len(words) > 4:
        return False
    if "goodbye" in words:
        return True
    if "good" in words and "bye" in words:
        return True
    if words in (["bye", "jarvis"], ["stop", "listening"], ["exit"], ["quit"]):
        return True
    return False


def is_junk(text: str) -> bool:
    plain = re.sub(r"[^a-z ]", "", text.lower()).strip()
    return plain == "" or plain in JUNK


def looks_like_command(text: str) -> bool:
    words = re.sub(r"[^a-z' ]", " ", normalize(text).lower()).split()
    if not words:
        return False
    if words[0] in COMMAND_WORDS or words[0] in PERSONAL_STARTS:
        return True
    return len(words) >= FREE_TALK_MIN_WORDS and bool({"i", "my", "me", "we"} & set(words))


def frame_rms(frame) -> float:
    """Loudness of one int16 audio frame (0.0 = silence)."""
    x = frame.astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(x ** 2)))


def beep():
    """Clear tone: 'I woke up, speak now'."""
    rate = 24000
    t = np.linspace(0, 0.12, int(rate * 0.12), endpoint=False)
    tone = (0.2 * np.sin(2 * np.pi * 880 * t)).astype(np.float32)
    sd.play(tone, samplerate=rate)
    sd.wait()


def tick():
    """Very quiet short tone: 'ready for your next sentence'."""
    if not LISTEN_TICK:
        return
    rate = 24000
    t = np.linspace(0, 0.06, int(rate * 0.06), endpoint=False)
    tone = (0.12 * np.sin(2 * np.pi * 660 * t)).astype(np.float32)
    sd.play(tone, samplerate=rate)
    sd.wait()


# ---------- Speech to text ----------
def boost(audio):
    """Make quiet audio louder (peak normalize to about 0.7). Silence is left alone."""
    peak = float(np.abs(audio).max())
    if peak < 0.003:
        return audio
    return (audio * (0.7 / peak)).astype("float32")


def run_whisper(audio, use_hint, use_vad):
    with whisper_lock:
        segments, _info = whisper.transcribe(
            audio, language="en", beam_size=WHISPER_BEAM,
            vad_filter=use_vad,
            initial_prompt=HINT if use_hint else None,
            condition_on_previous_text=False,
            temperature=0.0,
            without_timestamps=True,
        )
        return " ".join(s.text.strip() for s in segments).strip()


def transcribe(audio, retry=True) -> str:
    """Transcribe with hint + VAD. If retry is on and nothing comes back, try again
    more permissively (used by push-to-talk; conversation mode turns it off)."""
    audio = boost(audio)
    text = run_whisper(audio, use_hint=True, use_vad=True)
    if text or not retry:
        return text
    print("(attempt 1 heard nothing, retrying without hint and VAD...)")
    return run_whisper(audio, use_hint=False, use_vad=False)


# ---------- Push-to-talk ----------
def record_push():
    """Push-to-talk recording: Enter to start, Enter to stop."""
    q = queue.Queue()

    def callback(indata, frames, time_info, status):
        q.put(indata.copy())

    input("Press Enter to start recording...")
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                        device=DEVICE, callback=callback):
        input("Recording... press Enter to stop.")

    chunks = []
    while not q.empty():
        chunks.append(q.get())
    if not chunks:
        return None
    return np.concatenate(chunks, axis=0).flatten()


def listen_and_confirm():
    """Push-to-talk: record, transcribe, let the user fix the text.

    Returns (text, seconds spent transcribing), or (None, None).
    """
    while True:
        audio = record_push()
        if audio is None or len(audio) < SAMPLE_RATE // 2:
            print("Recording too short. Try again.")
            return None, None
        print(f"(recorded {len(audio) / SAMPLE_RATE:.1f}s, "
              f"loudest level {np.abs(audio).max():.3f})")
        t0 = time.perf_counter()
        text = transcribe(audio)
        stt_s = time.perf_counter() - t0
        if not text:
            print("(nothing heard)")
            return None, None
        print(f"Heard: {text}")
        choice = input("Enter = send, r = record again, or type a corrected sentence: ").strip()
        if choice == "":
            return text, stt_s
        if choice.lower() == "r":
            continue
        return choice, stt_s


# ---------- Wake word ----------
def make_wake_model():
    """Create a FRESH wake word detector."""
    from openwakeword.model import Model
    return Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")


def amplify(frame):
    """Multiply an int16 frame by WAKE_GAIN (clipped), for the wake word detector."""
    louder = frame.astype(np.float32) * WAKE_GAIN
    return np.clip(louder, -32768, 32767).astype(np.int16)


def wait_for_wake() -> bool:
    """Block until 'Hey Jarvis' is heard. Returns False if the microphone failed."""
    global noise_floor
    sd.stop()

    t0 = time.perf_counter()
    model = make_wake_model()
    print(f"[wake model ready in {time.perf_counter() - t0:.1f}s]")

    noise_history = deque(maxlen=40)            # last ~3 seconds of loudness readings
    frames_seen = 0
    best = 0.0
    window_peak = 0.0

    try:
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                blocksize=FRAME, device=DEVICE)
        stream.start()
    except Exception as e:
        print(f"(could not open the microphone: {e})")
        return False

    try:
        print("[mic open - say 'Hey Jarvis']")
        while True:
            data, _overflowed = stream.read(FRAME)
            frame = data[:, 0]
            level = frame_rms(frame)
            noise_history.append(level)
            window_peak = max(window_peak, level)
            frames_seen += 1
            scores = model.predict(amplify(frame))
            score = max(scores.values()) if scores else 0.0
            best = max(best, score)
            if frames_seen % STATUS_EVERY_FRAMES == 0:
                print(f"[sleeping... loudest level {window_peak:.4f}, best score {best:.2f}]")
                best = 0.0
                window_peak = 0.0
            if frames_seen > WARMUP_FRAMES and score >= WAKE_THRESHOLD:
                break

        noise_floor = max(0.0003, float(np.percentile(noise_history, 20)))
        print(f"[wake word, score {score:.2f} | background noise {noise_floor:.4f}]")
        return True
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass


# ---------- Conversation mode: record one sentence ----------
def record_utterance(wait_limit):
    """Open the mic, wait for you to start talking, record until you go quiet.

    Returns (status, audio): status is "ok", "idle" (nothing said within wait_limit
    seconds), "short" (just a noise), or "error" (mic problem).
    """
    global noise_floor
    try:
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                blocksize=FRAME, device=DEVICE)
        stream.start()
    except Exception as e:
        print(f"(could not open the microphone: {e})")
        return "error", None

    try:
        pre = deque(maxlen=PREROLL_FRAMES)      # the last few frames before speech
        chunks = []
        started = False
        loud_run = 0
        silent = 0
        speech_frames = 0
        total = 0
        while True:
            data, _overflowed = stream.read(FRAME)
            frame = data[:, 0].copy()
            level = frame_rms(frame)
            threshold = max(MIN_SPEECH_RMS, noise_floor * SPEECH_FACTOR)
            total += 1

            if not started:
                pre.append(frame)
                if level > threshold:
                    loud_run += 1
                    if loud_run >= START_FRAMES:
                        started = True
                        chunks = list(pre)
                        speech_frames = loud_run
                        silent = 0
                else:
                    loud_run = 0
                    # slowly follow the room's background noise level
                    noise_floor = max(0.0003, 0.97 * noise_floor + 0.03 * level)
                if not started and total * FRAME_SEC >= wait_limit:
                    return "idle", None
                continue

            chunks.append(frame)
            if level > threshold:
                silent = 0
                speech_frames += 1
            else:
                silent += 1
            if silent * FRAME_SEC >= END_SILENCE_SEC:
                break
            if len(chunks) * FRAME_SEC >= MAX_RECORD_SEC:
                break

        if speech_frames * FRAME_SEC < MIN_SPEECH_SEC:
            return "short", None
        audio = np.concatenate(chunks).astype(np.float32) / 32768.0
        return "ok", audio
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass


# ---------- Speaking ----------
def speech_text(text: str) -> str:
    """Turn one piece of an answer into text that sounds natural when read aloud."""
    kept = []
    for line in text.splitlines():
        line = re.sub(r"https?://\S+|www\.\S+", "", line)
        if re.fullmatch(r"\s*(sources?|references?)\s*:?\s*", line.lower()):
            continue
        line = re.sub(r"[*_`#>]+", "", line)
        line = re.sub(r"^\s*[-•]\s+", "", line)
        line = line.strip()
        if line:
            kept.append(line)
    return " ".join(kept).strip()


def synth(sentence: str):
    """Turn one sentence into (int16 audio, sample rate)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_out:
        voice.synthesize_wav(sentence, wav_out)
    buf.seek(0)
    with wave.open(buf, "rb") as wav_in:
        rate = wav_in.getframerate()
        frames = wav_in.readframes(wav_in.getnframes())
    return np.frombuffer(frames, dtype=np.int16), rate


def speak_stream(pieces, show=True):
    """Print and speak an answer while it is still being written.

    `pieces` yields sentence-sized strings. A background thread pulls them from the
    model and turns them into audio; this thread plays the audio in order. The
    finish signal is an Event that is checked together with an empty queue, so the
    player can never wait forever (the old end-marker could get lost on long answers).

    Returns (full_text, seconds until the first sound).
    """
    cancel = threading.Event()
    done = threading.Event()
    audio_q = queue.Queue(maxsize=3)
    full = []
    state = {"in_code": False, "chars": 0}
    t0 = time.perf_counter()

    def put(item):
        while not cancel.is_set():
            try:
                audio_q.put(item, timeout=0.2)
                return
            except queue.Full:
                pass

    def producer():
        first = True
        try:
            for piece in pieces:
                if cancel.is_set():
                    break
                full.append(piece)
                if show:
                    print(("Jarvis: " if first else "        ") + piece, flush=True)
                first = False
                if not speech_on:
                    continue
                fences = piece.count("```")
                skip = state["in_code"] or fences > 0     # code is shown, not read aloud
                if fences % 2:
                    state["in_code"] = not state["in_code"]
                if skip:
                    continue
                spoken = speech_text(piece)
                if not spoken or state["chars"] >= MAX_SPOKEN_CHARS:
                    continue
                state["chars"] += len(spoken)
                put(synth(spoken))
        except Exception as e:
            print(f"(answer failed: {e})")
            try:
                put(synth("Sorry, something went wrong."))
            except Exception:
                pass
        finally:
            close = getattr(pieces, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass
            done.set()

    thread = threading.Thread(target=producer, daemon=True)
    thread.start()
    first_sound = None
    try:
        while True:
            try:
                audio, rate = audio_q.get(timeout=0.1)
            except queue.Empty:
                if done.is_set() and audio_q.empty():
                    break
                continue
            if first_sound is None:
                first_sound = time.perf_counter() - t0
            sd.play(audio, samplerate=rate)
            sd.wait()
    finally:
        cancel.set()
        sd.stop()
    thread.join(timeout=1)
    return " ".join(full), (first_sound or 0.0)


def speak(text: str) -> float:
    """Speak a fixed string (used for short messages like 'Goodbye.')."""
    if not speech_on or not text:
        return 0.0
    return speak_stream(iter([text]), show=False)[1]


# ---------- Handling one message ----------
def print_timing(stt_s, first_sound_s):
    t = last_timing
    parts = []
    if stt_s is not None:
        parts.append(f"speech-to-text {stt_s:.1f}s")
    parts.append(f"memory recall {t.get('recall_s', 0):.1f}s")
    parts.append(f"LLM {t.get('llm_s', 0):.1f}s "
                 f"({t.get('llm_calls', 0)} calls, model load {t.get('load_s', 0):.1f}s, "
                 f"{t.get('tok_s', 0):.0f} tok/s)")
    parts.append(f"tools {t.get('tools_s', 0):.1f}s")
    if first_sound_s:
        parts.append(f"first sound after {first_sound_s:.1f}s")
    print("[timing] " + " | ".join(parts))


def handle(text: str, stt_s=None) -> bool:
    """Process one message. Returns False if the user asked to quit this mode."""
    if is_exit(text):
        speak("Goodbye.")
        return False

    m = re.match(r"^\s*task\b[\s,:.\-]*(.+)$", text, flags=re.IGNORECASE | re.DOTALL)
    if m:
        if run_task is None:
            print("Jarvis: multi-step tasks are not available.")
            speak("Multi-step tasks are not available.")
            return True
        result = run_task(m.group(1).strip(), confirm=True)
        print("Jarvis:", result)
        speak("Task finished." if result.startswith("Task finished") else result)
        return True

    _full, first_sound = speak_stream(chat_stream(text))
    print_timing(stt_s, first_sound)
    return True


# ---------- Modes ----------
def conversation():
    """Keep listening and answering until 'goodbye Jarvis' or a long silence."""
    print("[conversation on: just talk. Say 'goodbye Jarvis' to stop.]")
    last_active = time.perf_counter()           # you just woke me, so the next sentence counts

    while True:
        print("[listening...]")
        status, audio = record_utterance(IDLE_TIMEOUT_SEC)
        if status == "idle":
            print("(no speech for a while - going back to sleep)")
            return
        if status == "error":
            return
        if status == "short":
            continue

        t0 = time.perf_counter()
        text = transcribe(audio, retry=False)
        stt_s = time.perf_counter() - t0
        if is_junk(text):
            continue
        print(f"Heard: {text}")

        if is_exit(text):
            speak("Goodbye.")
            return

        recent = (time.perf_counter() - last_active) <= FOLLOWUP_WINDOW_SEC
        if REQUIRE_COMMAND_WORD and not recent and not looks_like_command(text):
            print("(ignored: sounds like background talk, not a command)")
            continue

        try:
            handle(text, stt_s)
        except Exception as e:
            print(f"(error while answering: {e})")

        last_active = time.perf_counter()
        time.sleep(LISTEN_DELAY_SEC)
        tick()


def run_wake_mode():
    print("\nSay 'Hey Jarvis' once, wait for the beep, then just talk.")
    print("Say 'goodbye Jarvis' to put it back to sleep. Ctrl+C returns to the menu.")
    try:
        while True:
            print("\nSleeping. Say 'Hey Jarvis' to wake me...")
            if not wait_for_wake():
                print("Microphone problem - returning to the menu.")
                return
            beep()
            conversation()
    except KeyboardInterrupt:
        print("\nBack to the menu.")


def run_push_mode():
    global speech_on
    try:
        while True:
            state = "on" if speech_on else "off"
            cmd = input(f"\nEnter = talk, m = mute/unmute (speech is {state}), "
                        f"b = back to menu: ").strip().lower()
            if cmd == "b":
                return
            if cmd == "m":
                speech_on = not speech_on
                print("Speech is now", "on." if speech_on else "off.")
                continue
            text, stt_s = listen_and_confirm()
            if text is None:
                continue
            if not handle(text, stt_s):
                return
    except KeyboardInterrupt:
        print("\nBack to the menu.")


def run_text_mode():
    global speech_on
    print("\nType your message. '/mute' toggles speech, 'exit' returns to the menu.")
    try:
        while True:
            text = input("\nYou: ").strip()
            if not text:
                continue
            if text.lower() == "/mute":
                speech_on = not speech_on
                print("Speech is now", "on." if speech_on else "off.")
                continue
            if not handle(text, None):
                return
    except KeyboardInterrupt:
        print("\nBack to the menu.")


# ---------- Start ----------
def main():
    global whisper, voice
    start = time.perf_counter()

    print("Warming up the chat and memory models in the background...")
    warm = threading.Thread(target=warm_up, daemon=True)
    warm.start()

    print("Loading Whisper (CPU)...")
    whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8",
                           cpu_threads=WHISPER_THREADS)
    print("Loading Piper voice (CPU)...")
    voice = PiperVoice.load(str(VOICE_PATH))
    warm.join()
    print(f"Ready in {time.perf_counter() - start:.1f}s.")

    try:
        while True:
            print("\n=== Jarvis ===")
            print("1 = hands-free ('Hey Jarvis' once, then just talk)")
            print("2 = push-to-talk (Enter to record)")
            print("3 = typing")
            print("q = quit")
            choice = input("Choose: ").strip().lower()
            if choice == "1":
                run_wake_mode()
            elif choice == "2":
                run_push_mode()
            elif choice == "3":
                run_text_mode()
            elif choice == "q":
                break
    except KeyboardInterrupt:
        pass
    print("Bye.")


if __name__ == "__main__":
    main()