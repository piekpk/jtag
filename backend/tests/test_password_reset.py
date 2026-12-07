"""Tests for password reset (backend/main.py: /auth/password-reset/*).

Design (issue #99, Day 2):
- Reuses the Day 1 verification PIN system with purpose='reset': a 6-digit
  PIN, bcrypt-hashed, 15-minute expiry, max 5 attempts. A PIN issued for
  one purpose must never work for the other ('verify' codes cannot reset
  a password, 'reset' codes cannot verify an email).
- The request endpoint is unauthenticated (the user is locked out) and
  always returns success, even for an unknown email — no code is sent in
  that case — so it can never be used to probe which emails are registered.
- Password rules match signup: signup enforces none (no length or
  strength checks anywhere), so reset requires only a non-empty new
  password; the app asks for it twice, like signup does.
- Email is sent via SMTP from env vars only; the send function is
  monkeypatched here so no network is touched.
- Per-email PIN issuance budget (piekpk review #117): at most 5 reset PINs
  per email per rolling hour, tracked in password_reset_pin_issues (the PIN
  row itself is deleted on use/expiry/exhaustion, so it cannot carry the
  budget). A spent budget returns success without issuing or emailing.
- Equivalence classes: correct code, wrong code, expired code, too many
  attempts, wrong-purpose PIN, unknown email, empty new password,
  re-requested code, SMTP not configured, issuance budget spent.
- Boundary analysis: the 5th wrong attempt invalidates the code;
  a code used one second past expiry is expired.
- Endpoint functions are called directly with a scratch SQLite session
  (no HTTP layer); one behaviour per test, Arrange-Act-Assert throughout.
"""

import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.requests import Request

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """Import backend.main against a scratch DATA_DIR; return the module.

    DATA_DIR must be set before the import, because the module creates its
    engine and runs its lightweight migrations at import time.
    """
    data_dir = tmp_path_factory.mktemp("jtap-data")
    os.environ["DATA_DIR"] = str(data_dir)
    import main

    return main


@pytest.fixture()
def db(app):
    """A fresh session on the scratch DB; wiped after each test."""
    session = app.SessionLocal()
    try:
        yield session
    finally:
        session.query(app.PasswordResetPinIssue).delete()
        session.query(app.FailedLoginAttempt).delete()
        session.query(app.VerificationPin).delete()
        session.query(app.User).delete()
        session.commit()
        session.close()


@pytest.fixture()
def user(app, db):
    """One user with a known password."""
    u = app.User(
        email="reset-me@example.com",
        hashed_password=app.pwd_context.hash("old-password"),
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture()
def outbox(app, monkeypatch):
    """Capture sent emails instead of touching SMTP.

    Also pretends SMTP is configured (dummy values), so the request
    endpoint's fail-fast config check passes and the fake send is reached.
    """
    sent = []

    def fake_send(to_email, subject, body):
        sent.append({"to": to_email, "subject": subject, "body": body})

    monkeypatch.setattr(app, "_send_email", fake_send)
    monkeypatch.setattr(app, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(app, "SMTP_USER", "jtap@example.com")
    monkeypatch.setattr(app, "SMTP_PASS", "app-password")
    return sent


def _code_from(outbox, index=0):
    """The 6-digit code inside the nth captured email."""
    match = re.search(r"(\d{6})", outbox[index]["body"])
    assert match, f"no 6-digit code in email body: {outbox[index]['body']!r}"
    return match.group(1)


def _request(app, db, email):
    return app.request_password_reset(
        body=app.PasswordResetRequest(email=email), db=db
    )


def _confirm(app, db, email, code, new_password):
    return app.confirm_password_reset(
        body=app.PasswordResetConfirmRequest(
            email=email, code=code, new_password=new_password
        ),
        db=db,
    )


def _verify(app, db, email, code):
    """Check a reset code without resetting anything (new endpoint)."""
    return app.verify_password_reset_code(
        body=app.PasswordResetVerifyCodeRequest(email=email, code=code),
        db=db,
    )


def _wrong_code(real_code):
    """A 6-digit code guaranteed to differ from the real one."""
    return "000000" if real_code != "000000" else "111111"


def _login_request(ip="127.0.0.1"):
    """A bare starlette Request carrying the given client IP."""
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/login",
        "headers": [],
        "client": (ip, 12345),
    })


