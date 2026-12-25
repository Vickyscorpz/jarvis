# Jarvis: Local Agentic AI Voice Assistant

Jarvis is a voice assistant for Windows. Speech recognition, the language model, memory and the voice all run on your own laptop, so it needs no paid AI API.

## How it works
1. **Wake:** openWakeWord listens for "Hey Jarvis".
2. **Listen:** faster-whisper (`small.en`, CPU) turns speech into text.
3. **Route:** common commands run instantly through built-in rules.
4. **Think:** other requests go to `qwen3:4b-instruct` in Ollama, which can call tools.
5. **Act:** the tool opens, searches, reads or controls something.
6. **Speak:** Piper reads the reply aloud.

Memories are stored in SQLite and searched by meaning using `nomic-embed-text`.

## What it can do
| Area | Example |
|---|---|
| Apps and websites | "open YouTube", "close Spotify" |
| Music and video | "play a song on Spotify" |
| Search | "search laptops on Amazon" |
| Files | find files, read documents, write notes |
| Gmail (optional) | "read my latest mail" |
| Daily use | weather, battery, "set a timer for 5 minutes" |
| Windows control | tabs, windows, screenshot, lock |
| Routines | "start study mode" |
| Memory | "remember that my exam is on Monday" |

## Laptop requirements
| Part | Minimum (estimate) | Recommended | Tested on |
|---|---|---|---|
| OS | Windows 10 64-bit | Windows 11 | Windows |
| CPU | 4 cores | 8 cores | Ryzen 7 7840HS |
| RAM | 8 GB (slow) | 16 GB | 16 GB |
| GPU | Not required (much slower) | NVIDIA, 6 GB VRAM | RTX 3050 6 GB |
| Free disk | 10 GB | 15 GB | |
| Audio | Microphone and speakers | Headset | |

Internet is needed for setup, web search, weather, Gmail and websites.

## Installation

### 1. Install the software
- [Python 3.12](https://www.python.org/downloads/) (tick "Add to PATH")
- [Git](https://git-scm.com/download/win)
- [Ollama](https://ollama.com/download)
- Google Chrome (for tab control)

### 2. Get the code
```powershell
git clone https://github.com/Vickyscorpz/jarvis.git
cd jarvis
python -m venv jarvis-env
.\jarvis-env\Scripts\Activate.ps1
```
If activation is blocked, run `Set-ExecutionPolicy -Scope Process RemoteSigned` and try again.

### 3. Install the packages
```powershell
pip install ollama faster-whisper piper-tts openwakeword ddgs sounddevice numpy pyperclip pypdf python-docx google-api-python-client google-auth-oauthlib
```

### 4. Download the models
```powershell
ollama pull qwen3:4b-instruct
ollama pull nomic-embed-text
python -c "import openwakeword.utils as u; u.download_models()"
```
Whisper downloads itself on the first run.

### 5. Add the voice
Create a `voices` folder inside the project. From [piper-voices](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium), put these two files in it:
- `en_US-lessac-medium.onnx`
- `en_US-lessac-medium.onnx.json`

### 6. Gmail (optional)
1. Create a project in Google Cloud Console and enable the Gmail API.
2. Create an OAuth client of type **Desktop app**.
3. Save the downloaded file as `credentials.json` in the project folder.
4. Sign in when the browser opens on first use. Access is read-only.

## Running
```powershell
python jarvis_agent.py
```
| Choice | Mode |
|---|---|
| 1 | Hands-free: say "Hey Jarvis", wait for the beep, talk |
| 2 | Push-to-talk |
| 3 | Typing |
| q | Quit |

Say "goodbye Jarvis" to put it back to sleep. For multi-step tasks, run `python jarvis_tasks.py`.

## Settings
| Setting | File | Purpose |
|---|---|---|
| `USER_NAME`, `HOME_CITY` | jarvis.py | Your name and weather city |
| `MODEL` | jarvis.py | Ollama model |
| `ROUTINES` | jarvis.py | What each mode opens |
| `WHISPER_MODEL` | jarvis_agent.py | Speech accuracy and speed |
| `WAKE_THRESHOLD` | jarvis_agent.py | Wake word sensitivity |
| `DEVICE` | jarvis_agent.py | Microphone |

## Project files
| File | Role |
|---|---|
| `jarvis.py` | Tools, rules and model replies |
| `jarvis_agent.py` | Voice, wake word and modes |
| `jarvis_memory.py` | Long-term memory |
| `jarvis_tasks.py` | Multi-step planner |

## Safety and privacy
- The file writing tool only saves `.txt` and `.md` files in `workspace`.
- Sensitive files such as keys and Gmail tokens are blocked from reading.
- Shutdown, restart and closing apps ask for confirmation.
- Voice commands can type and press keys in the active window, so check what is in focus.
- Chrome opens with a separate profile and a local debugging port. Other programs on your PC could control that browser, so avoid banking in it.
- Never commit `credentials.json`, `gmail_token.json`, `jarvis.db` or `chrome_profile`.

## Troubleshooting
| Problem | Try |
|---|---|
| Model not responding | Check Ollama is running: `ollama list` |
| Voice file error | Check both files are in `voices` |
| Wake word missed | Lower `WAKE_THRESHOLD` |
| Words misheard | Use a headset |
| Slow replies | Close heavy apps and check `ollama ps` |

## License
MIT