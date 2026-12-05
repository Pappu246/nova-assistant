"""
NOVA Agent Loop - Execute multi-step tasks with observe/verify/replan.
FIXED: task history prevents duplicate execution, deduplicates steps, smarter replanning.
"""
import time
import threading
import agent_state

MAX_RETRIES_PER_STEP = 2
MAX_REPLANS = 2

# ---------- Task history - FIXES BUG 4 (duplicate tasks) ----------
_TASK_HISTORY = []  # list of {goal:str, timestamp:float, result:str, success:bool}
_TASK_HISTORY_MAX = 50
_TASK_DEDUP_WINDOW_SEC = 90  # 90 seconds duplicate window
_TASK_LOCK = threading.Lock()


def _normalize_goal(g):
    return " ".join(g.lower().strip().split())


def _is_duplicate_task(goal):
    """Check if same goal was executed very recently AND succeeded.
    Failed tasks are NOT deduped so user can retry immediately."""
    norm = _normalize_goal(goal)
    now = time.time()
    with _TASK_LOCK:
        for entry in reversed(_TASK_HISTORY):
            if now - entry["timestamp"] > _TASK_DEDUP_WINDOW_SEC:
                break
            if _normalize_goal(entry["goal"]) == norm and entry.get("success"):
                return True, entry
    return False, None


def _record_task(goal, result, success):
    with _TASK_LOCK:
        _TASK_HISTORY.append({
            "goal": goal,
            "timestamp": time.time(),
            "result": str(result)[:300],
            "success": success,
        })
        # Keep capped
        if len(_TASK_HISTORY) > _TASK_HISTORY_MAX:
            _TASK_HISTORY[:] = _TASK_HISTORY[-_TASK_HISTORY_MAX:]


def get_task_history(limit=10):
    with _TASK_LOCK:
        return list(_TASK_HISTORY[-limit:])


def clear_task_history():
    with _TASK_LOCK:
        _TASK_HISTORY.clear()
    return "Task history cleared."


def _step_key(step):
    return (step.get("tool"), str(step.get("args", {})))


def _deduplicate_plan(plan, completed_keys=None):
    """
    DEDUP FIX (NOVA): sirf wo steps skip karo jo pehle SUCCESSFULLY complete
    ho chuke hain (completed_keys). Jo steps sirf TRY hue the (fail/retry),
    unhe dobara chalne do - warna WhatsApp jaisa flow toot jata hai jahan
    press_key enter do baar chahiye (contact select + message send).
    Within-plan sirf IMMEDIATE-consecutive identical duplicates hataye jate hain.
    """
    if not plan:
        return plan
    completed_keys = completed_keys or set()
    out = []
    prev_key = None
    for s in plan:
        key = _step_key(s)
        if key in completed_keys:
            print(f"[agent] Skipping already-SUCCEEDED step: {s['tool']} {s.get('args', {})}")
            continue
        if key == prev_key:
            print(f"[agent] Skipping consecutive duplicate step: {s['tool']} {s.get('args', {})}")
            continue
        prev_key = key
        out.append(s)
    # Renumber
    for i, s in enumerate(out, 1):
        s["step"] = i
    return out


# ---- CALL SAFEGUARD (NOVA): ASK-tools jo agent mode me auto-approve NAHI honge ----
# whatsapp_call se galti se call na lag jaye: agent mode me koi interactive
# confirmation channel nahi hai, isliye call plan ko yahin rok dete hain aur
# user se seedha confirm karwate hain (brain/rt_brain ka pending flow).
_CONFIRM_ONLY_TOOLS = {"whatsapp_call"}


def _call_guard_message(step):
    """Call step ke liye friendly, actionable message."""
    args = step.get("args", {}) or {}
    contact = str(args.get("contact") or args.get("name") or args.get("to") or "").strip()
    v = args.get("video", args.get("video_call", False))
    video = v if isinstance(v, bool) else str(v).strip().lower() in (
        "1", "true", "yes", "haan", "ha", "video")
    kind = "video call" if video else "call"
    who = (contact + " ko ") if contact else ""
    return ("Boss, " + who + "WhatsApp " + kind + " lagane se pehle confirmation chahiye - "
            "agent mode me main auto-call nahi lagata. "
            "Seedha bolo: '" + (contact or "contact") + " ko " + kind + " karo', "
            "main tab poochunga, phir 'haan' bolo.")


