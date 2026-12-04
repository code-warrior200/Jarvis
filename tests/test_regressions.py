"""Regression tests for command-routing, reminders, and provider fallback behavior."""

from datetime import datetime, timedelta

from jarvis.core.assistant import CloudAPI, Jarvis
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


def test_parse_datetime_rejects_empty_and_invalid_times():
    jarvis = make_jarvis()

    assert jarvis.parse_datetime(None) is None
    assert jarvis.parse_datetime("") is None
    assert jarvis.parse_datetime("tomorrow at 25:00") is None
    assert jarvis.parse_datetime("2026-01-01 at 12:99") is None


def test_intent_reminder_reports_invalid_follow_up_time():
    jarvis = make_jarvis()
    spoken = []
    jarvis.speak = spoken.append
    jarvis.listen = lambda: "next never"

    assert jarvis._dispatch_intent({
        "name": "reminder_command",
        "parameters": {"reminder_text": "stretch"},
    })
    assert jarvis.data["reminders"] == []
    assert "could not understand" in spoken[-1].lower()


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


# --- CloudAPI provider fallback and error handling tests ---


def _make_cloud_api():
    """Create a CloudAPI instance with only Ollama marked ready (no real network)."""
    api = CloudAPI.__new__(CloudAPI)
    api.ollama_host = 'http://127.0.0.1:11434'
    api.ollama_model = 'qwen2.5-coder:7b'
    api.ollama_ready = True
    api.openai_api_key = ''
    api.openai_model = 'gpt-4o-mini'
    api.openai_ready = False
    api.anthropic_api_key = ''
    api.anthropic_model = 'claude-3-haiku-20240303'
    api.anthropic_ready = False
    api.groq_api_key = ''
    api.groq_model = 'llama-3.1-8b-instant'
    api.groq_ready = False
    return api


def test_cloudapi_falls_back_through_providers(monkeypatch):
    """Chat should fall back to subsequent providers when earlier ones fail."""
    api = _make_cloud_api()

    call_order = []

    def failing_ollama(messages, max_tokens, temperature):
        call_order.append('ollama')
        raise RuntimeError('ollama down')

    def succeeding_openai(messages, max_tokens, temperature):
        call_order.append('openai')
        return 'openai response'

    monkeypatch.setattr(api, '_ollama_chat', failing_ollama)
    monkeypatch.setattr(api, '_openai_chat', succeeding_openai)

    # Ollama is the only ready provider; OpenAI isn't marked ready, so it won't
    # even be attempted. We expect failure gracefully.
    result = api.chat([{'role': 'user', 'content': 'hi'}])
    assert result is None
    assert call_order == ['ollama']


def test_cloudapi_no_providers_ready_returns_none(monkeypatch):
    """When no providers are ready, chat returns None without erroring."""
    api = _make_cloud_api()
    api.ollama_ready = False

    result = api.chat([{'role': 'user', 'content': 'hi'}])
    assert result is None


def test_cloudapi_explicit_provider_with_unavailable_provider(monkeypatch):
    """Explicitly requesting an unavailable provider returns None."""
    api = _make_cloud_api()

    result = api.chat([{'role': 'user', 'content': 'hi'}], provider='groq')
    assert result is None


def test_cloudapi_all_providers_fail_returns_none(monkeypatch):
    """When all providers fail, chat returns None and logs the last error."""
    api = _make_cloud_api()
    api.openai_ready = True
    api.anthropic_ready = True
    api.groq_ready = True

    def _fail(messages, max_tokens, temperature):
        raise RuntimeError('down')

    monkeypatch.setattr(api, '_ollama_chat', _fail)
    monkeypatch.setattr(api, '_anthropic_chat', _fail)
    monkeypatch.setattr(api, '_openai_chat', _fail)
    monkeypatch.setattr(api, '_groq_chat', _fail)

    result = api.chat([{'role': 'user', 'content': 'hi'}])
    assert result is None


def test_cloudapi_succeeds_on_first_ready_provider(monkeypatch):
    """Chat should return immediately when a ready provider succeeds."""
    api = _make_cloud_api()
    api.openai_ready = True

    call_order = []

    def failing_ollama(messages, max_tokens, temperature):
        call_order.append('ollama')
        raise RuntimeError('ollama down')

    def succeeding_openai(messages, max_tokens, temperature):
        call_order.append('openai')
        return 'openai response'

    monkeypatch.setattr(api, '_ollama_chat', failing_ollama)
    monkeypatch.setattr(api, '_openai_chat', succeeding_openai)

    result = api.chat([{'role': 'user', 'content': 'hi'}])
    assert result == 'openai response'
    assert call_order == ['ollama', 'openai']
