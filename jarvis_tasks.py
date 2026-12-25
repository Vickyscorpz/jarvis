import json

import ollama

from jarvis import TOOLS, MODEL, MAX_STEPS, clean

MAX_PLAN_STEPS = 5      # a plan can never have more steps than this
MAX_NOTE_CHARS = 2000   # how much of each step's result is passed to later steps

PLANNER_SYSTEM = (
    "You break a user's goal into a short plan of 1 to 5 steps. "
    "Each step must be one clear action that can be done with these tools: "
    "web_search (look up current information), "
    "write_file / read_file / list_files (.txt and .md documents in the workspace folder), "
    "remember / search_memory (long-term memory), get_time, add_numbers, open_app. "
    "Use as few steps as possible: a simple goal needs only 1 step. "
    "Write each step as a complete instruction, and include the file name "
    "whenever a file is involved. "
    "Reply only with JSON. /no_think"
)

PLAN_SCHEMA = {
    "type": "object",
    "properties": {"steps": {"type": "array", "items": {"type": "string"}}},
    "required": ["steps"],
}

STEP_SYSTEM = (
    "You are Jarvis, carrying out ONE step of a larger task. "
    "Do only the step you are given. Use tools; never guess. "
    "If the step says to write a file, call write_file with the full content, "
    "using the results of earlier steps. "
    "If the step uses web_search, answer in 2-3 sentences in your own words "
    "and list the source URLs. "
    "When done, reply with a short result that includes any facts a later step needs. "
    "/no_think"
)


def make_plan(goal: str) -> list:
    """Ask the model for a short list of steps. Returns [] if it fails."""
    response = ollama.chat(
        model=MODEL,
        messages=[{"role": "system", "content": PLANNER_SYSTEM},
                  {"role": "user", "content": goal}],
        format=PLAN_SCHEMA, think=False, keep_alive="30m",
    )
    try:
        data = json.loads(response.message.content or "")
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    raw_steps = data.get("steps", [])
    if not isinstance(raw_steps, list):
        return []
    steps = [s.strip() for s in raw_steps if isinstance(s, str) and s.strip()]
    return steps[:MAX_PLAN_STEPS]


def run_step(goal: str, step: str, notes: list):
    """Run one step with a fresh conversation. Returns the result text, or None if stuck."""
    if notes:
        earlier = "\n".join(f"- Step {i} result: {n}" for i, n in enumerate(notes, 1))
    else:
        earlier = "(nothing yet)"
    user_text = (f"Overall goal: {goal}\n\n"
                 f"Results of earlier steps:\n{earlier}\n\n"
                 f"Do ONLY this step now: {step}")
    msgs = [{"role": "system", "content": STEP_SYSTEM},
            {"role": "user", "content": user_text}]

    for _ in range(MAX_STEPS):
        response = ollama.chat(model=MODEL, messages=msgs,
                               tools=list(TOOLS.values()), think=False,
                               keep_alive="30m")
        msg = response.message
        if not msg.tool_calls:
            return clean(msg.content or "")

        msgs.append(msg)
        for call in msg.tool_calls:
            fn = TOOLS.get(call.function.name)
            try:
                result = fn(**call.function.arguments) if fn else "Unknown tool."
            except Exception as e:
                result = f"Tool error: {e}"
            print(f"    [tool] {call.function.name}({call.function.arguments}) "
                  f"-> {str(result)[:200]}")
            msgs.append({"role": "tool", "content": str(result),
                         "tool_name": call.function.name})
    return None


def run_task(goal: str, confirm: bool = True) -> str:
    """Plan, (optionally) ask for approval, execute, and return a final report."""
    goal = goal.strip()
    if not goal:
        return "No task given."

    print("Planning...")
    steps = make_plan(goal)
    if not steps:
        return "I could not make a plan for that. Try rephrasing the task."

    print("\nPlan:")
    for i, s in enumerate(steps, 1):
        print(f"  {i}. {s}")

    if confirm:
        ok = input("\nEnter = run this plan, n = cancel: ").strip().lower()
        if ok == "n":
            return "Cancelled."

    notes = []
    for i, step in enumerate(steps, 1):
        print(f"\n--- Step {i}/{len(steps)}: {step}")
        result = run_step(goal, step, notes)
        if result is None:
            return f"Stopped: step {i} got stuck ({step}). Earlier steps were completed."
        print(f"  Result: {result}")
        notes.append(result[:MAX_NOTE_CHARS])

    return "Task finished.\n\n" + "\n".join(
        f"Step {i}: {n}" for i, n in enumerate(notes, 1))


if __name__ == "__main__":
    while True:
        goal = input("\nTask for Jarvis (or exit): ")
        if goal.strip().lower() in ("exit", "quit"):
            break
        print(run_task(goal))