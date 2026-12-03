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

def test_radius_filter_keeps_near_drops_far(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    _set_user_location(a_id, 40.174, -75.0)
    _set_user_location(b_id, 40.507, -75.0)
    near = _create_listing(client, a_headers, title="Near winch")
    far = _create_listing(client, b_headers, title="Far winch")
    assert near.status_code == 200 and far.status_code == 200
    r = client.get("/marketplace", headers=a_headers,
                   params={"lat": 40.0, "lng": -75.0, "radius_miles": 25})
    ids = [x["id"] for x in r.json()["listings"]]
    assert near.json()["id"] in ids
    assert far.json()["id"] not in ids


def test_radius_filter_empty_when_nothing_inside(client, user_a):
    a_id, a_headers = user_a
    _set_user_location(a_id, 40.174, -75.0)
    created = _create_listing(client, a_headers, title="Twelve mile winch")
    assert created.status_code == 200, created.text
    r = client.get("/marketplace", headers=a_headers,
                   params={"lat": 40.0, "lng": -75.0, "radius_miles": 5})
    assert r.json()["listings"] == []
    assert r.json()["total"] == 0


def test_no_radius_returns_all_regardless_of_distance(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    _set_user_location(a_id, 40.174, -75.0)
    _set_user_location(b_id, 40.507, -75.0)
    near = _create_listing(client, a_headers, title="Near bumper")
    far = _create_listing(client, b_headers, title="Far bumper")
    r = client.get("/marketplace", headers=a_headers)
    ids = [x["id"] for x in r.json()["listings"]]
    assert near.json()["id"] in ids
    assert far.json()["id"] in ids


def test_radius_filter_excludes_hidden_seller(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    _set_user_location(b_id, 40.05, -75.0, discoverable=False)
    hidden = _create_listing(client, b_headers, title="Hidden winch")
    assert hidden.status_code == 200, hidden.text
    r = client.get("/marketplace", headers=a_headers,
                   params={"lat": 40.0, "lng": -75.0, "radius_miles": 50})
    ids = [x["id"] for x in r.json()["listings"]]
    assert hidden.json()["id"] not in ids

def test_radius_filter_excludes_seller_without_location(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    no_loc = _create_listing(client, b_headers, title="No location winch")
    assert no_loc.status_code == 200, no_loc.text
    r = client.get("/marketplace", headers=a_headers,
                   params={"lat": 40.0, "lng": -75.0, "radius_miles": 50})
    ids = [x["id"] for x in r.json()["listings"]]
    assert no_loc.json()["id"] not in ids