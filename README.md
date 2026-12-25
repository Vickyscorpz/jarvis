# Jarvis

A local agentic AI voice assistant for Windows.

## Features
- Wake word "hey jarvis"
- Speech recognition with faster-whisper and voice output with Piper
- Local LLM (qwen3:4b-instruct) through Ollama
- Tool calling for apps, files and web search
- Long-term memory with SQLite and nomic-embed-text

## Setup
    ollama pull qwen3:4b-instruct
    ollama pull nomic-embed-text
    pip install ollama faster-whisper piper-tts openwakeword ddgs sounddevice numpy

Download the Piper voice en_US-lessac-medium into the project folder.

## Run
    python jarvis_agent.py
