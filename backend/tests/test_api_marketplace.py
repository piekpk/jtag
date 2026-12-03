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

def _create_priced_listing(client, headers, price, title="Priced winch"):
    return client.post(
        "/marketplace",
        files={"photo": ("winch.png", PNG_BYTES, "image/png")},
        data={"title": title,
              "description": "Works fine, upgraded to a bigger one.",
              "contact_info": "seller@example.com",
              "price": str(price)},
        headers=headers,
    )


def _favorite(client, headers, listing_id):
    return client.post(f"/marketplace/{listing_id}/favorite", headers=headers)


def _notifications(client, headers):
    r = client.get("/notifications", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["notifications"]


def _set_price(client, headers, listing_id, price):
    return client.post(f"/marketplace/{listing_id}/price",
                       json={"price": price}, headers=headers)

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

def test_price_drop_notifies_favoriter(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_priced_listing(client, b_headers, 400)
    listing_id = created.json()["id"]
    _favorite(client, a_headers, listing_id)
    r = _set_price(client, b_headers, listing_id, 350)
    assert r.status_code == 200, r.text
    drops = [n for n in _notifications(client, a_headers) if n["type"] == "price_drop"]
    assert len(drops) == 1
    assert drops[0]["body"] == "Price drop: $400 → $350"
    assert drops[0]["data"]["listing_id"] == listing_id


def test_price_increase_no_notification(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_priced_listing(client, b_headers, 400)
    listing_id = created.json()["id"]
    _favorite(client, a_headers, listing_id)
    assert _set_price(client, b_headers, listing_id, 450).status_code == 200
    drops = [n for n in _notifications(client, a_headers) if n["type"] == "price_drop"]
    assert drops == []


def test_unfavorited_buyer_no_notification(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_priced_listing(client, b_headers, 400)
    listing_id = created.json()["id"]
    _favorite(client, a_headers, listing_id)
    d = client.delete(f"/marketplace/{listing_id}/favorite", headers=a_headers)
    assert d.status_code == 200, d.text
    assert _set_price(client, b_headers, listing_id, 300).status_code == 200
    drops = [n for n in _notifications(client, a_headers) if n["type"] == "price_drop"]
    assert drops == []


def test_price_update_guards(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_priced_listing(client, b_headers, 400)
    listing_id = created.json()["id"]
    r = _set_price(client, a_headers, listing_id, 350)
    assert r.status_code == 403
    r = _set_price(client, b_headers, listing_id, -5)
    assert r.status_code == 400


def test_second_drop_alerts_again_with_new_baseline(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_priced_listing(client, b_headers, 400)
    listing_id = created.json()["id"]
    _favorite(client, a_headers, listing_id)
    _set_price(client, b_headers, listing_id, 350)
    _set_price(client, b_headers, listing_id, 300)
    drops = [n for n in _notifications(client, a_headers) if n["type"] == "price_drop"]
    assert len(drops) == 2
    assert drops[0]["body"] == "Price drop: $350 → $300"