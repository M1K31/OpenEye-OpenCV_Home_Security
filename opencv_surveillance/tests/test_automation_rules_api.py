# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""Automation rules must survive the round trip through the API and the database."""
import time
from datetime import datetime

import pytest

from backend.core.automation_engine import evaluate_rule_conditions

RULE = {
    "name": "Rule A",
    "person_name": "Bob",
    "enabled": True,
    "cooldown_seconds": 60,
    "conditions": {
        "cameras": ["front"],
        "time_range": {"start": "08:00", "end": "18:00"},
        "confidence_threshold": 0.5,
        "days_of_week": [0, 1],
    },
    "actions": [{"type": "record", "config": {"duration": 30}}],
}


@pytest.fixture
def rule(client, user_auth_headers):
    response = client.post("/api/automations/", json=RULE, headers=user_auth_headers)
    assert response.status_code == 201
    return response.json()


def test_rules_read_back_as_saved(client, user_auth_headers, rule):
    listed = client.get("/api/automations/", headers=user_auth_headers).json()["rules"]
    single = client.get(f"/api/automations/{rule['id']}", headers=user_auth_headers).json()
    for found in (rule, listed[0], single):
        assert {key: found[key] for key in RULE} == RULE


def test_a_rule_can_be_edited_and_switched_off(client, user_auth_headers, rule):
    url = f"/api/automations/{rule['id']}"
    change = {"conditions": {**RULE["conditions"], "cameras": ["yard"]},
              "actions": [{"type": "webhook", "config": {"url": "https://example.com"}}]}
    edited = client.put(url, json=change, headers=user_auth_headers)
    assert edited.status_code == 200
    assert {key: edited.json()[key] for key in change} == change
    toggled = client.patch(f"{url}/toggle", headers=user_auth_headers)
    assert toggled.json()["enabled"] is False


def test_an_update_cannot_blank_a_required_field(client, user_auth_headers, rule):
    url = f"/api/automations/{rule['id']}"
    for field in ("name", "person_name", "enabled", "actions", "cooldown_seconds"):
        answer = client.put(url, json={field: None}, headers=user_auth_headers)
        assert answer.status_code == 422, field
    cleared = client.put(url, json={"conditions": None}, headers=user_auth_headers)
    assert cleared.status_code == 200 and cleared.json()["conditions"] is None


@pytest.fixture
def new_york(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("this system cannot change its time zone for a test")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_hours_and_weekdays_are_local(new_york):
    detected = datetime(2026, 12, 29, 1, 30)  # UTC; Monday 20:30 in New York
    evening = {"time_range": {"start": "20:00", "end": "21:00"}, "days_of_week": [0]}
    assert evaluate_rule_conditions(evening, detected_at=detected)
    assert not evaluate_rule_conditions({"days_of_week": [1]}, detected_at=detected)
    overnight = {"time_range": {"start": "20:00", "end": "06:00"}}
    assert evaluate_rule_conditions(overnight, detected_at=detected)
    assert not evaluate_rule_conditions(overnight, detected_at=datetime(2026, 12, 29, 17, 0))