# ---- FOCUS FIX (NOVA): vision click se pehle target app window focus karo ----
# Warna active-window / fullscreen fallback TERMINAL ya galat window pe
# click kar deta hai.
_FOCUS_BEFORE_CLICK_TOOLS = {
    "vision_click", "click_text", "double_click_text", "right_click_text",
}

_APP_WINDOW_TITLES = {
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "spotify": "Spotify",
    "chrome": "Chrome",
    "brave": "Brave",
    "edge": "Edge",
    "notepad": "Notepad",
    "discord": "Discord",
    "slack": "Slack",
    "code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "vlc": "VLC",
    "word": "Word",
    "excel": "Excel",
}


def _focus_target_app(app_name):
    """Target app ki window ko front pe lao (app_control.focus_window)."""
    if not app_name:
        return
    try:
        import app_control
        title = _APP_WINDOW_TITLES.get(str(app_name).strip().lower(), str(app_name).strip())
        r = app_control.focus_window(title)
        print("[agent] Focus before click ('" + title + "'): " + str(r)[:60])
        time.sleep(0.4)
    except Exception as e:
        print("[agent] focus-before-click skip: " + str(e)[:50])


def _execute_single_step(step):
    """Execute a single step with retries. Returns (success, result, reason)."""
    import verifier
    from tools import TOOLS

    tool_name = step["tool"]
    args = step.get("args", {}) or {}

    last_result = None
    last_reason = ""

    for attempt in range(MAX_RETRIES_PER_STEP + 1):
        try:
            result = TOOLS[tool_name](args)
            last_result = result
            ok, reason = verifier.verify(step, result)
            last_reason = reason

            if ok:
                return True, result, reason
            print("[agent] Step " + str(step["step"]) + " retry " + str(attempt + 1) + ": " + reason)
        except Exception as e:
            last_reason = "exception: " + str(e)[:80]
            last_result = None
            print("[agent] Step " + str(step["step"]) + " exception: " + str(e)[:80])
        time.sleep(1)

    return False, last_result, last_reason


def _build_replan_context(all_results, failed_step, failure_reason):
    """Build human-readable context for the planner to replan."""
    lines = []
    lines.append("Previous attempt summary:")
    for r in all_results:
        status = r.get("status", "?").upper()
        lines.append("- Step " + str(r.get("step", "?")) + " (" + str(r.get("tool", "?")) + "): " + status)
        if r.get("status") == "failed":
            lines.append("    Failed reason: " + str(r.get("reason", "unknown"))[:80])

    lines.append("")
    lines.append("Failed step: " + str(failed_step.get("tool")) + " " + str(failed_step.get("args", {})))
    lines.append("Failure reason: " + str(failure_reason)[:100])
    lines.append("")
    lines.append("Instructions for the NEW plan:")
    lines.append("1. Do NOT repeat tool calls that already succeeded.")
    lines.append("2. Try a DIFFERENT approach for the failed step.")
    lines.append("3. If the goal is impossible, return an empty plan []. Otherwise, continue toward the goal.")
    return "\n".join(lines)


def _filter_plan(plan):
    """Remove redundant open_app(chrome) if browse exists."""
    has_browse = any(s["tool"] == "browse" for s in plan)
    if has_browse:
        filtered = []
        for s in plan:
            if s["tool"] == "open_app":
                app = str(s.get("args", {}).get("app_name", "")).lower()
                if app in ("chrome", "browser", "edge", "firefox"):
                    print("[agent] Skipping open_app(" + app + ") - browse handles browser")
                    continue
            filtered.append(s)
        for i, s in enumerate(filtered, 1):
            s["step"] = i
        return filtered
    return plan


