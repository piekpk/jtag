"""Integration tests for marketplace listings: create and delete."""

import base64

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

def _age_user(user_id, days):
    from datetime import datetime, timedelta
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.created_at = datetime.utcnow() - timedelta(days=days)
        db.commit()
    finally:
        db.close()


def _set_banned(user_id, banned=True):
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.is_banned = banned
        db.commit()
    finally:
        db.close()


def _sell_one(client, headers, title="Sold winch"):
    created = _create_listing(client, headers, title=title)
    listing_id = created.json()["id"]
    r = client.post(f"/marketplace/{listing_id}/sold", headers=headers)
    assert r.status_code == 200, r.text
    return listing_id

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

def test_verified_seller_badge_shows(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 100)
    _sell_one(client, b_headers)
    created = _create_listing(client, b_headers, title="Verified winch")
    assert created.json()["seller_verified"] is True
    feed = client.get("/marketplace", headers=a_headers)
    row = [x for x in feed.json()["listings"] if x["id"] == created.json()["id"]][0]
    assert row["seller_verified"] is True


def test_young_seller_no_badge(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 10)
    _sell_one(client, b_headers)
    created = _create_listing(client, b_headers, title="Young seller winch")
    assert created.json()["seller_verified"] is False


def test_old_seller_without_sale_no_badge(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 100)
    created = _create_listing(client, b_headers, title="Unsold winch")
    assert created.json()["seller_verified"] is False


def test_banned_seller_loses_badge(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 100)
    _sell_one(client, b_headers)
    created = _create_listing(client, b_headers, title="Flagged winch")
    assert created.json()["seller_verified"] is True
    _set_banned(b_id, True)
    r = client.get(f"/marketplace/{created.json()['id']}", headers=a_headers)
    assert r.status_code == 200, r.text
    assert r.json()["seller_verified"] is False