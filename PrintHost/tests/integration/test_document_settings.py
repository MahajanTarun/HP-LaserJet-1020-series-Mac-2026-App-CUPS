from __future__ import annotations

from tests.support import create_draft, quote, session_state, upload_pdf


def set_settings(client, token: str, **overrides) -> dict:
    payload = {
        "copies": 1,
        "pageRange": "all",
        "orientation": "auto",
        "media": "A4",
        "color": "bw",
        "duplex": "none",
        "collate": False,
        "fitToPage": True,
        "quality": "normal",
        "preset": "default",
    }
    payload.update(overrides)
    response = client.put(f"/api/v1/sessions/{token}/settings", json=payload)
    assert response.status_code == 200, response.text
    return response.json()["printSettings"]


def set_document_settings(client, token: str, ordinal: int, **overrides) -> dict:
    payload = {
        "copies": 1,
        "pageRange": "all",
        "orientation": "auto",
        "media": "A4",
        "color": "bw",
        "duplex": "none",
        "collate": False,
        "fitToPage": True,
        "quality": "normal",
        "preset": "default",
    }
    payload.update(overrides)
    response = client.put(
        f"/api/v1/sessions/{token}/documents/{ordinal}/settings", json=payload
    )
    assert response.status_code == 200, response.text
    return response.json()["printSettings"]


def test_documents_can_override_the_session_settings(make_app) -> None:
    client, _ctx = make_app()
    token = create_draft(client)
    first = upload_pdf(client, token, pages=3)
    second = upload_pdf(client, token, pages=2)

    # Session default: page 1 only, one copy.
    set_settings(client, token, pageRange="1", copies=1)

    # Document 1 selects all three pages, two copies; document 2 keeps the default.
    saved = set_document_settings(client, token, first["ordinal"], pageRange="all", copies=2)
    assert saved["copies"] == 2

    state = session_state(client, token)
    by_ordinal = {doc["ordinal"]: doc for doc in state["documents"]}
    assert by_ordinal[first["ordinal"]]["hasCustomSettings"] is True
    assert by_ordinal[second["ordinal"]]["hasCustomSettings"] is False
    assert by_ordinal[first["ordinal"]]["printSettings"]["copies"] == 2
    assert by_ordinal[first["ordinal"]]["printSettings"]["pageRange"] == "all"
    assert by_ordinal[second["ordinal"]]["printSettings"]["pageRange"] == "1"

    # 3 pages x 2 copies + 1 page x 1 copy = 7 billing pages at 500 minor = 3500.
    priced = quote(client, token)
    assert priced["totalMinor"] == 3500

    # Clearing the override falls back to the session default: 1 + 1 = 2 pages.
    cleared = client.delete(
        f"/api/v1/sessions/{token}/documents/{first['ordinal']}/settings"
    )
    assert cleared.status_code == 204
    state = session_state(client, token)
    by_ordinal = {doc["ordinal"]: doc for doc in state["documents"]}
    assert by_ordinal[first["ordinal"]]["hasCustomSettings"] is False
    assert by_ordinal[first["ordinal"]]["printSettings"]["copies"] == 1
    assert quote(client, token)["totalMinor"] == 1000


def test_per_document_settings_are_validated_and_locked(make_app) -> None:
    client, _ctx = make_app()
    token = create_draft(client)
    doc = upload_pdf(client, token, pages=2)

    rejected = client.put(
        f"/api/v1/sessions/{token}/documents/{doc['ordinal']}/settings",
        json={
            "copies": 1,
            "pageRange": "all",
            "orientation": "auto",
            "media": "A3",
            "color": "bw",
            "duplex": "none",
            "collate": False,
            "fitToPage": True,
            "quality": "normal",
            "preset": "default",
        },
    )
    assert rejected.status_code == 422

    missing = client.put(
        f"/api/v1/sessions/{token}/documents/99/settings",
        json={
            "copies": 1,
            "pageRange": "all",
            "orientation": "auto",
            "media": "A4",
            "color": "bw",
            "duplex": "none",
            "collate": False,
            "fitToPage": True,
            "quality": "normal",
            "preset": "default",
        },
    )
    assert missing.status_code == 404
