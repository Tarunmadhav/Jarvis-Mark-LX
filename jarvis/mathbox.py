"""Maths in a separate process: a JSON request per line in, a JSON answer per line out. A sum that never ends can be killed."""
import json
import re
import sys

NAMES = set("""sin cos tan asin acos atan atan2 sinh cosh tanh asinh acosh atanh sec csc cot exp log ln sqrt cbrt abs Abs sign floor
ceiling factorial gamma erf pi E I oo Matrix det Min Max binomial Sum summation Product re im conjugate Heaviside""".split())


def tidy(text: str) -> str:
    text = str(text).replace("^", "**").replace("×", "*").replace("÷", "/").replace("−", "-").replace("π", "pi").strip()
    if len(text) > 400 or not re.fullmatch(r"[\w\s+\-*/().,=<>!\[\]]*", text) or "__" in text or re.search(r"\.(?!\d)|(?<![\d\s(*/+,-])\.", text):
        raise ValueError("I can't read that expression")
    for name in re.findall(r"[A-Za-z_]\w*", text):
        if name not in NAMES and not re.fullmatch(r"[A-Za-z](?:_?\d+|_[a-z])?|theta|alpha|beta|phi|omega|lam|mu|rho|sigma|tau", name) \
                and not re.fullmatch(r"[a-zA-Z]{2}", name):
            raise ValueError(f"I don't know what '{name}' means in that expression")
    return text


def parse(text: str):
    import sympy
    from sympy.parsing.sympy_parser import (convert_equals_signs, implicit_multiplication_application, parse_expr,
                                            standard_transformations)
    return parse_expr(tidy(text), transformations=(*standard_transformations, implicit_multiplication_application, convert_equals_signs),
                      local_dict={"ln": sympy.log, "e": sympy.E})


def pick(expr, name=""):
    import sympy
    free = sorted(expr.free_symbols, key=str)
    if name:
        return sympy.Symbol(name)
    return next((s for s in free if str(s) in "xtyz"), free[0] if free else sympy.Symbol("x"))


def solve(q):
    import sympy
    op = q.get("operation") or "solve"
    parts = [parse(p) for p in re.split(r"\s*;\s*|\s+and\s+", q["expression"]) if p]
    e = parts[0]
    x = pick(e, q.get("variable", ""))
    plain = e.lhs - e.rhs if isinstance(e, sympy.Equality) else e
    if op == "solve":
        if len(parts) > 1:
            return sympy.solve(parts, sorted({s for p in parts for s in p.free_symbols}, key=str), dict=True)
        if not e.free_symbols:
            return sympy.simplify(plain) if not isinstance(e, sympy.Equality) else sympy.simplify(plain) == 0
        return sympy.solve(e, x) if isinstance(e, sympy.Equality) or q.get("operation") else sympy.simplify(e)
    if op == "integrate" and q.get("low", "") != "" and q.get("high", "") != "":
        return sympy.integrate(plain, (x, parse(q["low"]), parse(q["high"])))
    if op == "limit":
        return sympy.limit(plain, x, parse(q.get("low") or "0"))
    return {"simplify": sympy.simplify, "expand": sympy.expand, "factor": sympy.factor, "evaluate": sympy.N,
            "differentiate": lambda v: sympy.diff(v, x), "integrate": lambda v: sympy.integrate(v, x),
            "series": lambda v: sympy.series(v, x)}[op](plain)


def plot(q):
    import numpy as np
    import sympy
    lo, hi = float(q.get("low") or -10), float(q.get("high") or 10)
    if not lo < hi:
        raise ValueError("the range is the wrong way round")
    xs, series = np.linspace(lo, hi, 400), []
    for part in q["expression"].split(";")[:4]:
        e = parse(part)
        e = e.rhs if isinstance(e, sympy.Equality) else e
        x = pick(e, q.get("variable", ""))
        with np.errstate(all="ignore"):
            ys = np.broadcast_to(np.asarray(sympy.lambdify(x, e, "numpy")(xs), dtype=complex), xs.shape)
        good = np.isfinite(ys) & (np.abs(ys.imag) < 1e-9)
        series.append({"name": part.strip(), "x": [round(float(v), 5) for v in xs],
                       "y": [round(float(v.real), 6) if g else None for v, g in zip(ys, good)]})
    return {"title": q["expression"], "xlabel": q.get("variable") or "x", "series": series}


def simulate(q):
    """Equations like "v' = -9.81 - 0.1*v" with starting values like "v = 20"."""
    import numpy as np
    import sympy
    from scipy.integrate import solve_ivp
    names, rates = [], []
    for line in q["equations"]:
        m = re.fullmatch(r"\s*(?:d?([A-Za-z]\w{0,3})\s*(?:'|/dt))\s*=\s*(.+)", line)
        if not m:
            raise ValueError("write each equation like x' = v")
        names.append(m[1])
        rates.append(parse(m[2]))
    start = {k.strip(): float(v) for k, v in (s.split("=") for s in q.get("start", []))}
    symbols = [sympy.Symbol("t"), *map(sympy.Symbol, names)]
    if extra := {s for r in rates for s in r.free_symbols} - set(symbols):
        raise ValueError(f"give {', '.join(map(str, extra))} a number")
    f = sympy.lambdify(symbols, rates, "numpy")
    seconds = min(float(q.get("seconds") or 10), 1e6)
    out = solve_ivp(lambda t, y: np.array(f(t, *y), dtype=float), (0, seconds), [start.get(n, 0.0) for n in names],
                    t_eval=np.linspace(0, seconds, 400), rtol=1e-6, max_step=seconds / 50)
    if not out.success:
        raise ValueError("the simulation broke down: " + out.message)
    facts = [f"{n} ends at {y[-1]:.4g}, highest {y.max():.4g} at t = {out.t[y.argmax()]:.3g}, lowest {y.min():.4g}" for n, y in zip(names, out.y)]
    return {"facts": facts, "title": q.get("title") or "Simulation", "xlabel": "time (s)", "series": [
        {"name": n, "x": [round(float(v), 5) for v in out.t], "y": [round(float(v), 6) for v in y]} for n, y in zip(names, out.y)]}


if __name__ == "__main__":
    for line in sys.stdin:
        request = json.loads(line)
        try:
            result = {"solve": solve, "plot": plot, "simulate": simulate}[request["kind"]](request)
            answer = {"ok": True, "result": result if isinstance(result, dict) and "series" in result else str(result).replace("**", "^")}
        except Exception as problem:
            answer = {"ok": False, "error": str(problem)[:300] or type(problem).__name__}
        print(json.dumps(answer), flush=True)
