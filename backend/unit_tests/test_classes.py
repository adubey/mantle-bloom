"""Classroom access (#1236): teacher-owned classes, join codes, device sessions, limits."""

import urllib.parse
from datetime import timedelta

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app import auth, class_routes, classes, users
from app.lesson_limits import RateLimiter
from unit_tests.auth_test_helpers import GOOGLE_USER, SECRET, _fake_google

HTTPS = "https://testserver"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_ID", "gid")
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", "gsecret")
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", SECRET)
    monkeypatch.delenv("MANTLE_BLOOM_PUBLIC_URL", raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_LOCAL_NO_LOGIN", raising=False)
    monkeypatch.setattr(users, "_shared", users.MemoryUserStore())
    monkeypatch.setattr(classes, "_shared", classes.ClassStore())


def _app():
    app = FastAPI()
    app.add_middleware(auth.AuthMiddleware, allow_local=False)
    app.include_router(auth.router)
    app.include_router(class_routes.create_router())

    @app.get("/lesson", dependencies=[Depends(class_routes.require_class_session)])
    def lesson():
        return {"ok": True}

    return app


def _client():
    return TestClient(_app(), base_url=HTTPS)


def _teacher(monkeypatch, client=None):
    client = client or _client()
    _fake_google(monkeypatch, GOOGLE_USER)
    state = _state(client)
    client.get("/auth/google/callback", params={"code": "abc", "state": state})
    return client


def _state(client):
    location = client.get("/auth/google", follow_redirects=False).headers["location"]
    return urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["state"][0]


def _make_class(teacher, cap=3):
    response = teacher.post("/classes", json={"name": "Period 3", "seat_cap": cap})
    assert response.status_code == 200, response.text
    return response.json()


def test_teacher_routes_need_a_signed_in_account():
    anonymous = _client()
    assert anonymous.post("/classes", json={"name": "x", "seat_cap": 5}).status_code == 401
    assert anonymous.get("/classes").status_code == 401


def test_teacher_creates_and_lists_a_class(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    assert len(made["short_code"]) == classes.CODE_LENGTH
    assert made["join_url"].startswith(f"{HTTPS}/join?c=")
    assert [c["id"] for c in teacher.get("/classes").json()["classes"]] == [made["id"]]


def test_another_teacher_cannot_see_a_class(monkeypatch):
    first = _teacher(monkeypatch)
    made = _make_class(first)
    other_store = users.shared_store()
    stranger = other_store.create_user("Other")
    store = classes.shared_store()
    with pytest.raises(classes.ClassError) as refused:
        store.owned_class(stranger.id, made["id"])
    assert refused.value.status == 404


def test_student_joins_by_code_and_is_remembered_by_cookie(monkeypatch):
    made = _make_class(_teacher(monkeypatch))
    student = _client()
    assert student.get("/lesson").status_code == 401
    joined = student.post("/class/join", json={"credential": made["short_code"].lower(), "nickname": "Sam"})
    assert joined.status_code == 200
    assert student.get("/lesson").status_code == 200
    assert student.get("/class/session").json() == {"class": "Period 3", "nickname": "Sam"}


def test_student_joins_by_link_token(monkeypatch):
    made = _make_class(_teacher(monkeypatch))
    token = made["join_url"].split("c=")[1]
    student = _client()
    assert student.post("/class/join", json={"credential": token}).status_code == 200
    assert student.get("/lesson").status_code == 200


def test_rotating_code_fails_old_code_and_keeps_sessions(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    student = _client()
    student.post("/class/join", json={"credential": made["short_code"]})
    rotated = teacher.post(f"/classes/{made['id']}/rotate-code").json()
    assert rotated["short_code"] != made["short_code"]
    assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 404
    assert _client().post("/class/join", json={"credential": rotated["short_code"]}).status_code == 200
    assert student.get("/lesson").status_code == 200


def test_pausing_joining_blocks_new_joins_but_not_sessions(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    student = _client()
    student.post("/class/join", json={"credential": made["short_code"]})
    teacher.post(f"/classes/{made['id']}/joining", json={"open": False})
    assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 404
    assert student.get("/lesson").status_code == 200
    teacher.post(f"/classes/{made['id']}/joining", json={"open": True})
    assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 200


def test_seat_cap_is_enforced(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher, cap=2)
    for _ in range(2):
        assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 200
    full = _client().post("/class/join", json={"credential": made["short_code"]})
    assert full.status_code == 409
    assert "full" in full.json()["detail"]


def test_removing_a_session_ends_that_device_and_frees_a_seat(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher, cap=1)
    student = _client()
    student.post("/class/join", json={"credential": made["short_code"], "nickname": "Kim"})
    detail = teacher.get(f"/classes/{made['id']}").json()
    assert [s["nickname"] for s in detail["sessions"]] == ["Kim"]
    assert teacher.delete(f"/classes/{made['id']}/sessions/{detail['sessions'][0]['id']}").status_code == 200
    assert student.get("/lesson").status_code == 401
    assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 200


def test_closing_a_class_ends_every_session_and_joining(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    student = _client()
    student.post("/class/join", json={"credential": made["short_code"]})
    assert teacher.delete(f"/classes/{made['id']}").status_code == 200
    assert student.get("/lesson").status_code == 401
    assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 404


def test_expired_code_fails_but_link_token_still_works(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    store = classes.shared_store()
    with store._lock:
        store._conn.execute("UPDATE classes SET code_expires_at = ?", ("2000-01-01T00:00:00+00:00",))
        store._conn.commit()
    assert _client().post("/class/join", json={"credential": made["short_code"]}).status_code == 404
    assert _client().post("/class/join", json={"credential": made["join_url"].split("c=")[1]}).status_code == 200


def test_expired_class_stops_authorizing(monkeypatch):
    made = _make_class(_teacher(monkeypatch))
    student = _client()
    student.post("/class/join", json={"credential": made["short_code"]})
    store = classes.shared_store()
    with store._lock:
        store._conn.execute("UPDATE classes SET expires_at = ?", ("2000-01-01T00:00:00+00:00",))
        store._conn.commit()
    assert student.get("/lesson").status_code == 401


def test_repeated_wrong_codes_lock_the_client_out(monkeypatch):
    made = _make_class(_teacher(monkeypatch))
    student = _client()
    for _ in range(class_routes.CLIENT_FAILURES):
        assert student.post("/class/join", json={"credential": "WRONG1"}).status_code == 404
    locked = student.post("/class/join", json={"credential": made["short_code"]})
    assert locked.status_code == 429


def test_global_failure_cap_blocks_spread_out_guessing(monkeypatch):
    made = _make_class(_teacher(monkeypatch))
    app = FastAPI()
    app.add_middleware(auth.AuthMiddleware, allow_local=False)
    app.include_router(class_routes.create_router(
        global_failures=RateLimiter(2, 60.0, max_keys=1),
    ))
    client = TestClient(app, base_url=HTTPS)
    client.post("/class/join", json={"credential": "NOPE11"})
    client.post("/class/join", json={"credential": "NOPE22"})
    assert client.post("/class/join", json={"credential": made["short_code"]}).status_code == 429


def test_nickname_is_trimmed_and_optional():
    store = classes.shared_store()
    record = store.create_class(1, "Room", 5)
    _, session, _ = store.join(record.short_code, "  " + "n" * 80 + "  ")
    assert session.nickname == "n" * classes.MAX_NICKNAME_LEN
    _, anonymous, _ = store.join(record.short_code, "   ")
    assert anonymous.nickname is None


def test_codes_avoid_look_alike_characters():
    assert not set("01OILZSB258") & set(classes.CODE_ALPHABET)


def test_class_inputs_are_validated():
    store = classes.shared_store()
    for name, cap in [("", 5), ("x", 0), ("x", classes.MAX_SEAT_CAP + 1), ("x" * 101, 5)]:
        with pytest.raises(classes.ClassError):
            store.create_class(1, name, cap)


def test_classes_and_sessions_survive_a_restart(tmp_path):
    path = str(tmp_path / "users.db")
    first = classes.ClassStore(path)
    record = first.create_class(7, "Room", 5)
    token, _, _ = first.join(record.short_code, "Ana")
    second = classes.ClassStore(path)
    assert [c.id for c in second.list_classes(7)] == [record.id]
    found = second.session_for_token(token)
    assert found is not None and found[0].nickname == "Ana"


def test_audit_log_records_rotation_and_removal(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    teacher.post(f"/classes/{made['id']}/rotate-code")
    events = [e["event"] for e in teacher.get(f"/classes/{made['id']}").json()["audit"]]
    assert events == ["created", "code_rotated"]


def test_timedelta_ttl_is_respected():
    store = classes.shared_store()
    record = store.create_class(1, "Short", 5, ttl=timedelta(seconds=-1))
    with pytest.raises(classes.ClassError):
        store.join(record.short_code, None)


def _google_round_trip(client, monkeypatch, start="/auth/google"):
    _fake_google(monkeypatch, GOOGLE_USER)
    location = client.get(start, follow_redirects=False).headers["location"]
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["state"][0]
    return client.get("/auth/google/callback", params={"code": "abc", "state": state}, follow_redirects=False)


def test_sign_in_returns_to_the_teacher_page_when_it_started_there(monkeypatch):
    done = _google_round_trip(_client(), monkeypatch, "/auth/google?next=/teacher")
    assert done.headers["location"] == "/teacher"


def test_sign_in_ignores_any_other_return_page(monkeypatch):
    for sneaky in ("https://evil.example/", "//evil.example", "/worlds", "/teacher/../x"):
        done = _google_round_trip(_client(), monkeypatch, "/auth/google?next=" + urllib.parse.quote(sneaky))
        assert done.headers["location"] == "/view", sneaky
    assert _google_round_trip(_client(), monkeypatch).headers["location"] == "/view"


def _age(store, **columns):
    with store._lock:
        for name, value in columns.items():
            store._conn.execute(f"UPDATE classes SET {name} = ?", (value,))
        store._conn.commit()


def test_a_closed_class_cannot_be_changed_again(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    teacher.delete(f"/classes/{made['id']}")
    for path in ("rotate-code",):
        assert teacher.post(f"/classes/{made['id']}/{path}").status_code == 409
    assert teacher.post(f"/classes/{made['id']}/joining", json={"open": True}).status_code == 409
    assert teacher.delete(f"/classes/{made['id']}").status_code == 409
    events = [e["event"] for e in classes.shared_store().audit_log(1, made["id"])]
    assert events == ["created", "closed"], "a refused change leaves no audit entry"


def test_an_expired_class_is_listed_as_ended_and_does_not_use_the_quota(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    _age(classes.shared_store(), expires_at="2000-01-01T00:00:00+00:00")
    listed = teacher.get("/classes").json()["classes"]
    assert [(c["id"], c["expired"]) for c in listed] == [(made["id"], True)]
    assert teacher.post(f"/classes/{made['id']}/rotate-code").status_code == 409
    store = classes.shared_store()
    for _ in range(classes.MAX_CLASSES_PER_TEACHER):
        store.create_class(1, "Another", 5)
    with pytest.raises(classes.ClassError):
        store.create_class(1, "One too many", 5)
    assert teacher.delete(f"/classes/{made['id']}").status_code == 200, "an ended class can still be closed"


def test_the_listing_counts_seats_for_every_class_at_once(monkeypatch):
    teacher = _teacher(monkeypatch)
    first, second = _make_class(teacher), _make_class(teacher)
    _client().post("/class/join", json={"credential": first["short_code"]})
    _client().post("/class/join", json={"credential": first["short_code"]})
    seats = {c["id"]: c["seats_used"] for c in teacher.get("/classes").json()["classes"]}
    assert seats == {first["id"]: 2, second["id"]: 0}


def test_a_class_behind_one_address_can_join_together(monkeypatch):
    made = _make_class(_teacher(monkeypatch), cap=40)
    one_address = _client()
    # Thirty-five students on one school address, each with a typo first: none is locked out.
    for _ in range(35):
        one_address.post("/class/join", json={"credential": "TYPO11"})
        student = TestClient(one_address.app, base_url=HTTPS)
        assert student.post("/class/join", json={"credential": made["short_code"]}).status_code == 200


def test_a_fresh_class_database_file_is_owner_only(tmp_path):
    path = tmp_path / "users.db"
    classes.ClassStore(str(path))
    assert path.stat().st_mode & 0o777 == 0o600


def test_join_validates_the_class_while_holding_the_seat_lock():
    """Validation, the seat count and the insert are one critical section, so a close, pause,
    rotation or expiry cannot land between them (review of #1238)."""
    store = classes.shared_store()
    record = store.create_class(1, "Room", 5)
    held = []
    real = store._joinable_locked

    def watching(credential):
        held.append(store._lock.locked())
        return real(credential)

    store._joinable_locked = watching
    token, _, _ = store.join(record.short_code, None)
    assert held == [True]
    # And a close that follows the join revokes its seat, so none outlives the class.
    store.close_class(1, record.id)
    assert store.session_for_token(token) is None
    with store._lock:
        assert store._conn.execute("SELECT COUNT(*) FROM class_sessions WHERE revoked = 0").fetchone()[0] == 0


def test_a_device_rejoining_its_own_class_keeps_one_seat(monkeypatch):
    made = _make_class(_teacher(monkeypatch), cap=1)
    student = _client()
    assert student.post("/class/join", json={"credential": made["short_code"], "nickname": "Sam"}).status_code == 200
    again = student.post("/class/join", json={"credential": made["join_url"].split("c=")[1]})
    assert again.status_code == 200, "a cap-1 class does not refuse its own student"
    assert student.get("/lesson").status_code == 200
    assert classes.shared_store().seats_used(1)[made["id"]] == 1


def test_a_device_joining_another_class_gets_a_new_session(monkeypatch):
    teacher = _teacher(monkeypatch)
    first, second = _make_class(teacher), _make_class(teacher)
    student = _client()
    student.post("/class/join", json={"credential": first["short_code"]})
    switched = student.post("/class/join", json={"credential": second["short_code"]})
    assert switched.json()["class"] == "Period 3"
    assert student.get("/class/session").status_code == 200
    seats = classes.shared_store().seats_used(1)
    assert seats == {first["id"]: 1, second["id"]: 1}, "the teacher can remove the abandoned seat"


def test_student_cookie_lasts_as_long_as_the_class_and_teacher_reads_are_not_cached(monkeypatch):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    assert teacher.get("/classes").headers["cache-control"] == "no-store"
    assert teacher.get(f"/classes/{made['id']}").headers["cache-control"] == "no-store"
    joined = _client().post("/class/join", json={"credential": made["short_code"], "nickname": ""})
    max_age = int(joined.headers["set-cookie"].split("Max-Age=")[1].split(";")[0])
    assert abs(max_age - 120 * 24 * 3600) < 120


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setenv("MANTLE_BLOOM_PUBLIC_URL", "https://bloom.example")
    monkeypatch.setenv("MANTLE_BLOOM_EMAIL_FROM", "noreply@mantle-bloom.com")
    monkeypatch.setenv("RESEND_API_KEY", "fake")
    monkeypatch.setattr(class_routes.class_email, "submit", lambda *args: sent.append(args))
    return sent


def test_email_qr_uses_owner_and_canonical_link_even_when_paused(monkeypatch, outbox):
    teacher = _teacher(monkeypatch)
    made = _make_class(teacher)
    path = f"/classes/{made['id']}"
    teacher.post(path + "/joining", json={"open": False})
    assert teacher.get("/auth/session").json()["email_available"]
    result = teacher.post(path + "/email-qr", headers={"host": "untrusted.invalid"})
    assert result.status_code == 202 and result.json() == {"status": "submitted"}
    assert result.headers["cache-control"] == "no-store"
    assert outbox == [(GOOGLE_USER["email"], made["name"], made["join_url"])]
    assert made["join_url"].startswith("https://bloom.example/join?c=")


def test_email_qr_rejects_untrusted_content_and_cross_origin(monkeypatch, outbox):
    teacher = _teacher(monkeypatch)
    path = f"/classes/{_make_class(teacher)['id']}/email-qr"
    assert teacher.post(path, json={"to": "other@example.com"}).status_code == 400
    assert teacher.post(path, content=iter([b"attachment"])).status_code == 400
    assert teacher.post(path + "?url=other").status_code == 400
    assert teacher.post(path, headers={"origin": "https://other.example"}).status_code == 403
    assert not outbox


def test_racing_first_login_clears_the_winning_address_if_unverified(monkeypatch, outbox):
    store = users.shared_store()
    link = store.link_identity
    winner = store.create_user()
    race = True

    def competing_login(provider, subject, user_id, email=None):
        nonlocal race
        if race:
            race = False
            link(provider, subject, winner.id, "previous@example.org")
        link(provider, subject, user_id, email)

    monkeypatch.setattr(store, "link_identity", competing_login)
    _fake_google(monkeypatch, {**GOOGLE_USER, "email_verified": False})
    teacher = _client()
    teacher.get("/auth/google/callback", params={"code": "abc", "state": _state(teacher)})
    path = f"/classes/{_make_class(teacher)['id']}/email-qr"
    assert store.identity_email("google", GOOGLE_USER["sub"], winner.id) is None
    assert teacher.post(path).status_code == 403
    # A later verified login on a different device cannot upgrade this unverified session.
    _teacher(monkeypatch)
    assert teacher.post(path).status_code == 403
    assert not outbox


def test_github_admin_cannot_email_a_teacher_qr(monkeypatch, outbox):
    made = _make_class(_teacher(monkeypatch))
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_ID", "client")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_SECRET", "test")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_OWNER_ID", "42")
    admin = _client()
    admin.cookies.set(auth.SESSION_COOKIE, auth.sign_token({"uid": 42}, SECRET.encode(), "session", 60))
    assert admin.post(f"/classes/{made['id']}/email-qr").status_code == 403
    assert not outbox


def test_email_qr_requires_fresh_google_login_and_ownership(monkeypatch, outbox):
    teacher = _teacher(monkeypatch)
    path = f"/classes/{_make_class(teacher)['id']}/email-qr"
    visitor = _client()
    assert visitor.post(path).status_code == 401
    user = users.shared_store().user_for_identity("google", GOOGLE_USER["sub"])
    for extra in ({}, {"google_sub": "wrong"}, {"google_sub": GOOGLE_USER["sub"], "via": "other"}):
        payload = {"user": user.id, "via": "google", **extra}
        visitor.cookies.set(auth.SESSION_COOKIE, auth.sign_token(payload, SECRET.encode(), "session", 60))
        refused = visitor.post(path)
        assert refused.status_code == 403 and refused.json()["code"] == "google_sign_in_required"
    visitor.cookies.clear()
    _fake_google(monkeypatch, {**GOOGLE_USER, "sub": "stranger"})
    visitor.get("/auth/google/callback", params={"code": "abc", "state": _state(visitor)})
    assert visitor.post(path).status_code == 404
    users.shared_store().link_identity("google", GOOGLE_USER["sub"], user.id, None)
    assert teacher.post(path).status_code == 403
    assert not outbox
    _fake_google(monkeypatch, {**GOOGLE_USER, "email": "new@example.com"})
    teacher.get("/auth/google/callback", params={"code": "abc", "state": _state(teacher)})
    assert teacher.post(path).status_code == 202
    assert outbox[0][0] == "new@example.com"


@pytest.mark.parametrize("action", ["closed", "expired", "MANTLE_BLOOM_PUBLIC_URL", "MANTLE_BLOOM_EMAIL_FROM", "RESEND_API_KEY"])
def test_email_qr_unavailable(monkeypatch, outbox, action):
    teacher = _teacher(monkeypatch)
    path = f"/classes/{_make_class(teacher)['id']}"
    if action == "closed":
        teacher.delete(path)
    elif action == "expired":
        _age(classes.shared_store(), expires_at="2000-01-01T00:00:00+00:00")
    else:
        monkeypatch.delenv(action)
        assert not teacher.get("/auth/session").json()["email_available"]
    assert teacher.post(path + "/email-qr").status_code == (409 if action in ("closed", "expired") else 503)
    assert not outbox


def test_email_qr_counts_failed_submissions_across_classes(monkeypatch, outbox):
    teacher = _teacher(monkeypatch)
    path = f"/classes/{_make_class(teacher)['id']}/email-qr"

    def fail(*args):
        outbox.append(1)
        raise class_routes.class_email.DeliveryError("Check your inbox")

    monkeypatch.setattr(class_routes.class_email, "submit", fail)
    for _ in range(5):
        assert teacher.post(path).status_code == 502
    assert teacher.post(f"/classes/{_make_class(teacher)['id']}/email-qr").status_code == 429
    assert len(outbox) == 5
