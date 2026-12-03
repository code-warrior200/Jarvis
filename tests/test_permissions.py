"""Unit tests for Jarvis permissions and tools modules."""

from jarvis.core.permissions import PermissionTier, get_permission_tier

def test_jarvis_permission_check(monkeypatch):
    from jarvis.core.assistant import Jarvis

    jarvis = Jarvis.__new__(Jarvis)
    jarvis.speak = lambda _text: None

    # Mock confirmation request
    called_confirm = []
    def mock_confirmation(action):
        called_confirm.append(action)
        return False # Cancel
    jarvis.request_confirmation = mock_confirmation

    intent = {"name": "close_app", "parameters": {"app_name": "notepad"}}

    # Should return True (handled) without calling close_app (mocked close_app not called)
    assert jarvis._dispatch_intent(intent) is True
    assert "close app" in called_confirm

