"""
NOVA brain - thin wrapper over think.py (no rules, pure thinking).
"""
import os

import intent_guard
import policy
try:
    from synthesis import synthesize as _synthesize
except Exception:
    def _synthesize(q, r): return str(r)

from think import think
from tools import TOOLS


def fast_decision(user_message, tools):
    """fast_router decision if enabled and its tool exists, else None."""
    if os.environ.get("NOVA_FAST_ROUTER", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    try:
        import fast_router
        decision = fast_router.route(user_message)
    except Exception:
        return None
    if decision and decision.get("tool") in tools:
        return decision
    return None


def normalize_command(text):
    """Hinglish spelling/Devanagari -> the words NOVA's parsers know
    ("5 bhaje" -> "5 baje", "दो गलास पानी" -> "2 glass paani")."""
    try:
        import hinglish
        return hinglish.normalize(text) or text
    except Exception:
        return text


def compound_reply(user_message, tools=None):
    """'dark mode karo phir light mode karo', 'paheli pucho phir jawab batao':
    every part is a fast-routed command -> run them in order and join the
    replies. None when it is not a compound command or any part needs the LLM.
    A part that needs Boss's "haan" stops there and asks (rest is dropped)."""
    if os.environ.get("NOVA_FAST_ROUTER", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    tools = TOOLS if tools is None else tools
    try:
        import fast_router
        parts = fast_router.split_compound(user_message)
        if not parts:
            return None
        decisions, seen = [], []
        for part in parts:
            d = fast_router.route_after(part, seen)
            if not d or d.get("tool") not in tools:
                return None
            decisions.append(d)
            seen.append(d["tool"])
    except Exception:
        return None
    replies = []
    for d in decisions:
        name, args = d["tool"], d.get("args", {}) or {}
        if policy.is_blocked(name, args):
            replies.append("Boss, ye blocked hai.")
            break
        if policy.requires_confirmation(name, args):
            policy.set_pending(name, args)
            replies.append(policy.make_confirmation_message(name, args) + " Haan ya nahi bolo.")
            break
        try:
            replies.append(str(tools[name](args)))
        except Exception as e:
            replies.append("Tool " + name + " fail: " + str(e)[:80])
    return " ".join(r.strip() for r in replies if r and r.strip())


def ask_nova(user_message, history=None):
    """Main entry - think + execute."""
    if history is None:
        history = []

    # Pending confirmation check
    pending = policy.get_pending()
    if pending:
        # A refusal always wins, even if it also contains the app/contact
        # name or a word such as "yes". Repeating an action is a new command,
        # not approval of the previously pending arguments.
        if policy.is_no(user_message):
            policy.clear_pending()
            return "Theek hai Boss, cancel kiya."

        if policy.is_confirmation(user_message, pending):
            policy.clear_pending()
            tool_name = pending["tool"]
            args = pending["args"]
            try:
                result = TOOLS[tool_name](args)
                return str(result)
            except Exception as e:
                return "Tool fail: " + str(e)[:100]

        policy.clear_pending()

    user_message = normalize_command(user_message)

    # "dobara bolo" / "kya kaha" -> the last reply again (no LLM, no new action)
    try:
        import fast_router
        if fast_router.wants_repeat(user_message):
            return fast_router.last_reply(history) or "Abhi tak maine kuch bola hi nahi, Boss."
    except Exception:
        pass

    # Instant offline route for short common commands (volume, time, maths,
    # battery, "notepad kholo"...). Anything else goes to the LLM.
    combo = compound_reply(user_message, TOOLS)
    if combo:
        return combo

    decision = fast_decision(user_message, TOOLS)
    if decision is None:
        decision = think(user_message, history=history)
        # Time from Boss's own words, "koi gaana bajao" plays instead of asking.
        decision = intent_guard.apply(decision, user_message)
    mode = decision.get("mode", "chat")

    # Chat
    if mode == "chat":
        return decision.get("reply", "Samajh nahi aaya.")

    # Error
    if mode == "error":
        return decision.get("reply", "Brain fail.")

    # Agent - multi-step
    if mode == "agent":
        goal = decision.get("goal", user_message)
        try:
            import agent_loop
            return agent_loop.run_task(goal)
        except Exception as e:
            return "Agent fail: " + str(e)[:100]

    # Tool
    if mode == "tool":
        tool_name = decision.get("tool", "")
        args = decision.get("args", {}) or {}

        if tool_name not in TOOLS:
            return "Boss, tool nahi mila: " + str(tool_name)

        if policy.is_blocked(tool_name, args):
            return "Boss, ye blocked hai."

        if policy.requires_confirmation(tool_name, args) and \
                not policy.confirms_previous_question(user_message, tool_name, args, history):
            policy.set_pending(tool_name, args)
            msg = policy.make_confirmation_message(tool_name, args)
            return msg + " Haan ya nahi bolo."

        try:
            result = str(TOOLS[tool_name](args))
            # Synthesize live data results
            LIVE_TOOLS = {"live_data", "live_news", "live_crypto", "live_stock"}
            if tool_name in LIVE_TOOLS:
                result = _synthesize(user_message, result)
            return result
        except Exception as e:
            return "Tool " + tool_name + " fail: " + str(e)[:100]

    return "Samajh nahi aaya."


def _fix_gender(text):
    """Kept for backward compatibility."""
    if not text:
        return text
    import re
    fixes = [
        (r"\bkar rahi hoon\b", "kar raha hoon"),
        (r"\bbol rahi hoon\b", "bol raha hoon"),
        (r"\bsun rahi hoon\b", "sun raha hoon"),
        (r"\bsoch rahi\b", "soch raha"),
        (r"\bbaithi hoon\b", "baitha hoon"),
        (r"\bgayi\b", "gaya"),
        (r"\brahi\b", "raha"),
        (r"\bthi\b", "tha"),
    ]
    t = text
    for p, r in fixes:
        t = re.sub(p, r, t, flags=re.IGNORECASE)
    return t


if __name__ == "__main__":
    tests = [
        "time kya hai",
        "kya kar rahe ho",
        "mera naam Pappu hai",
        "mera naam kya hai",
    ]
    for t in tests:
        print("\n>>> " + t)
        print("NOVA: " + ask_nova(t, history=[]))
