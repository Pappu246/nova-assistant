import datetime
import json
import os

import trackers

NOW = datetime.datetime(2026, 12, 1, 10, 0)
TODAY = NOW.date()


def test_add_expense_parses_amount_item_category():
    out = trackers.add_expense({"query": "200 rupaye chai pe kharch kiye"}, now=NOW)
    assert out == "Likh liya: 200 rupaye - chai (khana). Aaj ka kul kharcha 200 rupaye."
    out = trackers.add_expense({"query": "maine 1.5k petrol pe kharch kiye"}, now=NOW)
    assert out == "Likh liya: 1,500 rupaye - petrol (travel). Aaj ka kul kharcha 1,700 rupaye."
    out = trackers.add_expense({"amount": 999, "item": "jeans"}, now=NOW)
    assert "(shopping)" in out


def test_expense_needs_amount_and_sane_value():
    assert "Kitne rupaye" in trackers.add_expense({"query": "chai pe kharch kiye"}, now=NOW)
    assert "itna bada" in trackers.add_expense({"amount": 5e9}, now=NOW)
    assert not os.path.exists(trackers.DB_PATH)


def test_expense_report_periods():
    trackers.add_expense({"query": "200 chai"}, now=NOW)
    trackers.add_expense({"query": "500 petrol"}, now=NOW)
    trackers.add_expense({"query": "300 dawai"}, now=NOW - datetime.timedelta(days=1))
    trackers.add_expense({"query": "1000 rent"}, now=NOW - datetime.timedelta(days=20))
    today = trackers.expense_report({"period": "today"}, now=NOW)
    assert today.startswith("Aaj ka kharcha: 700 rupaye, 2 entries. travel 500 rupaye, khana 200 rupaye.")
    assert "Detail: chai 200 rupaye; petrol 500 rupaye." in today
    assert trackers.expense_report({"period": "kal"}, now=NOW).startswith("Kal ka kharcha: 300 rupaye")
    assert trackers.expense_report({"period": "week"}, now=NOW).startswith("Is hafte ka kharcha: 1,000 rupaye")
    # NOW is 1 December: yesterday (30 Nov) and 20 days ago belong to last month
    assert trackers.expense_report({"period": "month"}, now=NOW).startswith("Is mahine ka kharcha: 700 rupaye")
    assert trackers.expense_report({"period": "last_month"}, now=NOW).startswith("Pichhle mahine ka kharcha: 1,300 rupaye")
    assert trackers.expense_report({"period": "all"}, now=NOW).startswith("Ab tak ka kharcha: 2,000 rupaye")
    assert trackers.expense_report({"period": "today", "category": "travel"}, now=NOW).startswith(
        "Aaj ka kharcha (travel): 500 rupaye")
    assert trackers.expense_report({"query": "is mahine kitna"}, now=NOW).startswith("Is mahine")


def test_undo_expense_removes_only_last():
    trackers.add_expense({"query": "200 chai"}, now=NOW)
    trackers.add_expense({"query": "50 samosa"}, now=NOW)
    assert trackers.undo_expense() == "Aakhri entry hata di: samosa - 50 rupaye."
    assert "200 rupaye" in trackers.expense_report({"period": "today"}, now=NOW)
    trackers.undo_expense()
    assert trackers.undo_expense() == "Koi kharcha likha hi nahi hai."


def test_corrupt_file_is_moved_aside():
    with open(trackers.DB_PATH, "w") as f:
        f.write("{broken")
    out = trackers.add_expense({"query": "100 chai"}, now=NOW)
    assert "purani kharab file alag rakh di" in out
    folder = os.path.dirname(trackers.DB_PATH)
    assert any(n.startswith("trackers.json.corrupt-") for n in os.listdir(folder))
    with open(trackers.DB_PATH) as f:
        assert json.load(f)["expenses"][0]["amount"] == 100


