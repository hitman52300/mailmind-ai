"""Conversation memory for follow-up questions (stored per user and session in the DB)."""
from __future__ import annotations

import re

from backend.database.repository import Repository

FOLLOW_UP = re.compile(r"^(and|what about|how about|also|then|when is it|when is that|where|what time|is it|"
                       r"which one|tell me more|more details|and the|what's the deadline|the second|the first)\b|\b(it|that|this one|those|them)\b",
                       re.I)


class ConversationMemory:
    def __init__(self, repo: Repository, session_id: str, window: int = 6):
        self.repo = repo
        self.session_id = session_id
        self.window = window

    def history(self) -> list[tuple[str, str]]:
        return [(m.role, m.content) for m in self.repo.chat_history(self.session_id, self.window * 2)]

    def last_user_question(self) -> str:
        for role, content in reversed(self.history()):
            if role == "user":
                return content
        return ""

    def contextualize(self, question: str) -> str:
        """Expand short follow-ups ("and the OS exam?", "when is it?") with the previous question."""
        prev = self.last_user_question()
        if prev and len(question.split()) <= 7 and FOLLOW_UP.search(question):
            # keep the previous request's intent, but the new question's subject comes first
            return f"{question} (follow-up to: {prev})"
        return question

    @staticmethod
    def focus(effective: str) -> str:
        """The user's own new words of a contextualised follow-up."""
        return effective.split(" (follow-up to: ")[0]

    def save(self, question: str, answer: str, metadata: dict) -> None:
        self.repo.add_chat(self.session_id, "user", question)
        self.repo.add_chat(self.session_id, "assistant", answer, metadata)
