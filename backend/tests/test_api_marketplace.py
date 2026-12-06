"""Integration tests for marketplace listings: create and delete."""

import base64

from tests.api_helpers import signup_user

# 1x1 transparent PNG.
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _create_listing(client, headers, title="Used winch", condition="Used", is_obo=False, accepts_trades=False):
    return client.post(
        "/marketplace",
        files={"photo": ("winch.png", PNG_BYTES, "image/png")},
        data={
            "title": title,
            "description": "Works fine, upgraded to a bigger one.",
            "contact_info": "seller@example.com",
            "price": "150",
            "is_obo": str(is_obo).lower(),
            "accepts_trades": str(accepts_trades).lower(),
            "condition": condition,
        },
        headers=headers,
    )

def _create_sold(client, headers, price, category="Wheels & Tires", age_days=0):
    r = client.post(
        "/marketplace",
        headers=headers,
        data={"title": "Sold item", "price": str(price),
                "description": "d", "contact_info": "c", "category": category,
                "condition": "Used"},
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

def _age_user(user_id, days):
    from datetime import datetime, timedelta
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.created_at = datetime.utcnow() - timedelta(days=days)
        db.commit()
    finally:
        db.close()


def _set_banned(user_id, banned=True):
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.is_banned = banned
        db.commit()
    finally:
        db.close()


def _sell_one(client, headers, title="Sold winch"):
    created = _create_listing(client, headers, title=title)
    listing_id = created.json()["id"]
    r = client.post(f"/marketplace/{listing_id}/sold", headers=headers)
    assert r.status_code == 200, r.text
    return listing_id


def _favorite(client, headers, listing_id):
    return client.post(f"/marketplace/{listing_id}/favorite", headers=headers)


def _watchlist(client, headers):
    r = client.get("/marketplace/favorites", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["listings"]


def _save_search(client, headers, query="winch", category="All"):
    return client.post("/marketplace/saved-searches",
                       json={"query": query, "category": category}, headers=headers)


def _notifications(client, headers):
    r = client.get("/notifications", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["notifications"]


def _report(client, headers, listing_id, reason="Scam", note=None):
    return client.post(f"/marketplace/{listing_id}/report",
                       json={"reason": reason, "note": note}, headers=headers)


def _make_admin(user_id):
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.is_admin = True
        db.commit()
    finally:
        db.close()


def _dm_channel_for(a_id, b_id):
    low, high = sorted([a_id, b_id])
    return f"dm:{low}:{high}"


def _set_seller_settings(user_id, settings):
    from main import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        u.settings = settings
        db.commit()
    finally:
        db.close()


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
def test_verified_seller_badge_shows(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 100)
    _sell_one(client, b_headers)
    created = _create_listing(client, b_headers, title="Verified winch")
    assert created.json()["seller_verified"] is True
    feed = client.get("/marketplace", headers=a_headers)
    row = [x for x in feed.json()["listings"] if x["id"] == created.json()["id"]][0]
    assert row["seller_verified"] is True


def test_young_seller_no_badge(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 10)
    _sell_one(client, b_headers)
    created = _create_listing(client, b_headers, title="Young seller winch")
    assert created.json()["seller_verified"] is False


def test_old_seller_without_sale_no_badge(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 100)
    created = _create_listing(client, b_headers, title="Unsold winch")
    assert created.json()["seller_verified"] is False


def test_banned_seller_loses_badge(client, user_a, user_b):
    _a_id, a_headers = user_a
    b_id, b_headers = user_b
    _age_user(b_id, 100)
    _sell_one(client, b_headers)
    created = _create_listing(client, b_headers, title="Flagged winch")
    assert created.json()["seller_verified"] is True
    _set_banned(b_id, True)
    r = client.get(f"/marketplace/{created.json()['id']}", headers=a_headers)
    assert r.status_code == 200, r.text
    assert r.json()["seller_verified"] is False

def test_favorite_appears_in_watchlist(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Watched winch")
    listing_id = created.json()["id"]
    r = _favorite(client, a_headers, listing_id)
    assert r.status_code == 200, r.text
    assert [x["id"] for x in _watchlist(client, a_headers)] == [listing_id]
    assert _watchlist(client, b_headers) == []


def test_favorite_twice_still_one_entry(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Double-tapped winch")
    listing_id = created.json()["id"]
    assert _favorite(client, a_headers, listing_id).status_code == 200
    assert _favorite(client, a_headers, listing_id).status_code == 200
    assert [x["id"] for x in _watchlist(client, a_headers)] == [listing_id]


def test_unfavorite_removes_from_watchlist(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Removed winch")
    listing_id = created.json()["id"]
    _favorite(client, a_headers, listing_id)
    d = client.delete(f"/marketplace/{listing_id}/favorite", headers=a_headers)
    assert d.status_code == 200, d.text
    assert _watchlist(client, a_headers) == []


def test_favorite_missing_listing_404(client, user_a):
    _a_id, a_headers = user_a
    r = _favorite(client, a_headers, 999999)
    assert r.status_code == 404


def test_sold_listing_stays_in_watchlist(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Soon sold winch")
    listing_id = created.json()["id"]
    _favorite(client, a_headers, listing_id)
    sold = client.post(f"/marketplace/{listing_id}/sold", headers=b_headers)
    assert sold.status_code == 200, sold.text
    watch = _watchlist(client, a_headers)
    assert [x["id"] for x in watch] == [listing_id]
    assert watch[0]["is_sold"] is True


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


def test_report_listing_records_flag(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Suspicious winch")
    listing_id = created.json()["id"]
    r = _report(client, a_headers, listing_id, reason="Scam", note="Too good to be true")
    assert r.status_code == 200, r.text
    assert r.json()["reported"] is True
    assert r.json()["report_count"] == 1
    assert r.json()["hidden"] is False


def test_report_listing_duplicate_blocked(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Duplicate flag winch")
    listing_id = created.json()["id"]
    first = _report(client, a_headers, listing_id)
    assert first.status_code == 200, first.text
    second = _report(client, a_headers, listing_id)
    assert second.status_code == 400
    assert second.json()["detail"] == "You've already reported this listing"


def test_report_listing_invalid_reason_400(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Bad reason winch")
    listing_id = created.json()["id"]
    r = _report(client, a_headers, listing_id, reason="Meh")
    assert r.status_code == 400


def test_listing_hidden_from_feed_after_three_reports(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Flagged winch")
    listing_id = created.json()["id"]
    _c_id, c_headers = signup_user(client)
    _d_id, d_headers = signup_user(client)
    assert _report(client, a_headers, listing_id).status_code == 200
    assert _report(client, c_headers, listing_id).status_code == 200
    third = _report(client, d_headers, listing_id)
    assert third.status_code == 200, third.text
    assert third.json()["report_count"] == 3
    assert third.json()["hidden"] is True
    feed = client.get("/marketplace", headers=a_headers)
    ids = [x["id"] for x in feed.json()["listings"]]
    assert listing_id not in ids


def test_admin_queue_shows_reports(client, user_a, user_b):
    a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, b_headers, title="Queued winch")
    listing_id = created.json()["id"]
    r = _report(client, a_headers, listing_id, reason="Scam", note="Stolen photos")
    assert r.status_code == 200, r.text
    denied = client.get("/admin/marketplace/queue", headers=a_headers)
    assert denied.status_code == 403
    _make_admin(a_id)
    q = client.get("/admin/marketplace/queue", headers=a_headers)
    assert q.status_code == 200, q.text
    entry = [x for x in q.json()["listings"] if x["id"] == listing_id][0]
    assert entry["report_count"] == 1
    assert entry["reports"][0]["reason"] == "Scam"
    assert entry["reports"][0]["note"] == "Stolen photos"

def test_report_own_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="My own winch")
    r = _report(client, a_headers, created.json()["id"])
    assert r.status_code == 400


def test_dm_thread_shared_between_buyer_and_seller(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    chan = _dm_channel_for(a_id, b_id)
    sent = client.post("/chat", json={"user_id": a_id, "message": "Is the winch still available?", "channel": chan}, headers=a_headers)
    assert sent.status_code == 200, sent.text
    r = client.get("/chat", params={"channel": chan}, headers=b_headers)
    assert r.status_code == 200, r.text
    texts = [m["message"] for m in r.json()]
    assert "Is the winch still available?" in texts


def test_dm_channel_same_regardless_of_order(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, b_headers = user_b
    forward = _dm_channel_for(a_id, b_id)
    reverse = _dm_channel_for(b_id, a_id)
    assert forward == reverse
    sent = client.post("/chat", json={"user_id": b_id, "message": "Winch is available", "channel": reverse}, headers=b_headers)
    assert sent.status_code == 200, sent.text
    r = client.get("/chat", params={"channel": forward}, headers=a_headers)
    texts = [m["message"] for m in r.json()]
    assert "Winch is available" in texts


def test_dm_channel_forbidden_for_third_party(client, user_a, user_b):
    a_id, a_headers = user_a
    b_id, _b_headers = user_b
    _c_id, c_headers = signup_user(client)
    chan = _dm_channel_for(a_id, b_id)
    r = client.get("/chat", params={"channel": chan}, headers=c_headers)
    assert r.status_code == 403


def test_listing_flags_default_seller_no_rig(client, user_a):
    a_id, a_headers = user_a
    _set_seller_settings(a_id, {})
    created = _create_listing(client, a_headers, title="Plain seller winch")
    assert created.status_code == 200, created.text
    assert created.json()["seller_has_rig"] is False
    assert created.json()["seller_rig_private"] is False


def test_listing_flags_seller_with_rig(client, user_a):
    a_id, a_headers = user_a
    _set_seller_settings(a_id, {"vehicleTitle": "Trail Boss"})
    created = _create_listing(client, a_headers, title="Rig seller winch")
    assert created.status_code == 200, created.text
    assert created.json()["seller_has_rig"] is True
    assert created.json()["seller_rig_private"] is False


def test_listing_flags_private_rig(client, user_a):
    a_id, a_headers = user_a
    _set_seller_settings(a_id, {"vehicleTitle": "Trail Boss", "private": True})
    created = _create_listing(client, a_headers, title="Private rig winch")
    assert created.status_code == 200, created.text
    assert created.json()["seller_has_rig"] is True
    assert created.json()["seller_rig_private"] is True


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


def test_create_listing_obo_and_trades_saved(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, is_obo=True, accepts_trades=True)
    assert created.status_code == 200, created.text
    assert created.json()["is_obo"] is True
    assert created.json()["accepts_trades"] is True
    detail = client.get(f"/marketplace/{created.json()['id']}", headers=a_headers)
    assert detail.json()["is_obo"] is True
    assert detail.json()["accepts_trades"] is True


def test_create_listing_defaults_no_obo_no_trades(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers)
    assert created.status_code == 200, created.text
    assert created.json()["is_obo"] is False
    assert created.json()["accepts_trades"] is False


def test_feed_payload_includes_obo_flag(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="OBO winch", is_obo=True)
    assert created.status_code == 200, created.text
    response = client.get("/marketplace", headers=a_headers)
    assert response.status_code == 200, response.text
    mine = [x for x in response.json()["listings"] if x["id"] == created.json()["id"]]
    assert len(mine) == 1
    assert mine[0]["is_obo"] is True


def test_create_listing_saves_condition(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, condition="Like-new")
    assert created.status_code == 200, created.text
    assert created.json()["condition"] == "Like-new"
    detail = client.get(f"/marketplace/{created.json()['id']}", headers=a_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["condition"] == "Like-new"


def test_create_listing_without_condition_400(client, user_a):
    _a_id, a_headers = user_a
    response = client.post(
        "/marketplace",
        files={"photo": ("winch.png", PNG_BYTES, "image/png")},
        data={
            "title": "No condition",
            "description": "d",
            "contact_info": "seller@example.com",
            "price": "150",
        },
        headers=a_headers,
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Item condition is required"


def test_create_listing_invalid_condition_400(client, user_a):
    _a_id, a_headers = user_a
    response = _create_listing(client, a_headers, condition="Minty")
    assert response.status_code == 400


def test_feed_filter_by_condition(client, user_a):
    _a_id, a_headers = user_a
    like_new = _create_listing(client, a_headers, title="Shiny bumper", condition="Like-new")
    assert like_new.status_code == 200, like_new.text
    used = _create_listing(client, a_headers, title="Old bumper", condition="Used")
    assert used.status_code == 200, used.text
    response = client.get("/marketplace", headers=a_headers,
                          params={"condition": "Like-new"})
    assert response.status_code == 200, response.text
    ids = [x["id"] for x in response.json()["listings"]]
    assert like_new.json()["id"] in ids
    assert used.json()["id"] not in ids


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
        "condition": "Used",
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

def _age_listing(listing_id, days):
    import main
    from datetime import datetime, timedelta

    from models import MarketListing

    db = main.SessionLocal()
    try:
        listing = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
        listing.created_at = datetime.utcnow() - timedelta(days=days)
        db.commit()
    finally:
        db.close()


def _feed_ids(client, headers, **params):
    response = client.get("/marketplace", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [l["id"] for l in response.json()["listings"]]


def test_expired_listing_hidden_from_feed(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Old bumper")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    assert listing_id not in _feed_ids(client, b_headers)


def test_listing_29_days_still_in_feed(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Fresh-ish bumper")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 29)
    assert listing_id in _feed_ids(client, b_headers)


def test_expired_listing_still_in_my_listings(client, user_a):
    a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="My old bumper")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    ids = _feed_ids(client, a_headers, seller_id=a_id,
                    include_sold="true", include_expired="true")
    assert listing_id in ids


def test_repost_expired_listing_reactivates(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Repost me")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    assert listing_id not in _feed_ids(client, b_headers)
    response = client.post(f"/marketplace/{listing_id}/repost", headers=a_headers)
    assert response.status_code == 200, response.text
    assert response.json()["id"] == listing_id
    assert listing_id in _feed_ids(client, b_headers)


def test_repost_active_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="Still active")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    response = client.post(f"/marketplace/{listing_id}/repost", headers=a_headers)
    assert response.status_code == 400


def test_repost_other_users_listing_403(client, user_a, user_b):
    _a_id, a_headers = user_a
    _b_id, b_headers = user_b
    created = _create_listing(client, a_headers, title="Not yours to repost")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    _age_listing(listing_id, 31)
    response = client.post(f"/marketplace/{listing_id}/repost", headers=b_headers)
    assert response.status_code == 403


def test_repost_sold_listing_400(client, user_a):
    _a_id, a_headers = user_a
    created = _create_listing(client, a_headers, title="Sold and old")
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    sold = client.post(f"/marketplace/{listing_id}/sold", headers=a_headers)
    assert sold.status_code == 200, sold.text
    _age_listing(listing_id, 31)
    response = client.post(f"/marketplace/{listing_id}/repost", headers=a_headers)
    assert response.status_code == 400

def _create_priced_listing(client, headers, price, title="Priced winch"):
    return client.post(
        "/marketplace",
        files={"photo": ("winch.png", PNG_BYTES, "image/png")},
        data={"title": title,
              "description": "Works fine, upgraded to a bigger one.",
              "contact_info": "seller@example.com",
              "price": str(price),
              "condition": "Used"},
        headers=headers,
    )


def _set_price(client, headers, listing_id, price):
    return client.post(f"/marketplace/{listing_id}/price",
                       json={"price": price}, headers=headers)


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
