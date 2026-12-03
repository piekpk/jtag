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

def _set_user_location(user_id, lat, lng, discoverable=True):
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.latitude = lat
        u.longitude = lng
        s = dict(u.settings or {})
        s["discoverable"] = discoverable
        u.settings = s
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

def test_feed_distance_miles_for_nearby_seller(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    _set_user_location(a_id, 40.174, -75.0)
    created = _create_listing(client, a_headers, title="Distance winch")
    assert created.status_code == 200, created.text
    response = client.get("/marketplace", headers=b_headers,
                          params={"lat": 40.0, "lng": -75.0})
    assert response.status_code == 200, response.text
    mine = [x for x in response.json()["listings"] if x["id"] == created.json()["id"]]
    assert len(mine) == 1
    assert mine[0]["location_hidden"] is False
    assert mine[0]["distance_miles"] == 12


def test_feed_location_hidden_when_seller_not_discoverable(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    _set_user_location(a_id, 40.174, -75.0, discoverable=False)
    created = _create_listing(client, a_headers, title="Hidden winch")
    assert created.status_code == 200, created.text
    response = client.get("/marketplace", headers=b_headers,
                          params={"lat": 40.0, "lng": -75.0})
    mine = [x for x in response.json()["listings"] if x["id"] == created.json()["id"]]
    assert len(mine) == 1
    assert mine[0]["location_hidden"] is True
    assert mine[0]["distance_miles"] is None


def test_feed_no_distance_without_buyer_location(client, user_a):
    a_id, a_headers = user_a
    _set_user_location(a_id, 40.174, -75.0)
    created = _create_listing(client, a_headers, title="No coords winch")
    assert created.status_code == 200, created.text
    response = client.get("/marketplace", headers=a_headers)
    mine = [x for x in response.json()["listings"] if x["id"] == created.json()["id"]]
    assert len(mine) == 1
    assert mine[0]["location_hidden"] is False
    assert mine[0]["distance_miles"] is None