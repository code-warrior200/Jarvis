import ctypes
import os
import re
import json
import time
import random
import logging
import threading
import queue
import sys
import webbrowser
import subprocess
import shutil
import platform
from pathlib import Path
from datetime import datetime, timedelta
from urllib.parse import quote_plus

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import pyttsx3  # type: ignore
    PYTTSX3_IMPORT_ERROR = None
except ImportError as exc:
    pyttsx3 = None
    PYTTSX3_IMPORT_ERROR = str(exc)

try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import requests
except ImportError:
    requests = None

try:
    from llama_cpp import Llama # pyright: ignore[reportMissingImports]
except ImportError:
    Llama = None

try:
    from transformers import AutoTokenizer, AutoModelForCausalLM
except ImportError:
    AutoTokenizer = None
    AutoModelForCausalLM = None

try:
    import pygetwindow as gw # type: ignore
except ImportError:
    gw = None

try:
    import pyautogui # pyright: ignore[reportMissingModuleSource]
except ImportError:
    pyautogui = None

try:
    import psutil # pyright: ignore[reportMissingModuleSource]
except ImportError:
    psutil = None

DATA_FILE = Path(__file__).resolve().parents[2] / 'jarvis_data.json'
PROJECT_ROOT = DATA_FILE.parent


def initialize_com():
    """Initialize COM on Windows for pyttsx3/SAPI5 and audio subsystem access.

    Called before creating speech-recognition or text-to-speech objects in
    background threads (e.g. GUI startup), where COM must be initialized
    per-thread before COM-based APIs such as SAPI5 will work.
    """
    if sys.platform == 'win32':
        try:
            # Only initialize COM if it's not already initialized in this thread
            import threading
            thread_id = threading.get_ident()
            # Try to check if COM is already initialized by catching the specific error
            ctypes.windll.ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
        except OSError:
            # COM already initialized in this thread, or another error;
            # neither is fatal - SAPI5/pyaudio may still work if COM is up.
            pass

from jarvis.utils import * # TODO: fix import
from jarvis.core.permissions import PermissionTier, get_permission_tier

# --- LLM Function Calling Schema ---
# This JSON schema defines all functions the LLM can call.
# Each entry maps to a Jarvis method; the LLM outputs JSON matching this structure.
TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "intents": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "enum": [
                            "weather_command",
                            "calendar_command",
                            "reminder_command",
                            "open_app",
                            "volume_command",
                            "brightness_command",
                            "lock_screen_command",
                            "sleep_command",
                            "system_info_command",
                            "tell_joke",
                            "say_time",
                            "say_date",
                            "small_talk",
                            "show_help",
                            "search_web",
                            "face_command",
                            "minimize_app",
                            "maximize_app",
                            "close_app",
                            "focus_app",
                            "list_open_windows",
                            "remember_fact",
                            "list_memories",
                            "forget_fact",
                            "clear_memories",
                            "update_profile",
                        ],
                    },
                    "parameters": {
                        "type": "object",
                        "properties": {
                            # weather_command
                            "city": {"type": "string"},
                            "date": {"type": "string"},
                            # calendar_command
                            "event_title": {"type": "string"},
                            "event_date": {"type": "string"},
                            "event_time": {"type": "string"},
                            # reminder_command
                            "reminder_text": {"type": "string"},
                            "reminder_time": {"type": "string"},
                            # open_app
                            "app_name": {"type": "string"},
                            # volume_command
                            "action": {
                                "type": "string",
                                "enum": ["up", "down", "set", "mute"],
                            },
                            "level": {"type": "integer", "minimum": 0, "maximum": 100},
                            # brightness_command
                            "action": {
                                "type": "string",
                                "enum": ["up", "down", "set"],
                            },
                            "level": {"type": "integer", "minimum": 0, "maximum": 100},
                            # memory commands
                            "fact": {"type": "string"},
                            "profile_field": {
                                "type": "string",
                                "enum": ["name", "city", "preferred_voice", "voice_rate"],
                            },
                            "profile_value": {"type": "string"},
                            # tell_joke / small_talk / show_help - no extra params needed
                        },
                        "additionalProperties": False,
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        },
        "conversational_response": {
            "type": "string",
        },
    },
    "required": ["intents", "conversational_response"],
    "additionalProperties": False,
}


def load_local_configuration():
    """Load shared settings followed by machine-specific local settings."""
    if not load_dotenv:
        logging.warning('python-dotenv is unavailable; using system environment settings only.')
        return
    load_dotenv(PROJECT_ROOT / '.env', override=False)
    load_dotenv(PROJECT_ROOT / '.env.local', override=True)


load_local_configuration()


class CloudAPI:
    """Handles cloud API integrations for Ollama, OpenAI, Anthropic, and Groq."""

    PROVIDER_READY_KEYS = (
        'ollama_ready',
        'openai_ready',
        'anthropic_ready',
        'groq_ready',
    )

    def __init__(self):
        # Ollama config
        self.ollama_host = os.getenv('JARVIS_OLLAMA_HOST', 'http://127.0.0.1:11434').rstrip('/')
        self.ollama_model = os.getenv('JARVIS_OLLAMA_MODEL', 'qwen2.5-coder:7b').strip()
        self.ollama_ready = False

        # OpenAI config
        self.openai_api_key = os.getenv('OPENAI_API_KEY', '').strip()
        self.openai_model = os.getenv('JARVIS_OPENAI_MODEL', 'gpt-4o-mini').strip()
        self.openai_ready = False

        # Anthropic config
        self.anthropic_api_key = os.getenv('ANTHROPIC_API_KEY', '').strip()
        self.anthropic_model = os.getenv('JARVIS_ANTHROPIC_MODEL', 'claude-3-haiku-20240303').strip()
        self.anthropic_ready = False

        # Groq config
        self.groq_api_key = os.getenv('GROQ_API_KEY', '').strip()
        self.groq_model = os.getenv('JARVIS_GROQ_MODEL', 'llama-3.1-8b-instant').strip()
        self.groq_ready = False

        # Initialize readiness
        self._check_ollama()
        self._check_openai()
        self._check_anthropic()
        self._check_groq()

    def _check_ollama(self):
        """Check if Ollama is available and the configured model is installed."""
        if not requests or not self.ollama_model:
            return
        try:
            response = requests.get(f'{self.ollama_host}/api/tags', timeout=2)
            response.raise_for_status()
            installed_models = {item.get('name') for item in response.json().get('models', [])}
            if self.ollama_model in installed_models:
                self.ollama_ready = True
        except Exception:
            pass

    def _check_openai(self):
        self.openai_ready = bool(self.openai_api_key)

    def _check_anthropic(self):
        self.anthropic_ready = bool(self.anthropic_api_key)

    def _check_groq(self):
        self.groq_ready = bool(self.groq_api_key)

    def chat(self, messages, max_tokens=500, temperature=0.7, provider=None):
        """Unified chat method for all providers.

        Falls back through ready providers if no explicit provider is requested.
        Returns the response string, or None if no provider could fulfill the request.
        """
        provider_order = ['ollama', 'anthropic', 'openai', 'groq']
        if provider and provider in provider_order:
            provider_order = [provider]

        last_error = None
        for name in provider_order:
            if name == 'ollama' and not self.ollama_ready:
                continue
            if name == 'openai' and not self.openai_ready:
                continue
            if name == 'anthropic' and not self.anthropic_ready:
                continue
            if name == 'groq' and not self.groq_ready:
                continue
            try:
                return getattr(self, f'_{name}_chat')(messages, max_tokens, temperature)
            except Exception as exc:
                last_error = exc
                logging.warning('%s chat failed: %s', name.capitalize(), exc)
                continue
        if last_error:
            logging.warning('All cloud chat providers failed; last error: %s', last_error)
        return None

    def _ollama_chat(self, messages, max_tokens, temperature):
        try:
            response = requests.post(
                f'{self.ollama_host}/api/chat',
                json={
                    'model': self.ollama_model,
                    'messages': messages,
                    'stream': False,
                    'options': {'num_predict': max_tokens, 'temperature': temperature},
                },
                timeout=120,
            )
            response.raise_for_status()
            data = response.json()
            return data.get('message', {}).get('content', '').strip()
        except Exception as exc:
            logging.warning('Ollama chat failed: %s', exc)
            raise

    def _anthropic_chat(self, messages, max_tokens, temperature):
        try:
            # Reformat messages for Anthropic (system prompt is separate)
            system = next((m['content'] for m in messages if m['role'] == 'system'), None)
            user_msgs = [m for m in messages if m['role'] != 'system']

            headers = {
                "x-api-key": self.anthropic_api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json"
            }
            payload = {
                "model": self.anthropic_model,
                "max_tokens": max_tokens,
                "messages": user_msgs,
                "temperature": temperature
            }
            if system:
                payload["system"] = system

            response = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=payload,
                timeout=120
            )
            response.raise_for_status()
            data = response.json()
            return data.get('content', [{}])[0].get('text', '').strip()
        except Exception as exc:
            logging.warning('Anthropic chat failed: %s', exc)
            raise

    def _openai_chat(self, messages, max_tokens, temperature):
        try:
            headers = {
                "Authorization": f"Bearer {self.openai_api_key}",
                "Content-Type": "application/json"
            }
            payload = {
                "model": self.openai_model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature
            }
            response = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=120
            )
            response.raise_for_status()
            data = response.json()
            return data.get('choices', [{}])[0].get('message', {}).get('content', '').strip()
        except Exception as exc:
            logging.warning('OpenAI chat failed: %s', exc)
            raise

    def _groq_chat(self, messages, max_tokens, temperature):
        try:
            headers = {
                "Authorization": f"Bearer {self.groq_api_key}",
                "Content-Type": "application/json"
            }
            payload = {
                "model": self.groq_model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature
            }
            response = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=120
            )
            response.raise_for_status()
            data = response.json()
            return data.get('choices', [{}])[0].get('message', {}).get('content', '').strip()
        except Exception as exc:
            logging.warning('Groq chat failed: %s', exc)
            raise



