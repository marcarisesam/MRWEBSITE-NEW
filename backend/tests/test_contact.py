"""Backend tests for Marca Rise — POST /api/contact and persistence."""
import os
import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://marca-rise-analysis.preview.emergentagent.com").rstrip("/")
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "test_database")


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def mongo_col():
    c = MongoClient(MONGO_URL)
    yield c[DB_NAME].contact_submissions
    c.close()


# Health check
def test_api_root(session):
    r = session.get(f"{BASE_URL}/api/")
    assert r.status_code == 200
    assert "message" in r.json()


# Valid contact submission
def test_contact_success_and_persistence(session, mongo_col):
    payload = {
        "full_name": "TEST_QA Bot",
        "email": "qa+bot@example.com",
        "phone": "+91 9999999999",
        "services": ["UI/UX Design", "Web Development"],
        "website_url": "https://example.com",
        "message": "This is an automated test submission for the contact form.",
    }
    r = session.post(f"{BASE_URL}/api/contact", json=payload)
    # Backend should return 200 if Resend accepts; 502 if Resend rejects sandbox email.
    assert r.status_code in (200, 502), f"Unexpected {r.status_code}: {r.text}"
    if r.status_code == 200:
        data = r.json()
        assert data.get("status") == "success"
        assert "id" in data and isinstance(data["id"], str)
        # Verify persistence
        doc = mongo_col.find_one({"id": data["id"]})
        assert doc is not None
        assert doc["full_name"] == "TEST_QA Bot"
        assert doc["email"] == "qa+bot@example.com"
        assert doc["services"] == ["UI/UX Design", "Web Development"]
        assert doc["email_status"] in ("sent", "failed", "skipped_no_api_key")
    else:
        # 502 path: should still persist record with failed status
        recent = list(mongo_col.find({"email": "qa+bot@example.com"}).sort("created_at", -1).limit(1))
        assert len(recent) >= 1
        assert recent[0]["email_status"] == "failed"


# Validation: missing required fields
def test_contact_missing_fields(session):
    r = session.post(f"{BASE_URL}/api/contact", json={})
    assert r.status_code == 422


def test_contact_bad_email(session):
    payload = {
        "full_name": "TEST_X",
        "email": "not-an-email",
        "phone": "1234567",
        "services": ["UI/UX Design"],
        "message": "hello world",
    }
    r = session.post(f"{BASE_URL}/api/contact", json=payload)
    assert r.status_code == 422


def test_contact_empty_services(session):
    payload = {
        "full_name": "TEST_X",
        "email": "ok@example.com",
        "phone": "1234567",
        "services": [],
        "message": "hello world here",
    }
    r = session.post(f"{BASE_URL}/api/contact", json=payload)
    assert r.status_code == 422


def test_contact_short_message(session):
    payload = {
        "full_name": "TEST_X",
        "email": "ok@example.com",
        "phone": "1234567",
        "services": ["UI/UX Design"],
        "message": "hi",
    }
    r = session.post(f"{BASE_URL}/api/contact", json=payload)
    assert r.status_code == 422


# Cleanup
def test_cleanup_test_data(mongo_col):
    res = mongo_col.delete_many({"full_name": {"$regex": "^TEST_"}})
    assert res.acknowledged
