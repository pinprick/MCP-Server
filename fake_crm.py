from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class FakeCRMUser:
    id: str
    name: str
    email: str
    platform: str
    appVersion: str
    plan: str
    accountStatus: str


@dataclass(frozen=True)
class FakeCRMTicket:
    id: str
    userId: str
    title: str
    text: str
    status: str
    category: str
    priority: str


class FakeCRMRepository:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.users_path = base_dir / "users.json"
        self.tickets_path = base_dir / "tickets.json"

    def get_user_by_id(self, user_id: str) -> FakeCRMUser | None:
        users = self._load_users()
        return users.get(user_id)

    def get_ticket_by_id(self, ticket_id: str) -> FakeCRMTicket | None:
        tickets = self._load_tickets()
        return tickets.get(ticket_id)

    def get_support_context(self, user_id: str, ticket_id: str) -> dict:
        user = self.get_user_by_id(user_id)
        ticket = self.get_ticket_by_id(ticket_id)

        ticket_matches_user = None
        warnings: list[str] = []

        if user is None:
            warnings.append(f"User '{user_id}' was not found in fake CRM.")
        if ticket is None:
            warnings.append(f"Ticket '{ticket_id}' was not found in fake CRM.")

        if user is not None and ticket is not None:
            ticket_matches_user = ticket.userId == user.id
            if not ticket_matches_user:
                warnings.append(
                    f"Ticket '{ticket.id}' belongs to user '{ticket.userId}', not '{user.id}'."
                )

        return {
            "user": asdict(user) if user else None,
            "ticket": asdict(ticket) if ticket else None,
            "consistency": {
                "ticketMatchesUser": ticket_matches_user,
            },
            "warnings": warnings,
        }

    def _load_users(self) -> dict[str, FakeCRMUser]:
        raw_users = self._load_json(self.users_path)
        users: dict[str, FakeCRMUser] = {}
        for item in raw_users:
            user = FakeCRMUser(**item)
            users[user.id] = user
        return users

    def _load_tickets(self) -> dict[str, FakeCRMTicket]:
        raw_tickets = self._load_json(self.tickets_path)
        tickets: dict[str, FakeCRMTicket] = {}
        for item in raw_tickets:
            ticket = FakeCRMTicket(**item)
            tickets[ticket.id] = ticket
        return tickets

    def _load_json(self, path: Path) -> list[dict]:
        if not path.exists():
            raise ValueError(f"Fake CRM data file is missing: {path}")

        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Fake CRM data file has invalid JSON: {path}") from exc
