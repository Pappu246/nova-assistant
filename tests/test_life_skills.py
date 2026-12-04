import datetime

import pytest

import life_skills as L

T = datetime.date(2026, 12, 1)          # Tuesday


def dc(q):
    return L.date_calc({"query": q}, today=T)


# ------------------------------------------------------------- amounts ---

@pytest.mark.parametrize("text,value", [
    ("10 lakh", 1_000_000), ("2 crore", 20_000_000), ("1.5k", 1500), ("₹2,500", 2500),
    ("rs 300", 300), ("5 hazaar", 5000), ("12,00,000", 1_200_000), ("abc", None),
])
def test_parse_amount(text, value):
    assert L.parse_amount(text) == value


# --------------------------------------------------------------- dates ---

@pytest.mark.parametrize("q,expected", [
    ("15 august me kitne din baaki hain",
     "Independence Day, 15 August 2027 (Sunday) me 257 din baaki hain (lagbhag 8 mahine)."),
    ("15/08/2027 tak kitne din", "Independence Day, 15 August 2027 (Sunday) me 257 din baaki hain (lagbhag 8 mahine)."),
    ("5 march me kitne din", "5 March 2027 (Friday) me 94 din baaki hain (lagbhag 3 mahine)."),
    ("christmas kab hai", "Christmas, 25 December 2026 (Friday) me 24 din baaki hain."),
    ("new year me kitne din", "New Year, 1 January 2027 (Friday) me 31 din baaki hain."),
    ("10 din baad kya date hogi", "11 December 2026 (Friday) hogi."),
    ("2 hafte baad", "15 December 2026 (Tuesday) hogi."),
    ("100 din pehle kya date thi", "23 August 2026 (Sunday) thi."),
    ("2 mahine baad", "1 February 2027 (Monday) hogi."),
    ("26 january 2027 ko kaunsa din hai", "Republic Day, 26 January 2027 ko Tuesday hoga."),
    ("15/08/1947 ko kaunsa din tha", "Independence Day, 15 August 1947 ko Friday tha."),
    ("1 dec", "1 December 2026 to aaj hi hai!"),
    ("1 jan 2026 se 15 march 2026 tak kitne din", "1 January 2026 se 15 March 2026 tak 73 din hain (lagbhag 2 mahine)."),
    ("15 august 2020 se kitne din ho gaye", "Independence Day, 15 August 2020 se 2299 din ho gaye (lagbhag 6 saal 4 mahine)."),
])
def test_date_calc(q, expected):
    assert dc(q) == expected


def test_month_end_clamps():
    assert L._add_months(datetime.date(2027, 1, 31), 1) == datetime.date(2027, 2, 28)
    assert L._add_months(datetime.date(2028, 1, 31), 1) == datetime.date(2028, 2, 29)


def test_leap_day_goes_to_next_leap_year():
    assert L.next_occurrence(2, 29, T) == datetime.date(2028, 2, 29)


def test_age():
    assert dc("meri date of birth 12 june 1995 hai meri umar kitni hai") == "Umar 31 saal 5 mahine hai. Agla birthday 193 din me."
    assert dc("1995 me paida hua to umar kitni") == \
        "Agar 1995 me paida hue to umar lagbhag 31 saal hai (birthday ke hisaab se 30 ya 31)."
    assert "happy birthday" in dc("1 december 2000 ko paida hua umar")
    assert "future" in dc("umar 5 march 2030")


def test_variable_festival_is_honest():
    out = dc("diwali kab hai")
    assert "panchang" in out and "badalti" in out


def test_invalid_dates_rejected():
    assert "samajh nahi" in dc("31/02 kitne din")
    assert "samajh nahi" in dc("kitne din baaki")
    assert "kaunsi date" in dc("")


# ------------------------------------------------------------- finance ---

