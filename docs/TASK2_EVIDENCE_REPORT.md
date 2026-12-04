# Task 2 Evidence Report: WhatsApp direct send + start/stop scripts

Yeh report batati hai ki Task 2 mein kya badla, kaise verify hua, aur kya
abhi bhi **verify nahi** hua hai. Sab facts PR #22, uske CI runs aur Codex review
threads se liye gaye hain. Jo cheez test nahi hui, use "test nahi hua" hi likha hai.

## 1. Kya maanga gaya tha

- WhatsApp message aur reply **ek hi command par seedhe** jaayein, confirmation
  ke bina: normal, voice (`rt_brain`) aur agent mode, teeno mein.
- Lekin galat insaan ko message na jaaye: recipient exact ho, sahi chat khuli
  ho, aur shaq ho toh kuch na bheje (fail closed).
- `nova_startup.bat` / `nova_stop.bat` theek chalein. Stop sirf NOVA ko band
  kare, doosre Python programs ya tumhare browser ko nahi.
- Tests kabhi asli data (contacts, memory, Gmail credentials) ko na chhuein.

## 2. Kahan merge hua

| Cheez | Value |
|---|---|
| PR | #22, "Test isolation + safety fixes; direct one-command WhatsApp send/reply; fix nova_stop (supersedes #20)" |
| Merge commit | `152b3f7` (2026-12-03, `gh pr merge 22 --merge --match-head-commit 866fab4...`) |
| Final PR head | `866fab4` |
| Post-merge `main` CI | green: runs 47213078558, 47213078624 |
| Purana PR #20 | iske 12 commits #22 mein bina badle shaamil (fast-forward) |

## 3. Commits aur unka kaam

| Commit | Kya hua |
|---|---|
| `878a7f7` | Session 15f896e2 ke bina commit hue safety fixes verified backup se wapas (106/106 SHA-256 match): Telegram fail-closed, agent plan preflight, "nahi" ko approval se upar priority, mutating `ui_*` aur delete actions par confirmation. `NOVA_ALLOW_ANY` wala CI bypass wapas **nahi** aaya. |
| `ba48e3a` | Owner decision: WhatsApp send **aur** reply seedhe, ek command par. `nova_stop.bat` ka pehla fix. |
| `586778b` | Test network guard mein asyncio ka Windows `socketpair` allow (CI failure ka fix). |
| `cdc7425` | Codex round 1: exact-name contact (substring nahi), phone path ek window (HWND) se bandha, honest wording, global kill hataya. |
| `351b7f0` | Codex round 2: ek naam ke alag numbers = fail closed; poora international number (truncate nahi); `nova_stop.bat` folder-path wala tree kill. |
| `bdc699d` | Codex round 3: naam se send ke liye unique chat, ek bound window, exact composer; stop script ka dry run. |
| `677b51d` | Codex round 4: phone path par bhi composer bilkul message ke barabar hona chahiye (purana draft saath na jaaye). |
| `866fab4` | Codex round 5: `save_contact` country code rakhta hai (`+<poora number>`); purani 10-digit entries number ke roop mein kabhi use nahi hoti. |

## 4. WhatsApp safeguards (jo ab code mein hain)

- **Number kab use hota hai:** sirf jab tumne number khud bola ho, ya exactly us
  naam se ek hi number saved ho. "Sam" kabhi "Samir" nahi banta. Ek naam ke alag
  numbers -> kuch nahi bhejta.
- **Country code:** `+CC` / `00CC` / "plus" poora rakha jaata hai (8-15 digits).
  Bina code ke sirf 10 digit (Indian), `0`+10 ya `91`+10. Baaki sab refuse,
  kabhi kaat ke `91` nahi lagta.
- **Phone path:** Enter sirf ek baar, aur tabhi jab wahi WhatsApp window
  (same HWND) foreground ho, header naam/number se match kare, aur composer mein
  **bilkul** wahi message ho. Enter se theek pehle foreground dobara check.
- **Naam path:** search box, result count, header, composer, sab usi window se
  padhe jaate hain jise keys milti hain. Same naam ki 2+ rows (jaise contact aur
  group) -> chat khulne se pehle ruk jaata hai. Composer mein pehle se draft ho
  -> na bhejta, na mitaata (fail closed).
- **Reply:** recipient batana zaroori; "last chat" wala purana tareeka hata diya.
- **Honest reporting:** "bhej diya" sirf composer khaali hone ke baad
  (WhatsApp ne accept kiya). Delivery ticks check nahi hote, aur reply yeh
  saaf kehta hai. Verifier sirf verified-send marker ko success maanta hai.
- **Calls** ab bhi confirmation maangti hain (policy ASK).

## 5. Start/stop scripts

- `nova_startup.bat`: `main.py --continuous` ko **poore path** se chalata hai
  (window title "NOVA", minimised).
