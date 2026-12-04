"""whatsapp_call contact lookup: EXACT name only, never a substring match.

Before: whatsapp_call used _resolve_contact(), which matched contacts by
substring ('Sam' -> 'Samir') and logged that other person's number as if it
were the target's, assuming +91. Now it uses the same exact resolver as
whatsapp_send (_wa_resolve_phone_exact). A name saved with several different
numbers is ambiguous and the call is refused before WhatsApp is touched.

The call itself still opens the chat BY NAME with the exact header check;
no number is ever dialled. Everything here is offline: the chat-open layer is
replaced, contacts live in a tmp file.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import comms_agent


@pytest.fixture
def call_env(monkeypatch, tmp_path):
    contacts = tmp_path / "contacts.json"
    monkeypatch.setattr(comms_agent, "CONTACTS_PATH", str(contacts))
    opened = []

    def fake_open(name, after_open=None, wait_load=12):
        opened.append(name)
        return True, "uia invoke 'Voice call'", comms_agent.WA_CALL_DETECTED

    def no_substring_resolver(*_a, **_k):
        raise AssertionError("whatsapp_call must not use the substring resolver")

    monkeypatch.setattr(comms_agent, "_wa_open_chat_and_run", fake_open)
    monkeypatch.setattr(comms_agent, "_resolve_contact", no_substring_resolver)

    def save(data):
        contacts.write_text(json.dumps(data), encoding="utf-8")

    return save, opened


def test_substring_contact_is_not_used(call_env, capsys):
    save, opened = call_env
    save({"Samir": {"phone": "+919812345678"}})
    reply = comms_agent.whatsapp_call({"contact": "Sam"})
    out = capsys.readouterr().out
    assert opened == ["Sam"], opened
    assert "laga diya" in reply
    assert "5678" not in out and "9812345678" not in out, out


def test_exact_contact_logs_only_masked_number(call_env, capsys):
    save, opened = call_env
    save({"Pinkesh": {"phone": "+919876543210"}})
    reply = comms_agent.whatsapp_call({"contact": "pinkesh "})
    out = capsys.readouterr().out
    assert opened == ["pinkesh"], opened
    assert "laga diya" in reply
    assert "...3210" in out
    assert "9876543210" not in out and "+91" not in out, out


@pytest.mark.parametrize("contacts", [
    {"Ravi": {"phone": "+919876543210"}, "ravi ": {"phone": "+14155552671"}},
    {"Ravi": {"phone": "+919876543210"}, "RAVI": {"phone": "9123456780"}},   # stray legacy entry
    {"Ravi": {"phone": "+919876543210"}, " Ravi": {"phone": "12-34"}},       # one unusable number
])
def test_ambiguous_exact_name_refuses_before_whatsapp(call_env, contacts):
    save, opened = call_env
    save(contacts)
    reply = comms_agent.whatsapp_call({"contact": "Ravi", "video": True})
    assert opened == [], "WhatsApp must not be touched for an ambiguous name"
    assert "nahi laga paya, fail" in reply and "video call" in reply
    assert "laga diya" not in reply


def test_same_number_saved_twice_is_not_ambiguous(call_env):
    save, opened = call_env
    save({"Ravi": {"phone": "+919876543210"}, "ravi": {"phone": "+91 98765 43210"}})
    reply = comms_agent.whatsapp_call({"contact": "Ravi"})
    assert opened == ["Ravi"] and "laga diya" in reply


@pytest.mark.parametrize("contacts", [
    {},                                              # unknown name: WhatsApp name search
    {"Ravi": {"phone": "9876543210"}},               # old 10-digit entry (not trusted, not needed)
    {"Ravi": {"email": "ravi@example.invalid"}},     # no phone at all
])
def test_name_path_still_used_without_unique_number(call_env, contacts):
    save, opened = call_env
    save(contacts)
    reply = comms_agent.whatsapp_call({"contact": "Ravi"})
    assert opened == ["Ravi"] and "laga diya" in reply


def test_number_target_skips_contact_lookup(call_env, monkeypatch):
    save, opened = call_env
    save({"Ravi": {"phone": "+919876543210"}, "ravi ": {"phone": "+14155552671"}})

    def no_lookup(*_a, **_k):
        raise AssertionError("a spoken/typed number needs no contact lookup")

    monkeypatch.setattr(comms_agent, "_wa_resolve_phone_exact", no_lookup)
    reply = comms_agent.whatsapp_call({"contact": "+91 98765 43210"})
    assert opened == ["+91 98765 43210"] and "laga diya" in reply


def test_contacts_read_error_does_not_crash(call_env, monkeypatch):
    _save, opened = call_env

    def boom(_path):
        raise OSError("disk")

    monkeypatch.setattr(comms_agent, "_load_json", boom)
    reply = comms_agent.whatsapp_call({"contact": "Ravi"})
    assert opened == ["Ravi"] and "laga diya" in reply


def test_whatsapp_call_source_has_no_substring_resolver():
    import inspect
    src = inspect.getsource(comms_agent.whatsapp_call)
    assert "_resolve_contact(" not in src
    assert "_wa_resolve_phone_exact(" in src
