"""Читаемая история контролёра из результата конкретного запуска."""

from html import escape

STATUS = {
    "accepted": "проверка пройдена",
    "accepted_with_escalations": "есть вопросы к аналитику",
    "fixed_by_rerun": "результат уточнён при повторной обработке",
    "unresolved": "нужна ручная проверка",
}


def render_trace(result: dict) -> str:
    tel = result["telemetry"]
    status = STATUS.get(result["review_status"], result["review_status"])
    steps = []
    if tel["llm_calls"]:
        steps.append(
            f"{result['llm_model']} · из кэша {tel['llm_calls_cached']}, "
            f"запросов к модели {tel['llm_calls_live']}, ошибок {tel['llm_calls_failed']}."
        )
    else:
        steps.append("Обработка без запросов к модели.")
    for rnd in result["review_trace"]:
        issues = rnd["issues"]
        details = " ".join(dict.fromkeys(i["detail"] for i in issues))
        steps.append(f"Проверка {rnd['round']}. {details or 'Новых замечаний нет.'}")
        for action in rnd.get("actions", []):
            if action.get("skipped"):
                steps.append(f"Повтор пропущен. {action['skipped']}")
                continue
            if action.get("extractor") == "deterministic_fallback":
                label = "Повторная обработка парсером."
            elif action["step"] == "court_extraction":
                label = "Повторный разбор судебного решения моделью."
            else:
                label = "Повторное извлечение показателей моделью."
            filled = [
                f"{code} за {year} г."
                for item in action.get("outcomes", [])
                if item.get("result") == "filled"
                for code, year in [item["slot"]]
            ]
            if filled:
                label += " Заполнены строки " + ", ".join(filled) + "."
            steps.append(label)
    items = "".join(f"<li>{escape(text)}</li>" for text in steps)
    return (
        '<details class="card" id="workflow">'
        f"<summary>Как получен результат · {escape(status)}</summary>"
        f'<ol>{items}</ol><a href="#diagnostics">Вызовы модели и затраты</a></details>'
    )