- `nova_stop.bat`: ek PowerShell command. Sirf woh `python.exe`/`pythonw.exe`
  chunta hai jiski command line mein `<isi folder>\main.py` ya
  `<isi folder>\rt_main.py` ho, aur `taskkill /PID <pid> /T /F` se uska poora
  tree band karta hai (browser-use ka chromium bhi). Window title, `/IM` ya
  browser-wide kill nahi. Doosri NOVA copy, doosre Python programs aur tumhara
  browser safe.
- Purane `nova_startup.bat` (relative path) se chala NOVA match nahi hota: use
  ek baar haath se band karna padega.

## 6. Verification evidence

| Check | Result |
|---|---|
| CI (Windows: `syntax-check`, `test (3.11)`, `test (3.12)`, `test (3.14)`) on `866fab4` | green: push 47210397771 / 47210397819, pull_request 47210414450 / 47210414414 |
| Local suite | 1017 passed / 5 skipped: do baar, ek baar files ulte order mein, ek baar Windows emulation ke saath |
| Real-data safety (disposable copy, fake HOME) | 12 seeded runtime files (`contacts.json`, `comms_config.json`, `nova_memory.db`, `boss_voice.npy` waghera) suite ke baad byte-identical; fake HOME same. Files na hon toh koi nayi nahi banti. |
| Mutation checks (sirf disposable copies) | rounds 3-5: 28 mutants killed (M4 equivalent, discard), stop-script rewrite ke 2; pehle ke rounds 16 + 12 + 11 + 9 killed |
| Secret scan (added lines) | 0 matches; sirf synthetic values |
| Codex code review | 5 rounds, har finding fix + reply; final head `866fab4` par clean |
| Codex security review | kabhi start hi nahi hua (state `null`); ise security approval mat samjho |

Codex review threads jinke reply diye gaye: round 1: 4790754128, 4790754550,
4790754888, 4790755286; round 2: 4791152290, 4791152697, 4791153141; round 3:
4791654209, 4791654649, 4791655072, 4791655420; round 4: 4791851352; round 5:
4792045070.

## 7. Kya abhi verify NAHI hua

- WhatsApp automation aur `nova_stop.bat` sirf fakes, static checks aur dry run
  se test hue hain. **Asli Windows machine par manual test abhi baaki hai.**
- CI job logs sandbox se download nahi ho paaye, isliye yeh independently
  confirm nahi ki Windows-only PowerShell dry-run test chala ya skip hua.
- Same-naam check sirf woh rows dekhta hai jo WhatsApp UIA mein dikhata hai. Na
  dikhaye toh naam se direct send fail closed hoga; tab number bolo ya save karo.
- Khaali composer UIA mein khaali padhna chahiye (post-send check isi par tika hai).
- Tests pass hona security proof nahi hai.

## 8. Tumhare karne ke manual steps (Windows)

1. `git pull` karke latest `main` lo.
2. `nova_startup.bat` chalao, phir `nova_stop.bat`: sirf NOVA band ho, baaki
   Python/Chrome chalte rahein.
3. Apne hi number par ek direct send: "bhej diya" tabhi aaye jab message sach
   mein chala gaya ho.
4. WhatsApp mein us chat mein pehle se ek draft chhod kar send try karo:
   NOVA ko fail bolna chahiye, draft na bheje na mitaaye.
5. Purane contacts country code ke saath dobara save karo:
   `save contact Ravi number +91 98765 43210` (apna asli number).
6. GitHub Settings -> Branches mein `main` par branch protection: required
   checks `syntax-check`, `test (3.11)`, `test (3.12)`, `test (3.14)`; force push
   aur delete band. (API se 403 aaya, yeh sirf owner kar sakta hai.)

## 9. Follow-ups jo Task 2 ke baad hue

- **PR #23** (merge `0b5299f`): voice auth fail-closed (PR #21 ka port).
  `NOVA_ALLOW_ANY` bypass hata, realtime path STT se pehle gated, startup par
  voice setup adhoora ho toh NOVA bolke batata hai.
- **Is PR mein:**
  - `whatsapp_call` ab exact naam resolver use karta hai (substring
    `_resolve_contact` nahi). Ek naam ke alag numbers saved hon toh WhatsApp
    chhue bina call refuse. Log mein sirf last 4 digit.
  - `tools.close_browser()` ab sirf NOVA ka automation browser band karta hai
    (NOVA process ka child + automation flag). Tumhara apna Chrome kabhi nahi.
- **Baad mein:** awaaz ka profile ab `boss_voice.npy` mein hai (`pickle` nahi,
  BUG-03); purana `boss_voice.pkl` ek baar safe loader se badla jaata hai.
- **Abhi baaki:** `qa_report.py` ab bhi substring `_resolve_contact` use karta
  hai (sirf QA report, koi message/call nahi).
