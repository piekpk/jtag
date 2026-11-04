"""Integration tests for user profiles: viewing, editing, permissions."""


def test_get_other_profile_ok(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    response = client.get(f"/users/{b_id}/profile", headers=a_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == b_id
    assert "settings" in body


def test_get_missing_user_404(client, user_a):
    _a_id, a_headers = user_a
    response = client.get("/users/999999/profile", headers=a_headers)
    assert response.status_code == 404


def test_patch_own_profile_saves_settings(client, user_a):
    a_id, a_headers = user_a
    response = client.patch(
        f"/users/{a_id}/profile",
        json={"settings": {"vehicleTitle": "Trail Tester"}},
        headers=a_headers,
    )
    assert response.status_code == 200, response.text
    check = client.get(f"/users/{a_id}/profile", headers=a_headers)
    assert check.json()["settings"]["vehicleTitle"] == "Trail Tester"


def test_patch_other_profile_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    response = client.patch(
        f"/users/{b_id}/profile",
        json={"settings": {"vehicleTitle": "Not Mine"}},
        headers=a_headers,
    )
    assert response.status_code == 403


def test_patch_profane_vehicle_title_400(client, user_a):
    a_id, a_headers = user_a
    response = client.patch(
        f"/users/{a_id}/profile",
        json={"settings": {"vehicleTitle": "shit wagon"}},
        headers=a_headers,
    )
    assert response.status_code == 400


def test_patch_oversized_owner_name_400(client, user_a):
    a_id, a_headers = user_a
    response = client.patch(
        f"/users/{a_id}/profile",
        json={"settings": {"ownerName": "x" * 31}},
        headers=a_headers,
    )
    assert response.status_code == 400


# Story 1.8: privacy toggle — a private profile is locked to peers.


def _set_private(client, user_id, headers, value):
    response = client.patch(
        f"/users/{user_id}/profile",
        json={"settings": {"vehicleTitle": "2021 Wrangler", "mods": [{"id": "m1", "category": "Suspension", "name": "Lift kit"}], "private": value}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
# Story 1.3: delete vehicle profile (rig data only, account survives).


def _setup_rig(client, user_id, headers):
    response = client.patch(
        f"/users/{user_id}/profile",
        json={"settings": {
            "ownerName": "Trail Tester",
            "vehicleTitle": "2021 Wrangler",
            "specs": {"engine": "2.0L"},
            "mods": [{"id": "m1", "category": "Suspension", "name": "Lift kit"}],
            "photos": ["photo1.jpg", "", "", ""],
            "coverPhoto": "cover.jpg",
        }},
        headers=headers,
    )
    assert response.status_code == 200, response.text


def test_private_profile_locked_to_peers(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    _set_private(client, a_id, a_headers, True)
    response = client.get(f"/users/{a_id}/profile", headers=b_headers)
    assert response.status_code == 403
    assert response.json()["detail"] == "This rig profile is private"
    # No modification data may leak in the locked response.
    assert "Lift kit" not in response.text


def test_private_profile_visible_to_owner(client, user_a):
    a_id, a_headers = user_a
    _set_private(client, a_id, a_headers, True)
    response = client.get(f"/users/{a_id}/profile", headers=a_headers)
    assert response.status_code == 200, response.text
    assert response.json()["settings"].get("private") is True
    assert response.json()["settings"]["mods"] == [{"id": "m1", "category": "Suspension", "name": "Lift kit"}]


def test_public_profile_visible_to_peers(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    _set_private(client, a_id, a_headers, False)
    response = client.get(f"/users/{a_id}/profile", headers=b_headers)
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["mods"] == [{"id": "m1", "category": "Suspension", "name": "Lift kit"}]
# Story 1.4: structured per-item mods by category.


def _patch_mods(client, user_id, headers, mods):
    return client.patch(
        f"/users/{user_id}/profile",
        json={"settings": {"mods": mods}},
        headers=headers,
    )
# Story 1.2: profile-photo validation (JPG/PNG only, strict 5MB limit).
# Format is checked from magic bytes, so a renamed file must not pass.

_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
_GIF = b"GIF89a" + b"\x00" * 100
_PDF = b"%PDF-1.4" + b"\x00" * 100
_PHOTO_LIMIT = 5 * 1024 * 1024


def _upload_photo(client, user_id, headers, filename, data, content_type):
    return client.post(
        f"/users/{user_id}/profile-picture",
        files={"file": (filename, data, content_type)},
        headers=headers,
    )


def test_add_structured_mod_ok(client, user_a):
    a_id, a_headers = user_a
    response = _patch_mods(client, a_id, a_headers, [
        {"id": "m1", "category": "Suspension", "name": "2-inch lift kit"},
    ])
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["mods"] == [
        {"id": "m1", "category": "Suspension", "name": "2-inch lift kit"},
    ]


def test_mod_missing_id_assigned(client, user_a):
    a_id, a_headers = user_a
    response = _patch_mods(client, a_id, a_headers, [
        {"category": "Armor", "name": "Steel bumper"},
    ])
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["mods"][0]["id"]


def test_mod_name_over_100_rejected(client, user_a):
    a_id, a_headers = user_a
    response = _patch_mods(client, a_id, a_headers, [
        {"id": "m1", "category": "Suspension", "name": "x" * 101},
    ])
    assert response.status_code == 400


def test_mod_unknown_category_rejected(client, user_a):
    a_id, a_headers = user_a
    response = _patch_mods(client, a_id, a_headers, [
        {"id": "m1", "category": "Warp Drive", "name": "Flux capacitor"},
    ])
    assert response.status_code == 400


def test_mod_string_rejected(client, user_a):
    a_id, a_headers = user_a
    response = _patch_mods(client, a_id, a_headers, "Lift kit")
    assert response.status_code == 400


def test_mod_peer_patch_403(client, user_a, user_b):
    a_id, _a_headers = user_a
    b_id, b_headers = user_b
    response = _patch_mods(client, a_id, b_headers, [
        {"id": "m1", "category": "Suspension", "name": "2-inch lift kit"},
    ])
    assert response.status_code == 403
def test_upload_valid_jpg_ok(client, user_a):
    a_id, a_headers = user_a
    response = _upload_photo(client, a_id, a_headers, "rig.jpg", _JPEG, "image/jpeg")
    assert response.status_code == 200, response.text
    assert response.json()["url"].endswith(".jpg")


def test_upload_valid_png_ok(client, user_a):
    a_id, a_headers = user_a
    response = _upload_photo(client, a_id, a_headers, "rig.png", _PNG, "image/png")
    assert response.status_code == 200, response.text
    assert response.json()["url"].endswith(".png")


def test_upload_gif_rejected(client, user_a):
    a_id, a_headers = user_a
    response = _upload_photo(client, a_id, a_headers, "rig.gif", _GIF, "image/gif")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid file format. Please upload a JPG or PNG"


def test_upload_pdf_rejected(client, user_a):
    a_id, a_headers = user_a
    response = _upload_photo(client, a_id, a_headers, "rig.pdf", _PDF, "application/pdf")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid file format. Please upload a JPG or PNG"


def test_upload_renamed_pdf_rejected(client, user_a):
    # Extension alone must not pass: a PDF renamed to .jpg is still a PDF.
    a_id, a_headers = user_a
    response = _upload_photo(client, a_id, a_headers, "rig.jpg", _PDF, "image/jpeg")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid file format. Please upload a JPG or PNG"


def test_upload_over_5mb_rejected(client, user_a):
    a_id, a_headers = user_a
    big = b"\xff\xd8\xff\xe0" + b"\x00" * _PHOTO_LIMIT
    response = _upload_photo(client, a_id, a_headers, "rig.jpg", big, "image/jpeg")
    assert response.status_code == 400
    assert response.json()["detail"] == "File size exceeds 5MB limit"


def test_upload_exactly_5mb_ok(client, user_a):
    a_id, a_headers = user_a
    exact = b"\xff\xd8\xff\xe0" + b"\x00" * (_PHOTO_LIMIT - 4)
    response = _upload_photo(client, a_id, a_headers, "rig.jpg", exact, "image/jpeg")
    assert response.status_code == 200, response.text
def test_delete_own_rig_clears_vehicle_only(client, user_a):
    a_id, a_headers = user_a
    _setup_rig(client, a_id, a_headers)
    response = client.delete(f"/users/{a_id}/rig", headers=a_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    for key in ("vehicleTitle", "specs", "mods", "photos", "coverPhoto"):
        assert key not in body["settings"]
    assert body["profile_picture_url"] is None
    # The account itself survives with its identity intact.
    check = client.get(f"/users/{a_id}/profile", headers=a_headers)
    assert check.status_code == 200
    assert check.json()["settings"].get("ownerName") == "Trail Tester"
    assert check.json()["email"]


def test_delete_rig_drops_photo_reactions(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    _setup_rig(client, a_id, a_headers)
    react = client.post(f"/users/{a_id}/photos/0/react", json={"emoji": "like"}, headers=b_headers)
    assert react.status_code == 200, react.text
    response = client.delete(f"/users/{a_id}/rig", headers=a_headers)
    assert response.status_code == 200, response.text
    reactions = client.get(f"/users/{a_id}/photos/reactions", headers=b_headers)
    assert reactions.status_code == 200, reactions.text
    assert reactions.json()["counts"] == {}


def test_delete_other_rig_403(client, user_a, user_b):
    a_id, _a_headers = user_a
    b_id, b_headers = user_b
    response = client.delete(f"/users/{a_id}/rig", headers=b_headers)
    assert response.status_code == 403


def test_delete_rig_unauthenticated_401(client, user_a):
    a_id, _a_headers = user_a
    response = client.delete(f"/users/{a_id}/rig")
    assert response.status_code == 401
