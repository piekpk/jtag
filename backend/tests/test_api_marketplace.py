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

def _save_search(client, headers, query="winch", category="All"):
    return client.post("/marketplace/saved-searches",
                       json={"query": query, "category": category}, headers=headers)


def _notifications(client, headers):
    r = client.get("/notifications", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["notifications"]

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

def test_save_and_list_saved_search(client, user_a):
    _a_id, a_headers = user_a
    r = _save_search(client, a_headers, query="35-inch tires", category="Wheels & Tires")
    assert r.status_code == 200, r.text
    assert r.json()["query"] == "35-inch tires"
    assert r.json()["category"] == "Wheels & Tires"
    lst = client.get("/marketplace/saved-searches", headers=a_headers)
    assert lst.status_code == 200
    assert [s["id"] for s in lst.json()["saved_searches"]] == [r.json()["id"]]


def test_saved_search_match_notifies_buyer(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    _save_search(client, b_headers, query="winch")
    created = _create_listing(client, a_headers, title="Used winch")
    notes = _notifications(client, b_headers)
    match = [n for n in notes if n["type"] == "saved_search_match"]
    assert len(match) == 1
    assert match[0]["data"]["listing_id"] == created.json()["id"]


def test_saved_search_category_mismatch_no_notification(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    _save_search(client, b_headers, query="tires", category="Wheels & Tires")
    _create_listing(client, a_headers, title="35-inch tires")
    notes = _notifications(client, b_headers)
    assert [n for n in notes if n["type"] == "saved_search_match"] == []


def test_deleted_saved_search_no_notification(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    saved = _save_search(client, b_headers, query="winch")
    d = client.delete(f"/marketplace/saved-searches/{saved.json()['id']}", headers=b_headers)
    assert d.status_code == 200, d.text
    _create_listing(client, a_headers, title="Used winch")
    notes = _notifications(client, b_headers)
    assert [n for n in notes if n["type"] == "saved_search_match"] == []


def test_saved_searches_are_private(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    saved = _save_search(client, a_headers, query="winch")
    lst = client.get("/marketplace/saved-searches", headers=b_headers)
    assert lst.json()["saved_searches"] == []
    d = client.delete(f"/marketplace/saved-searches/{saved.json()['id']}", headers=b_headers)
    assert d.status_code == 403