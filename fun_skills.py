"""Light, offline fun: jokes, motivation, paheliyan, fun facts, pahade.

"ek joke sunao", "motivate karo", "paheli pucho" -> "jawab batao",
"koi fact batao", "7 ka pahada".
Nothing repeats until the whole list has been used once.
"""
import random
import re
import time

JOKES = [
    "Teacher: Tum late kyun aaye? Student: Sir, board pe likha tha 'School ahead, go slow'!",
    "Mummy: Itni der se phone me kya dekh rahe ho? Beta: Mummy, 'phone kam chalane ke 10 tarike' padh raha hoon!",
    "Teacher: Agar tumhare paas 10 aam hain aur main 5 maang loon, to kitne bachenge? Pappu: Ma'am, 10 hi - main doonga hi nahi!",
    "Boss: Office late kyun aaye? Employee: Sir, sapne me meeting chal rahi thi, beech me uthna accha nahi lagta!",
    "Ek computer ne doosre se poocha: Itne thake hue kyun ho? Doosra bola: Kal raat bahut saari windows khuli reh gayi thi!",
    "Dost se Wi-Fi password poocha, wo bola: pehle chai pilao. Bahut try kiya, password nikla 'pehlechaipilao'!",
    "Student: Sir, jo kaam maine kiya hi nahi, uski saza milegi? Sir: Bilkul nahi. Student: Phir theek hai, maine homework nahi kiya!",
    "Doctor: Khaansi ab kaisi hai? Patient: Pehle se behtar doctor sahab, raat bhar practice jo ki!",
    "Ek machhar doosre se: Aaj party hai! Doosra: Kahan? Pehla: Wo bhaiya bina machhardani ke so rahe hain!",
    "Pappu ne calendar chura liya. Ab use 12 mahine ki saza hui hai!",
    "Teacher: Sabse purana jaanwar kaunsa hai? Student: Zebra sir, kyunki wo black and white hai!",
    "Doctor: Roz ek seb khaya karo. Patient: Doctor sahab, phone wala chalega? Wo bhi Apple hai!",
    "Pati: Aaj khane me kya hai? Patni: Jo kal tha. Pati: Kal to kuch bana hi nahi tha! Patni: Haan, wahi aaj bhi hai.",
    "Robot se poocha: Tumhe gussa kyun nahi aata? Robot: Wo feature agle update me aayega!",
    "Teacher: Hawa dikhai kyun nahi deti? Student: Kyunki wo hamesha 'airplane mode' me rehti hai!",
    "Pappu exam me paper ghoor raha tha. Teacher: Kya hua? Pappu: Sawaal itne aasaan hain ki shak ho raha hai paper mera hi hai ya nahi!",
    "Main itna busy hoon ki 'aaram' bhi calendar me likh ke karta hoon - aur phir reschedule kar deta hoon!",
    "Alarm: Utho! Main: Paanch minute aur. Alarm, ek ghante baad: Main to bas yaad dila raha tha...",
]

QUOTES = [
    "Mehnat itni khamoshi se karo ki safalta shor macha de.",
    "Kaal kare so aaj kar, aaj kare so ab - Kabir.",
    "Uthiye, jaagiye aur tab tak mat rukiye jab tak lakshya na mil jaaye - Swami Vivekananda.",
    "Har din ek nayi shuruaat hai - aaj ko kal se behtar banao.",
    "Girna haar nahi hai, gir ke na uthna haar hai.",
    "Chhote kadam bhi aage hi le jaate hain - bas rukna mat.",
    "Kaam karte raho, nateeje khud bolenge.",
    "Jo aaj mushkil lag raha hai, wahi kal aapki taakat banega.",
    "Koshish karne walon ki kabhi haar nahi hoti.",
    "Discipline wo pul hai jo sapnon ko haqeeqat se jodta hai.",
    "Aaj ki mehnat, kal ka aaram.",
    "Us cheez pe dhyan do jo aapke control me hai - baaki chhod do.",
    "Perfect ka intezaar mat karo, shuru karo - perfect raaste me ban jaoge.",
    "Doosron se nahi, apne kal wale khud se muqabla karo.",
]

FACTS = [
    "Shahad kabhi kharab nahi hota - hazaaron saal purana shahad bhi khaane layak mila hai.",
    "Octopus ke teen dil hote hain.",
    "Shukra grah pe ek din, wahan ke ek saal se bhi lamba hota hai.",
    "Bade insaan ke sharir me 206 haddiyan hoti hain.",
    "Shatranj ka janam Bharat me hua tha - pehle ise chaturanga kehte the.",
    "Botany ke hisaab se kela berry hai, par strawberry berry nahi hai.",
    "Sooraj ki roshni ko Dharti tak aane me lagbhag 8 minute 20 second lagte hain.",
    "Zero ko number ki tarah istemal karne ke niyam sabse pehle Bharatiya ganitagya Brahmagupta ne likhe the.",
    "Giraffe ki lambi gardan me bhi insaan jitni, yaani sirf 7 haddiyan hoti hain.",
    "Hamara dimaag sharir ke vajan ka lagbhag 2% hai, par lagbhag 20% energy khata hai.",
    "Bijli ka ek bolt Sooraj ki satah se kai guna garam hota hai.",
    "Bharat ke samvidhan ki Aathvi Anusuchi me 22 bhashayein hain.",
    "Cheetah kuch hi second me 0 se 100 kilometre per ghanta ki speed pakad leta hai.",
    "Mount Everest har saal thoda sa, kuch millimetre, upar uthta hai.",
]

