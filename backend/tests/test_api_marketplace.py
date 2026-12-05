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

def _edit_data(**overrides):
    """
    Helper function to generate default data for editing a listing.
    Allows overriding specific fields using the `overrides` parameter.
    """
    data = {
        "title": "Used winch (edited)",
        "description": "Works fine, upgraded to a bigger one.",
        "contact_info": "seller@example.com",
        "price": "125",
    }
    data.update(overrides)
    return data


def test_edit_own_listing_without_photo_keeps_photo(client, user_a):
    """
    Test that editing a listing without providing a new photo retains the existing photo.
    """
    _a_id, a_headers = user_a

    # Step 1: Create a listing with a photo
    created = _create_listing(client, a_headers)
    assert created.status_code == 200, created.text
    listing = created.json()
    listing_id = listing["id"]
    original_photo_url = listing["photo_url"]

    # Step 2: Edit the listing without providing a new photo
    edit_data = _edit_data()
    response = client.put(f"/marketplace/{listing_id}", headers=a_headers, data=edit_data)
    assert response.status_code == 200, response.text

    # Step 3: Verify that the photo remains unchanged
    updated_listing = response.json()
    assert updated_listing["photo_url"] == original_photo_url, "Photo URL should remain unchanged"
    assert updated_listing["title"] == edit_data["title"], "Title should be updated"
    assert updated_listing["description"] == edit_data["description"], "Description should be updated"
    assert updated_listing["contact_info"] == edit_data["contact_info"], "Contact info should be updated"
    assert updated_listing["price"] == float(edit_data["price"]), "Price should be updated"


def test_edit_other_users_listing_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Not yours")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.put(
        f"/marketplace/{listing_id}", data=_edit_data(), headers=b_headers
    )
    assert response.status_code == 403


def test_edit_missing_listing_404(client, user_a):
    _a_id, a_headers = user_a
    response = client.put(
        "/marketplace/999999", data=_edit_data(), headers=a_headers
    )
    assert response.status_code == 404


def test_edit_blank_title_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers)
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.put(
        f"/marketplace/{listing_id}",
        data=_edit_data(title="   "),
        headers=a_headers,
    )
    assert response.status_code == 400


def test_edit_sold_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers)
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    sold = client.post(f"/marketplace/{listing_id}/sold", headers=a_headers)
    assert sold.status_code == 200, sold.text
    response = client.put(
        f"/marketplace/{listing_id}", data=_edit_data(), headers=a_headers
    )
    assert response.status_code == 400


def test_edit_own_listing_with_new_photo_adds_photo(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers)
    assert created.status_code == 200, created.text
    listing = created.json()
    response = client.put(
        f"/marketplace/{listing['id']}",
        files=[("photos", ("new.png", PNG_BYTES, "image/png"))],
        data=_edit_data(),
        headers=a_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["photo_url"] == listing["photo_url"]  # cover unchanged
    assert len(body["photo_urls"]) == 2
    assert body["photo_urls"][0] == listing["photo_url"]


def _photo_files(count):
    return [("photos", (f"p{i}.png", PNG_BYTES, "image/png")) for i in range(count)]


def _create_data(**overrides):
    data = {
        "title": "Used winch",
        "description": "Works fine, upgraded to a bigger one.",
        "contact_info": "seller@example.com",
        "price": "150",
    }
    data.update(overrides)
    return data


def test_create_listing_with_three_photos(client, user_a):
    _a_id, a_headers = user_a
    response = client.post(
        "/marketplace", files=_photo_files(3), data=_create_data(), headers=a_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["photo_urls"]) == 3
    assert body["photo_url"] == body["photo_urls"][0]
    fetched = client.get(f"/marketplace/{body['id']}", headers=a_headers)
    assert len(fetched.json()["photo_urls"]) == 3


def test_create_listing_with_six_photos_400(client, user_a):
    _a_id, a_headers = user_a
    response = client.post(
        "/marketplace", files=_photo_files(6), data=_create_data(), headers=a_headers
    )
    assert response.status_code == 400
    assert "Maximum 5 photos per listing" in response.text


def test_create_listing_single_photo_has_one_photo_url(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["photo_urls"] == [body["photo_url"]]


def test_create_listing_rejects_non_image_among_photos(client, user_a):
    _a_id, a_headers = user_a
    files = [
        ("photos", ("a.png", PNG_BYTES, "image/png")),
        ("photos", ("b.txt", b"not an image", "text/plain")),
    ]
    response = client.post(
        "/marketplace", files=files, data=_create_data(), headers=a_headers
    )
    assert response.status_code == 400


def test_edit_cannot_exceed_five_photos(client, user_a):
    _a_id, a_headers = user_a
    created = client.post(
        "/marketplace", files=_photo_files(5), data=_create_data(), headers=a_headers
    )
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.put(
        f"/marketplace/{listing_id}",
        files=_photo_files(1),
        data=_edit_data(),
        headers=a_headers,
    )
    assert response.status_code == 400
    assert "Maximum 5 photos per listing" in response.text