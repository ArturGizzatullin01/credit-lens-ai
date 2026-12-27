"""Один проход по актам, до одного повтора. По умолчанию только локальный кэш."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from creditlens.contracts import strict_json
from creditlens.court_control import inspect_prediction, retry_feedback, select_attempt
from creditlens.court_model import MODEL, digest, payload, request

DATA = Path(__file__).resolve().parents[1] / "data" / "courts30"
RUN = DATA / "runs" / "qwen27"


def inputs():
    acts = strict_json((DATA / "court_cases.json").read_bytes())
    targets = strict_json((DATA / "targets.json").read_bytes())
    by_case = {a["case_number"]: a for a in acts}
    if (
        len(acts) != 30
        or len(by_case) != 30
        or len(targets) != 30
        or set(by_case) != {t["case_number"] for t in targets}
        or sorted(t["id"] for t in targets) != list(range(1, 31))
    ):
        raise ValueError("Нарушена связь решений с компаниями")
    return [(by_case[t["case_number"]], t) for t in sorted(targets, key=lambda x: x["id"])]


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def protocol(items):
    modules = ("court_run", "court_model", "court_control", "court_evidence", "contracts")
    return {
        "model": MODEL,
        "development": [1, 10],
        "held_out": [11, 30],
        "max_attempts": 2,
        "inputs_hash": digest(items),
        "code": {
            name: sha256(
                Path(__file__).with_name(name + ".py").read_text(encoding="utf-8").encode()
            ).hexdigest()
            for name in modules
        },
        "requests": {str(t["id"]): digest(payload(act, t["target"])) for act, t in items},
    }


def frozen(folder, items, create=False):
    path = folder / "freeze.json"
    current = protocol(items)
    if path.exists():
        if strict_json(path.read_bytes()) != current:
            raise ValueError(
                "Эксперимент изменён. Сохраните исходные результаты и используйте другой каталог."
            )
    elif create:
        save(path, current)
    else:
        raise ValueError("Нет freeze.json. Сначала зафиксируйте протокол после проверки 1–10.")


def process(act, target, folder, live=False):
    attempts = []
    feedback = ""
    for _ in range(2):
        body = payload(act, target["target"], feedback)
        record = request(body, folder / "cache", live)
        if record["finish_reason"] != "stop":
            raise ValueError(f"{target['id']}: ответ оборван")
        raw = strict_json(record["content"])
        check = inspect_prediction(raw, act, target["target"])
        attempts.append(
            {
                "key": record["request_hash"],
                "raw": raw,
                "check": check,
                "feedback": feedback,
                "seconds": record["seconds"],
                "usage": record["usage"],
            }
        )
        feedback = retry_feedback(check)
        if not feedback:
            break
    chosen = select_attempt(attempts)
    return {"case_number": act["case_number"], "id": target["id"], "attempts": attempts, "chosen": chosen}


def predictions(traces, first=False):
    return [
        dict(t["attempts"][0 if first else t["chosen"]]["raw"], case_number=t["case_number"]) for t in traces
    ]


def run(folder=RUN, *, live=False, development=False, freeze=False):
    items = inputs()
    if not development or (folder / "freeze.json").exists():
        frozen(folder, items)
    subset = items[:10] if development else items

    def task(pair):
        act, t = pair
        return process(act, t, folder, live)

    with ThreadPoolExecutor(max_workers=3) as pool:
        traces = list(pool.map(task, subset))
    if freeze:
        if not development:
            raise ValueError("Фиксация доступна только при запуске 1–10")
        frozen(folder, items, True)
    return traces


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Разрешить платные запросы для отсутствующих ответов"
    )
    parser.add_argument("--development", action="store_true", help="Только дела 1–10")
    parser.add_argument("--freeze", action="store_true", help="Сохранить параметры после прогона 1–10")
    parser.add_argument("--folder", type=Path, default=RUN)
    parser.add_argument("--output", type=Path, default=DATA / "replay" / "qwen27")
    args = parser.parse_args()
    traces = run(args.folder, live=args.live, development=args.development, freeze=args.freeze)
    save(args.output / "trace.json", traces)
    save(args.output / "first.json", predictions(traces, True))
    save(args.output / "final.json", predictions(traces))
    for t in traces:
        last = t["attempts"][t["chosen"]]["check"]
        print(
            t["id"],
            t["case_number"],
            "попыток",
            len(t["attempts"]),
            "замечаний",
            len(last["issues"]),
            "ручная проверка",
            bool(last["manual"] or last["issues"]),
        )


if __name__ == "__main__":
    main()
