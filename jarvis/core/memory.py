"""Structured local memory management for Jarvis."""

import json
import logging
from pathlib import Path
from threading import RLock

class MemoryManager:
    def __init__(self, data_file: Path):
        self.data_file = data_file
        self.lock = RLock()
        self.data = self._load_data()

    def _load_data(self):
        with self.lock:
            if self.data_file.exists():
                try:
                    return json.loads(self.data_file.read_text())
                except Exception:
                    logging.error("Failed to load memory data, using defaults")
            return {'events': [], 'reminders': [], 'action_log': [], 'facts': []}

    def save_data(self):
        with self.lock:
            self.data_file.write_text(json.dumps(self.data, indent=2))

    def add_fact(self, fact: str):
        with self.lock:
            self.data.setdefault('facts', []).append(fact)
            self.save_data()

    def list_facts(self):
        with self.lock:
            return self.data.get('facts', [])

    def clear_memories(self):
        with self.lock:
            self.data['facts'] = []
            self.save_data()

    def add_reminder(self, text: str, time: str):
        with self.lock:
            self.data.setdefault('reminders', []).append({'text': text, 'time': time, 'shown': False})
            self.save_data()

    def get_reminders(self):
        with self.lock:
            return self.data.get('reminders', [])
