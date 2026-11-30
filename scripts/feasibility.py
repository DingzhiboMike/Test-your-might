#!/usr/bin/env python3
"""Расчёт до теста: можно ли снять гипотезу ещё до живой проверки — по пяти числам и правилам, а не по мнению.

  python3 scripts/feasibility.py tasks/<папка> --hyp 1 --base N-001 --p0 N-002 --value N-003 \
      [--test-n N-004] [--fixed N-005] [--payout N-006] [--best-past N-007] [--goal N-008] [--expected N-009] \
      [--range N-002=0.08..0.12 …] [--alpha 0.05] [--power 0.8]
  python3 scripts/feasibility.py tasks/<папка> --hyp 2 --na "почему расчёт не применим" \
      --instead "чем решить, стоит ли проверять, и что сделать" --return-when "какие числа вернут расчёт"
  python3 scripts/feasibility.py tasks/<папка> --check        # сверка с полем «Расчёт до теста» в 02c-validation.md

Все входы — id из реестра чисел (numbers.csv, add_number.py): факт, производное или допущение с причиной.
Доли — дробью (0.12, а не 12).
- base — сколько клиентов затронет изменение при раскатке; p0 — доля, которая сделает целевое действие и так
  (контроль, естественная база); value — доход (маржа) на одного добавочного клиента за горизонт окупаемости;
- test_n — сколько клиентов на группу доступно тесту за окно (нет — половина base); fixed — разовая стоимость запуска;
  payout — выплата каждому, кто сделал действие (и тем, кто сделал бы его и так: так считается инкрементальность);
- best_past — лучший прирост похожей механики в прошлых тестах или внешний ориентир; goal — цель из ТЗ в тех же
  деньгах; expected — заложенный прирост (нет — считается по порогу окупаемости).

Пять чисел (методология: Э · Нужен ли тут эксперимент, Э · Чувствительность, П · Окупаемость акции, M11 · Обратный счёт):
1. потолок — прибыль, если действие сделают все, кто может: base·(1−p0)·value − fixed − base·payout;
2. порог — прирост, с которого окупается: (fixed + base·p0·payout) / (base·(value − payout));
3. правдоподобие — порог против best_past;
4. видимость — наименьший прирост, который тест увидит на test_n в группе, против порога; и сколько нужно в группу;
5. вклад — прибыль при expected как доля goal (без expected не считается: на пороге прибыль по определению ноль).
Исход по первому сработавшему правилу: «снять» (потолок ≤ 0, выплата ≥ дохода, порог недостижим) →
«переупаковать» (заложенный прирост или лучший прошлый ниже порога) → «сменить метод» (тест не видит порог) → «к тесту».
Если внутри --range исход меняется — «сначала узнать <N-id>» с исходом при базовых значениях.

«Не применим» — не финальный ответ (как «нет данных», R-007): к причине обязательны --instead — рекомендация, чем
решить без денежного расчёта, стоит ли проверка своей цены (что она меняет в решении, во что обходится, какой
прокси-показатель смотреть) и первый шаг; и --return-when — какие числа сделают расчёт применимым и где их взять,
либо к какой механике с деньгами гипотеза ведёт и когда считать её. Отказ («нет данных», «неизвестно» …) не принимается.

Запись — tasks/<папка>/checks/feasibility.json, отчёт — checks/feasibility.md. Строку «Расчёт до теста: …»
проверка по сути переносит в блок гипотезы как есть. --check: у каждой «ГИПОТЕЗА N» в 02c-validation.md поле
«Расчёт до теста» начинается с исхода, записанного скриптом; у «не применим» в поле есть «→ вместо:» и «→ вернётся, когда:». Ошибка — код 1; неверный вход — код 2.
"""
import argparse
import csv
import json
import os
import re
import sys
from statistics import NormalDist

HYP = re.compile(r"^\s*(?:#{1,4}\s*)?\**ГИПОТЕЗА\s+(\d+)\b", re.M)
FIELD = re.compile(r"^\s*Расчёт до теста\s*:\s*(.*)$", re.M | re.I)
SHARES = ("p0", "best_past", "expected")
REFUSAL = re.compile(r"^\W*(нет данных|данных нет|недостаточно|неизвестно|не знаю|невозможно|нельзя|никогда|пока неясно|"
                     r"зависит от|не применим|нет)\W*$", re.I)
NA_PARTS = ("→ вместо:", "→ вернётся, когда:")


def fail(msg):
    sys.stderr.write("feasibility: " + msg + "\n")
    sys.exit(2)