def run_task(goal, on_step=None, force=False):
    """Execute multi-step task with replanning. Returns final summary. force=True bypasses dedup."""
    import planner
    import policy
    from tools import TOOLS

    # --- DEDUP CHECK (BUG 4 FIX) ---
    if not force:
        is_dup, prev = _is_duplicate_task(goal)
        if is_dup:
            elapsed = int(time.time() - prev["timestamp"])
            print(f"[agent] Duplicate task detected ({elapsed}s ago), skipping: {goal}")
            # If previous succeeded, return its result; if failed, allow retry after 90s anyway?
            # We already checked 90s window, so we return dedup message
            return f"Boss, ye task {elapsed} second pehle hi kiya tha. Result: {prev['result'][:120]}. Dobara karna hai to 'force' bolo."

    state = agent_state.get_state()
    print("[agent] Goal: " + goal)
    state.start_task(goal)

    all_results = []
    replan_count = 0
    # DEDUP FIX (NOVA): sirf successfully-completed step keys yahan jama hote hain
    completed_keys = set()
    # FOCUS FIX (NOVA): last open kiya hua app yaad rakho (click se pehle focus)
    last_app = None

    # First plan
    plan = planner.create_plan(goal, context=None)
    # Deduplicate consecutive same tool calls
    plan = _deduplicate_plan(plan, completed_keys)

    success_final = False
    while True:
        if not plan:
            state.complete_task("failed")
            result_msg = "Boss, plan nahi bana paaya."
            _record_task(goal, result_msg, False)
            return result_msg

        plan = _filter_plan(plan)
        plan = _deduplicate_plan(plan, completed_keys)
        if not plan:
            state.complete_task("failed")
            result_msg = "Boss, plan ke saare steps skip ho gaye."
            _record_task(goal, result_msg, False)
            return result_msg

        # Agent mode has no trusted interactive approval channel. Preflight the
        # entire plan, including replans, before *any* step in it runs. Never
        # create a pending confirmation here: a later unrelated 'yes' must not
        # silently resume this multi-step plan.
        if policy.plan_requires_confirmation(plan):
            state.complete_task("blocked")
            result_msg = policy.PLAN_CONFIRM_MESSAGE
            _record_task(goal, result_msg, False)
            return result_msg

        for step in plan:
            tool_name = step.get("tool", "")
            args = step.get("args")
            if policy.is_blocked(tool_name, args):
                state.complete_task("blocked")
                result_msg = "Boss, agent plan policy ke hisaab se blocked hai; is plan ko nahi chalaunga."
            elif tool_name in _CONFIRM_ONLY_TOOLS:
                state.complete_task("blocked")
                result_msg = _call_guard_message(step)
            elif policy.requires_confirmation(tool_name, args):
                state.complete_task("blocked")
                result_msg = ("Boss, is action ke liye confirmation chahiye. Agent mode "
                              "mein auto-approve nahi karta; action seedha alag se bolo.")
            else:
                continue
            _record_task(goal, result_msg, False)
            return result_msg

        print("[agent] Plan: " + str(len(plan)) + " steps")
        state.planned_steps = plan
        state.set_status("executing")

        failed_step = None
        failure_reason = ""

        for step in plan:
            # Recheck immediately before execution in case policy or arguments
            # changed since preflight. Do not replan around an approval gate.
            tool_name = step.get("tool", "")
            args = step.get("args")
            if (policy.is_blocked(tool_name, args)
                    or tool_name in _CONFIRM_ONLY_TOOLS
                    or policy.requires_confirmation(tool_name, args)
                    or policy.plan_requires_confirmation(plan)):
                state.complete_task("blocked")
                result_msg = ("Boss, agent action blocked hai ya confirmation chahiye; "
                              "pehle ke steps ho sakte hain, action seedha alag se bolo.")
                _record_task(goal, result_msg, False)
                return result_msg

            state.set_step(step["step"])
            print("[agent] Step " + str(step["step"]) + "/" + str(len(plan)) + ": " + step["tool"] + " " + str(step.get("args", {})))

            if on_step:
                try:
                    on_step(step["step"], len(plan), step["tool"], step.get("description", ""))
                except Exception:
                    pass

            # A callback can change a step or policy; recheck before focusing
            # a window or calling the tool. There is no automatic approval.
            tool_name = step.get("tool", "")
            args = step.get("args")
            if (policy.is_blocked(tool_name, args)
                    or tool_name in _CONFIRM_ONLY_TOOLS
                    or policy.requires_confirmation(tool_name, args)
                    or policy.plan_requires_confirmation(plan)):
                state.complete_task("blocked")
                result_msg = ("Boss, agent action blocked hai ya confirmation chahiye; "
                              "pehle ke steps ho sakte hain, action seedha alag se bolo.")
                _record_task(goal, result_msg, False)
                return result_msg

            # FOCUS FIX (NOVA): vision/OCR click se pehle target app focus karo,
            # warna fullscreen fallback terminal pe click kar deta hai
            if step["tool"] in _FOCUS_BEFORE_CLICK_TOOLS and last_app:
                _focus_target_app(last_app)

            # Execute with retries
            success, result, reason = _execute_single_step(step)
            state.record_action(step["tool"] + " " + str(step.get("args")))
            state.record_tool_result(result)

            all_results.append({
                "step": step["step"],
                "tool": step["tool"],
                "status": "success" if success else "failed",
                "reason": reason,
                "result": str(result)[:150] if result else "",
            })

            if success:
                print("[agent] Step " + str(step["step"]) + " OK: " + reason)
                # DEDUP FIX (NOVA): sirf SUCCEEDED steps future dedup me count hote hain
                completed_keys.add(_step_key(step))
                # FOCUS FIX (NOVA): kaunsa app khula/focus hua track karo
                if step["tool"] == "open_app":
                    last_app = (step.get("args") or {}).get("app_name") or last_app
                elif step["tool"] in ("focus_window", "ui_focus_window", "ui_focus_app"):
                    last_app = (step.get("args") or {}).get("title") or last_app
            else:
                print("[agent] Step " + str(step["step"]) + " FAILED: " + reason)
                failed_step = step
                failure_reason = reason
                break

        # All steps in this plan succeeded
        if failed_step is None:
            success_final = True
            break

        # Try replanning
        if replan_count >= MAX_REPLANS:
            print("[agent] Max replans (" + str(MAX_REPLANS) + ") reached, giving up")
            break

        replan_count += 1
        print("[agent] Replanning (attempt " + str(replan_count) + "/" + str(MAX_REPLANS) + ")")
        state.increment_retry()

        context = _build_replan_context(all_results, failed_step, failure_reason)
        new_plan = planner.create_plan(goal, context=context)

        if not new_plan:
            print("[agent] Planner returned empty. Giving up.")
            break

        plan = new_plan
        # DEDUP FIX (NOVA): replan me sirf pehle-SUCCEEDED steps skip hote hain
        plan = _deduplicate_plan(plan, completed_keys)

    # Build summary
    success_count = sum(1 for r in all_results if r["status"] == "success")
    failed_count = sum(1 for r in all_results if r["status"] == "failed")

    if failed_count == 0:
        state.complete_task("done")
        success_final = True
    else:
        state.complete_task("partial")

    # Technical step list -> console only; Boss HEARS a short plain sentence.
    print("[agent] Steps: " + str(success_count) + " OK, " + str(failed_count) + " fail.")
    for r in all_results:
        if r["status"] == "success":
            print("[agent]   OK: " + r["tool"])
        else:
            print("[agent]   FAIL: " + r["tool"] + " - " + str(r.get("reason", ""))[:80])

    final_msg = spoken_summary(all_results)
    _record_task(goal, final_msg, success_final)
    return final_msg


