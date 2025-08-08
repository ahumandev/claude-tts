#!/usr/bin/env python3

"""
Claude TTS Script - Speaks the last Claude response using Kokoro TTS
Converts bash script to Python and skips technical markdown code blocks

INSTALLATION REQUIREMENTS (for WSL2 with 12GB+ VRAM):
==================================================

1. SYSTEM DEPENDENCIES:
   sudo apt update && sudo apt install -y pulseaudio-utils espeak-ng libsndfile1

2. WSL AUDIO CONFIGURATION:
   echo 'export PULSE_SERVER=unix:/mnt/wslg/PulseServer' >> ~/.bashrc
   source ~/.bashrc

3. GPU-ACCELERATED PYTORCH (for 12GB VRAM):
   pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121

4. KOKORO TTS AND DEPENDENCIES:
   pip install kokoro soundfile

5. SCRIPT SETUP:
   # Copy this script to ~/.claude/scripts/claude-tts.py
   chmod +x ~/.claude/scripts/claude-tts.py

6. CLAUDE CODE HOOK INTEGRATION:
   Add to your Claude settings hooks configuration to call this script on events like:
   - Notification: ~/.claude/scripts/claude-tts.py
   - Stop: ~/.claude/scripts/claude-tts.py
   - etc.

For example
```
"hooks": {
    "Notification": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "/home/me/.claude/scripts/claude-tts.py"
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "/home/me/.claude/scripts/claude-tts.py"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "/home/me/.claude/scripts/claude-tts.py"
          }
        ]
      }
    ]
  }
```

HARDWARE REQUIREMENTS:
- WSL2 with WSLg (Windows 11 recommended)
- NVIDIA GPU with 12GB+ VRAM
- CUDA drivers installed in Windows

TROUBLESHOOTING:
- If no audio: Check Windows audio isn't muted, WSLg is running
- If CUDA issues: Verify NVIDIA drivers and select correct PyTorch CUDA version
- If 'externally-managed-environment': Always activate the virtual environment first

WSL AUDIO PROBLEM SOLUTION:
==========================
If you get no audio output despite successful script execution:

1. CHECK WSL AUDIO ENVIRONMENT:
   echo $PULSE_SERVER  # Should show: unix:/mnt/wslg/PulseServer

2. FIX WSL AUDIO (if not working):
   export PULSE_SERVER=unix:/mnt/wslg/PulseServer
   pactl set-sink-volume @DEFAULT_SINK@ 100%
   pactl set-sink-mute @DEFAULT_SINK@ false

3. TEST AUDIO DIRECTLY:
   # Generate test audio file with Kokoro
   python3 -c "
   from kokoro import KPipeline; import soundfile as sf
   pipeline = KPipeline(lang_code='a')
   audio = list(pipeline('Test audio', voice='af_bella'))[0].output.audio.numpy()
   sf.write('test.wav', audio, 24000)
   "
   
   # Try playing with paplay
   export PULSE_SERVER=unix:/mnt/wslg/PulseServer
   paplay test.wav
   
   # If paplay works but script doesn't, the problem is in script audio routing

4. PERMANENT FIX:
   echo 'export PULSE_SERVER=unix:/mnt/wslg/PulseServer' >> ~/.bashrc
   source ~/.bashrc

5. VERIFY WINDOWS AUDIO:
   # If WSL audio still fails, test by opening the .wav file in Windows
   explorer.exe test.wav

COMMON ISSUES:
- RDP sink shows as SUSPENDED: This is normal, it activates when audio plays
- No sound but paplay exit code 0: Check Windows system volume/mute
- WSLg not available: Requires Windows 11 or Windows 10 with WSLg update
"""

import sys
import os
import tempfile
import json
import glob
import re
import fcntl
import subprocess
from pathlib import Path

def setup_logging():
    """Redirect stderr to log file"""
    log_file = Path.home() / ".claude" / "scripts" / "claude-tts.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    return open(log_file, "a")

def acquire_lock():
    """Prevent multiple instances from running simultaneously"""
    lock_file = Path.home() / ".claude" / "scripts" / "claude-tts.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        lock_fd = open(lock_file, "w")
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock_fd
    except (IOError, OSError):
        # Another instance is running
        sys.exit(0)