class LocalLLM:
    def __init__(self, model_path=None):
        self.model_path = model_path or os.getenv('JARVIS_LOCAL_MODEL_PATH')
        self.ollama_host = os.getenv('JARVIS_OLLAMA_HOST', 'http://127.0.0.1:11434').rstrip('/')
        self.ollama_model = os.getenv('JARVIS_OLLAMA_MODEL', 'qwen2.5-coder:7b').strip()
        self.engine = None
        self.tokenizer = None
        self.model = None
        self.backend = None
        self.ready = False
        self.conversation = [{
            'role': 'system',
            'content': (
                'You are Jarvis, a warm and capable voice assistant. '
                'Reply naturally and concisely because responses are spoken aloud. '
                'Keep context from the conversation and ask one helpful follow-up only when needed.'
            ),
        }]
        self.system_prompt = (
            'You are Jarvis, a helpful voice assistant. '
            'When the user speaks, respond with EXACTLY one JSON object with two keys: '
            '"intents" (a list of intent objects) and "conversational_response" (a short '
            'natural-language string to speak aloud). '
            'Each intent object must have exactly two fields: "name" (a string matching '
            'one of the allowed function names below) and "parameters" (an object with '
            'matching parameter keys; may be empty {} if no parameters are needed). '
            'Output ONLY the JSON object — do NOT wrap it in markdown, do NOT add any '
            'surrounding text, do NOT include code fences, do NOT add any explanation. '
            'If you cannot map the user input to any known function, set "intents" to an '
            'empty list [] and provide a conversational_response explaining what you can '
            'help with instead. '
            'Allowed function names: weather_command, calendar_command, reminder_command, '
            'open_app, volume_command, brightness_command, lock_screen_command, sleep_command, '
            'system_info_command, tell_joke, say_time, say_date, small_talk, show_help, '
            'search_web, face_command, minimize_app, maximize_app, close_app, focus_app, '
            'list_open_windows. '
            'For parameters, follow these conventions: '
            '- weather_command: city (string), date (string like "tomorrow" or "2024-01-15") '
            '- calendar_command: event_title (string), event_date (string), event_time (string) '
            '- reminder_command: reminder_text (string), reminder_time (string) '
            '- open_app: app_name (string) '
            '- volume_command: action ("up"|"down"|"set"|"mute"), level (integer 0-100) '
            '- brightness_command: action ("up"|"down"|"set"), level (integer 0-100) '
            '- tell_joke, small_talk, show_help: no parameters needed (use {}) '
            '- search_web: no parameters needed (use {}) '
            '- face_command, minimize_app, maximize_app, close_app, focus_app, '
            '  list_open_windows: no parameters needed (use {})'
        )

        if self._connect_ollama():
            return

        if Llama and self.model_path:
            try:
                self.engine = Llama(model_path=self.model_path)
                self.backend = 'llama.cpp'
                self.ready = True
            except Exception:
                self.engine = None

        if not self.ready and AutoTokenizer and AutoModelForCausalLM and self.model_path:
            try:
                self.tokenizer = AutoTokenizer.from_pretrained(self.model_path, local_files_only=True)
                self.model = AutoModelForCausalLM.from_pretrained(self.model_path, local_files_only=True)
                self.backend = 'transformers'
                self.ready = True
            except Exception:
                self.tokenizer = None
                self.model = None

    def _connect_ollama(self):
        """Use a locally running Ollama model when the configured model is present."""
        if not requests or not self.ollama_model:
            return False
        try:
            response = requests.get(f'{self.ollama_host}/api/tags', timeout=2)
            response.raise_for_status()
            installed_models = {item.get('name') for item in response.json().get('models', [])}
            if self.ollama_model not in installed_models:
                return False
        except Exception as exc:
            logging.info('Ollama unavailable: %s', exc)
            return False

        self.backend = 'ollama'
        self.ready = True
        return True

    def generate(self, prompt, max_tokens=200):
        if self.backend == 'ollama':
            try:
                response = requests.post(
                    f'{self.ollama_host}/api/generate',
                    json={
                        'model': self.ollama_model,
                        'prompt': prompt,
                        'stream': False,
                        'options': {'num_predict': max_tokens},
                    },
                    timeout=120,
                )
                response.raise_for_status()
                answer = response.json().get('response', '').strip()
                return answer or self.fallback(prompt)
            except Exception as exc:
                logging.warning('Ollama generation failed: %s', exc)
                return self.fallback(prompt)

        if self.ready and self.engine:
            try:
                response = self.engine.complete(prompt=prompt, max_tokens=max_tokens)
                return response['choices'][0]['text'].strip()
            except Exception:
                return self.fallback(prompt)

        if self.ready and self.tokenizer and self.model:
            try:
                encoded = self.tokenizer(prompt, return_tensors='pt')
                outputs = self.model.generate(**encoded, max_new_tokens=max_tokens)
                return self.tokenizer.decode(outputs[0], skip_special_tokens=True).strip()
            except Exception:
                return self.fallback(prompt)

        return self.fallback(prompt)

    def chat(self, message, max_tokens=300):
        """Continue a natural multi-turn conversation through Ollama."""
        if self.backend != 'ollama':
            return self.generate(message, max_tokens)

        self.conversation.append({'role': 'user', 'content': message})
        try:
            response = requests.post(
                f'{self.ollama_host}/api/chat',
                json={
                    'model': self.ollama_model,
                    'messages': self.conversation,
                    'stream': False,
                    'options': {'num_predict': max_tokens},
                },
                timeout=120,
            )
            response.raise_for_status()
            answer = response.json().get('message', {}).get('content', '').strip()
            if not answer:
                return self.fallback(message)
            self.conversation.append({'role': 'assistant', 'content': answer})
            self.conversation = self.conversation[:1] + self.conversation[-12:]
            return answer
        except Exception as exc:
            logging.warning('Ollama chat failed: %s', exc)
            self.conversation.pop()
            return self.fallback(message)

    def call_with_schema(self, user_text, schema):
        """Send user text to the LLM and ask it to return JSON matching the given schema.

        Returns a dict with keys "intents" and "conversational_response", or None
        if the LLM is unavailable or the output cannot be parsed.
        """
        if not self.ready:
            return None

        # Choose the best backend: ollama first
        if self.backend == 'ollama':
            try:
                response = requests.post(
                    f'{self.ollama_host}/api/chat',
                    json={
                        'model': self.ollama_model,
                        'messages': [
                            {'role': 'system', 'content': self.system_prompt},
                            {'role': 'user', 'content': user_text},
                        ],
                        'stream': False,
                        'options': {'num_predict': 500},
                    },
                    timeout=120,
                )
                response.raise_for_status()
                text = response.json().get('message', {}).get('content', '').strip()
                if not text:
                    return None
            except Exception as exc:
                logging.warning('Ollama chat in call_with_schema failed: %s', exc)
                text = None
        else:
            text = None

        if text is None:
            # Fall back to generate() if ollama not available but model is loaded
            if self.backend in ('llama.cpp', 'transformers') and self.ready:
                text = self.generate(user_text, max_tokens=500)
            else:
                return None

        if text is None:
            return None

        # Extract the first { ... } JSON block from the response
        json_text = self._extract_json(text)
        if json_text is None:
            return None

        # Parse the JSON
        try:
            parsed = json.loads(json_text)
        except json.JSONDecodeError:
            logging.warning('LLM output was not valid JSON: %s', json_text)
            return None

        # Validate structure: must have 'intents' (list) and 'conversational_response' (string)
        if not isinstance(parsed.get('intents'), list):
            logging.warning('LLM output missing "intents" list')
            return None

        if not isinstance(parsed.get('conversational_response'), str):
            logging.warning('LLM output missing "conversational_response" string')
            return None

        # Validate each intent has a 'name' field that is a known function
        known_names = {
            'weather_command', 'calendar_command', 'reminder_command', 'open_app',
            'volume_command', 'brightness_command', 'lock_screen_command', 'sleep_command',
            'system_info_command', 'tell_joke', 'say_time', 'say_date', 'small_talk',
            'show_help', 'search_web', 'face_command', 'minimize_app', 'maximize_app',
            'close_app', 'focus_app', 'list_open_windows',
        }
        validated_intents = []
        for intent in parsed['intents']:
            if not isinstance(intent, dict) or 'name' not in intent:
                logging.warning('LLM intent missing "name" field: %s', intent)
                continue
            name = intent['name']
            if name not in known_names:
                logging.warning('LLM intent has unknown name: %s', name)
                continue
            # parameters may be missing or not a dict; default to {}
            params = intent.get('parameters', {})
            if not isinstance(params, dict):
                params = {}
            # Sanitize parameters: trim strings, clamp integers
            sanitized_params = self._sanitize_params(name, params)
            validated_intents.append({'name': name, 'parameters': sanitized_params})

        if not validated_intents:
            # No intents were valid; still return conversational_response if present
            conversational = parsed.get('conversational_response', '')
            return {
                'intents': [],
                'conversational_response': conversational,
            }

        conversational = parsed.get('conversational_response', '')
        return {
            'intents': validated_intents,
            'conversational_response': conversational,
        }

    @staticmethod
    def _extract_json(text):
        """Find and return the first { ... } block in text, using brace-counting.

        Returns the inner JSON string (without the outer braces counted from the
        very first '{' to the matching '}' that closes it at top level), or None
        if no balanced { … } block can be found.
        """
        start = text.find('{')
        if start == -1:
            return None
        depth = 0
        in_string = False
        escape = False
        for i in range(start, len(text)):
            ch = text[i]
            if escape:
                escape = False
                continue
            if ch == '\\' and in_string:
                escape = True
                continue
            if ch == '"' and not escape:
                in_string = not in_string
                continue
            if not in_string:
                if ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0:
                        # Found the matching closing brace
                        candidate = text[start:i + 1]
                        return candidate
        return None

    @staticmethod
    def _sanitize_params(intent_name, params):
        """Trim string values and clamp integer parameters to valid ranges."""
        sanitized = {}
        for key, value in params.items():
            if isinstance(value, str):
                sanitized[key] = value.strip()
            elif isinstance(value, (int, float)):
                if intent_name == 'volume_command' and key == 'level':
                    sanitized[key] = max(0, min(100, int(value)))
                elif intent_name == 'brightness_command' and key == 'level':
                    sanitized[key] = max(0, min(100, int(value)))
                else:
                    sanitized[key] = int(value)
            else:
                sanitized[key] = value
        return sanitized

    def clear_conversation(self):
        """Start a fresh voice-chat session without restarting Jarvis."""
        self.conversation = self.conversation[:1]

    @staticmethod
    def fallback(prompt):
        prompt = prompt.lower()
        if 'weather' in prompt:
            return 'Ask me about weather in a city, for example: "weather in London".'
        if 'calendar' in prompt or 'event' in prompt:
            return 'I can add or list calendar events for you.'
        if 'reminder' in prompt or 'remind' in prompt:
            return 'Tell me what to remind you about and when.'
        if 'open' in prompt or 'launch' in prompt:
            return 'I can open apps like Notepad, Calculator, Chrome, or VS Code.'
        if 'search' in prompt or 'web' in prompt:
            return 'I can search the web and open it in your browser.'
        if 'face' in prompt or 'camera' in prompt:
            return 'I can run face detection if OpenCV is installed.'
        return 'I am ready. Say "help" to see the commands I support.'