_FRIENDLY_TOOL = {
    "open_app": "app kholna", "type_text": "likhna", "click_text": "click karna",
    "vision_click": "click karna", "ui_click_element": "button dabana", "set_theme": "theme badalna",
    "ui_type_in_field": "likhna", "ui_press_key": "key dabana", "window_action": "window badalna",
    "browse": "website kholna", "web_search": "search karna", "whatsapp_send": "message bhejna",
    "take_screenshot": "screenshot lena", "read_screen": "screen padhna",
}


def _plain_result(text):
    t = " ".join(str(text or "").split())
    if not t or t.startswith(("{", "[", "True", "False", "None")) or "Traceback" in t:
        return ""
    return t[:140]


def spoken_summary(all_results):
    """A short, non-technical sentence for TTS ("Boss, kaam ho gaya. ...")."""
    ok = [r for r in all_results if r.get("status") == "success"]
    bad = [r for r in all_results if r.get("status") != "success"]
    if not all_results:
        return "Boss, ye kaam nahi ho paya."
    if not bad:
        last = _plain_result(ok[-1].get("result")) if ok else ""
        return "Boss, kaam ho gaya." + ((" " + last) if last else "")
    what = _FRIENDLY_TOOL.get(bad[-1].get("tool"), "ek step")
    if ok:
        return "Boss, kaam aadha hua - " + what + " nahi ho paya. Dobara bolo ya thoda alag tareeke se bolo."
    return "Boss, ye kaam nahi ho paya (" + what + " me dikkat aayi). Dobara try karo."


if __name__ == "__main__":
    print("Testing agent_loop imports...")
    import planner
    import verifier
    import agent_state
    print("All imports OK")
    print("Task history test:")
    clear_task_history()
    print("is_dup false:", _is_duplicate_task("Chrome kholo")[0])
    _record_task("Chrome kholo", "done", True)
    print("is_dup true:", _is_duplicate_task("Chrome kholo")[0])
    print("force bypass still runs")