def skip_markdown_code_blocks(text):
    """
    Skip technical markdown code blocks and only return content after the last code block.
    If no substantial content exists after the last code block, return content before code blocks.
    Only matches proper multi-line code blocks (```), not inline code (`).
    """
    if not text:
        return text
    
    # Only match multi-line code blocks: ```language\n...content...\n```
    # Don't match inline code to avoid issues with filenames like `claude-tts.py`
    code_block_pattern = r'```[\w]*\s*\n.*?\n```'
    
    # Split text by code blocks
    parts = re.split(code_block_pattern, text, flags=re.DOTALL)
    
    if len(parts) <= 1:
        # No code blocks found, return original text
        return text
    
    # Check content after the last code block first
    last_part = parts[-1].strip()
    
    # If ANY content exists after last code block, use it (even if short)
    if last_part:
        return last_part
    
    # Only if there's absolutely nothing after code blocks,
    # look for content before code blocks
    for part in reversed(parts[:-1]):
        part = part.strip()
        if part and len(part) >= 10:
            return part
    
    # Fallback: return original text
    return text

def get_text_to_speak():
    """Get text from command line argument or find Claude's last response"""
    if len(sys.argv) > 1 and sys.argv[1] != "--background":
        return " ".join(sys.argv[1:])
    
    text_to_speak = ""
    
    # First check if data is passed via stdin (new Claude Code hook format)
    if not sys.stdin.isatty():
        try:
            stdin_data = sys.stdin.read()
            hook_data = json.loads(stdin_data)
            transcript_path = hook_data.get("transcript_path")
            
                
            # Set environment variables from hook data
            os.environ["transcript_path"] = transcript_path or ""
            if "hook_event_name" in hook_data:
                os.environ["hook_event_name"] = hook_data["hook_event_name"]
                
        except Exception:
            pass
    
    # Try to find Claude's last response from transcript files
    transcript_path = os.environ.get("transcript_path")
    if transcript_path and Path(transcript_path).exists():
        try:
            with open(transcript_path, "r") as f:
                content = f.read()
                matches = re.findall(r'"text":"((?:[^"\\]|\\.)*)"', content)
                if matches:
                    text_to_speak = matches[-1]
        except Exception:
            pass
    
    # If still empty, look for recent JSONL conversation files
    if not text_to_speak:
        try:
            # Try multiple possible locations for Claude data
            possible_dirs = [
                Path.home() / ".claude",
                Path.home() / ".local" / "share" / "claude",
                Path.home() / ".config" / "claude",
                Path(os.environ.get("CLAUDE_PROJECT_DIR", "")) if os.environ.get("CLAUDE_PROJECT_DIR") else None,
                Path.cwd() / ".claude"
            ]
            
            jsonl_files = []
            for claude_dir in possible_dirs:
                if claude_dir and claude_dir.exists():
                    # Look for JSONL files in directory and subdirectories
                    found_files = list(claude_dir.glob("**/*.jsonl"))
                    jsonl_files.extend(found_files)
            
            if jsonl_files:
                # Sort by modification time, newest first
                recent_jsonl = max(jsonl_files, key=lambda p: p.stat().st_mtime)
                
                with open(recent_jsonl, "r") as f:
                    lines = f.readlines()
                    
                # Read from end to find last assistant response
                for line in reversed(lines):
                    try:
                        data = json.loads(line.strip())
                        if data.get("role") == "assistant" and "text" in data:
                            text_to_speak = data["text"]
                            break
                    except json.JSONDecodeError:
                        continue
        except Exception:
            pass
    
    return text_to_speak

