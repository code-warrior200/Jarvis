"""Unit tests for Jarvis memory management module."""

from jarvis.core.memory import MemoryManager

def test_memory_manager_crud(tmp_path):
    data_file = tmp_path / "test_data.json"
    manager = MemoryManager(data_file)

    assert manager.list_facts() == []
    manager.add_fact("User prefers dark mode")
    assert manager.list_facts() == ["User prefers dark mode"]

    manager.clear_memories()
    assert manager.list_facts() == []
