"""Tests for status query validation on GET /api/v1/approvals."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_list_approvals_rejects_unknown_status(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/approvals?status=unknown")
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("status_value", ["pending", "approved", "rejected", "cancelled"])
async def test_list_approvals_accepts_valid_status(
    api_client: AsyncClient, status_value: str
) -> None:
    response = await api_client.get(f"/api/v1/approvals?status={status_value}")
    assert response.status_code == 200
    assert isinstance(response.json(), list)
