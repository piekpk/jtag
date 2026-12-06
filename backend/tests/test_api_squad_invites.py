"""Integration tests for squad invites (S3.1, #46):
POST /squads/{id}/invites, GET /invites, POST /invites/{id}/accept,
POST /invites/{id}/decline."""

from tests.api_helpers import signup_user, unique_name


def _make_squad(client, headers, **extra):
    response = client.post(
        "/squads", json={"name": unique_name("Invite Crew"), **extra},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _invite(client, headers, squad_id, user_id):
    return client.post(
        f"/squads/{squad_id}/invites", json={"user_id": user_id},
        headers=headers,
    )


# --- Create ---


def test_create_invite_success(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, _b_headers = user_b
    client.patch(
        f"/users/{a_id}/profile",
        json={"settings": {"ownerName": "Trail Boss"}},
        headers=a_headers,
    )
    squad = _make_squad(client, a_headers)
    response = _invite(client, a_headers, squad["id"], b_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["squad_id"] == squad["id"]
    assert body["squad_name"] == squad["name"]
    assert body["invited_user_id"] == b_id
    assert body["invited_by"] == a_id
    assert body["inviter_display_name"] == "Trail Boss"
    assert body["status"] == "pending"
    assert "email" not in body


def test_create_invite_by_plain_member(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    c_id, _c_headers = signup_user(client)
    squad = _make_squad(client, a_headers)
    joined = client.post(f"/squads/{squad['id']}/join", headers=b_headers)
    assert joined.status_code == 200, joined.text
    response = _invite(client, b_headers, squad["id"], c_id)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending"


def test_create_invite_unauthenticated_401(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    squad = _make_squad(client, a_headers)
    response = client.post(
        f"/squads/{squad['id']}/invites", json={"user_id": b_id}
    )
    assert response.status_code == 401


def test_create_invite_squad_not_found_404(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    response = _invite(client, a_headers, 999999999, b_id)
    assert response.status_code == 404


def test_create_invite_target_not_found_404(client, user_a):
    _a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    response = _invite(client, a_headers, squad["id"], 999999999)
    assert response.status_code == 404


def test_create_invite_non_member_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    c_id, _c_headers = signup_user(client)
    squad = _make_squad(client, a_headers)
    response = _invite(client, b_headers, squad["id"], c_id)
    assert response.status_code == 403


def test_create_invite_already_member_400(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, _b_headers = user_b
    squad = _make_squad(client, a_headers)
    response = _invite(client, a_headers, squad["id"], a_id)
    assert response.status_code == 400


def test_create_invite_duplicate_pending_400(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    squad = _make_squad(client, a_headers)
    first = _invite(client, a_headers, squad["id"], b_id)
    assert first.status_code == 200, first.text
    second = _invite(client, a_headers, squad["id"], b_id)
    assert second.status_code == 400


# --- Pending list (GET /invites) ---


def test_list_invites_shows_pending_with_squad_name(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    created = _invite(client, a_headers, squad["id"], b_id)
    assert created.status_code == 200, created.text
    response = client.get("/invites", headers=b_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == created.json()["id"]
    assert body[0]["squad_name"] == squad["name"]
    assert body[0]["status"] == "pending"


def test_list_invites_empty_for_non_invitee(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    response = client.get("/invites", headers=b_headers)
    assert response.status_code == 200, response.text
    assert response.json() == []


def test_list_invites_unauthenticated_401(client):
    response = client.get("/invites")
    assert response.status_code == 401


# --- Accept ---


def test_accept_invite_joins_squad(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    response = client.post(f"/invites/{invite['id']}/accept",
                           headers=b_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "accepted"
    detail = client.get(f"/squads/{squad['id']}", headers=b_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["my_role"] == "member"
    assert detail.json()["member_count"] == 2
    # The invite no longer shows as pending.
    pending = client.get("/invites", headers=b_headers)
    assert pending.json() == []


def test_accept_invite_to_private_squad(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers, is_private=True)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    response = client.post(f"/invites/{invite['id']}/accept",
                           headers=b_headers)
    assert response.status_code == 200, response.text
    detail = client.get(f"/squads/{squad['id']}", headers=b_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["my_role"] == "member"


def test_accept_invite_wrong_user_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    _c_id, c_headers = signup_user(client)
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    response = client.post(f"/invites/{invite['id']}/accept",
                           headers=c_headers)
    assert response.status_code == 403


def test_accept_invite_twice_400(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    first = client.post(f"/invites/{invite['id']}/accept", headers=b_headers)
    assert first.status_code == 200, first.text
    second = client.post(f"/invites/{invite['id']}/accept", headers=b_headers)
    assert second.status_code == 400


def test_accept_invite_not_found_404(client, user_a):
    _a_id, a_headers = user_a
    response = client.post("/invites/999999999/accept", headers=a_headers)
    assert response.status_code == 404


def test_accept_invite_unauthenticated_401(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    response = client.post(f"/invites/{invite['id']}/accept")
    assert response.status_code == 401


# --- Decline ---


def test_decline_invite_success(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    response = client.post(f"/invites/{invite['id']}/decline",
                           headers=b_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "declined"
    detail = client.get(f"/squads/{squad['id']}", headers=b_headers)
    assert detail.json()["my_role"] is None
    assert detail.json()["member_count"] == 1
    pending = client.get("/invites", headers=b_headers)
    assert pending.json() == []


def test_decline_invite_wrong_user_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    _c_id, c_headers = signup_user(client)
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    response = client.post(f"/invites/{invite['id']}/decline",
                           headers=c_headers)
    assert response.status_code == 403


def test_decline_then_accept_400(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    declined = client.post(f"/invites/{invite['id']}/decline",
                           headers=b_headers)
    assert declined.status_code == 200, declined.text
    response = client.post(f"/invites/{invite['id']}/accept",
                           headers=b_headers)
    assert response.status_code == 400


# --- Delete cleans up invites (Paul's #143 review) ---


def test_delete_squad_removes_pending_invites(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    invite = _invite(client, a_headers, squad["id"], b_id).json()
    # Sanity: the invite is pending for B before the delete.
    pending = client.get("/invites", headers=b_headers)
    assert pending.status_code == 200, pending.text
    assert [i["id"] for i in pending.json()] == [invite["id"]]
    deleted = client.delete(f"/squads/{squad['id']}", headers=a_headers)
    assert deleted.status_code == 200, deleted.text
    # The deleted squad's invites are gone from the pending list,
    # and accepting one now 404s instead of lingering forever.
    pending = client.get("/invites", headers=b_headers)
    assert pending.status_code == 200, pending.text
    assert pending.json() == []
    gone = client.post(f"/invites/{invite['id']}/accept", headers=b_headers)
    assert gone.status_code == 404
