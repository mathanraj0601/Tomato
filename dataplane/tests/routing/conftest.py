from unittest.mock import AsyncMock

import pytest


@pytest.fixture(autouse=True)
def mock_history_store(monkeypatch):
    monkeypatch.setattr("app.routes.chat.start_request", AsyncMock())
    monkeypatch.setattr("app.routes.chat.finish_request", AsyncMock())