class WindowManager:
    """Manages window operations like minimize, maximize, close, resize, focus."""

    @staticmethod
    def find_window(app_name):
        """Find a window by app name (case-insensitive partial match)."""
        if not gw:
            return None
        try:
            windows = gw.getAllWindows()
            app_lower = app_name.lower()
            for window in windows:
                if app_lower in window.title.lower():
                    return window
        except Exception:
            pass
        return None

    @staticmethod
    def list_windows():
        """List all open windows."""
        if not gw:
            return []
        try:
            return [w.title for w in gw.getAllWindows() if w.title.strip()]
        except Exception:
            return []

    @staticmethod
    def minimize(app_name):
        """Minimize a window by app name."""
        window = WindowManager.find_window(app_name)
        if window:
            try:
                window.minimize()
                return True
            except Exception:
                pass
        return False

    @staticmethod
    def maximize(app_name):
        """Maximize a window by app name."""
        window = WindowManager.find_window(app_name)
        if window:
            try:
                window.maximize()
                return True
            except Exception:
                pass
        return False

    @staticmethod
    def close(app_name):
        """Close a window by app name."""
        window = WindowManager.find_window(app_name)
        if window:
            try:
                window.close()
                return True
            except Exception:
                pass
        return False

    @staticmethod
    def focus(app_name):
        """Bring a window to foreground by app name."""
        window = WindowManager.find_window(app_name)
        if window:
            try:
                window.activate()
                return True
            except Exception:
                pass
        return False

    @staticmethod
    def resize(app_name, width, height):
        """Resize a window by app name."""
        window = WindowManager.find_window(app_name)
        if window:
            try:
                window.width = width
                window.height = height
                return True
            except Exception:
                pass
        return False


class SystemControl:
    """Controls system-level features like volume, brightness, and system info."""

    @staticmethod
    def set_volume(level):
        """Set volume to a percentage (0-100). Windows only."""
        if not pyautogui:
            return False
        try:
            level = max(0, min(100, int(level)))
            steps = level // 10
            pyautogui.press('volumemute')
            time.sleep(0.1)
            for _ in range(steps):
                pyautogui.press('volumeup')
                time.sleep(0.05)
            return True
        except Exception:
            return False

    @staticmethod
    def volume_up():
        """Increase volume."""
        if not pyautogui:
            return False
        try:
            pyautogui.press('volumeup')
            return True
        except Exception:
            return False

    @staticmethod
    def volume_down():
        """Decrease volume."""
        if not pyautogui:
            return False
        try:
            pyautogui.press('volumedown')
            return True
        except Exception:
            return False

    @staticmethod
    def set_brightness(level):
        """Set brightness (0-100). Works on Windows with compatible hardware."""
        if not pyautogui:
            return False
        try:
            level = max(0, min(100, int(level)))
            steps = (level - 50) // 10
            if steps > 0:
                for _ in range(abs(steps)):
                    pyautogui.press('brightnessup')
                    time.sleep(0.05)
            elif steps < 0:
                for _ in range(abs(steps)):
                    pyautogui.press('brightnessdown')
                    time.sleep(0.05)
            return True
        except Exception:
            return False

    @staticmethod
    def brightness_up():
        """Increase brightness."""
        if not pyautogui:
            return False
        try:
            pyautogui.press('brightnessup')
            return True
        except Exception:
            return False

    @staticmethod
    def brightness_down():
        """Decrease brightness."""
        if not pyautogui:
            return False
        try:
            pyautogui.press('brightnessdown')
            return True
        except Exception:
            return False

    @staticmethod
    def lock_screen():
        """Lock the Windows screen."""
        try:
            subprocess.Popen(['rundll32.exe', 'user32.dll,LockWorkStation'])
            return True
        except Exception:
            return False

    @staticmethod
    def sleep():
        """Put system to sleep."""
        try:
            os.system('rundll32.exe powrprof.dll,SetSuspendState 0,1,0')
            return True
        except Exception:
            return False

    @staticmethod
    def system_info():
        """Get system information."""
        if not psutil:
            return 'System info requires psutil.'
        try:
            cpu_percent = psutil.cpu_percent(interval=1)
            ram = psutil.virtual_memory()
            disk = psutil.disk_usage('/')
            info = (
                f"CPU: {cpu_percent}%, "
                f"RAM: {ram.percent}% ({ram.used // (1024**3)}GB/{ram.total // (1024**3)}GB), "
                f"Disk: {disk.percent}% used"
            )
            return info
        except Exception:
            return 'Could not retrieve system information.'