RIDDLES = [
    ("Aisi kaunsi cheez hai jo tootne ke baad hi kaam aati hai?", "Anda", ["anda", "egg", "ande"]),
    ("Wo kya hai jo aapka hai, par doosre usse zyada istemal karte hain?", "Aapka naam", ["naam", "name"]),
    ("Kiske paas daant hote hain par wo kaat nahi sakta?", "Kangha", ["kangha", "kanghi", "comb"]),
    ("Aisi kaunsi cheez hai jo sukhaate-sukhaate khud geeli ho jaati hai?", "Tauliya", ["tauliya", "towel", "toliya"]),
    ("Wo kya hai jo hamesha upar jaata hai, kabhi neeche nahi aata?", "Umar", ["umar", "umr", "age"]),
    ("Jiske paas shehar hain par ghar nahi, jungle hain par ped nahi, paani hai par machhli nahi?", "Naksha (map)",
     ["naksha", "map"]),
    ("Kaunsa sawaal hai jiska jawab koi kabhi 'haan' me nahi de sakta?", "'Kya aap so rahe ho?'",
     ["so rahe", "sote", "sleeping", "neend"]),
    ("Ek aadmi baarish me bina chhaate ke chala, par uska ek bhi baal geela nahi hua. Kaise?", "Wo ganja tha!",
     ["ganja", "gaanja", "baal nahi", "bald", "takla", "taklu"]),
    ("Kiski aankh hoti hai par wo dekh nahi sakti?", "Sui (needle)", ["sui", "suii", "needle"]),
    ("Wo kya hai jise hum khane ke liye khareedte hain, par khaate nahi?", "Thaali / plate",
     ["thaali", "thali", "plate", "bartan", "chammach", "spoon"]),
    ("Kiski gardan hoti hai par sir nahi?", "Botal", ["botal", "bottle"]),
    ("Aisi kaunsi cheez hai jo jitni zyada ho, utna kam dikhta hai?", "Andhera", ["andhera", "andhkaar", "dark"]),
]

_HINDI_TABLE = ["ekam", "dooni", "tiya", "chauke", "panje", "chhakke", "satte", "aththe", "nam", "dahaam"]

_bags = {}
_riddle = {"current": None}


def _pick(name, items, rng=random):
    bag = _bags.get(name)
    if not bag:
        bag = list(range(len(items)))
        rng.shuffle(bag)
        _bags[name] = bag
    return items[bag.pop()]


def tell_joke(args=None, rng=random):
    return _pick("joke", JOKES, rng) + " Haha!"


def motivational_quote(args=None, rng=random):
    return _pick("quote", QUOTES, rng)


def fun_fact(args=None, rng=random):
    return "Fun fact: " + _pick("fact", FACTS, rng)


def riddle(args=None, rng=random):
    q, ans, keys = _pick("riddle", RIDDLES, rng)
    _riddle["current"] = (q, ans, keys)
    _riddle["asked"] = time.monotonic()
    return "Paheli: " + q + " Socho, phir jawab bolo - ya 'jawab batao' bolo."


def riddle_pending(max_age=None):
    """A paheli is waiting for its answer (asked within max_age seconds)."""
    if _riddle["current"] is None:
        return False
    return max_age is None or time.monotonic() - _riddle.get("asked", 0) <= max_age


def riddle_answer(args=None):
    """Args: {guess?}. A guess is checked; no guess reveals the answer."""
    a = args if isinstance(args, dict) else {"guess": str(args or "")}
    cur = _riddle["current"]
    if not cur:
        return "Abhi koi paheli poochi hi nahi. Bolo 'paheli pucho'."
    q, ans, keys = cur
    guess = str(a.get("guess") or "").lower().strip()
    if guess and not re.fullmatch(r"(?:jawab|answer|uttar)?\s*(?:batao|bata\s*do|kya\s+hai|bolo)?|pata\s+nahi|nahi\s+pata|haar\s+gaya|haar\s+gayi|give\s+up", guess):
        if any(k in guess for k in keys):
            _riddle["current"] = None
            return "Sahi jawab - %s! Kamaal Boss!" % ans
        return "Nahi Boss, ek baar aur socho - ya 'jawab batao' bolo."
    _riddle["current"] = None
    return "Jawab hai: %s." % ans


def multiplication_table(args):
    """Args: {number}. Hindi style: 7 ekam 7, 7 dooni 14 ..."""
    a = args if isinstance(args, dict) else {"number": args}
    try:
        raw = a.get("number") if a.get("number") is not None else a.get("n")
        n = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return "Kiska pahada? Jaise '7 ka pahada'."
    if not 1 <= n <= 1000:
        return "1 se 1000 tak ka pahada bata sakta hoon."
    return "%d ka pahada: " % n + ", ".join("%d %s %d" % (n, w, n * (i + 1)) for i, w in enumerate(_HINDI_TABLE)) + "."


FUN_TOOLS = {
    "tell_joke": tell_joke,
    "motivational_quote": motivational_quote,
    "fun_fact": fun_fact,
    "riddle": riddle,
    "riddle_answer": riddle_answer,
    "multiplication_table": multiplication_table,
}

FUN_SPECS = {
    "tell_joke": "Tell a clean Hinglish joke. Args: {}.",
    "motivational_quote": "Motivational line. Args: {}. USE FOR 'motivate karo', 'koi quote'.",
    "fun_fact": "An interesting true fact. Args: {}.",
    "riddle": "Ask a paheli (riddle). Args: {}.",
    "riddle_answer": "Check Boss's guess for the last paheli, or reveal it. Args: {guess?}.",
    "multiplication_table": "Pahada / times table. Args: {number}.",
}
