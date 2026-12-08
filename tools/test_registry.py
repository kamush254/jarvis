"""Self-test for tools/registry.py.   Run:  python -m tools.test_registry"""

from tools.registry import MAX_ERRORS, REGISTRY, Risk, Registry, _short, tool, validate_args


def _self_test():
    import random

    results = []

    def expect(name, condition):
        results.append(bool(condition))
        print(("  PASS" if condition else "  FAIL"), "-", name)

    def refused(rules, value):
        ok, _, errors = validate_args({"x": rules}, {"x": value})
        return (not ok) and bool(errors) and "'x" in errors[0]

    def raises(function, *args, **kwargs):
        try:
            function(*args, **kwargs)
        except ValueError:
            return True
        except Exception:
            return False
        return False

    S = {"type": "string"}
    I = {"type": "integer"}
    N = {"type": "number"}
    B = {"type": "boolean"}
    L = {"type": "string_list"}

    print("PART 1: good values are accepted and cleaned")
    ok, got, _ = validate_args({"x": S}, {"x": "  word  "})
    expect("text is trimmed", ok and got == {"x": "word"})
    ok, got, _ = validate_args({"x": {"type": "string", "strip": False}}, {"x": "  word  "})
    expect("trimming can be switched off", ok and got == {"x": "  word  "})
    ok, got, _ = validate_args({"x": S}, {"x": "café ☕ 你好"})
    expect("accents, emoji and other scripts are fine", ok and got["x"] == "café ☕ 你好")
    ok, got, _ = validate_args({"x": {"type": "string", "allow_newlines": True}},
                               {"x": "line one\nline two\ttabbed\r\n"})
    expect("newlines and tabs are allowed when the tool asks for them", ok)
    ok, got, _ = validate_args({"x": {"type": "integer", "min": 1, "max": 10}}, {"x": 1})
    expect("integer at the lower bound", ok and got == {"x": 1})
    ok, got, _ = validate_args({"x": {"type": "integer", "min": 1, "max": 10}}, {"x": 10})
    expect("integer at the upper bound", ok and got == {"x": 10})
    ok, got, _ = validate_args({"x": N}, {"x": 3})
    expect("a whole number is fine where any number is allowed", ok and got == {"x": 3})
    ok, got, _ = validate_args({"x": N}, {"x": -2.5})
    expect("a decimal number is fine", ok and got == {"x": -2.5})
    ok, got, _ = validate_args({"x": B}, {"x": False})
    expect("false is a valid boolean", ok and got == {"x": False})
    ok, got, _ = validate_args({"x": L}, {"x": [" a ", "b"]})
    expect("a list of text is cleaned item by item", ok and got == {"x": ["a", "b"]})
    ok, got, _ = validate_args({"x": {"type": "string", "choices": ["word", "excel"]}}, {"x": "excel"})
    expect("a listed choice is accepted", ok)
    ok, got, _ = validate_args({"x": {"type": "string", "allow_empty": True}}, {"x": ""})
    expect("an empty string is accepted when allowed", ok and got == {"x": ""})
    ok, got, _ = validate_args({"x": {"type": "path"}}, {"x": "C:\\Users\\me\\notes.txt"})
    expect("a path is checked as text and left for the folder guard", ok)

    print("\nPART 2: defaults and optional arguments")
    spec = {"name": S, "count": {"type": "integer", "default": 3},
            "tags": {"type": "string_list", "default": ["a"]},
            "note": {"type": "string", "required": False}}
    ok, got, _ = validate_args(spec, {"name": "x"})
    expect("defaults are filled in and an optional argument may be absent",
           ok and got == {"name": "x", "count": 3, "tags": ["a"]})
    ok, got, _ = validate_args(spec, {"name": "x", "count": None, "note": None})
    expect("null for an optional argument counts as 'not given'", ok and got["count"] == 3 and "note" not in got)
    ok, first, _ = validate_args(spec, {"name": "x"})
    first["tags"].append("changed")
    ok, second, _ = validate_args(spec, {"name": "x"})
    expect("a changed default doesn't leak into the next call", second["tags"] == ["a"])
    ok, got, _ = validate_args(spec, {"name": "x", "count": 7})
    expect("a given value beats the default", got["count"] == 7)

    print("\nPART 3: strict refusals (each must be refused with a reason naming the argument)")
    cases = [
        ("true is not a whole number", I, True),
        ("5.0 is not a whole number", I, 5.0),
        ("'5' (text) is not a whole number", I, "5"),
        ("null for a required argument", S, None),
        ("a list where text is expected", S, ["a"]),
        ("a number where text is expected", S, 5),
        ("an object where text is expected", S, {"a": 1}),
        ("NaN is not a number", N, float("nan")),
        ("infinity is not a number", N, float("inf")),
        ("negative infinity is not a number", N, float("-inf")),
        ("true is not a number", N, True),
        ("a huge integer is out of range", I, 10 ** 400),
        ("a huge integer is out of range for numbers too (no crash)", N, 10 ** 400),
        ("below the minimum", {"type": "integer", "min": 1, "max": 10}, 0),
        ("above the maximum", {"type": "integer", "min": 1, "max": 10}, 11),
        ("a null byte", S, "a\x00b"),
        ("a bell character", S, "a\x07b"),
        ("the DEL character", S, "a\x7fb"),
        ("a newline when not allowed", S, "a\nb"),
        ("a tab when not allowed", S, "a\tb"),
        ("a newline in a path, even if newlines are allowed",
         {"type": "path", "allow_newlines": True}, "C:\\a\nb"),
        ("501 characters of text", S, "x" * 501),
        ("1001 characters of path", {"type": "path"}, "C:\\" + "x" * 1000),
        ("a lone surrogate character", S, "bad\ud800text"),
        ("an empty string", S, ""),
        ("only spaces", S, "   "),
        ("a choice that is not listed", {"type": "string", "choices": ["word", "excel"]}, "powerpoint"),
        ("a choice in the wrong case", {"type": "string", "choices": ["word", "excel"]}, "Word"),
        ("text where a boolean is expected", B, "true"),
        ("1 where a boolean is expected", B, 1),
        ("0 where a boolean is expected", B, 0),
        ("null where a boolean is expected", B, None),
        ("a string instead of a list", L, "a,b"),
        ("a list containing a number", L, ["a", 5]),
        ("a list containing an empty item", L, ["a", ""]),
        ("a list containing a null", L, ["a", None]),
        ("an empty list", L, []),
        ("51 items", L, ["x"] * 51),
        ("too many items for a custom limit", {"type": "string_list", "max_items": 2}, ["a", "b", "c"]),
        ("a list item with a control character", L, ["ok", "bad\x00"]),
        ("a nested list inside a list", L, [["a"]]),
    ]
    for label, rules, value in cases:
        expect(label, refused(rules, value))

    print("\nPART 4: the arguments as a whole")
    spec = {"a": S, "b": I}
    ok, got, errors = validate_args(spec, {"a": "x", "b": 1, "c": 2})
    expect("an unknown argument is refused and named", (not ok) and "'c'" in errors[0] and got == {})
    ok, got, errors = validate_args(spec, {"a": "x"})
    expect("a missing required argument is refused and named", (not ok) and "'b'" in errors[0])
    ok, got, errors = validate_args(spec, {"a": 5, "b": "no"})
    expect("every problem is reported, not just the first", (not ok) and len(errors) == 2)
    ok, got, errors = validate_args(spec, {})
    expect("an empty request reports each missing argument", (not ok) and len(errors) == 2)
    ok, got, errors = validate_args(spec, {1: "x", "a": "x", "b": 1})
    expect("a non-text key is refused", not ok)
    for label, junk in (("a list", ["a"]), ("text", "a"), ("None", None), ("a number", 5)):
        ok, got, errors = validate_args(spec, junk)
        expect(f"args given as {label} is refused", (not ok) and got == {} and errors)
    many = {f"k{i}": i for i in range(200)}
    ok, got, errors = validate_args(spec, many)
    expect("a flood of unknown arguments gives a short error list", (not ok) and len(errors) <= MAX_ERRORS + 1)
    ok, got, errors = validate_args({}, {})
    expect("a tool with no arguments accepts none", ok and got == {})
    ok, got, errors = validate_args({}, {"x": 1})
    expect("a tool with no arguments refuses any", not ok)

    print("\nPART 5: registering tools (mistakes are caught immediately)")
    ran = []

    def work(args, ctx=None):
        ran.append(args)
        return "done"

    r = Registry()
    t = r.register("copy_file", "Copy a file.", "medium", work,
                   {"source": {"type": "path"}, "target": {"type": "path"}, "note": S})
    expect("a valid tool registers", "copy_file" in r and len(r) == 1 and r.names() == ["copy_file"])
    expect("risk text becomes the Risk type", t.risk is Risk.MEDIUM)
    expect("every path argument is flagged for the folder guard automatically",
           t.path_args == ("source", "target"))
    expect("risk given in capitals is accepted", Registry().register("x1", "d", " HIGH ", work).risk is Risk.HIGH)
    expect("a Risk value is accepted", Registry().register("x1", "d", Risk.LOW, work).risk is Risk.LOW)
    expect("get() finds the tool and nothing else", r.get("copy_file") is t and r.get("nope") is None
           and r.get(None) is None and r.get(["copy_file"]) is None)
    bad_names = ["Open", "1x", "a", "x" * 41, "has space", "has-dash", "", None, 5, "ünï"]
    for name in bad_names:
        expect(f"bad tool name {_short(name)} is refused",
               raises(Registry().register, name, "d", "low", work))
    expect("a duplicate name is refused", raises(r.register, "copy_file", "d", "low", work))
    expect("an empty description is refused", raises(Registry().register, "x1", "  ", "low", work))
    expect("a 301-character description is refused", raises(Registry().register, "x1", "d" * 301, "low", work))
    for risk in ("critical", "", None, 5, "lowest"):
        expect(f"risk {_short(risk)} is refused", raises(Registry().register, "x1", "d", risk, work))
    expect("a function that can't be called is refused", raises(Registry().register, "x1", "d", "low", "nope"))
    expect("args that aren't a dictionary are refused", raises(Registry().register, "x1", "d", "low", work, ["a"]))
    expect("a bad argument name is refused",
           raises(Registry().register, "x1", "d", "low", work, {"Bad Name": S}))
    expect("an unknown rule is refused",
           raises(Registry().register, "x1", "d", "low", work, {"a": {"type": "string", "colour": 1}}))
    expect("an unknown type is refused",
           raises(Registry().register, "x1", "d", "low", work, {"a": {"type": "banana"}}))
    expect("a missing type is refused", raises(Registry().register, "x1", "d", "low", work, {"a": {}}))
    expect("a default that breaks its own rules is refused",
           raises(Registry().register, "x1", "d", "low", work,
                  {"a": {"type": "integer", "min": 1, "default": 0}}))
    expect("min larger than max is refused",
           raises(Registry().register, "x1", "d", "low", work, {"a": {"type": "integer", "min": 5, "max": 1}}))
    expect("choices on a number are refused",
           raises(Registry().register, "x1", "d", "low", work, {"a": {"type": "integer", "choices": ["a"]}}))
    expect("an empty choices list is refused",
           raises(Registry().register, "x1", "d", "low", work, {"a": {"type": "string", "choices": []}}))
    expect("a describe that can't be called is refused",
           raises(Registry().register, "x1", "d", "low", work, {}, "nope"))
    original = {"a": {"type": "string"}}
    t2 = Registry().register("x1", "d", "low", work, original)
    original["a"]["type"] = "integer"
    expect("changing the original schema later doesn't change the registered tool",
           t2.args["a"]["type"] == "string")

    print("\nPART 6: checking what the AI proposes")
    r = Registry()
    r.register("open_app", "Open an app.", "low", work,
               {"name": {"type": "string", "choices": ["word", "excel"]}})
    r.register("delete_file", "Delete a file.", "high", work, {"path": {"type": "path"}})
    r.register("list_tools", "List tools.", "low", work)
    ran.clear()

    res = r.validate_call({"tool": "open_app", "args": {"name": "word"}})
    expect("a good request passes", res.ok and res.tool.name == "open_app" and res.args == {"name": "word"})
    res = r.validate_call({"tool": "open_app", "args": {"name": " excel "}, "plan": {"intent": "x"}})
    expect("cleaned arguments and the plan come back", res.ok and res.args == {"name": "excel"}
           and res.plan == {"intent": "x"})
    expect("a missing plan or a null plan is fine", r.validate_call({"tool": "list_tools"}).ok
           and r.validate_call({"tool": "list_tools", "plan": None}).plan == {})
    res = r.validate_call({"tool": "list_tools", "plan": ["not", "an", "object"]})
    expect("a plan that isn't an object is refused", not res.ok and "plan" in res.error_text())
    expect("missing args count as empty (fine for a tool with none)", r.validate_call({"tool": "list_tools"}).ok)
    expect("null args count as empty", r.validate_call({"tool": "list_tools", "args": None}).ok)
    res = r.validate_call({"tool": "open_app"})
    expect("missing args for a tool that needs them are refused", not res.ok and "name" in res.error_text())
    for label, junk in (("None", None), ("text", "open_app"), ("a list", ["open_app"]), ("a number", 5)):
        res = r.validate_call(junk)
        expect(f"a request that is {label} is refused", not res.ok and res.tool is None and res.errors)
    res = r.validate_call({"args": {}})
    expect("a request with no tool is refused", not res.ok)
    for label, name in (("an unknown name", "format_disk"), ("wrong case", "Open_App"),
                        ("a number", 5), ("null", None), ("a list", ["open_app"]), ("empty", "")):
        res = r.validate_call({"tool": name, "args": {}})
        expect(f"tool name: {label} is refused", not res.ok and res.tool is None)
    res = r.validate_call({"tool": "format_disk"})
    expect("an unknown tool's refusal lists what is available",
           "open_app" in res.error_text() and "delete_file" in res.error_text())
    res = r.validate_call({"tool": "open_app", "args": {"name": "word"}, "risk": "low"})
    expect("an AI that supplies its own 'risk' is refused", not res.ok and "risk" in res.error_text())
    for key in ("confirm", "command", "force", "approved", "permission"):
        res = r.validate_call({"tool": "open_app", "args": {"name": "word"}, key: True})
        expect(f"an extra field '{key}' is refused", not res.ok)
    res = r.validate_call({"tool": "delete_file", "args": {"path": "C:\\x"}, "risk": "low"})
    expect("even when refused, the tool's real risk stays HIGH", res.tool.risk is Risk.HIGH)
    res = r.validate_call({"tool": "delete_file", "args": {"path": "C:\\x"}})
    expect("the risk of a valid call comes from the registry", res.ok and res.tool.risk is Risk.HIGH)
    res = r.validate_call({"tool": "open_app", "args": {"name": "spotify"}})
    expect("an invalid argument is refused with the allowed choices",
           not res.ok and "word" in res.error_text())
    res = r.validate_call({"tool": "open_app", "args": {"name": "word"}})
    expect("failed results carry no arguments", r.validate_call({"tool": "open_app", "args": {}}).args == {})
    expect("validating never runs the tool", ran == [])

    print("\nPART 7: summaries, descriptions and the decorator")
    tool_obj = r.get("delete_file")
    expect("the default summary names the tool and its values",
           "delete_file" in tool_obj.summary({"path": "C:\\old"}) and "C:\\old" in tool_obj.summary({"path": "C:\\old"}))
    expect("paths in a summary keep single backslashes (no doubling)",
           "C:\\old\\file.txt" in tool_obj.summary({"path": "C:\\old\\file.txt"})
           and "\\\\" not in tool_obj.summary({"path": "C:\\old\\file.txt"}))
    expect("a line break in a value can't spill into the summary",
           "\n" not in tool_obj.summary({"path": "a\nb"}))
    expect("a long value is shortened in the summary",
           len(tool_obj.summary({"path": "x" * 500})) < 120)
    custom = Registry().register("x1", "d", "low", work, {"a": S},
                                 describe=lambda a: f"do the thing to {a['a']}")
    expect("a custom summary is used", custom.summary({"a": "file"}) == "do the thing to file")
    broken = Registry().register("x1", "d", "low", work, {"a": S}, describe=lambda a: a["missing"])
    expect("a summary function that crashes falls back to the default",
           "x1" in broken.summary({"a": "file"}))
    text = r.describe_for_model()
    expect("the prompt text names every tool", all(n in text for n in r.names()))
    expect("it shows the allowed choices", "one of: word, excel" in text)
    mixed = Registry()
    mixed.register("z1", "Mixed args.", "low", work,
                   {"a": S, "b": {"type": "string", "required": False},
                    "c": {"type": "integer", "default": 2}})
    mixed_text = mixed.describe_for_model()
    expect("it marks required and optional arguments",
           "a (text, required)" in mixed_text and "b (text, optional)" in mixed_text
           and "c (whole number, optional)" in mixed_text)
    expect("a tool with no arguments says so", "Args: none" in r.describe_for_model())
    fresh = Registry()

    @tool("hello", "Say hello.", "low", {"who": S}, registry=fresh)
    def hello(args, ctx=None):
        return "hi " + args["who"]

    expect("the decorator registers the tool and returns the function unchanged",
           "hello" in fresh and hello({"who": "me"}) == "hi me")
    expect("the global registry starts empty (the tests didn't pollute it)", len(REGISTRY) == 0)

    print("\nPART 8: random garbage (3,000 attempts, nothing may crash or slip through)")
    fuzz = Registry()
    fuzz.register("kitchen_sink", "Uses every type.", "medium", work, {
        "name": {"type": "string", "choices": ["a", "b"]},
        "count": {"type": "integer", "min": 0, "max": 100, "default": 1},
        "ratio": {"type": "number", "required": False},
        "flag": {"type": "boolean", "default": False},
        "tags": {"type": "string_list", "max_items": 3, "required": False},
        "where": {"type": "path", "required": False},
    })
    rng = random.Random(1234)
    atoms = [None, True, False, 0, 1, -1, 5, 100, 101, 3.5, float("nan"), float("inf"), 10 ** 30,
             "", " ", "a", "b", "A", "x" * 600, "a\x00b", "line\nbreak", "\ud800", "café", "C:\\x\\y"]

    def junk(depth=0):
        roll = rng.random()
        if depth < 3 and roll < 0.2:
            return [junk(depth + 1) for _ in range(rng.randint(0, 4))]
        if depth < 3 and roll < 0.35:
            keys = ["name", "count", "ratio", "flag", "tags", "where", "tool", "args", "plan", "x", 1, None]
            return {rng.choice(keys): junk(depth + 1) for _ in range(rng.randint(0, 5))}
        return rng.choice(atoms)

    crashed, accepted, refused_count, bad_accept = 0, 0, 0, 0
    for _ in range(3000):
        shape = rng.random()
        if shape < 0.1:
            call = junk()
        elif shape < 0.5:
            base = {"name": rng.choice(["a", "b"]), "count": rng.randint(0, 100),
                    "ratio": rng.random() * 10, "flag": rng.choice([True, False]),
                    "tags": ["t"] * rng.randint(1, 3), "where": "C:\\x\\y"}
            for optional in ("count", "ratio", "flag", "tags", "where"):
                if rng.random() < 0.4:
                    del base[optional]
            if rng.random() < 0.5 and base:
                base[rng.choice(list(base))] = junk()
            call = {"tool": "kitchen_sink", "args": base}
        elif shape < 0.7:
            call = {"tool": "kitchen_sink", "args": junk()}
        else:
            call = {"tool": "kitchen_sink", "args": {k: junk() for k in
                    rng.sample(["name", "count", "ratio", "flag", "tags", "where"], rng.randint(0, 6))}}
            if rng.random() < 0.2:
                call[rng.choice(["risk", "plan", "x"])] = junk()
        try:
            res = fuzz.validate_call(call)
        except Exception:
            crashed += 1
            continue
        if not res.ok:
            refused_count += 1
            if res.args:
                bad_accept += 1
            continue
        accepted += 1
        again_ok, again, _ = validate_args(res.tool.args, res.args)
        if not (again_ok and again == res.args and set(res.args) <= set(res.tool.args)
                and "name" in res.args and res.args["name"] in ("a", "b")
                and 0 <= res.args["count"] <= 100 and isinstance(res.args["flag"], bool)):
            bad_accept += 1
    print(f"   {accepted} accepted, {refused_count} refused")
    expect("no input made the checker crash", crashed == 0)
    expect("everything accepted is valid, complete and stable when checked again", bad_accept == 0)
    expect("the garbage included both accepted and refused cases", accepted > 20 and refused_count > 1000)

    print(f"\n{sum(results)} of {len(results)} checks passed")


if __name__ == "__main__":
    _self_test()