class Jarvis:
    def __init__(self, gui_callback=None):
        self.voice_enabled = bool(pyttsx3)
        self.tts_engine = None
        self.tts_voice_name = None
        self.tts_error = None
        # pyttsx3 owns a single event loop. Several commands can complete on
        # background threads, so all speech must pass through one gate.
        self.tts_lock = threading.RLock()
        self.tts_queue: queue.Queue[tuple[str, threading.Event | None]] = queue.Queue()
        self.tts_worker: threading.Thread | None = None
        self.recognizer = sr.Recognizer() if sr else None
        self.microphone_available = False
        self.microphone_device_index = None
        self.microphone_name = None
        self.last_voice_error = None
        self.user_name = None
        self.gui_callback = gui_callback  # Callback for GUI updates
        self.configure_voice()
        if self.recognizer and sr:
            try:
                with self.create_microphone() as source:
                    if source.stream is None:
                        raise OSError('The selected microphone could not open an audio stream.')
                self.microphone_available = True
            except Exception as e:
                logging.warning('Microphone unavailable: %s', e)

        self.llm = LocalLLM()
        self.data = self.load_data()
        self.reminder_thread = threading.Thread(target=self.reminder_worker, daemon=True)
        self.reminder_thread.start()
        self.commands = {
            'help': self.show_help,
            'weather': self.weather_command,
            'calendar': self.calendar_command,
            'reminder': self.reminder_command,
            'open': self.open_app,
            'launch': self.open_app,
            'search': self.search_web,
            'web': self.search_web,
            'face': self.face_command,
            'camera': self.face_command,
            'minimize': self.minimize_app,
            'maximize': self.maximize_app,
            'close': self.close_app,
            'focus': self.focus_app,
            'windows': self.list_open_windows,
            'volume': self.volume_command,
            'brightness': self.brightness_command,
            'lock': self.lock_screen_command,
            'sleep': self.sleep_command,
            'system': self.system_info_command,
        }

    def configure_voice(self):
        """Configure text-to-speech, preferring African female voices when installed."""
        if not pyttsx3:
            self.voice_enabled = False
            self.tts_error = (
                'Text-to-speech could not load in '
                f'{sys.executable}: {PYTTSX3_IMPORT_ERROR or "pyttsx3 is unavailable"}. '
                'Launch Jarvis with start_jarvis.cmd.'
            )
            return

        try:
            self.tts_engine = pyttsx3.init()
            voices = self.tts_engine.getProperty('voices') or []
            selected_voice = self.select_voice(voices)
            if selected_voice:
                self.tts_engine.setProperty('voice', selected_voice.id)
                self.tts_voice_name = getattr(selected_voice, 'name', None) or selected_voice.id

            self.tts_engine.setProperty('rate', int(os.getenv('JARVIS_VOICE_RATE', '170')))
            self.tts_engine.setProperty('volume', float(os.getenv('JARVIS_VOICE_VOLUME', '1.0')))
            self.voice_enabled = True
            self.tts_error = None
            self.tts_worker = threading.Thread(target=self._run_tts_queue, daemon=True)
            self.tts_worker.start()
        except Exception as e:
            logging.warning('Text-to-speech unavailable: %s', e)
            self.tts_engine = None
            self.tts_voice_name = None
            self.voice_enabled = False
            if getattr(e, 'hresult', None) == -2147024891 or 'Access is denied' in str(e):
                self.tts_error = (
                    'Windows denied access to its speech voice. Open Windows Settings, '
                    'install or repair an English speech voice, then restart Jarvis.'
                )
            else:
                self.tts_error = f'Windows speech engine could not start: {e}'

    def select_voice(self, voices):
        """Pick the best voice from installed voices.

        Set JARVIS_VOICE_NAME to force a specific installed voice by name or id.
        """
        if not voices:
            return None

        preferred = os.getenv('JARVIS_VOICE_NAME', '').strip().lower()
        if preferred:
            for voice in voices:
                searchable = self.voice_search_text(voice)
                if preferred in searchable:
                    return voice

        best_voice = None
        best_score = -1
        for voice in voices:
            searchable = self.voice_search_text(voice)
            score = 0

            for token in (
                'female', 'woman', 'zira', 'hazel', 'susan', 'heera',
                'abeo', 'ebun', 'amina', 'asili', 'aslia', 'zuri',
            ):
                if token in searchable:
                    score += 5

            for token in (
                'africa', 'african', 'nigeria', 'ghana', 'kenya',
                'south africa', 'tanzania', 'uganda', 'en-ng', 'en-ke',
                'en-za', 'en-gh', 'sw-ke', 'sw-tz',
            ):
                if token in searchable:
                    score += 10

            if 'english' in searchable or 'en_' in searchable or 'en-' in searchable:
                score += 2

            if score > best_score:
                best_score = score
                best_voice = voice

        return best_voice

    @staticmethod
    def voice_search_text(voice):
        parts = [
            str(getattr(voice, 'id', '')),
            str(getattr(voice, 'name', '')),
            str(getattr(voice, 'languages', '')),
            str(getattr(voice, 'gender', '')),
        ]
        return ' '.join(parts).lower()

    def create_microphone(self):
        """Open the input device selected in the local configuration.

        ``JARVIS_MICROPHONE_INDEX`` may be a numeric device index, or blank/
        ``default`` to let Windows select its default recording device.
        """
        if not sr:
            raise RuntimeError('SpeechRecognition is not installed.')

        configured_index = os.getenv('JARVIS_MICROPHONE_INDEX', '').strip()
        if configured_index.lower() in {'', 'default', 'none'}:
            device_index = None
        else:
            try:
                device_index = int(configured_index)
            except ValueError as exc:
                raise ValueError(
                    'JARVIS_MICROPHONE_INDEX must be a number or "default".'
                ) from exc

        self.microphone_device_index = device_index
        if device_index is None:
            self.microphone_name = 'Windows default microphone'
        else:
            names = sr.Microphone.list_microphone_names()
            if device_index < 0 or device_index >= len(names):
                raise ValueError(
                    f'JARVIS_MICROPHONE_INDEX={device_index} is not a valid microphone index.'
                )
            self.microphone_name = names[device_index]
        return sr.Microphone(device_index=device_index)

    @staticmethod
    def voice_listen_settings():
        """Read recognition settings while accepting ``None`` for no limit."""
        def optional_seconds(name, default):
            value = os.getenv(name, str(default)).strip()
            if value.lower() in {'', 'none', 'null'}:
                return None
            try:
                return float(value)
            except ValueError as exc:
                raise ValueError(f'{name} must be a number or "None".') from exc

        return (
            optional_seconds('JARVIS_LISTEN_TIMEOUT', 8),
            optional_seconds('JARVIS_PHRASE_TIME_LIMIT', 10),
            os.getenv('JARVIS_VOICE_LANG', 'en-US').strip() or 'en-US',
        )

    @staticmethod
    def voice_float_setting(name, default, minimum=0.0):
        """Read a positive voice-timing setting with a safe fallback."""
        try:
            value = float(os.getenv(name, str(default)))
        except ValueError:
            return default
        return value if value >= minimum else default

    def load_data(self):
        if DATA_FILE.exists():
            try:
                data = json.loads(DATA_FILE.read_text())
                if 'action_log' not in data: data['action_log'] = []
                return data
            except Exception:
                return {'events': [], 'reminders': [], 'action_log': []}
        return {'events': [], 'reminders': [], 'action_log': []}

    def save_data(self):
        DATA_FILE.write_text(json.dumps(self.data, indent=2))

    def log_action(self, action_name, params, status, result=None, error=None):
        """Log an assistant action to the local history."""
        entry = {
            'timestamp': datetime.now().isoformat(),
            'action': action_name,
            'parameters': params,
            'status': status,
            'result': result,
            'error': error
        }
        if 'action_log' not in self.data:
            self.data['action_log'] = []
        self.data['action_log'].append(entry)
        # Keep only the last 100 entries
        self.data['action_log'] = self.data['action_log'][-100:]
        self.save_data()

    def request_confirmation(self, action_description):
        """Ask the user for confirmation before performing a sensitive action."""
        prompt = f"I am about to {action_description}. Are you sure?"
        self.speak(prompt)
        response = self.listen().lower()
        confirmed = any(word in response for word in ('yes', 'sure', 'ok', 'do it', 'confirm', 'yep'))
        if not confirmed:
            self.speak("Action cancelled.")
        return confirmed

    def _run_tts_queue(self):
        """Speak queued replies one at a time without blocking command handling."""
        while True:
            text, finished = self.tts_queue.get()
            try:
                if self.tts_engine:
                    with self.tts_lock:
                        self.tts_engine.say(text)
                        self.tts_engine.runAndWait()
            except Exception as e:
                logging.warning('Text-to-speech failed: %s', e)
            finally:
                if finished:
                    finished.set()
                self.tts_queue.task_done()

    def speak(self, text, wait=False):
        """Show a response immediately and play it without delaying the command."""
        print('Jarvis:', text)
        if self.gui_callback:
            try:
                self.gui_callback("Jarvis", text)
            except Exception as e:
                # A transcript rendering failure should not prevent the
                # spoken response from reaching the user.
                logging.warning('Transcript update failed: %s', e)
        if self.voice_enabled and self.tts_engine:
            finished = threading.Event() if wait else None
            self.tts_queue.put((text, finished))
            if finished:
                finished.wait()

    def listen(self):
        if not self.recognizer or not sr:
            self.speak('Voice-only mode requires SpeechRecognition and a microphone. Exiting.')
            raise SystemExit

        self.last_voice_error = None
        try:
            timeout, phrase_time_limit, language = self.voice_listen_settings()
            with self.create_microphone() as source:
                if source.stream is None:
                    raise OSError('The selected microphone could not open an audio stream.')
                # The GUI already signals when listening. Avoid a blocking spoken
                # prompt here: it delays capture and can be recognized as input.
                self.recognizer.pause_threshold = self.voice_float_setting(
                    'JARVIS_PAUSE_THRESHOLD', 0.45, minimum=0.1
                )
                self.recognizer.adjust_for_ambient_noise(
                    source,
                    duration=self.voice_float_setting(
                        'JARVIS_AMBIENT_CALIBRATION_SECONDS', 0.25, minimum=0.0
                    ),
                )
                audio = self.recognizer.listen(
                    source, timeout=timeout, phrase_time_limit=phrase_time_limit
                )

            # Google recognition is generally faster and more accurate for short
            # commands. PocketSphinx provides an offline fallback when that
            # service is temporarily unavailable.
            try:
                return self.recognizer.recognize_google(audio, language=language)
            except sr.RequestError:
                logging.info('Online voice recognition unavailable; trying local recognition.')
            if hasattr(self.recognizer, 'recognize_sphinx'):
                try:
                    return self.recognizer.recognize_sphinx(audio)
                except Exception as sphinx_error:
                    raise sr.RequestError(
                        f'Online recognition failed and the offline fallback could not transcribe audio: {sphinx_error}'
                    ) from sphinx_error
            raise sr.RequestError(
                'Online recognition failed and PocketSphinx is not installed. '
                'Install project requirements to enable offline voice recognition.'
            )

        except sr.WaitTimeoutError:
            self.last_voice_error = 'I did not hear anything. Please try again.'
            self.speak(self.last_voice_error)
        except sr.UnknownValueError:
            self.last_voice_error = 'I could not understand you. Please try again.'
            self.speak(self.last_voice_error)
        except sr.RequestError as e:
            self.last_voice_error = f'Voice recognition service is unavailable: {e}'
            self.speak(self.last_voice_error)
        except Exception as e:
            self.last_voice_error = f'Voice recognition failed: {e}'
            self.speak(self.last_voice_error)
        return ''

    def parse_datetime(self, text):
        if not isinstance(text, str) or not text.strip():
            return None
        now = datetime.now()
        text = text.lower().strip()
        if 'in ' in text:
            match = re.search(r'in (\d+) (minute|minutes|hour|hours|day|days)', text)
            if match:
                value = int(match.group(1))
                unit = match.group(2)
                if 'minute' in unit:
                    return now + timedelta(minutes=value)
                if 'hour' in unit:
                    return now + timedelta(hours=value)
                if 'day' in unit:
                    return now + timedelta(days=value)
        if 'tomorrow' in text:
            time_match = re.search(r'at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?', text)
            due = now + timedelta(days=1)
            if time_match:
                hour = int(time_match.group(1))
                minute = int(time_match.group(2) or 0)
                ampm = time_match.group(3)
                if ampm == 'pm' and hour < 12:
                    hour += 12
                if ampm == 'am' and hour == 12:
                    hour = 0
                try:
                    return due.replace(hour=hour, minute=minute, second=0, microsecond=0)
                except ValueError:
                    return None
            return due.replace(hour=9, minute=0, second=0, microsecond=0)
        date_match = re.search(r'(\d{4}-\d{1,2}-\d{1,2})', text)
        time_match = re.search(r'at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?', text)
        if date_match:
            date_str = date_match.group(1)
            try:
                dt = datetime.fromisoformat(date_str)
                if time_match:
                    hour = int(time_match.group(1))
                    minute = int(time_match.group(2) or 0)
                    ampm = time_match.group(3)
                    if ampm == 'pm' and hour < 12:
                        hour += 12
                    if ampm == 'am' and hour == 12:
                        hour = 0
                    dt = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
                return dt
            except ValueError:
                pass
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2) or 0)
            ampm = time_match.group(3)
            if ampm == 'pm' and hour < 12:
                hour += 12
            if ampm == 'am' and hour == 12:
                hour = 0
            try:
                return now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            except ValueError:
                return None
        return None

    def reminder_worker(self):
        while True:
            now = datetime.now()
            changed = False
            for reminder in list(self.data.get('reminders', [])):
                try:
                    due = datetime.fromisoformat(reminder['time'])
                except (KeyError, TypeError, ValueError):
                    logging.warning('Ignoring reminder with an invalid time: %r', reminder)
                    continue
                if now >= due and not reminder.get('shown'):
                    self.speak(f"Reminder: {reminder['text']}")
                    reminder['shown'] = True
                    changed = True
            if changed:
                self.save_data()
            time.sleep(30)

    def show_help(self, _=None):
        message = (
            'I can help with these commands:\n'
            '- weather in <city>\n'
            '- add calendar event <title> on <YYYY-MM-DD> at <HH:MM>\n'
            '- list calendar events\n'
            '- remind me to <task> in <minutes/hours/days>\n'
            '- open notepad / chrome / edge / code / calculator\n'
            '- search for <query>\n'
            '- face recognition\n'
            '- minimize / maximize / close / focus <app name>\n'
            '- list windows\n'
            '- volume up / down / set to <number>\n'
            '- brightness up / down / set to <number>\n'
            '- lock screen\n'
            '- sleep\n'
            '- system info\n'
            '- tell me a joke\n'
            '- what time is it\n'
            '- what is the date\n'
            '- how are you\n'
            '- help\n'
            'You can also speak freely and I will do my best to understand and help.\n'
        )
        self.speak(message)

    def tell_joke(self, _=None):
        jokes = [
            'Why did the computer show up at work late? It had a hard drive.',
            'Why do programmers prefer dark mode? Because light attracts bugs.',
            'Why was the cell phone wearing glasses? Because it lost its contacts.',
        ]
        self.speak(random.choice(jokes))

    def say_time(self, _=None):
        self.speak(f'The time is {datetime.now().strftime("%I:%M %p")}.')

    def say_date(self, _=None):
        self.speak(f'Today is {datetime.now().strftime("%A, %B %d, %Y")}.')

    def small_talk(self, text):
        if 'how are you' in text or 'how do you feel' in text:
            self.speak('I am doing great, thanks for asking. I am ready to help you.')
        elif 'who are you' in text or 'what is your name' in text:
            self.speak('I am Jarvis, your personal assistant.')
        elif 'thank you' in text or 'thanks' in text:
            self.speak('You are welcome. Happy to help.')
        else:
            self.speak('I am here and listening.')

    def geocode_location(self, location):
        if not requests:
            return None
        url = 'https://geocoding-api.open-meteo.com/v1/search'
        params = {'name': location, 'count': 1}
        try:
            response = requests.get(url, params=params, timeout=10)
            result = response.json()
            if result.get('results'):
                return result['results'][0]
        except Exception:
            pass
        return None

    def weather_command(self, city=None, date=None):
        if not requests:
            self.speak('Weather requires the requests package. Install it and try again.')
            return
        if not city:
            self.speak('Which city weather do you want?')
            city = self.listen()
        location = city.replace('weather', '').strip() or city.strip()
        place = self.geocode_location(location)
        if not place:
            self.speak('Could not find that location.')
            return
        lat, lon = place['latitude'], place['longitude']
        try:
            url = f'https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true&timezone=auto'
            data = requests.get(url, timeout=10).json()
            current = data.get('current_weather', {})
            if current:
                self.speak(f"Weather in {place['name']}: {current['temperature']} degrees C, wind {current['windspeed']} km/h.")
                return
        except Exception:
            pass
        self.speak('Unable to retrieve weather right now.')

    def calendar_command(self, text=None):
        if not text:
            self.speak('What would you like to do with your calendar?')
            text = self.listen()
        if 'list' in text or 'show' in text:
            events = self.data.get('events', [])
            if not events:
                self.speak('Your calendar is empty.')
                return
            lines = ['Your calendar events:'] + [f"{item['time']} - {item['title']}" for item in events]
            self.speak('\n'.join(lines))
            return
        title_match = re.search(r'add calendar event (.+?) on (\d{4}-\d{1,2}-\d{1,2})(?: at (\d{1,2}(?::\d{2})?\s*(?:am|pm)?))?', text)
        if title_match:
            title = title_match.group(1).strip()
            date_text = title_match.group(2)
            time_text = title_match.group(3) or '09:00'
            dt = self.parse_datetime(f'{date_text} at {time_text}')
            if dt:
                self.data['events'].append({'title': title, 'time': dt.isoformat()})
                self.save_data()
                self.speak(f'Added event {title} on {dt.strftime("%Y-%m-%d %H:%M")}.')
                return
        self.speak('Please say: add calendar event <title> on YYYY-MM-DD at HH:MM.')

    def reminder_command(self, text=None):
        if not text:
            self.speak('What should I remind you about?')
            text = self.listen()
        if 'remind me to' in text:
            task = text.split('remind me to', 1)[1].strip()
            dt = self.parse_datetime(task)
            if not dt:
                self.speak('When should I remind you? You can say "in 10 minutes" or "tomorrow at 9am".')
                schedule = self.listen()
                dt = self.parse_datetime(schedule)
            if dt:
                # Keep the requested task when the schedule was provided in a
                # separate reply instead of replacing it with the time phrase.
                reminder_text = re.sub(
                    r'\s+(?:in \d+ (?:minute|minutes|hour|hours|day|days)|tomorrow(?: at .*)?)\s*$',
                    '',
                    task,
                    flags=re.IGNORECASE,
                ) or task
                self.data['reminders'].append({'text': reminder_text, 'time': dt.isoformat(), 'shown': False})
                self.save_data()
                self.speak(f'Reminder set for {dt.strftime("%Y-%m-%d %H:%M")}.')
                return
        self.speak('Please say: remind me to <task> in <minutes/hours/days>.')

    def open_app(self, text=None):
        if not text:
            self.speak('Which app do you want to open?')
            text = self.listen()
        target = text.lower().strip()
        for prefix in ('open ', 'launch ', 'start ', 'run ', 'please open ', 'please launch ', 'please start ', 'please run '):
            if target.startswith(prefix):
                target = target[len(prefix):].strip()
                break

        if not target:
            self.speak('I did not catch the app name. Please say the app you want to open.')
            return

        known_apps = {
            'notepad': ['notepad.exe'],
            'calculator': ['calc.exe'],
            'chrome': ['chrome.exe', 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'],
            'edge': ['msedge.exe'],
            'code': ['code.cmd', 'code.exe'],
            'vscode': ['code.cmd', 'code.exe'],
            'word': ['winword.exe'],
            'excel': ['excel.exe'],
            'powerpoint': ['powerpnt.exe'],
            'paint': ['mspaint.exe'],
            'terminal': ['wt.exe'],
            'windows terminal': ['wt.exe'],
        }

        for key, commands in known_apps.items():
            if key in target:
                for cmd in commands:
                    try:
                        subprocess.Popen([cmd])
                        self.speak(f'Opening {key}.')
                        return
                    except Exception:
                        continue

        if os.path.exists(target) or target.endswith('.exe'):
            try:
                if os.path.exists(target):
                    os.startfile(target)
                else:
                    subprocess.Popen([target])
                self.speak(f'Opening {target}.')
                return
            except Exception:
                pass

        candidate = shutil.which(target)
        if not candidate and not target.endswith('.exe'):
            candidate = shutil.which(target + '.exe')
        if candidate:
            try:
                subprocess.Popen([candidate])
                self.speak(f'Opening {target}.')
                return
            except Exception:
                pass

        try:
            subprocess.Popen(f'start "" "{target}"', shell=True)
            self.speak(f'Attempting to open {target}.')
            return
        except Exception:
            pass

        self.speak('I could not open that app. Try using its exact executable name or full path.')
    def search_web(self, text=None):
        if not text:
            self.speak('What should I search for?')
            text = self.listen()
        query = text.replace('search', '').replace('web', '').strip() or text.strip()
        if not query:
            self.speak('Search query is empty.')
            return
        url = f'https://www.google.com/search?q={quote_plus(query)}'
        webbrowser.open(url)
        self.speak(f'Searching the web for {query}.')

    def face_command(self, _=None):
        if not cv2:
            self.speak('Face recognition requires OpenCV. Install opencv-python and try again.')
            return
        face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            self.speak('Cannot open camera.')
            return
        self.speak('Starting face detection. Press Q to stop.')
        faces = []
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5)
            for (x, y, w, h) in faces:
                cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 255, 0), 2)
            cv2.imshow('Jarvis Face Recognition', frame)
            if cv2.waitKey(1) & 0xFF == ord('q'):
                break
        cap.release()
        cv2.destroyAllWindows()
        self.speak(f'Detected {len(faces)} face(s).')

    def minimize_app(self, text=None):
        if not text:
            self.speak('Which app should I minimize?')
            text = self.listen()
        app_name = text.replace('minimize', '').strip()
        if not app_name:
            self.speak('Please specify an app name.')
            return
        if WindowManager.minimize(app_name):
            self.speak(f'Minimized {app_name}.')
        else:
            self.speak(f'Could not find or minimize {app_name}.')

    def maximize_app(self, text=None):
        if not text:
            self.speak('Which app should I maximize?')
            text = self.listen()
        app_name = text.replace('maximize', '').strip()
        if not app_name:
            self.speak('Please specify an app name.')
            return
        if WindowManager.maximize(app_name):
            self.speak(f'Maximized {app_name}.')
        else:
            self.speak(f'Could not find or maximize {app_name}.')

    def close_app(self, text=None):
        if not text:
            self.speak('Which app should I close?')
            text = self.listen()
        app_name = text.replace('close', '').strip()
        if not app_name:
            self.speak('Please specify an app name.')
            return
        if WindowManager.close(app_name):
            self.speak(f'Closed {app_name}.')
        else:
            self.speak(f'Could not find or close {app_name}.')

    def focus_app(self, text=None):
        if not text:
            self.speak('Which app should I focus?')
            text = self.listen()
        app_name = text.replace('focus', '').strip()
        if not app_name:
            self.speak('Please specify an app name.')
            return
        if WindowManager.focus(app_name):
            self.speak(f'Focused {app_name}.')
        else:
            self.speak(f'Could not find or focus {app_name}.')

    def list_open_windows(self, _=None):
        windows = WindowManager.list_windows()
        if not windows:
            self.speak('No windows found.')
            return
        window_list = ', '.join(windows[:10])
        if len(windows) > 10:
            self.speak(f'You have many windows open. Here are the first 10: {window_list}')
        else:
            self.speak(f'Open windows: {window_list}')

    def volume_command(self, text=None):
        if not text:
            self.speak('What would you like to do with volume? Say up, down, or set to a number.')
            text = self.listen()
        text = text.lower()
        if 'up' in text:
            if SystemControl.volume_up():
                self.speak('Volume increased.')
            else:
                self.speak('Could not adjust volume.')
        elif 'down' in text:
            if SystemControl.volume_down():
                self.speak('Volume decreased.')
            else:
                self.speak('Could not adjust volume.')
        else:
            match = re.search(r'(\d+)', text)
            if match:
                level = int(match.group(1))
                if SystemControl.set_volume(level):
                    self.speak(f'Volume set to {level} percent.')
                else:
                    self.speak('Could not set volume.')

    def brightness_command(self, text=None):
        if not text:
            self.speak('What would you like to do with brightness? Say up, down, or set to a number.')
            text = self.listen()
        text = text.lower()
        if 'up' in text:
            if SystemControl.brightness_up():
                self.speak('Brightness increased.')
            else:
                self.speak('Could not adjust brightness.')
        elif 'down' in text:
            if SystemControl.brightness_down():
                self.speak('Brightness decreased.')
            else:
                self.speak('Could not adjust brightness.')
        else:
            match = re.search(r'(\d+)', text)
            if match:
                level = int(match.group(1))
                if SystemControl.set_brightness(level):
                    self.speak(f'Brightness set to {level} percent.')
                else:
                    self.speak('Could not set brightness.')

    def lock_screen_command(self, _=None):
        if SystemControl.lock_screen():
            self.speak('Locking screen.')
        else:
            self.speak('Could not lock screen.')

    def sleep_command(self, _=None):
        self.speak('Putting system to sleep.')
        time.sleep(1)
        SystemControl.sleep()

    def system_info_command(self, _=None):
        info = SystemControl.system_info()
        self.speak(info)

    def _dispatch_intent(self, intent):
        """Dispatch a single parsed intent to the appropriate handler method.

        Returns True if the intent was dispatched, False otherwise.
        """
        name = intent['name']
        params = intent.get('parameters', {})

        # --- Phase 2: Permission Check ---
        tier = get_permission_tier(name)
        if tier == PermissionTier.CONFIRM_REQUIRED:
            if not self.request_confirmation(name.replace('_', ' ')):
                return True # Handled (cancelled)

        if name == 'weather_command':
            city = params.get('city')
            date = params.get('date')
            if city:
                self.weather_command(city=city, date=date)
            else:
                self.weather_command()
            return True

        if name == 'calendar_command':
            title = params.get('event_title')
            date = params.get('event_date')
            time = params.get('event_time')
            if title:
                if time:
                    dt = self.parse_datetime(f'{date} at {time}' if date else time)
                else:
                    dt = self.parse_datetime(f'{date} at 09:00' if date else '09:00')
                if dt:
                    self.data['events'].append({'title': title, 'time': dt.isoformat()})
                    self.save_data()
                    self.speak(f'Added event {title} on {dt.strftime("%Y-%m-%d %H:%M")}.')
                else:
                    self.speak('Please say: add calendar event <title> on YYYY-MM-DD at HH:MM.')
            else:
                self.calendar_command()
            return True

        if name == 'reminder_command':
            text = params.get('reminder_text')
            time = params.get('reminder_time')
            if not text:
                self.reminder_command()
                return True
            if time:
                dt = self.parse_datetime(time)
            else:
                dt = None
            if not dt:
                self.speak('When should I remind you? You can say "in 10 minutes" or "tomorrow at 9am".')
                schedule = self.listen()
                if schedule:
                    dt = self.parse_datetime(schedule)
                else:
                    dt = None
            if dt:
                self.data['reminders'].append({'text': text, 'time': dt.isoformat(), 'shown': False})
                self.save_data()
                self.speak(f'Reminder set for {dt.strftime("%Y-%m-%d %H:%M")}.')
            else:
                self.speak('I could not understand that time. Please try again with a time such as "in 10 minutes".')
            return True

        if name == 'open_app':
            app_name = params.get('app_name')
            if app_name:
                self.open_app(app_name)
            else:
                self.open_app()
            return True

        if name == 'volume_command':
            action = params.get('action')
            level = params.get('level')
            if action == 'mute':
                if pyautogui:
                    try:
                        pyautogui.press('volumemute')
                        self.speak('Volume muted.')
                    except Exception:
                        pass
                else:
                    self.speak('Volume muted.')
            elif action == 'up':
                if SystemControl.volume_up():
                    self.speak('Volume increased.')
                else:
                    self.speak('Could not adjust volume.')
            elif action == 'down':
                if SystemControl.volume_down():
                    self.speak('Volume decreased.')
                else:
                    self.speak('Could not adjust volume.')
            elif level is not None and SystemControl.set_volume(level):
                self.speak(f'Volume set to {level} percent.')
            else:
                self.volume_command()
            return True

        if name == 'brightness_command':
            action = params.get('action')
            level = params.get('level')
            if action == 'up':
                if SystemControl.brightness_up():
                    self.speak('Brightness increased.')
                else:
                    self.speak('Could not adjust brightness.')
            elif action == 'down':
                if SystemControl.brightness_down():
                    self.speak('Brightness decreased.')
                else:
                    self.speak('Could not adjust brightness.')
            elif level is not None and SystemControl.set_brightness(level):
                self.speak(f'Brightness set to {level} percent.')
            else:
                self.brightness_command()
            return True

        if name == 'lock_screen_command':
            SystemControl.lock_screen()
            self.speak('Locking screen.')
            return True

        if name == 'sleep_command':
            self.speak('Putting system to sleep.')
            time.sleep(1)
            SystemControl.sleep()
            return True

        if name == 'system_info_command':
            info = SystemControl.system_info()
            self.speak(info)
            return True

        if name == 'tell_joke':
            self.tell_joke()
            return True

        if name == 'say_time':
            self.say_time()
            return True

        if name == 'say_date':
            self.say_date()
            return True

        if name == 'small_talk':
            self.small_talk(params.get('topic', ''))
            return True

        if name == 'show_help':
            self.show_help()
            return True

        # Parameter validation using TOOL_SCHEMA before dispatch
        schema_map = {
            'weather_command': {'city': {'type': 'string'}, 'date': {'type': 'string'}},
            'calendar_command': {'event_title': {'type': 'string'}, 'event_date': {'type': 'string'}, 'event_time': {'type': 'string'}},
            'reminder_command': {'reminder_text': {'type': 'string'}, 'reminder_time': {'type': 'string'}},
            'open_app': {'app_name': {'type': 'string'}},
            'volume_command': {'action': {'type': 'string', 'enum': ['up', 'down', 'set', 'mute']}, 'level': {'type': 'integer', 'minimum': 0, 'maximum': 100}},
            'brightness_command': {'action': {'type': 'string', 'enum': ['up', 'down', 'set']}, 'level': {'type': 'integer', 'minimum': 0, 'maximum': 100}},
            'lock_screen_command': {},
            'sleep_command': {},
            'system_info_command': {},
            'tell_joke': {},
            'say_time': {},
            'say_date': {},
            'small_talk': {'topic': {'type': 'string'}},
            'show_help': {},
            'search_web': {'query': {'type': 'string'}},
            'face_command': {},
            'minimize_app': {'app_name': {'type': 'string'}},
            'maximize_app': {'app_name': {'type': 'string'}},
            'close_app': {'app_name': {'type': 'string'}},
            'focus_app': {'app_name': {'type': 'string'}},
            'list_open_windows': {},
        }

        def _validate_params(intent_name, params_dict):
            schema = schema_map.get(intent_name)
            if schema is None:
                return params_dict, None
            validated = {}
            for pname, pschema in schema.items():
                if pname not in params_dict:
                    continue
                val = params_dict[pname]
                ptype = pschema.get('type')
                if ptype == 'integer':
                    try:
                        validated[pname] = int(val)
                    except (ValueError, TypeError):
                        return None, f"Parameter '{pname}' must be an integer"
                elif ptype == 'string':
                    if not isinstance(val, str):
                        return None, f"Parameter '{pname}' must be a string"
                    validated[pname] = val.strip()
                elif ptype == 'boolean':
                    if isinstance(val, bool):
                        validated[pname] = val
                    elif isinstance(val, str):
                        validated[pname] = val.lower() in ('true', '1', 'yes')
                    else:
                        return None, f"Parameter '{pname}' must be a boolean"
                else:
                    validated[pname] = val
            return validated, None

        # -------------------- Validate then dispatch --------------------

        if name == 'face_command':
            validated, err = _validate_params('face_command', params)
            if err:
                self.speak(f"Invalid parameter: {err}")
            else:
                self.face_command()
            return True

        if name == 'minimize_app':
            app_name = params.get('app_name')
            validated, err = _validate_params('minimize_app', {'app_name': app_name} if app_name else {})
            if err:
                self.speak(f"Invalid parameter: {err}")
            elif app_name:
                self.minimize_app(app_name)
            else:
                self.speak('Please specify an app name.')
            return True

        if name == 'maximize_app':
            app_name = params.get('app_name')
            validated, err = _validate_params('maximize_app', {'app_name': app_name} if app_name else {})
            if err:
                self.speak(f"Invalid parameter: {err}")
            elif app_name:
                self.maximize_app(app_name)
            else:
                self.speak('Please specify an app name.')
            return True

        if name == 'close_app':
            app_name = params.get('app_name')
            validated, err = _validate_params('close_app', {'app_name': app_name} if app_name else {})
            if err:
                self.speak(f"Invalid parameter: {err}")
            elif app_name:
                self.close_app(app_name)
            else:
                self.speak('Please specify an app name.')
            return True

        if name == 'focus_app':
            app_name = params.get('app_name')
            validated, err = _validate_params('focus_app', {'app_name': app_name} if app_name else {})
            if err:
                self.speak(f"Invalid parameter: {err}")
            elif app_name:
                self.focus_app(app_name)
            else:
                self.speak('Please specify an app name.')
            return True

        if name == 'list_open_windows':
            self.list_open_windows()
            return True

        if name == 'weather_command':
            validated, err = _validate_params('weather_command', params)
            if err:
                self.speak(f"Invalid parameter: {err}")
            else:
                city = validated.get('city')
                date = validated.get('date')
                self.weather_command(city=city, date=date)
            return True

        if name == 'calendar_command':
            validated, err = _validate_params('calendar_command', params)
            if err:
                self.speak(f"Invalid parameter: {err}")
            else:
                title = validated.get('event_title')
                date = validated.get('event_date')
                time = validated.get('event_time')
                if title:
                    self.calendar_command(text=f"add calendar event {title} on {date} at {time}" if date and time else ("add calendar event {title} on {date}" if date else "add calendar event <title> on YYYY-MM-DD at HH:MM."))
                else:
                    self.calendar_command()
            return True

        if name == 'reminder_command':
            validated, err = _validate_params('reminder_command', params)
            if err:
                self.speak(f"Invalid parameter: {err}")
            else:
                text = validated.get('reminder_text')
                time = validated.get('reminder_time')
                if not text:
                    self.reminder_command()
                elif time:
                    dt = self.parse_datetime(time)
                    if dt:
                        self.data['reminders'].append({'text': text, 'time': dt.isoformat(), 'shown': False})
                        self.save_data()
                        self.speak(f'Reminder set for {dt.strftime("%Y-%m-%d %H:%M")}.')
                    else:
                        self.speak('When should I remind you? You can say "in 10 minutes" or "tomorrow at 9am".')
                        schedule = self.listen()
                        if schedule:
                            dt = self.parse_datetime(schedule)
                        else:
                            dt = None
                else:
                    self.speak('Please say: remind me to <task> in <minutes/hours/days>.')
            return True

        if name == 'volume_command':
            validated, err = _validate_params('volume_command', params)
            if err:
                self.speak(f"Invalid parameter: {err}")
            else:
                action = validated.get('action')
                level = validated.get('level')
                if action == 'mute':
                    if pyautogui:
                        try:
                            pyautogui.press('volumemute')
                            self.speak('Volume muted.')
                        except Exception:
                            pass
                        else:
                            self.speak('Volume muted.')
                elif action == 'up':
                    if SystemControl.volume_up():
                        self.speak('Volume increased.')
                    else:
                        self.speak('Could not adjust volume.')
                elif action == 'down':
                    if SystemControl.volume_down():
                        self.speak('Volume decreased.')
                    else:
                        self.speak('Could not adjust volume.')
                elif level is not None and SystemControl.set_volume(level):
                    self.speak(f'Volume set to {level} percent.')
                else:
                    self.volume_command()
            return True

        if name == 'brightness_command':
            validated, err = _validate_params('brightness_command', params)
            if err:
                self.speak(f"Invalid parameter: {err}")
            else:
                action = validated.get('action')
                level = validated.get('level')
                if action == 'up':
                    if SystemControl.brightness_up():
                        self.speak('Brightness increased.')
                    else:
                        self.speak('Could not adjust brightness.')
                elif action == 'down':
                    if SystemControl.brightness_down():
                        self.speak('Brightness decreased.')
                    else:
                        self.speak('Could not adjust brightness.')
                elif level is not None and SystemControl.set_brightness(level):
                    self.speak(f'Brightness set to {level} percent.')
                else:
                    self.brightness_command()
            return True

        if name == 'small_talk':
            topic = validated.get('topic', '') if 'validated' in dir() else params.get('topic', '')
            self.small_talk(topic)
            return True

        if name == 'search_web':
            query = params.get('query')
            if query:
                self.search_web(query)
            else:
                self.search_web()
            return True

        logging.warning('Unknown intent name: %s', name)
        return False

    def _dispatch_intents(self, result):
        """Dispatch multiple intents from LLM output, returning conversational response."""
        intents = result.get('intents', [])
        conversational = result.get('conversational_response', '')

        if not intents:
            if conversational:
                self.speak(conversational)
            return conversational

        for intent in intents:
            try:
                success = self._dispatch_intent(intent)
                if not success:
                    logging.warning('Failed to dispatch intent: %s', intent)
            except Exception as e:
                logging.exception('Error dispatching intent: %s', e)

        if conversational:
            self.speak(conversational)

        return conversational

    def handle_command(self, text):
        normalized = text.lower().strip()

        # 1. Handle exit/quit/bye commands directly (preserved)
        if normalized in ('exit', 'quit', 'stop', 'bye'):
            self.speak('Goodbye.')
            raise SystemExit

        # 2. Handle personal identity commands (preserved)
        if 'my name is ' in normalized:
            name = normalized.split('my name is ', 1)[1].strip().split()[0]
            self.user_name = name.title()
            return self.speak(f'Nice to meet you, {self.user_name}.')
        if 'what is my name' in normalized or "what's my name" in normalized:
            if self.user_name:
                return self.speak(f'Your name is {self.user_name}.')
            return self.speak('I do not know your name yet. Tell me by saying my name is followed by your name.')
        if 'joke' in normalized:
            return self.tell_joke()
        if 'time' in normalized and 'date' not in normalized:
            return self.say_time()
        if 'date' in normalized:
            return self.say_date()
        if 'how are you' in normalized or 'who are you' in normalized or 'what is your name' in normalized:
            return self.small_talk(normalized)
        if 'thank you' in normalized or 'thanks' in normalized:
            return self.small_talk(normalized)
        if 'what can you do' in normalized or 'what are your capabilities' in normalized:
            return self.show_help()

        # 3. Try LLM-based intent parsing first (only if LLM is available)
        if hasattr(self, 'llm') and self.llm is not None and self.llm.ready:
            result = self.llm.call_with_schema(normalized, TOOL_SCHEMA)
            if result is not None:
                return self._dispatch_intents(result)

        # 4. LLM failed or returned nothing - fall back to existing keyword routing
        if any(keyword in normalized for keyword in ('weather', 'temperature', 'forecast')):
            return self.weather_command(normalized)
        if any(keyword in normalized for keyword in ('calendar', 'event', 'meeting', 'schedule')):
            return self.calendar_command(normalized)
        if any(keyword in normalized for keyword in ('remind', 'reminder', 'remember')):
            return self.reminder_command(normalized)
        if any(keyword in normalized for keyword in ('list windows', 'show windows', 'open windows')):
            return self.list_open_windows(normalized)
        if any(keyword in normalized for keyword in ('open', 'launch', 'start', 'run')):
            return self.open_app(normalized)
        if any(keyword in normalized for keyword in ('search', 'google', 'find', 'look up')):
            return self.search_web(normalized)
        if any(keyword in normalized for keyword in ('face', 'camera', 'detect', 'recognition')):
            return self.face_command(normalized)
        if any(keyword in normalized for keyword in ('minimize', 'minify')):
            return self.minimize_app(normalized)
        if any(keyword in normalized for keyword in ('maximize', 'maxify')):
            return self.maximize_app(normalized)
        if any(keyword in normalized for keyword in ('close', 'shut')):
            return self.close_app(normalized)
        if any(keyword in normalized for keyword in ('focus', 'bring', 'switch')):
            return self.focus_app(normalized)
        if any(keyword in normalized for keyword in ('volume', 'sound')):
            return self.volume_command(normalized)
        if any(keyword in normalized for keyword in ('brightness', 'screen brightness')):
            return self.brightness_command(normalized)
        if any(keyword in normalized for keyword in ('lock', 'lock screen', 'lock computer')):
            return self.lock_screen_command(normalized)
        if any(keyword in normalized for keyword in ('sleep', 'hibernate')):
            return self.sleep_command(normalized)

        # 5. Nothing matched at all - give a generic response
        self.speak('I am not sure how to do exactly that yet, but I can still answer questions or help with weather, calendar, reminders, app launch, and face recognition.')
        return self.handle_generic_request(text)

    def handle_generic_request(self, text):
        if self.llm.ready:
            self.speak('Let me think about that.')
            answer = self.llm.chat(text) if self.llm.backend == 'ollama' else self.llm.generate(
                f'You are a helpful assistant named Jarvis. The user said: "{text}". Respond as helpfully as possible.'
            )
            self.speak(answer)
            return

        fallback_answer = LocalLLM.fallback(text)
        if fallback_answer:
            self.speak(fallback_answer)
            return

        self.speak('I am not sure how to do exactly that yet, but I can still answer questions or help with weather, calendar, reminders, app launch, and face recognition.')

    def run(self):
        if not self.microphone_available:
            self.speak('Voice-only mode requires a working microphone. Please connect one and restart Jarvis.')
            return

        self.speak('Hello, I am Jarvis. Say help for a list of commands.')
        while True:
            command = self.listen()
            if not command:
                continue
            try:
                self.handle_command(command)
                self.speak('What else can I do for you?')
            except SystemExit:
                break
            except Exception as e:
                logging.exception('Unhandled error in handle_command: %s', e)
                self.speak(f'An error occurred: {e}')




if __name__ == '__main__':
    jarvis = Jarvis()
    jarvis.run()
