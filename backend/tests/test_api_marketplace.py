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

def _create_sold(client, headers, price, category="Wheels & Tires", age_days=0):
    r = client.post(
        "/marketplace",
        headers=headers,
        data={"title": "Sold item", "price": str(price),
              "description": "d", "contact_info": "c", "category": category},
        files={"photo": ("p.png", PNG_BYTES, "image/png")},
    )
    assert r.status_code == 200, r.text
    listing_id = r.json()["id"]
    if age_days:
        from datetime import datetime, timedelta
        from main import SessionLocal
        from models import MarketListing
        db = SessionLocal()
        try:
            l = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
            l.created_at = datetime.utcnow() - timedelta(days=age_days)
            db.commit()
        finally:
            db.close()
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

def test_price_history_not_enough_data(client, user_a):
    _a_id, a_headers = user_a
    for p in (100, 200, 300):
        _create_sold(client, a_headers, p, category="Lighting")
    r = client.get("/marketplace/price-history",
                   params={"category": "Lighting"}, headers=a_headers)
    d = r.json()
    assert d["count"] == 3
    assert d["enough_data"] is False
    assert d["median"] is None
    assert d["min"] is None
    assert d["max"] is None


def test_price_history_excludes_old_sales(client, user_a):
    _a_id, a_headers = user_a
    for p in (100, 200, 300, 400, 500):
        _create_sold(client, a_headers, p, category="Recovery", age_days=100)
    r = client.get("/marketplace/price-history",
                   params={"category": "Recovery"}, headers=a_headers)
    d = r.json()
    assert d["count"] == 0
    assert d["enough_data"] is False


def test_price_history_category_isolated_and_anonymous(client, user_a):
    _a_id, a_headers = user_a
    for p in (100, 200, 300, 400, 500):
        _create_sold(client, a_headers, p, category="Interior")
    r = client.get("/marketplace/price-history",
                   params={"category": "Exterior"}, headers=a_headers)
    d = r.json()
    assert d["count"] == 0
    assert set(d.keys()) == {"category", "count", "enough_data",
                             "median", "min", "max"}

def test_price_history_median_and_range(client, user_a):
    _a_id, a_headers = user_a
    for p in (100, 200, 300, 400, 500):
        _create_sold(client, a_headers, p)
    r = client.get("/marketplace/price-history",
                   params={"category": "Wheels & Tires"}, headers=a_headers)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["count"] == 5
    assert d["enough_data"] is True
    assert d["median"] == 300
    assert d["min"] == 100
    assert d["max"] == 500