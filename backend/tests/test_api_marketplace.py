"""Integration tests for marketplace listings: create and delete."""

import base64

from tests.api_helpers import signup_user

# 1x1 transparent PNG.
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _create_listing(client, headers, title="Used winch"):
    return client.post(
        "/marketplace",
        files={"photo": ("winch.png", PNG_BYTES, "image/png")},
        data={
            "title": title,
            "description": "Works fine, upgraded to a bigger one.",
            "contact_info": "seller@example.com",
            "price": "150",
        },
        headers=headers,
    )

def _report(client, headers, listing_id, reason="Scam", note=None):
    return client.post(f"/marketplace/{listing_id}/report",
                       json={"reason": reason, "note": note}, headers=headers)


def _make_admin(user_id):
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.is_admin = True
        db.commit()
    finally:
        db.close()

def test_create_listing_success(client, user_a):
    a_id, a_headers = user_a
    response = _create_listing(client, a_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Used winch"
    assert body["user_id"] == a_id


def test_create_listing_missing_title_400(client, user_a):
    _a_id, a_headers = user_a
    # Whitespace-only: reaches the handler, which strips it and rejects
    # the listing as missing its title (an empty field never gets there).
    response = _create_listing(client, a_headers, title="   ")
    assert response.status_code == 400


def test_create_listing_without_photo_rejected(client, user_a):
    _a_id, a_headers = user_a
    response = client.post(
        "/marketplace",
        data={"title": "No photo", "description": "d", "contact_info": "c"},
        headers=a_headers,
    )
    assert response.status_code in (400, 422)


def test_create_listing_unauthenticated_401(client):
    response = client.post(
        "/marketplace",
        files={"photo": ("winch.png", PNG_BYTES, "image/png")},
        data={"title": "T", "description": "d", "contact_info": "c"},
    )
    assert response.status_code == 401


def test_delete_own_listing(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="Delete me")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.delete(f"/marketplace/{listing_id}", headers=a_headers)
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True


def test_delete_other_users_listing_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Not yours")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.delete(f"/marketplace/{listing_id}", headers=b_headers)
    assert response.status_code == 403

def test_report_listing_records_flag(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Suspicious winch")
    listing_id = created.json()["id"]
    r = _report(client, a_headers, listing_id, reason="Scam", note="Too good to be true")
    assert r.status_code == 200, r.text
    assert r.json()["reported"] is True
    assert r.json()["report_count"] == 1
    assert r.json()["hidden"] is False


def test_report_listing_duplicate_blocked(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Duplicate flag winch")
    listing_id = created.json()["id"]
    first = _report(client, a_headers, listing_id)
    assert first.status_code == 200, first.text
    second = _report(client, a_headers, listing_id)
    assert second.status_code == 400
    assert second.json()["detail"] == "You've already reported this listing"


def test_report_listing_invalid_reason_400(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Bad reason winch")
    listing_id = created.json()["id"]
    r = _report(client, a_headers, listing_id, reason="Meh")
    assert r.status_code == 400


def test_listing_hidden_from_feed_after_three_reports(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Flagged winch")
    listing_id = created.json()["id"]
    _c_id, c_headers = signup_user(client)
    _d_id, d_headers = signup_user(client)
    assert _report(client, a_headers, listing_id).status_code == 200
    assert _report(client, c_headers, listing_id).status_code == 200
    third = _report(client, d_headers, listing_id)
    assert third.status_code == 200, third.text
    assert third.json()["report_count"] == 3
    assert third.json()["hidden"] is True
    feed = client.get("/marketplace", headers=a_headers)
    ids = [x["id"] for x in feed.json()["listings"]]
    assert listing_id not in ids


def test_admin_queue_shows_reports(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Queued winch")
    listing_id = created.json()["id"]
    r = _report(client, a_headers, listing_id, reason="Scam", note="Stolen photos")
    assert r.status_code == 200, r.text
    denied = client.get("/admin/marketplace/queue", headers=a_headers)
    assert denied.status_code == 403
    _make_admin(a_id)
    q = client.get("/admin/marketplace/queue", headers=a_headers)
    assert q.status_code == 200, q.text
    entry = [x for x in q.json()["listings"] if x["id"] == listing_id][0]
    assert entry["report_count"] == 1
    assert entry["reports"][0]["reason"] == "Scam"
    assert entry["reports"][0]["note"] == "Stolen photos"

def test_report_own_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="My own winch")
    r = _report(client, a_headers, created.json()["id"])
    assert r.status_code == 400