def test_habits_water_goal_and_streak():
    assert trackers.log_habit({"habit": "paani", "count": 3}, now=NOW) == \
        "Note kar liya! Aaj paani 3 glass. Goal 8 - 5 aur."
    assert trackers.log_habit({"habit": "maine 5 glass paani piya"}, now=NOW).endswith("Aaj ka goal poora - shabaash Boss!")
    for d in (2, 1):
        trackers.log_habit({"habit": "exercise"}, now=NOW - datetime.timedelta(days=d))
    assert trackers.log_habit({"habit": "gym ho gaya"}, now=NOW) == "Note kar liya! Aaj exercise 1 baar. Lagatar 3 din se!"
    rep = trackers.habit_report({"habit": "paani"}, now=NOW)
    assert rep.startswith("Aaj paani 8 glass (goal 8), pichhle 7 din me 8.")
    assert trackers.habit_report({}, now=NOW) == "Aaj: exercise 1 baar, paani 8 glass."
    assert "Lagatar 3 din" in trackers.habit_report({"habit": "exercise"}, now=NOW)


def test_streak_survives_until_today_is_logged():
    logs = [{"ts": (TODAY - datetime.timedelta(days=d)).isoformat()} for d in (1, 2)]
    assert trackers._streak(logs, TODAY) == 2
    assert trackers._streak([{"ts": (TODAY - datetime.timedelta(days=3)).isoformat()}], TODAY) == 0


def test_habit_goal_and_limits():
    assert trackers.set_habit_goal({"habit": "roz 10 glass paani ka goal"}) == "Theek hai, roz 10 glass paani ka goal set."
    assert "Goal 10" in trackers.log_habit({"habit": "paani"}, now=NOW)
    assert "itna" in trackers.log_habit({"habit": "paani", "count": 500}, now=NOW)
    assert "Kya note" in trackers.log_habit({"habit": ""}, now=NOW)


def test_birthdays_save_list_today_forget():
    assert trackers.save_birthday({"name": "Rahul", "date": "5 march"}, today=TODAY) == \
        "Yaad rakh liya: Rahul ka birthday 5 March. Agla 94 din baad hai. Us din yaad dila dunga."
    trackers.save_birthday({"name": "Priya ka", "date": "1 december 1998"}, today=TODAY)
    trackers.save_birthday({"name": "Amit", "date": "02/12"}, today=TODAY)
    assert trackers.list_birthdays({"name": "rahul"}, today=TODAY) == "Rahul ka birthday 5 March ko hai - 94 din baaki."
    assert trackers.list_birthdays({"name": "priya"}, today=TODAY) == "Priya ka birthday aaj hi hai!"
    assert trackers.list_birthdays({}, today=TODAY) == "Aane wale birthdays: Priya - aaj; Amit - kal."
    assert trackers.birthday_line(TODAY) == \
        "Aaj Priya ka birthday hai (28 saal) - wish karna mat bhoolna! Kal Amit ka birthday hai."
    assert trackers.forget_birthday({"name": "amit"}) == "Amit ka birthday hata diya."
    assert "nahi hai" in trackers.forget_birthday({"name": "amit"})
    assert "nahi pata" in trackers.list_birthdays({"name": "sonu"}, today=TODAY)


def test_birthday_needs_a_real_date():
    assert "kis date" in trackers.save_birthday({"name": "Rahul", "date": "jaldi"}, today=TODAY)
    assert "Kiska" in trackers.save_birthday({"name": "", "date": "5 march"}, today=TODAY)
    assert "kis date" in trackers.save_birthday({"name": "Rahul", "date": "31/02"}, today=TODAY)


def test_briefing_mentions_birthday(monkeypatch):
    import extra_skills
    trackers.save_birthday({"name": "Priya", "date": "%d %s" % (datetime.date.today().day,
                                                              datetime.date.today().strftime("%B"))})
    out = extra_skills.daily_briefing({"news": "no"}, parts={
        "weather": lambda: None, "reminders": lambda: None, "calendar": lambda: None, "todo": lambda: None})
    assert "Aaj Priya ka birthday hai" in out


def test_birthday_watch_says_once_per_day():
    import system_watch
    w = system_watch.BirthdayWatch()
    assert w.check(TODAY, line="Aaj Priya ka birthday hai!") == "Boss, aaj Priya ka birthday hai!"
    assert w.check(TODAY, line="Aaj Priya ka birthday hai!") is None
    assert w.check(TODAY + datetime.timedelta(days=1), line="") is None
