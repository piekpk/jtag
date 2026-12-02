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

def _age_listing(listing_id, days):
    import main
    from datetime import datetime, timedelta

    from models import MarketListing

    db = main.SessionLocal()
    try:
        listing = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
        listing.created_at = datetime.utcnow() - timedelta(days=days)
        db.commit()
    finally:
        db.close()


def _feed_ids(client, headers, **params):
    response = client.get("/marketplace", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [l["id"] for l in response.json()["listings"]]


def test_expired_listing_hidden_from_feed(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Old bumper")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    assert listing_id not in _feed_ids(client, b_headers)


def test_listing_29_days_still_in_feed(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Fresh-ish bumper")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 29)
    assert listing_id in _feed_ids(client, b_headers)


def test_expired_listing_still_in_my_listings(client, user_a):
    a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="My old bumper")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    ids = _feed_ids(client, a_headers, seller_id=a_id,
                    include_sold="true", include_expired="true")
    assert listing_id in ids


def test_repost_expired_listing_reactivates(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Repost me")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    assert listing_id not in _feed_ids(client, b_headers)
    response = client.post(f"/marketplace/{listing_id}/repost", headers=a_headers)
    assert response.status_code == 200, response.text
    assert response.json()["id"] == listing_id
    assert listing_id in _feed_ids(client, b_headers)


def test_repost_active_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="Still active")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.post(f"/marketplace/{listing_id}/repost", headers=a_headers)
    assert response.status_code == 400


def test_repost_other_users_listing_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Not yours to repost")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    response = client.post(f"/marketplace/{listing_id}/repost", headers=b_headers)
    assert response.status_code == 403


def test_repost_sold_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="Sold and old")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    sold = client.post(f"/marketplace/{listing_id}/sold", headers=a_headers)
    assert sold.status_code == 200, sold.text
    _age_listing(listing_id, 31)
    response = client.post(f"/marketplace/{listing_id}/repost", headers=a_headers)
    assert response.status_code == 400