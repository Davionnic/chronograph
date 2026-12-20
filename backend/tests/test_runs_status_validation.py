"""Tests for status query validation on GET /api/v1/runs."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_list_runs_rejects_unknown_status(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/runs?status=not_a_status")
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_list_runs_accepts_valid_status(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/runs?status=succeeded")
    assert response.status_code == 200
    assert isinstance(response.json(), list)
