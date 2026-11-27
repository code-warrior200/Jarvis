"""Regression tests for command-routing and reminder behavior."""

from datetime import datetime, timedelta

from jarvis.core.assistant import Jarvis
import jarvis.core.assistant as assistant_module


def make_jarvis():
    """Create a lightweight assistant without hardware initialization."""
    jarvis = Jarvis.__new__(Jarvis)
    jarvis.data = {"events": [], "reminders": []}
    jarvis.speak = lambda _text: None
    jarvis.save_data = lambda: None
    return jarvis


def test_list_open_windows_is_not_routed_to_app_launcher():
    jarvis = make_jarvis()
    called = []
    jarvis.list_open_windows = lambda _text: called.append("windows")
    jarvis.open_app = lambda _text: called.append("open")

    jarvis.handle_command("list open windows")

    assert called == ["windows"]


def test_reminder_keeps_task_when_schedule_is_answered_later():
    jarvis = make_jarvis()
    jarvis.listen = lambda: "in 10 minutes"

    jarvis.reminder_command("remind me to stretch")

    reminder = jarvis.data["reminders"][0]
    assert reminder["text"] == "stretch"
    assert datetime.fromisoformat(reminder["time"]) > datetime.now() + timedelta(minutes=9)


def test_listen_uses_configured_recognition_settings(monkeypatch):
    class Source:
        stream = object()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Recognizer:
        pause_threshold = None

        def adjust_for_ambient_noise(self, *_args, **_kwargs):
            pass

        def listen(self, _source, **kwargs):
            self.listen_kwargs = kwargs
            return 'audio'

        def recognize_google(self, audio, **kwargs):
            self.google_audio = audio
            self.google_kwargs = kwargs
            return 'hello jarvis'

    jarvis = make_jarvis()
    jarvis.recognizer = Recognizer()
    jarvis.create_microphone = lambda: Source()
    jarvis.speak = lambda *_args, **_kwargs: None
    monkeypatch.setattr(assistant_module, 'sr', object())
    monkeypatch.setenv('JARVIS_LISTEN_TIMEOUT', '12')
    monkeypatch.setenv('JARVIS_PHRASE_TIME_LIMIT', 'None')
    monkeypatch.setenv('JARVIS_VOICE_LANG', 'en-GB')

    assert jarvis.listen() == 'hello jarvis'
    assert jarvis.recognizer.listen_kwargs == {'timeout': 12.0, 'phrase_time_limit': None}
    assert jarvis.recognizer.google_kwargs == {'language': 'en-GB'}
    assert jarvis.recognizer.pause_threshold == 0.45


def test_configure_voice_explains_windows_access_denied(monkeypatch):
    class SpeechEngineModule:
        @staticmethod
        def init():
            raise OSError('Access is denied.')

    jarvis = Jarvis.__new__(Jarvis)
    jarvis.voice_enabled = True
    jarvis.tts_engine = None
    jarvis.tts_voice_name = None
    jarvis.tts_error = None
    monkeypatch.setattr(assistant_module, 'pyttsx3', SpeechEngineModule)

    jarvis.configure_voice()

    assert jarvis.voice_enabled is False
    assert 'Windows denied access' in jarvis.tts_error
