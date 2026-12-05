"""Integration tests for the squad activity feed (S6.1, #52):
GET /squads/{id}/feed. Events are derived from existing tables:
member joins, duck drops, duck claims, and duck gives by members."""

from tests.api_helpers import unique_name


def _make_squad(client, headers, **extra):
    response = client.post(
        "/squads", json={"name": unique_name("Feed Crew"), **extra},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _classic_duck_type_id(client, headers):
    catalog = client.get("/ducks/catalog", headers=headers)
    assert catalog.status_code == 200, catalog.text
    for entry in catalog.json():
        if entry["slug"] == "classic_yellow":
            return entry["id"]
    raise AssertionError("classic_yellow missing from duck catalog")


def test_feed_member_sees_join_events_newest_first(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    client.patch(
        f"/users/{b_id}/profile",
        json={"settings": {"ownerName": "Mud Puppy"}},
        headers=b_headers,
    )
    squad = _make_squad(client, a_headers)
    joined = client.post(f"/squads/{squad['id']}/join", headers=b_headers)
    assert joined.status_code == 200, joined.text
    response = client.get(f"/squads/{squad['id']}/feed", headers=a_headers)
    assert response.status_code == 200, response.text
    events = response.json()
    assert len(events) == 2
    assert all(e["type"] == "member_joined" for e in events)
    # B joined after A created the squad, so B's event is first.
    assert events[0]["user_id"] == b_id
    assert events[0]["display_name"] == "Mud Puppy"
    assert events[0]["detail"] == "Mud Puppy joined the squad"
    assert events[1]["user_id"] == a_id
    assert "email" not in events[0]


def test_feed_non_member_public_squad_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    response = client.get(f"/squads/{squad['id']}/feed", headers=b_headers)
    assert response.status_code == 403


def test_feed_non_member_private_squad_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad(client, a_headers, is_private=True)
    response = client.get(f"/squads/{squad['id']}/feed", headers=b_headers)
    assert response.status_code == 403


def test_feed_unauthenticated_401(client, user_a):
    _a_id, a_headers = user_a
    squad = _make_squad(client, a_headers)
    response = client.get(f"/squads/{squad['id']}/feed")
    assert response.status_code == 401


def test_feed_squad_not_found_404(client, user_a):
    _a_id, a_headers = user_a
    response = client.get("/squads/999999999/feed", headers=a_headers)
    assert response.status_code == 404


def test_feed_pagination_bounds(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    joined = client.post(f"/squads/{squad['id']}/join", headers=b_headers)
    assert joined.status_code == 200, joined.text
    page1 = client.get(
        f"/squads/{squad['id']}/feed?limit=1", headers=a_headers
    )
    assert page1.status_code == 200, page1.text
    assert len(page1.json()) == 1
    page2 = client.get(
        f"/squads/{squad['id']}/feed?limit=1&offset=1", headers=a_headers
    )
    assert len(page2.json()) == 1
    assert page2.json()[0]["user_id"] != page1.json()[0]["user_id"]
    # An over-max limit is clamped, not an error.
    clamped = client.get(
        f"/squads/{squad['id']}/feed?limit=500", headers=a_headers
    )
    assert clamped.status_code == 200, clamped.text
    assert len(clamped.json()) == 2


def test_feed_includes_duck_events(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    joined = client.post(f"/squads/{squad['id']}/join", headers=b_headers)
    assert joined.status_code == 200, joined.text

    # A (leader, a member) gives B a duck -> duck_given event.
    given = client.post(f"/users/{b_id}/duck", headers=a_headers)
    assert given.status_code == 200, given.text

    # A creates a duck drop -> duck_drop_created event.
    duck_type_id = _classic_duck_type_id(client, a_headers)
    drop = client.post(
        "/drops",
        json={"duck_type_id": duck_type_id, "latitude": 40.0,
              "longitude": -73.0, "max_claims": 1, "label": "Feed test drop"},
        headers=a_headers,
    )
    assert drop.status_code == 200, drop.text
    drop_id = drop.json()["id"]

    # B (a member) claims it -> duck_claimed event.
    claim = client.post(
        f"/drops/{drop_id}/claim", json={"lat": 40.0, "lng": -73.0},
        headers=b_headers,
    )
    assert claim.status_code == 200, claim.text

    response = client.get(f"/squads/{squad['id']}/feed", headers=a_headers)
    assert response.status_code == 200, response.text
    types = [e["type"] for e in response.json()]
    assert "duck_given" in types
    assert "duck_drop_created" in types
    assert "duck_claimed" in types
    # Newest first: the claim happened last.
    assert types[0] == "duck_claimed"


def test_feed_excludes_events_by_non_members(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    squad = _make_squad(client, a_headers)
    # B is NOT a member; B's duck activity must not appear in the feed.
    given = client.post(f"/users/{a_id}/duck", headers=b_headers)
    assert given.status_code == 200, given.text
    response = client.get(f"/squads/{squad['id']}/feed", headers=a_headers)
    assert response.status_code == 200, response.text
    events = response.json()
    assert len(events) == 1
    assert events[0]["type"] == "member_joined"
