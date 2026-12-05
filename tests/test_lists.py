"""lists.py - shopping / to-do lists (isolated lists.json per test)."""
import json
import os

import pytest

import lists
import policy


def test_add_show_remove_clear():
    assert lists.list_add({"item": "doodh, anda aur bread", "list": "shopping list"}).startswith(
        "doodh, anda, bread Shopping list me daal diya. Ab 3 items hain.")
    assert "pehle se" in lists.list_add({"item": "Doodh", "list": "grocery"})
    assert lists.list_show({"list": "saman"}) == "Shopping list me 3 items: doodh, anda, bread."
    assert lists.list_remove({"item": "anda"}) == "anda list se hata diya."
    assert lists.list_clear({"list": "shopping"}) == "Shopping list khali kar di (2 items hataye)."
    assert lists.list_show({"list": "shopping"}) == "Shopping list khali hai."


def test_default_list_is_todo_and_show_all():
    lists.list_add({"item": "report likhna"})
    lists.list_add({"item": "chai patti", "list": "shopping"})
    assert lists.list_show() == "To-do list: report likhna. Shopping list: chai patti."


def test_remove_partial_and_missing():
    lists.list_add({"item": "doodh ka packet, bread", "list": "shopping"})
    reply = lists.list_remove({"item": "doodh aur sabzi", "list": "shopping"})
    assert reply == "doodh ka packet list se hata diya. sabzi nahi mila."


def test_remove_ambiguous_partial_keeps_both():
    lists.list_add({"item": "red pen, blue pen", "list": "shopping"})
    assert "nahi mila" in lists.list_remove({"item": "pen"})
    assert lists.list_show({"list": "shopping"}).endswith("red pen, blue pen.")


def test_empty_requests():
    assert "kya daalna" in lists.list_add({"item": ""})
    assert "kya hatana" in lists.list_remove({})
    assert lists.list_show() == "Boss, abhi koi list nahi hai."


def test_split_items():
    assert lists.split_items("doodh, anda aur bread and butter; jam") == [
        "doodh", "anda", "bread", "butter", "jam"]
    assert lists.split_items("ek kilo aata") == ["ek kilo aata"]       # quantity kept


def test_corrupt_file_is_moved_aside_not_overwritten():
    with open(lists.DB_PATH, "w", encoding="utf-8") as f:
        f.write("{broken")
    lists.list_add({"item": "doodh", "list": "shopping"})
    folder = os.path.dirname(lists.DB_PATH)
    backups = [n for n in os.listdir(folder) if ".corrupt-" in n]
    assert len(backups) == 1
    assert open(os.path.join(folder, backups[0]), encoding="utf-8").read() == "{broken"
    assert json.load(open(lists.DB_PATH, encoding="utf-8")) == {"shopping": ["doodh"]}


def test_policy():
    for t in ("list_add", "list_show", "list_remove"):
        assert policy.classify(t, {}) == policy.SAFE
    assert policy.classify("list_clear", {}) == policy.ASK
    assert policy.make_confirmation_message("list_clear", {"list": "shopping"}) == \
        "'shopping' list poori khali karni hai?"