def registry(task):
    path = os.path.join(task, "numbers.csv")
    if not os.path.exists(path):
        fail("нет %s — сначала зарегистрируй числа через add_number.py" % path)
    with open(path, newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def money(x):
    a = abs(x)
    for div, unit in ((1e9, " млрд"), (1e6, " млн"), (1e3, " тыс.")):
        if a >= div:
            return ("%.1f" % (x / div)).replace(".", ",") + unit
    return "%.0f" % x


def pp(x):
    return ("%+.2f" % (x * 100)).replace(".", ",") + " п.п."


def compute(v, alpha, power):
    """(исход, причина, числа) по значениям ролей."""
    base, p0, value = v["base"], v["p0"], v["value"]
    fixed, payout = v.get("fixed", 0.0), v.get("payout", 0.0)
    n = v.get("test_n") or base / 2
    out = {}
    ceiling = base * (1 - p0) * value - fixed - base * payout
    out["потолок"] = ceiling
    if ceiling <= 0:
        return "снять", "не окупится, даже если действие сделают все (потолок %s)" % money(ceiling), out
    if value <= payout:
        return "снять", "выплата на клиента не меньше дохода с него — не окупается ни при каком приросте", out
    need = (fixed + base * p0 * payout) / (base * (value - payout))
    out["порог"] = need
    if need >= 1 - p0:
        return "снять", "окупается только при приросте %s — больше, чем осталось клиентов" % pp(need), out
    z = NormalDist().inv_cdf(1 - alpha / 2) + NormalDist().inv_cdf(power)
    pbar = p0 + need / 2
    mde = z * (2 * pbar * (1 - pbar) / n) ** 0.5
    n_need = z ** 2 * (p0 * (1 - p0) + (p0 + need) * (1 - p0 - need)) / need ** 2 if need > 0 else 0.0
    out.update({"видит_от": mde, "в_группе": n, "нужно_в_группу": n_need})
    if v.get("expected") is not None:
        exp = v["expected"]
        profit = base * exp * value - fixed - base * (p0 + exp) * payout
        out["прибыль"] = profit
        if v.get("goal"):
            out["вклад"] = profit / v["goal"]
        if exp < need:
            return "переупаковать", "заложенный прирост %s ниже порога окупаемости %s" % (pp(exp), pp(need)), out
    if v.get("best_past") is not None and need > v["best_past"]:
        return "переупаковать", "нужен прирост %s, а лучший прошлый %s" % (pp(need), pp(v["best_past"])), out
    if mde > need:
        return "сменить метод", ("тест видит прирост от %s, а окупается от %s: нужно %.0f в группу вместо %.0f"
                                 % (pp(mde), pp(need), n_need, n)), out
    return "к тесту", "окупается от %s, тест его видит" % pp(need), out


def summary(outcome, why, out, goal):
    parts = [outcome + " — " + why]
    if "порог" in out and not any(w in why for w in ("окупается от", "нужен прирост", "порога окупаемости")):
        parts.append("окупается от " + pp(out["порог"]))
    if "потолок" not in why:
        parts.append("потолок " + money(out["потолок"]))
    if "видит_от" in out and "тест видит прирост" not in why:
        parts.append("тест видит от %s на %.0f в группе" % (pp(out["видит_от"]), out["в_группе"]))
    if goal and "вклад" in out:
        parts.append("вклад %.0f%% цели" % (out["вклад"] * 100))
    return "; ".join(parts)


def run(a):
    reg = registry(a.task)
    roles = {"base": a.base, "p0": a.p0, "value": a.value, "test_n": a.test_n, "fixed": a.fixed,
             "payout": a.payout, "best_past": a.best_past, "goal": a.goal, "expected": a.expected}
    missing = [r for r in ("base", "p0", "value") if not roles[r]]
    if missing:
        fail("нужны --%s (id из реестра чисел)" % ", --".join(missing))
    values, ids = {}, {}
    for role, nid in roles.items():
        if not nid:
            continue
        flag = "--" + role.replace("_", "-")
        if not re.match(r"^N-\d{3,}$", nid):
            fail("%s: «%s» — нужен id из реестра (N-001), а не число: число без паспорта опорой не служит" % (flag, nid))
        if nid not in reg:
            fail("%s: %s нет в реестре чисел" % (flag, nid))
        try:
            values[role] = float(reg[nid]["value"])
        except ValueError:
            fail("%s: значение «%s» — не число" % (nid, reg[nid]["value"]))
        ids[role] = nid
        if role in SHARES and not 0 <= values[role] <= 1:
            fail("%s %s = %s: доля — дробью от 0 до 1" % (flag, nid, reg[nid]["value"]))
    if values["base"] <= 0:
        fail("--base: размер группы должен быть больше нуля")
    outcome, why, out = compute(values, a.alpha, a.power)
    flips = []
    for spec in a.ranges:
        m = re.match(r"^(N-\d{3,})=(-?[\d.]+)\.\.(-?[\d.]+)$", spec.replace(",", "."))
        if not m:
            fail("--range «%s» — ожидается N-002=0.08..0.12" % spec)
        nid = m.group(1)
        hit = [r for r, i in ids.items() if i == nid]
        if not hit:
            fail("--range: %s не входит в расчёт этой гипотезы" % nid)
        for bound in (float(m.group(2)), float(m.group(3))):
            vv = dict(values)
            for r in hit:
                vv[r] = bound
            alt = compute(vv, a.alpha, a.power)[0]
            if alt != outcome:
                flips.append("%s=%g → %s" % (nid, bound, alt))
    base_outcome = outcome
    if flips:
        keys = sorted({f.split("=")[0] for f in flips})
        why = "исход меняется внутри диапазона (%s); при базовых значениях — %s: %s" % ("; ".join(flips), outcome, why)
        outcome = "сначала узнать " + ", ".join(keys)
    line = "Расчёт до теста: " + summary(outcome, why, out, values.get("goal"))
    record(a.task, a.hyp, {"исход": "сначала узнать" if flips else base_outcome, "строка": line, "входы": ids,
                           "диапазоны": a.ranges, "числа": out})
    print(line)
    return 0


def record(task, hyp, rec):
    os.makedirs(os.path.join(task, "checks"), exist_ok=True)
    path = os.path.join(task, "checks", "feasibility.json")
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except ValueError:
            data = {}
    data[str(hyp)] = rec
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    lines = ["# Расчёт до теста: " + os.path.basename(task), ""]
    for k in sorted(data, key=int):
        lines.append("- ГИПОТЕЗА %s — %s" % (k, data[k]["строка"].replace("Расчёт до теста: ", "")))
    with open(os.path.join(task, "checks", "feasibility.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def check(task):
    path = os.path.join(task, "02c-validation.md")
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    heads = list(HYP.finditer(text))
    if not heads:
        print("Гипотез в 02c-validation.md нет: проверять нечего.")
        return 0
    jpath = os.path.join(task, "checks", "feasibility.json")
    data = {}
    if os.path.exists(jpath):
        with open(jpath, encoding="utf-8") as f:
            data = json.load(f)
    errors = []
    for i, h in enumerate(heads):
        num = h.group(1)
        block = text[h.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        m = FIELD.search(block)
        rec = data.get(num)
        if not m:
            errors.append("ГИПОТЕЗА %s: нет поля «Расчёт до теста» — запусти feasibility.py (или --na с причиной)" % num)
        elif not rec:
            errors.append("ГИПОТЕЗА %s: «Расчёт до теста» есть, а записи скрипта нет — исход ставит feasibility.py" % num)
        elif not m.group(1).strip().lower().startswith(rec["исход"]):
            errors.append("ГИПОТЕЗА %s: в поле «%s», а скрипт записал исход «%s»"
                          % (num, m.group(1).strip()[:30], rec["исход"]))
        elif rec["исход"] == "не применим" and not all(x in m.group(1) for x in NA_PARTS):
            errors.append("ГИПОТЕЗА %s: «не применим» без рекомендации — в поле нужны «→ вместо:» и «→ вернётся, когда:»"
                          " (строка feasibility.py как есть)" % num)
    for e in errors:
        print("расчёт до теста: " + e)
    if not errors:
        print("Расчёт до теста: гипотез %d, исходы совпадают с записью скрипта." % len(heads))
    return 1 if errors else 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("task")
    p.add_argument("--hyp", type=int)
    p.add_argument("--na", help="расчёт не применим: почему")
    p.add_argument("--instead", help="при --na: чем решить, стоит ли проверка своей цены, и первый шаг")
    p.add_argument("--return-when", help="при --na: какие числа вернут расчёт и где их взять")
    p.add_argument("--check", action="store_true")
    for name in ("base", "p0", "value", "test-n", "fixed", "payout", "best-past", "goal", "expected"):
        p.add_argument("--" + name)
    p.add_argument("--range", action="append", default=[], dest="ranges")
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--power", type=float, default=0.8)
    a = p.parse_args()
    a.task = a.task.rstrip("/")
    if a.check:
        return check(a.task)
    if a.hyp is None:
        fail("нужен --hyp N (номер гипотезы) или --check")
    if a.na is not None:
        if len(a.na.strip()) < 10:
            fail("--na: напиши, почему расчёт не применим")
        for flag, val in (("--instead", a.instead), ("--return-when", a.return_when)):
            if not val or len(val.strip()) < 15 or REFUSAL.match(val.strip()):
                fail("%s: «не применим» — не финальный ответ; нужна рекомендация: %s" % (flag, {
                    "--instead": "чем решить без расчёта, стоит ли проверка своей цены, и первый шаг",
                    "--return-when": "какие числа вернут расчёт и где их взять, или к какой механике с деньгами ведёт "
                                     "гипотеза"}[flag]))
        line = "Расчёт до теста: не применим — %s %s %s %s %s" % (a.na.strip(), NA_PARTS[0], a.instead.strip(),
                                                                 NA_PARTS[1], a.return_when.strip())
        record(a.task, a.hyp, {"исход": "не применим", "строка": line, "входы": {}, "диапазоны": [], "числа": {}})
        print(line)
        return 0
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