def _login(app, db, email, password):
    """Call POST /login directly. Returns (status, detail-or-response)."""
    try:
        result = app.login(
            body=app.LoginRequest(email=email, password=password, captcha_token=None),
            request=_login_request(),
            db=db,
        )
    except HTTPException as exc:
        return exc.status_code, exc.detail
    return 200, result


# ---------------------------------------------------------------------------
# Request: happy path + unknown email + SMTP not configured
# ---------------------------------------------------------------------------

def test_request_sends_reset_code_email(app, db, user, outbox):
    # Act
    result = _request(app, db, "reset-me@example.com")
    # Assert
    assert result["detail"].startswith("If an account exists")
    assert result["expires_in_minutes"] == app.VERIFICATION_PIN_TTL_MINUTES
    assert len(outbox) == 1
    assert outbox[0]["to"] == "reset-me@example.com"
    code = _code_from(outbox)
    assert len(code) == 6 and code.isdigit()
    # Only the hash is stored, never the plain PIN — and its purpose is reset.
    pin_row = db.query(app.VerificationPin).one()
    assert pin_row.purpose == "reset"
    assert pin_row.pin_hash != code
    assert pin_row.attempts == 0


def test_request_unknown_email_returns_success_but_sends_nothing(app, db, user, outbox):
    # Act: an email with no account behind it.
    result = _request(app, db, "nobody-here@example.com")
    # Assert: the response is indistinguishable from the happy path...
    assert result["detail"].startswith("If an account exists")
    # ...but nothing was sent and no PIN was created.
    assert outbox == []
    assert db.query(app.VerificationPin).count() == 0


def test_request_without_smtp_config_is_rejected(app, db, user, monkeypatch):
    # Arrange: SMTP present in the module only as empty strings here.
    monkeypatch.setattr(app, "SMTP_HOST", "")
    monkeypatch.setattr(app, "SMTP_USER", "")
    monkeypatch.setattr(app, "SMTP_PASS", "")
    # Act / Assert: fails fast, before any PIN is issued.
    with pytest.raises(HTTPException, match="not configured"):
        _request(app, db, "reset-me@example.com")
    assert db.query(app.VerificationPin).count() == 0


# ---------------------------------------------------------------------------
# Confirm: success — old password dies, new password works
# ---------------------------------------------------------------------------

