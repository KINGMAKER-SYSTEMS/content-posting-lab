"""
Smoke tests for FastAPI backend.
Verifies basic app startup and health endpoints.
"""

import pytest


@pytest.mark.asyncio
async def test_app_startup(sync_client):
    """Test that the app starts without errors."""
    response = sync_client.get("/api/health")
    assert response.status_code == 200


def test_public_health_exposes_generate_path_status(sync_client, monkeypatch):
    import app as app_module

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "off")
    response = sync_client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["generate_path"] == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }

    monkeypatch.setattr(
        app_module.backend_order,
        "generate_path_status",
        lambda: {
            "default_engine": "comfyui",
            "replicate_fallback_enabled": True,
            "comfyui_available": False,
        },
    )

    response = sync_client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["generate_path"] == {
        "default_engine": "comfyui",
        "replicate_fallback_enabled": True,
        "comfyui_available": False,
    }


def test_public_health_generate_path_does_not_expose_comfyui_target(sync_client, monkeypatch):
    from providers import backend_order, base

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", "http://secret-host.test:8188")
    backend_order.reset()
    try:
        response = sync_client.get("/api/health")

        assert response.status_code == 200
        assert response.json()["generate_path"] == {
            "default_engine": "comfyui",
            "replicate_fallback_enabled": True,
            "comfyui_available": False,
        }
        assert "secret-host" not in response.text
        assert "http://secret-host.test:8188" not in response.text
    finally:
        backend_order.reset()


@pytest.mark.asyncio
@pytest.mark.parametrize("corrupt", [False, True])
async def test_public_health_only_exposes_budget_integrity(
    sync_client, monkeypatch, corrupt
):
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "generation_budget_status",
        lambda: {
            "day": "2026-10-04",
            "budgetUsd": 175.0,
            "spentUsd": 12.5,
            "remainingUsd": 162.5,
            "resetsAt": "2026-10-05T00:00:00Z",
            "corrupt": corrupt,
        },
    )

    response = sync_client.get("/api/health")

    assert response.status_code == 200
    budget = response.json()["generation_budget"]
    assert budget == {"corrupt": corrupt}
    assert not {"day", "budgetUsd", "spentUsd", "remainingUsd", "resetsAt"} & set(
        budget
    )


@pytest.mark.asyncio
async def test_api_docs(sync_client):
    """Test that OpenAPI docs are available."""
    response = sync_client.get("/docs")
    assert response.status_code == 200
    assert "swagger" in response.text.lower()