def process_text(text_to_speak):
    """Process and clean the text, handling markdown code blocks"""
    if not text_to_speak:
        return ""
    
    # First, skip markdown code blocks
    text_after_code_skip = skip_markdown_code_blocks(text_to_speak)
    
    # Split into paragraphs FIRST, before cleaning up newlines
    # Handle both actual newlines and escaped newlines
    text_for_splitting = text_after_code_skip.replace('\\n\\n', '\n\n').replace('\\n', '\n')
    paragraphs = re.split(r'\n\s*\n', text_for_splitting.strip())
    paragraphs = [p.strip() for p in paragraphs if p.strip()]
    
    # Select the last paragraph
    if len(paragraphs) > 1:
        # Multiple paragraphs - take only the last one
        selected_text = paragraphs[-1]
    elif len(paragraphs) == 1:
        # Single paragraph - take it
        selected_text = paragraphs[0]
    else:
        # No paragraphs - fallback to original text
        selected_text = text_after_code_skip
    
    
    # NOW clean up the selected text
    last_sentence = (selected_text
                    .replace('\\n\\n', ' ')  # Handle double escaped newlines
                    .replace('\\n', ' ')     # Handle single escaped newlines
                    .replace('\n', ' ')      # Handle actual newlines
                    .replace('\r', ' ')
                    .replace('\t', ' ')
                    .replace('\\', '')       # Remove remaining backslashes
                    .replace('**', '')       # Remove bold markdown
                    .replace('*', '')        # Remove italic markdown
                    .replace('__', '')       # Remove bold markdown
                    .replace('_', '')        # Remove italic markdown
                    .replace('`', '')        # Remove inline code
                    .replace('~~', '')       # Remove strikethrough
                    .replace('###', '')      # Remove headers
                    .replace('##', '')       # Remove headers
                    .replace('#', ''))       # Remove headers
    
    
    # Remove markdown links [text](url) and [text]
    last_sentence = re.sub(r'\[[^\]]*\]\([^)]*\)', '', last_sentence)
    last_sentence = re.sub(r'\[[^\]]*\]', '', last_sentence)
    
    # Remove URLs
    last_sentence = re.sub(r'\(http[^)]*\) *', '', last_sentence)
    
    # Remove headers
    last_sentence = re.sub(r'#+\s*', '', last_sentence)
    
    # Clean up whitespace
    last_sentence = re.sub(r' +', ' ', last_sentence)
    last_sentence = last_sentence.strip()
    
    # Filter out symbolic icons and emoji
    last_sentence = filter_symbolic_icons(last_sentence)
    
    return last_sentence

def filter_symbolic_icons(text):
    """Filter out symbolic icons and emoji by removing non-ASCII characters"""
    if not text:
        return text
    
    # Keep only ASCII characters (0-127) which covers basic Latin letters, numbers, and punctuation
    # This will remove all emoji, symbolic icons, and special Unicode characters
    filtered_text = ''.join(char for char in text if ord(char) < 128)
    
    # Clean up extra whitespace that might result from removing characters
    filtered_text = re.sub(r'\s+', ' ', filtered_text).strip()
    
    return filtered_text

def should_skip_duplicate(text):
    """Check if this text was already spoken"""
    last_text_file = Path(".claude/scripts/last-spoken.txt")
    last_text_file.parent.mkdir(parents=True, exist_ok=True)
    
    if last_text_file.exists():
        try:
            with open(last_text_file, "r") as f:
                last_spoken = f.read().strip()
                if text == last_spoken:
                    return True
        except Exception:
            pass
    
    # Store current text for next comparison
    try:
        with open(last_text_file, "w") as f:
            f.write(text)
    except Exception:
        pass
    
    return False

def speak_with_kokoro(text):
    """
    Speak using Kokoro TTS via pipx installation
    
    DEPENDENCIES REQUIRED:
    - Kokoro TTS installed via pipx: pipx install kokoro
    - Additional packages: pipx inject kokoro torch torchvision torchaudio soundfile
    - WSLg PulseAudio server running (automatic in WSL2 with GUI support)
    - PULSE_SERVER environment variable set to unix:/mnt/wslg/PulseServer
    """
    # Set PulseAudio server for WSLg compatibility (critical for WSL2 audio)
    os.environ["PULSE_SERVER"] = "unix:/mnt/wslg/PulseServer"
    
    # Find pipx kokoro environment
    pipx_kokoro_python = Path.home() / ".local" / "share" / "pipx" / "venvs" / "kokoro" / "bin" / "python"
    if not pipx_kokoro_python.exists():
        # Kokoro not installed via pipx
        return
    
    if not text or text.strip() == "":
        text = "Task completed"
    
    # Import from pipx environment and run directly
    import sys
    import glob
    # Find the actual Python version directory dynamically
    kokoro_lib_path = Path.home() / ".local" / "share" / "pipx" / "venvs" / "kokoro" / "lib"
    python_dirs = glob.glob(str(kokoro_lib_path / "python*"))
    if python_dirs:
        site_packages_path = Path(python_dirs[0]) / "site-packages"
        sys.path.insert(0, str(site_packages_path))
    
    try:
        from kokoro import KPipeline
        import numpy as np
        import queue
        import threading
        
        pipeline = KPipeline(lang_code='a')
        sr = 24000
        
        cmd = [
            'paplay',
            '--latency-msec=2000',
            '--rate={}'.format(sr),
            '--channels=1', 
            '--format=s16le',
            '--raw'
        ]
        
        audio_queue = queue.Queue(maxsize=20)
        
        def generate_audio():
            try:
                result_gen = pipeline(text, voice='af_bella')
                for result in result_gen:
                    audio_chunk = result.output.audio.numpy()
                    audio_int16 = (audio_chunk * 32767).astype(np.int16)
                    audio_queue.put(audio_int16)
                audio_queue.put(None)
            except Exception:
                audio_queue.put(None)
        
        def play_audio(paplay_proc):
            try:
                while True:
                    chunk = audio_queue.get()
                    if chunk is None:
                        break
                    paplay_proc.stdin.write(chunk.tobytes())
                    paplay_proc.stdin.flush()
                    audio_queue.task_done()
            except (BrokenPipeError, OSError):
                pass
        
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, bufsize=sr*8, env=os.environ) as paplay_proc:
            try:
                generator_thread = threading.Thread(target=generate_audio)
                player_thread = threading.Thread(target=play_audio, args=(paplay_proc,))
                
                generator_thread.start()
                player_thread.start()
                
                generator_thread.join()
                player_thread.join()
                
                paplay_proc.stdin.close()
                paplay_proc.wait()
                
            except (BrokenPipeError, subprocess.TimeoutExpired):
                paplay_proc.kill()
                
    except ImportError:
        # Kokoro not available in pipx environment
        return