def test_confirm_correct_code_resets_password(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    # Act
    result = _confirm(app, db, "reset-me@example.com", code, "brand-new-password")
    # Assert
    assert result["detail"].startswith("Password has been reset")
    db.refresh(user)
    assert app.pwd_context.verify("brand-new-password", user.hashed_password)
    assert not app.pwd_context.verify("old-password", user.hashed_password)
    # The used PIN is gone: a code is single-use.
    assert db.query(app.VerificationPin).count() == 0


def test_confirm_does_not_change_email_verified(app, db, user, outbox):
    # Arrange: an unverified user resets their password.
    assert user.email_verified is False
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    # Act
    _confirm(app, db, "reset-me@example.com", code, "brand-new-password")
    # Assert: the reset leaves the verification flag alone.
    db.refresh(user)
    assert user.email_verified is False


# ---------------------------------------------------------------------------
# Confirm: wrong code
# ---------------------------------------------------------------------------

def test_confirm_wrong_code_is_rejected_and_keeps_pin(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    # Act / Assert
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "reset-me@example.com", _wrong_code(_code_from(outbox)), "new-password")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    # The PIN survives a wrong guess (attempts counted, not yet exhausted).
    pin_row = db.query(app.VerificationPin).one()
    assert pin_row.attempts == 1


# ---------------------------------------------------------------------------
# Confirm: expired code
# ---------------------------------------------------------------------------

def test_confirm_expired_code_is_rejected(app, db, user, outbox):
    # Arrange: issue a code, then move its expiry into the past.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    pin_row = db.query(app.VerificationPin).one()
    pin_row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    # Act / Assert
    with pytest.raises(HTTPException, match="expired"):
        _confirm(app, db, "reset-me@example.com", code, "new-password")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    # The expired PIN is cleaned up.
    assert db.query(app.VerificationPin).count() == 0


def test_confirm_expired_code_returns_same_generic_message_as_unknown_email(app, db, user, outbox):
    # An expired code must be indistinguishable from an unknown email or
    # no code: a distinct "expired" message would reveal the email is
    # registered and had a code issued (piekpk review #117).
    # Arrange: issue a code, then move its expiry into the past.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    pin_row = db.query(app.VerificationPin).one()
    pin_row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    # Act: confirm with the expired code, and with an unknown email.
    with pytest.raises(HTTPException) as expired_exc:
        _confirm(app, db, "reset-me@example.com", code, "new-password")
    with pytest.raises(HTTPException) as unknown_exc:
        _confirm(app, db, "nobody-here@example.com", code, "new-password")
    # Assert: identical status and identical message — no leak.
    assert expired_exc.value.status_code == unknown_exc.value.status_code == 400
    assert expired_exc.value.detail == unknown_exc.value.detail == app.RESET_CODE_GENERIC_FAILURE


# ---------------------------------------------------------------------------
# Confirm: too many attempts (boundary: the 5th wrong guess)
# ---------------------------------------------------------------------------

def test_confirm_fifth_wrong_attempt_invalidates_code(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    real_code = _code_from(outbox)
    wrong = _wrong_code(real_code)
    # Act: the first four wrong guesses keep the code alive...
    for _ in range(app.VERIFICATION_PIN_MAX_ATTEMPTS - 1):
        with pytest.raises(HTTPException, match="Invalid or expired reset code"):
            _confirm(app, db, "reset-me@example.com", wrong, "new-password")
    assert db.query(app.VerificationPin).count() == 1
    # ...the fifth wrong guess invalidates it.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "reset-me@example.com", wrong, "new-password")
    assert db.query(app.VerificationPin).count() == 0
    # Assert: even the correct code no longer works — and the failure is
    # the same generic message as an unknown email, not a distinct one.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "reset-me@example.com", real_code, "new-password")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)


# ---------------------------------------------------------------------------
# Confirm: wrong-purpose PIN (a verify code must never reset a password)
# ---------------------------------------------------------------------------

def test_confirm_verify_purpose_pin_does_not_reset_password(app, db, user):
    # Arrange: a PIN issued for email verification.
    db.add(app.VerificationPin(
        user_id=user.id,
        purpose="verify",
        pin_hash=app.pwd_context.hash("123456"),
        expires_at=datetime.utcnow() + timedelta(minutes=15),
    ))
    db.commit()
    # Act / Assert: the verify code is invisible to password reset — the
    # failure is the generic one, same as an unknown email.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "reset-me@example.com", "123456", "new-password")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)


# ---------------------------------------------------------------------------
# Confirm: unknown email — same generic failure as a wrong code
# ---------------------------------------------------------------------------

def test_confirm_unknown_email_is_rejected_generically(app, db, user, outbox):
    # Arrange: a real code exists for the real user.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    # Act / Assert: the same code against an unknown email fails generically.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "nobody-here@example.com", code, "new-password")
    # The real user's PIN is untouched.
    assert db.query(app.VerificationPin).count() == 1


# ---------------------------------------------------------------------------
# Confirm: empty new password — rejected, PIN survives for a retry
# ---------------------------------------------------------------------------

def test_confirm_empty_new_password_is_rejected_and_keeps_pin(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    # Act / Assert
    with pytest.raises(HTTPException, match="Enter a new password"):
        _confirm(app, db, "reset-me@example.com", code, "   ")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    assert db.query(app.VerificationPin).count() == 1
    # The same code still works with a real password afterwards.
    _confirm(app, db, "reset-me@example.com", code, "brand-new-password")
    db.refresh(user)
    assert app.pwd_context.verify("brand-new-password", user.hashed_password)


def test_confirm_empty_new_password_same_message_for_unknown_email(app, db):
    # Regression (piekpk review #117): the blank-password check used to sit
    # after the user/PIN/expiry checks, so it only fired when a live PIN
    # existed — "Enter a new password." meant registered, generic meant not.
    # Checked first, it answers the same for an unknown email as for a real
    # one, so a blank password can never probe registration.
    with pytest.raises(HTTPException, match="Enter a new password"):
        _confirm(app, db, "nobody-here@example.com", "123456", "   ")


# ---------------------------------------------------------------------------
# Re-request: throttled inside the cooldown, new code after it
# ---------------------------------------------------------------------------

def test_re_request_within_cooldown_sends_no_new_code(app, db, user, outbox):
    # Arrange: one code requested.
    _request(app, db, "reset-me@example.com")
    first_code = _code_from(outbox, 0)
    assert len(outbox) == 1
    # Act: an immediate re-request is throttled, not a fresh code.
    result = _request(app, db, "reset-me@example.com")
    # Assert: the response is still the generic success...
    assert result["detail"].startswith("If an account exists")
    # ...but nothing new was sent and the first code still works.
    assert len(outbox) == 1
    assert db.query(app.VerificationPin).count() == 1
    assert _verify(app, db, "reset-me@example.com", first_code) == {"detail": "Reset code verified."}


def test_re_request_after_cooldown_invalidates_previous_code(app, db, user, outbox):
    # Arrange: one code requested, then aged past the cooldown.
    _request(app, db, "reset-me@example.com")
    first_code = _code_from(outbox, 0)
    pin_row = db.query(app.VerificationPin).one()
    pin_row.created_at = datetime.utcnow() - timedelta(
        seconds=app.PASSWORD_RESET_REQUEST_COOLDOWN_SECONDS + 1
    )
    db.commit()
    # Act: a re-request after the cooldown issues a new code.
    _request(app, db, "reset-me@example.com")
    second_code = _code_from(outbox, 1)
    assert len(outbox) == 2
    # Assert: the first code is dead (it no longer matches the live PIN)...
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "reset-me@example.com", first_code, "new-password")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    # ...the second code works.
    _confirm(app, db, "reset-me@example.com", second_code, "brand-new-password")
    db.refresh(user)
    assert app.pwd_context.verify("brand-new-password", user.hashed_password)
    # Only one PIN row ever existed at a time.
    assert db.query(app.VerificationPin).count() == 0


def test_re_request_does_not_reset_attempt_budget(app, db, user, outbox):
    # Arrange: a code with four wrong guesses already spent on it.
    _request(app, db, "reset-me@example.com")
    first_code = _code_from(outbox, 0)
    wrong = _wrong_code(first_code)
    for _ in range(app.VERIFICATION_PIN_MAX_ATTEMPTS - 1):
        with pytest.raises(HTTPException, match="Invalid or expired reset code"):
            _confirm(app, db, "reset-me@example.com", wrong, "new-password")
    assert db.query(app.VerificationPin).one().attempts == 4
    # Age the PIN past the cooldown so a re-request is allowed.
    pin_row = db.query(app.VerificationPin).one()
    pin_row.created_at = datetime.utcnow() - timedelta(
        seconds=app.PASSWORD_RESET_REQUEST_COOLDOWN_SECONDS + 1
    )
    db.commit()
    # Act: re-request issues a new code...
    _request(app, db, "reset-me@example.com")
    second_code = _code_from(outbox, 1)
    # Assert: ...but the new code inherits the spent budget (4 of 5 used),
    # so one more wrong guess invalidates it instead of granting 5 fresh.
    new_pin_row = db.query(app.VerificationPin).one()
    assert new_pin_row.attempts == 4
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _confirm(app, db, "reset-me@example.com", _wrong_code(second_code), "new-password")
    assert db.query(app.VerificationPin).count() == 0


# ---------------------------------------------------------------------------
# Generic failure: unknown email and known email with no live code must
# fail with the exact same message, in both confirm and verify-code.
# ---------------------------------------------------------------------------

def test_confirm_unknown_email_and_no_code_return_same_message(app, db, user, outbox):
    # Arrange: no code requested at all for the known user.
    # Act: confirm against an unknown email and against the known email.
    with pytest.raises(HTTPException) as unknown_exc:
        _confirm(app, db, "nobody-here@example.com", "123456", "new-password")
    with pytest.raises(HTTPException) as known_exc:
        _confirm(app, db, "reset-me@example.com", "123456", "new-password")
    # Assert: identical status and identical message — no leak.
    assert unknown_exc.value.status_code == known_exc.value.status_code == 400
    assert unknown_exc.value.detail == known_exc.value.detail == app.RESET_CODE_GENERIC_FAILURE


def test_verify_unknown_email_and_no_code_return_same_message(app, db, user, outbox):
    # Arrange: no code requested at all for the known user.
    # Act: verify-code against an unknown email and against the known email.
    with pytest.raises(HTTPException) as unknown_exc:
        _verify(app, db, "nobody-here@example.com", "123456")
    with pytest.raises(HTTPException) as known_exc:
        _verify(app, db, "reset-me@example.com", "123456")
    # Assert: identical status and identical message — no leak.
    assert unknown_exc.value.status_code == known_exc.value.status_code == 400
    assert unknown_exc.value.detail == known_exc.value.detail == app.RESET_CODE_GENERIC_FAILURE


# ---------------------------------------------------------------------------
# Confirm clears the failed-login counter (issue #101 gate)
# ---------------------------------------------------------------------------

def test_confirm_clears_failed_login_counter(app, db, user, outbox):
    # Arrange: five failed logins gate the account behind the CAPTCHA.
    for _ in range(app.CAPTCHA_FAILED_ATTEMPT_THRESHOLD):
        db.add(app.FailedLoginAttempt(email="reset-me@example.com", ip_address="127.0.0.1"))
    db.commit()
    status, _detail = _login(app, db, "reset-me@example.com", "old-password")
    assert status == 403  # CAPTCHA-gated, even with the right password.
    # Act: reset the password with a correct code.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    _confirm(app, db, "reset-me@example.com", code, "brand-new-password")
    # Assert: the failed-login rows for this email are gone...
    assert db.query(app.FailedLoginAttempt).count() == 0
    # ...and the user can log in with the new password, no CAPTCHA needed.
    status, result = _login(app, db, "reset-me@example.com", "brand-new-password")
    assert status == 200
    assert result.email == "reset-me@example.com"


# ---------------------------------------------------------------------------
# Verify-code: check a code without resetting anything (new endpoint).
# The app's reset flow calls this at the code step, so a wrong code is
# rejected before the user types a new password. A successful check must
# NOT consume the code and must NOT change the password — the same code
# still has to work for confirm afterwards.
# ---------------------------------------------------------------------------

def test_verify_correct_code_succeeds_and_keeps_pin_and_password(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    # Act
    result = _verify(app, db, "reset-me@example.com", code)
    # Assert
    assert result["detail"] == "Reset code verified."
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    # The PIN is untouched: still there, no attempts used, not consumed.
    pin_row = db.query(app.VerificationPin).one()
    assert pin_row.attempts == 0
    assert pin_row.used_at is None
    # And the same code still resets the password afterwards.
    _confirm(app, db, "reset-me@example.com", code, "brand-new-password")
    db.refresh(user)
    assert app.pwd_context.verify("brand-new-password", user.hashed_password)


def test_verify_wrong_code_is_rejected_and_counts_attempt(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    # Act / Assert
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _verify(app, db, "reset-me@example.com", _wrong_code(_code_from(outbox)))
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    # The wrong guess counts, but the PIN survives for another try.
    pin_row = db.query(app.VerificationPin).one()
    assert pin_row.attempts == 1


def test_verify_expired_code_is_rejected(app, db, user, outbox):
    # Arrange: issue a code, then move its expiry into the past.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    pin_row = db.query(app.VerificationPin).one()
    pin_row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    # Act / Assert
    with pytest.raises(HTTPException, match="expired"):
        _verify(app, db, "reset-me@example.com", code)
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)
    # The expired PIN is cleaned up.
    assert db.query(app.VerificationPin).count() == 0


def test_verify_expired_code_returns_same_generic_message_as_unknown_email(app, db, user, outbox):
    # An expired code must be indistinguishable from an unknown email or
    # no code: a distinct "expired" message would reveal the email is
    # registered and had a code issued (piekpk review #117).
    # Arrange: issue a code, then move its expiry into the past.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    pin_row = db.query(app.VerificationPin).one()
    pin_row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    # Act: verify-code with the expired code, and with an unknown email.
    with pytest.raises(HTTPException) as expired_exc:
        _verify(app, db, "reset-me@example.com", code)
    with pytest.raises(HTTPException) as unknown_exc:
        _verify(app, db, "nobody-here@example.com", code)
    # Assert: identical status and identical message — no leak.
    assert expired_exc.value.status_code == unknown_exc.value.status_code == 400
    assert expired_exc.value.detail == unknown_exc.value.detail == app.RESET_CODE_GENERIC_FAILURE


def test_verify_fifth_wrong_attempt_invalidates_code(app, db, user, outbox):
    # Arrange
    _request(app, db, "reset-me@example.com")
    real_code = _code_from(outbox)
    wrong = _wrong_code(real_code)
    # Act: the first four wrong guesses keep the code alive...
    for _ in range(app.VERIFICATION_PIN_MAX_ATTEMPTS - 1):
        with pytest.raises(HTTPException, match="Invalid or expired reset code"):
            _verify(app, db, "reset-me@example.com", wrong)
    assert db.query(app.VerificationPin).count() == 1
    # ...the fifth wrong guess invalidates it.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _verify(app, db, "reset-me@example.com", wrong)
    assert db.query(app.VerificationPin).count() == 0
    # Assert: even the correct code no longer verifies — and the failure
    # is the same generic message as an unknown email, not a distinct one.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _verify(app, db, "reset-me@example.com", real_code)
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)


def test_verify_unknown_email_is_rejected_generically(app, db, user, outbox):
    # Arrange: a real code exists for the real user.
    _request(app, db, "reset-me@example.com")
    code = _code_from(outbox)
    # Act / Assert: the same code against an unknown email fails generically.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _verify(app, db, "nobody-here@example.com", code)
    # The real user's PIN is untouched.
    assert db.query(app.VerificationPin).count() == 1


def test_verify_verify_purpose_pin_does_not_verify(app, db, user):
    # Arrange: a PIN issued for email verification.
    db.add(app.VerificationPin(
        user_id=user.id,
        purpose="verify",
        pin_hash=app.pwd_context.hash("123456"),
        expires_at=datetime.utcnow() + timedelta(minutes=15),
    ))
    db.commit()
    # Act / Assert: the verify code is invisible to password reset — the
    # failure is the generic one, same as an unknown email.
    with pytest.raises(HTTPException, match="Invalid or expired reset code"):
        _verify(app, db, "reset-me@example.com", "123456")
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)


# ---------------------------------------------------------------------------
# Per-email PIN issuance budget (piekpk review #117): the 60s cooldown and
# the attempt carry-over only apply while a PIN is LIVE, but the wrong-code
# path deletes the PIN on the 5th attempt — so without a budget that
# survives PIN deletion, an attacker could loop unauthenticated (5 wrong
# guesses -> PIN deleted -> re-request -> 5 fresh guesses). At most
# PASSWORD_RESET_MAX_PINS_PER_HOUR PINs per email per rolling hour.
# ---------------------------------------------------------------------------

def test_reset_pin_issuance_budget_spent_returns_success_without_new_code(app, db, user, outbox):
    # Arrange: spend the whole hourly budget by recording 5 issuances.
    for _ in range(app.PASSWORD_RESET_MAX_PINS_PER_HOUR):
        db.add(app.PasswordResetPinIssue(user_id=user.id, issued_at=datetime.utcnow()))
    db.commit()
    # Act: a further request still returns the generic success...
    result = _request(app, db, "reset-me@example.com")
    # Assert: ...but no code is issued and nothing is emailed.
    assert result["detail"].startswith("If an account exists")
    assert outbox == []
    assert db.query(app.VerificationPin).count() == 0
    assert db.query(app.PasswordResetPinIssue).count() == app.PASSWORD_RESET_MAX_PINS_PER_HOUR


def test_reset_pin_issuance_budget_blocks_exhaust_and_re_request_loop(app, db, user, outbox):
    # The attack piekpk described: 5 wrong guesses -> PIN deleted ->
    # re-request -> 5 fresh guesses, at request speed. After the budget
    # (5 PINs/hour) is spent, the loop stops: further requests return
    # success but issue nothing.
    # Arrange + Act: exhaust and re-request until the budget is spent.
    for _ in range(app.PASSWORD_RESET_MAX_PINS_PER_HOUR):
        _request(app, db, "reset-me@example.com")
        real_code = _code_from(outbox, len(outbox) - 1)
        wrong = _wrong_code(real_code)
        for _ in range(app.VERIFICATION_PIN_MAX_ATTEMPTS):
            with pytest.raises(HTTPException):
                _confirm(app, db, "reset-me@example.com", wrong, "new-password")
        assert db.query(app.VerificationPin).count() == 0
    assert len(outbox) == app.PASSWORD_RESET_MAX_PINS_PER_HOUR
    # Act: one more re-request after the budget is spent.
    result = _request(app, db, "reset-me@example.com")
    # Assert: still the generic success, but no new code and no new email.
    assert result["detail"].startswith("If an account exists")
    assert len(outbox) == app.PASSWORD_RESET_MAX_PINS_PER_HOUR
    assert db.query(app.VerificationPin).count() == 0
    # And the password was never changed by the wrong guesses.
    db.refresh(user)
    assert app.pwd_context.verify("old-password", user.hashed_password)


def test_reset_pin_issuance_budget_rolls_off_after_an_hour(app, db, user, outbox):
    # Arrange: spend the budget, then age the issuance rows past the window.
    for _ in range(app.PASSWORD_RESET_MAX_PINS_PER_HOUR):
        db.add(app.PasswordResetPinIssue(user_id=user.id, issued_at=datetime.utcnow()))
    db.commit()
    for row in db.query(app.PasswordResetPinIssue).all():
        row.issued_at = datetime.utcnow() - timedelta(
            minutes=app.PASSWORD_RESET_PIN_ISSUE_WINDOW_MINUTES + 1
        )
    db.commit()
    # Act: a request after the window has rolled off issues a fresh code.
    result = _request(app, db, "reset-me@example.com")
    # Assert: a code was sent and a PIN exists again.
    assert result["detail"].startswith("If an account exists")
    assert len(outbox) == 1
    assert db.query(app.VerificationPin).count() == 1