@pytest.mark.parametrize("q,expected", [
    ("10 lakh ka loan 9% pe 5 saal emi",
     "10,00,000 rupaye ke loan pe 9% byaj, 5 saal: EMI 20,758 rupaye mahina. Kul byaj 2,45,501 rupaye, kul bharna 12,45,501 rupaye."),
    ("1000 pe 18% gst", "1,000 rupaye pe 18% GST = 180 rupaye. Total 1,180 rupaye (CGST 90 + SGST 90)."),
    ("1180 me 18% gst included hai", "1,180 rupaye me 18% GST shamil hai: asli keemat 1,000, GST 180 rupaye."),
    ("2000 pe 30% discount", "2,000 rupaye pe 30% discount: 600 rupaye bachenge, dene honge 1,400 rupaye."),
    ("1200 ka bill 4 logon me baanto", "1,200 rupaye 4 logon me: har ek ke 300 rupaye."),
    ("1500 ka bill 10% tip 3 log", "1,500 rupaye (10% tip milake 1,650) 3 logon me: har ek ke 550 rupaye."),
    ("1 lakh ki fd 7% pe 3 saal",
     "1,00,000 rupaye ki FD 7% pe 3 saal: maturity pe lagbhag 1,23,144 rupaye milenge (byaj 23,144). Quarterly compounding maan ke."),
    ("10000 pe 5% simple interest 2 saal", "10,000 rupaye pe 5% saalana, 2 saal: simple interest 1,000 rupaye, total 11,000."),
    ("200 me se 50 kitne percent hai", "50, 200 ka 25% hai."),
    ("50000 se 60000 salary kitne percent badhi", "50,000 se 60,000: 20% badha."),
])
def test_finance(q, expected):
    assert L.finance_calc({"query": q}) == expected


def test_sip_monthly_amount_is_not_the_period():
    out = L.finance_calc({"query": "5000 mahina sip 12% 10 saal"})
    assert out.startswith("5,000 rupaye mahina SIP, 12% saalana return, 10 saal: lagbhag 11,61,695 rupaye")
    assert "guaranteed nahi" in out


def test_emi_months_and_zero_rate():
    assert "EMI 4,442 rupaye" in L.finance_calc({"query": "emi 50000 12 percent 12 mahine"})
    assert "EMI 10,000 rupaye" in L.finance_calc({"query": "1.2 lakh loan 0% 12 mahine emi"})


def test_finance_missing_parts_ask():
    assert "teen cheezein" in L.finance_calc({"query": "10 lakh ka loan emi"})
    assert "samajh nahi" in L.finance_calc({"query": "kuch bhi"})
    assert "sahi nahi" in L.finance_calc({"query": "10 lakh loan 90% 5 saal emi"})


# ----------------------------------------------------------------- bmi ---

def test_bmi():
    assert L.bmi({"query": "mera weight 70 kg height 5 feet 8 inch bmi"}).startswith("BMI 23.5 hai - normal.")
    assert L.bmi({"query": "bmi 60 kilo 165 cm"}).startswith("BMI 22.0 hai - normal.")
    assert "obese" in L.bmi({"query": "weight 90 height 1.7 m"})
    assert "underweight" in L.bmi({"weight": 45, "height": 175})
    assert L.bmi({"weight": "70", "height": "5 feet 8"}).startswith("BMI 23.5")
    assert "weight aur height" in L.bmi({"query": "bmi batao"})
    assert "sahi nahi" in L.bmi({"weight": 5, "height": 170})


# --------------------------------------------------------------- focus ---

def test_focus_mode_start_status_stop():
    added, deleted = [], []
    now = datetime.datetime(2026, 12, 1, 10, 0)
    add = lambda text, when: added.append((text, when)) or "Theek hai Boss"
    delete = lambda q: deleted.append(q) or "hata diya"
    out = L.focus_mode({"action": "start", "minutes": 30}, add=add, delete=delete, now=now)
    assert "30 minute" in out and "10:30 AM" in out
    assert added == [(L.FOCUS_LABEL, "30 minute baad")]
    out = L.focus_mode({"action": "status"}, add=add, delete=delete, now=now + datetime.timedelta(minutes=12))
    assert out == "Focus session me 18 minute baaki hain."
    assert L.focus_mode({"action": "stop"}, add=add, delete=delete, now=now) == "Focus session band kar diya."
    assert deleted == ["Focus session khatam"]
    assert "chal nahi raha" in L.focus_mode({"action": "stop"}, add=add, delete=delete, now=now)


def test_focus_mode_limits_and_failed_reminder():
    add = lambda text, when: "Boss, samay samajh nahi aaya"
    assert "5 se 180" in L.focus_mode({"minutes": 2}, add=add, delete=lambda q: "")
    assert L.focus_mode({"minutes": 25}, add=add, delete=lambda q: "") == "Boss, samay samajh nahi aaya"
    assert L._focus["end"] is None


def test_focus_label_finds_its_reminder():
    """stop deletes by 'Focus session khatam' - must match the label words."""
    assert "focus session khatam" in L.FOCUS_LABEL.lower()