def main():
    """
    Main function - Entry point for Claude TTS script
    
    INSTALLATION VERIFICATION:
    Before running, ensure all dependencies are installed by checking:
    1. Kokoro installed via pipx: pipx install kokoro
    2. PULSE_SERVER environment variable is set  
    3. WSLg is running (automatic in WSL2)
    4. Test with: ~/.claude/scripts/claude-tts.py "Hello world"
    
    The script will silently exit if dependencies are missing.
    Check ~/.claude/scripts/claude-tts.log for error details.
    """
    
    # Check if we're being called as background process
    if len(sys.argv) > 1 and sys.argv[1] == "--background":
        # Already in background, continue normally
        pass
    else:
        # First call - get the text, process it completely, then pass to background
        raw_text = get_text_to_speak()
        processed_text = process_text(raw_text) if raw_text else "Task completed"
        
        # Spawn background process with the PROCESSED text
        try:
            script_path = Path(__file__)
            # Pass processed text as environment variable
            env = os.environ.copy()
            env["TTS_BACKGROUND_TEXT"] = processed_text
            
            subprocess.Popen([sys.executable, str(script_path), "--background"], 
                           stdout=subprocess.DEVNULL, 
                           stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL,
                           env=env,
                           start_new_session=True)
            # Exit immediately so Claude Code continues
            os._exit(0)
        except Exception:
            # Fallback - continue in foreground
            pass
    
    # Child process continues here
    # Setup logging
    log_file = setup_logging()
    lock_fd = None
    
    try:
        # Acquire lock to prevent multiple instances
        lock_fd = acquire_lock()
        
        # Get text to speak - background process receives already processed text
        if os.environ.get("TTS_BACKGROUND_TEXT"):
            last_sentence = os.environ.get("TTS_BACKGROUND_TEXT")
        else:
            # Fallback - shouldn't happen with background flag but handle it
            text_to_speak = get_text_to_speak()
            last_sentence = process_text(text_to_speak)
        
        
        # Check if we should skip duplicate BEFORE fallback
        original_text = last_sentence
        
        # Fallback messages if text is empty after cleaning
        if not last_sentence or last_sentence == " ":
            hook_event_name = os.environ.get("hook_event_name", "")
            if hook_event_name == "Notification":
                last_sentence = "I need your attention"
            elif hook_event_name == "Stop":
                last_sentence = "I am done"
            elif hook_event_name == "PreToolUse":
                # If we have nothing to day, just exit
                return
        
        # Check if this text was already spoken (like bash script)
        last_text_file = Path(".claude/last-spoken.txt")
        if last_text_file.exists():
            try:
                with open(last_text_file, "r") as f:
                    last_spoken = f.read().strip()
                    if last_sentence == last_spoken:
                        # Same text as last time, skip speaking
                        return
            except Exception:
                pass
        
        # Store current text for next comparison (like bash script)
        try:
            with open(last_text_file, "w") as f:
                f.write(last_sentence)
        except Exception:
            pass
        
        # Speak the text
        speak_with_kokoro(last_sentence)
        
    except Exception as e:
        # Log any errors
        print(f"Error: {e}", file=log_file)
    finally:
        # Close lock file to clean up
        if lock_fd:
            lock_fd.close()
        log_file.close()

if __name__ == "__main__":
    main()