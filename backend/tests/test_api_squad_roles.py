"""Integration tests for squad role enforcement (S5.1, #50):
PATCH /squads/{id}, DELETE /squads/{id}/members/{user_id},
POST /squads/{id}/transfer. Every endpoint is leader-only: each
non-leader attempt must answer 403."""

from tests.api_helpers import signup_user, unique_name


def _make_squad_with_member(client, a_headers, b_headers, **extra):
    response = client.post(
        "/squads", json={"name": unique_name("Role Crew"), **extra},
        headers=a_headers,
    )
    assert response.status_code == 200, response.text
    squad = response.json()
    joined = client.post(f"/squads/{squad['id']}/join", headers=b_headers)
    assert joined.status_code == 200, joined.text
    return squad


def _make_squad(client, headers, **extra):
    response = client.post(
        "/squads", json={"name": unique_name("Role Crew"), **extra},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- PATCH /squads/{id} (edit squad) ---


def test_update_squad_leader_success(client, user_a):
    _a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    new_name = unique_name("Renamed Crew")
    response = client.patch(
        f"/squads/{squad['id']}",
        json={"name": new_name, "description": "Now with more mud.",
              "is_private": True},
        headers=a_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == new_name
    assert body["description"] == "Now with more mud."
    assert body["is_private"] is True
    assert body["my_role"] == "leader"


def test_update_squad_member_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.patch(
        f"/squads/{squad['id']}", json={"name": unique_name("Hijack")},
        headers=b_headers,
    )
    assert response.status_code == 403


def test_update_squad_non_member_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    response = client.patch(
        f"/squads/{squad['id']}", json={"description": "nope"},
        headers=b_headers,
    )
    assert response.status_code == 403


def test_update_squad_not_found_404(client, user_a):
    _a_id, a_headers = user_a
    response = client.patch(
        "/squads/999999999", json={"description": "nope"}, headers=a_headers
    )
    assert response.status_code == 404


def test_update_squad_unauthenticated_401(client, user_a):
    _a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    response = client.patch(
        f"/squads/{squad['id']}", json={"description": "nope"}
    )
    assert response.status_code == 401


def test_update_squad_duplicate_name_400(client, user_a):
    _a_id, a_headers = user_a
    first = _make_squad(client, a_headers)
    second = _make_squad(client, a_headers)
    response = client.patch(
        f"/squads/{second['id']}", json={"name": first["name"]},
        headers=a_headers,
    )
    assert response.status_code == 400


def test_update_squad_blank_name_400(client, user_a):
    _a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    response = client.patch(
        f"/squads/{squad['id']}", json={"name": "   "}, headers=a_headers
    )
    assert response.status_code == 400


# --- DELETE /squads/{id}/members/{user_id} (remove member) ---


def test_remove_member_leader_success(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.request(
        "DELETE", f"/squads/{squad['id']}/members/{b_id}", headers=a_headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["member_count"] == 1
    detail = client.get(f"/squads/{squad['id']}", headers=b_headers)
    assert detail.json()["my_role"] is None


def test_remove_member_by_member_403(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.request(
        "DELETE", f"/squads/{squad['id']}/members/{a_id}", headers=b_headers
    )
    assert response.status_code == 403


def test_remove_member_non_member_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _c_id, c_headers = signup_user(client)
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.request(
        "DELETE", f"/squads/{squad['id']}/members/{b_id}", headers=c_headers
    )
    assert response.status_code == 403


def test_remove_member_leader_self_400(client, user_a):
    a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    response = client.request(
        "DELETE", f"/squads/{squad['id']}/members/{a_id}", headers=a_headers
    )
    assert response.status_code == 400


def test_remove_member_target_not_member_404(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    squad = _make_squad(client, a_headers)
    response = client.request(
        "DELETE", f"/squads/{squad['id']}/members/{b_id}", headers=a_headers
    )
    assert response.status_code == 404


def test_remove_member_squad_not_found_404(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    response = client.request(
        "DELETE", f"/squads/999999999/members/{b_id}", headers=a_headers
    )
    assert response.status_code == 404


def test_remove_member_unauthenticated_401(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.request(
        "DELETE", f"/squads/{squad['id']}/members/{b_id}"
    )
    assert response.status_code == 401


# --- POST /squads/{id}/transfer ---


def test_transfer_leadership_success(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.post(
        f"/squads/{squad['id']}/transfer", json={"user_id": b_id},
        headers=a_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["my_role"] == "member"
    detail = client.get(f"/squads/{squad['id']}", headers=b_headers)
    assert detail.json()["my_role"] == "leader"
    roles = {m["user_id"]: m["role"] for m in detail.json()["members"]}
    assert roles[b_id] == "leader"


def test_transfer_then_old_leader_can_leave(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    moved = client.post(
        f"/squads/{squad['id']}/transfer", json={"user_id": b_id},
        headers=a_headers,
    )
    assert moved.status_code == 200, moved.text
    left = client.request(
        "DELETE", f"/squads/{squad['id']}/leave", headers=a_headers
    )
    assert left.status_code == 200, left.text
    assert left.json()["member_count"] == 1


def test_transfer_by_member_403(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.post(
        f"/squads/{squad['id']}/transfer", json={"user_id": a_id},
        headers=b_headers,
    )
    assert response.status_code == 403


def test_transfer_target_not_member_400(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    squad = _make_squad(client, a_headers)
    response = client.post(
        f"/squads/{squad['id']}/transfer", json={"user_id": b_id},
        headers=a_headers,
    )
    assert response.status_code == 400


def test_transfer_target_not_found_404(client, user_a):
    _a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    response = client.post(
        f"/squads/{squad['id']}/transfer", json={"user_id": 999999999},
        headers=a_headers,
    )
    assert response.status_code == 404


def test_transfer_squad_not_found_404(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, _b_headers = user_b
    response = client.post(
        "/squads/999999999/transfer", json={"user_id": b_id},
        headers=a_headers,
    )
    assert response.status_code == 404


def test_transfer_unauthenticated_401(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad_with_member(client, a_headers, b_headers)
    response = client.post(
        f"/squads/{squad['id']}/transfer", json={"user_id": b_id}
    )
    assert response.status_code == 401
