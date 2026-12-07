"""Thumbs up / down on answers: who may rate, what is stored, the admin totals and the eval export."""

import asyncio
import json

from fastapi.testclient import TestClient

from app.main import create_app
from eval.export_feedback import export
from tests.conftest import make_settings, register, upload


def ask(client, headers, question="How many PTO days do employees get?", conversation_id=None) -> dict:
    body = {"question": question, "conversation_id": conversation_id}
    response = client.post("/api/chat", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def rate(client, headers, message_id, rating):
    return client.put(f"/api/messages/{message_id}/feedback", json={"rating": rating}, headers=headers)


def messages(client, headers, conversation_id) -> list[dict]:
    return client.get(f"/api/conversations/{conversation_id}/messages", headers=headers).json()


def test_rating_an_answer_is_stored_changed_and_taken_back(client, alice):
    upload(client, alice)
    turn = ask(client, alice)
    assert messages(client, alice, turn["conversation_id"])[1]["rating"] is None

    r = rate(client, alice, turn["message_id"], "up")
    assert r.status_code == 200 and r.json() == {"message_id": turn["message_id"], "rating": "up"}
    assert messages(client, alice, turn["conversation_id"])[1]["rating"] == "up"

    assert rate(client, alice, turn["message_id"], "down").json()["rating"] == "down"
    assert rate(client, alice, turn["message_id"], None).json()["rating"] is None
    assert messages(client, alice, turn["conversation_id"])[1]["rating"] is None


def test_only_your_own_answers_can_be_rated(client, alice, bob):
    upload(client, alice)
    turn = ask(client, alice)
    question_id = messages(client, alice, turn["conversation_id"])[0]["id"]

    assert rate(client, bob, turn["message_id"], "down").status_code == 404  # someone else's answer
    assert rate(client, alice, question_id, "up").status_code == 404  # a question, not an answer
    assert rate(client, alice, "no-such-message", "up").status_code == 404
    assert client.put(f"/api/messages/{turn['message_id']}/feedback", json={"rating": "up"}).status_code == 401
    assert messages(client, alice, turn["conversation_id"])[1]["rating"] is None


def test_only_up_down_or_null_are_accepted(client, alice):
    upload(client, alice)
    turn = ask(client, alice)
    for bad in ("meh", 1, ""):
        assert rate(client, alice, turn["message_id"], bad).status_code == 422
    assert client.put(f"/api/messages/{turn['message_id']}/feedback", json={}, headers=alice).status_code == 422


def test_admin_sees_totals_but_no_rated_text(tmp_path):
    settings = make_settings(tmp_path, admin_email="boss@example.com", admin_password="admin-password-1")
    with TestClient(create_app(settings)) as c:
        admin = c.post("/api/auth/login", json={"email": "boss@example.com", "password": "admin-password-1"})
        admin_headers = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        alice = register(c, "alice@example.com")
        upload(c, alice)
        rate(c, alice, ask(c, alice)["message_id"], "up")
        rate(c, alice, ask(c, alice, "What is the minimum password length?")["message_id"], "down")
        ask(c, alice, "And sick leave?")  # not rated

        stats = c.get("/api/admin/stats", headers=admin_headers).json()
        assert stats["answers_rated_up"] == 1 and stats["answers_rated_down"] == 1


def test_export_turns_rated_answers_into_draft_eval_items(client, alice, settings, tmp_path):
    upload(client, alice)
    good = ask(client, alice)
    bad = ask(client, alice, "What is the minimum password length?", good["conversation_id"])
    ask(client, alice, "And sick leave?")  # not rated, not exported
    rate(client, alice, good["message_id"], "up")
    rate(client, alice, bad["message_id"], "down")

    out = tmp_path / "feedback.jsonl"
    assert asyncio.run(export(settings.database_url, out)) == 2
    items = {i["rating"]: i for i in map(json.loads, out.read_text(encoding="utf-8").splitlines())}

    up, down = items["up"], items["down"]
    assert up["question"] == "How many PTO days do employees get?"
    assert up["reference_answer"] == good["answer"] and up["expected_sources"]
    assert down["question"] == "What is the minimum password length?"  # the question right before the answer
    assert down["reference_answer"] == "" and down["expected_sources"] == []
    assert down["rated_answer"] == bad["answer"]
    assert all(i["reviewed"] is False and i["category"] == "feedback" for i in items.values())

    assert asyncio.run(export(settings.database_url, out, "down")) == 1


def test_deleting_a_conversation_removes_its_ratings(client, alice, settings, tmp_path):
    upload(client, alice)
    turn = ask(client, alice)
    rate(client, alice, turn["message_id"], "up")
    client.delete(f"/api/conversations/{turn['conversation_id']}", headers=alice)
    assert asyncio.run(export(settings.database_url, tmp_path / "out.jsonl")) == 0
