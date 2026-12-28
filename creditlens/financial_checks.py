"""Контрольные изменения одной копии d09, отдельно от результатов на 12 досье."""

from creditlens.dossier import EXAMPLE, recheck_example

# Изменение, ожидаемые числа совпадений, расхождений и несопоставимых строк.
CASES = (
    ("Завышенная выручка", "48 000", "50 000", (7, 1, 0)),
    ("Верхняя граница допуска", "48 000", "48 001", (8, 0, 0)),
    ("Нижняя граница допуска", "48 000", "47 999", (8, 0, 0)),
    ("Выше допуска", "48 000", "48 002", (7, 1, 0)),
    ("Ниже допуска", "48 000", "47 998", (7, 1, 0)),
    ("Убыток в скобках", "2 500", "(2 500)", (7, 1, 0)),
    ("Нулевая выручка", "48 000", "0", (7, 1, 0)),
    ("Пропуск выручки", "48 000", "-", (7, 0, 1)),
    ("Обмен значений между годами", "48 000   41 000", "41 000   48 000", (6, 2, 0)),
    ("Рубли вместо тысяч", "тыс. руб.", "руб.", (0, 8, 0)),
    ("Неизвестный масштаб", "Единица измерения: тыс. руб.", "", (0, 0, 8)),
    ("ИНН аудитора в шапке", "7700000009", "7799887766", (0, 0, 8)),
)


def check():
    source = (EXAMPLE / "borrower_report.txt").read_text(encoding="utf-8")
    aligned = source.replace("50 000", "48 000").replace("4 100", "2 500")
    for title, old, new, expected in CASES:
        if aligned.count(old) != 1:
            raise ValueError(f"Изменилась форма d09, проверьте сценарий «{title}»")
        result = recheck_example(aligned.replace(old, new))
        counts = result["counts"]
        actual = tuple(counts[k] for k in ("matched", "mismatched", "unavailable"))
        by_key = {(r["line_code"], r["period"]): r for r in result["reconciliation"]}
        if new == "(2 500)" and by_key["2400", 2025]["document_value_rub"] != -2_500_000:
            raise ValueError("Неверный знак убытка")
        if new == "41 000   48 000":
            revenue = [by_key["2110", year]["document_value_rub"] for year in (2025, 2024)]
            if revenue != [41_000_000, 48_000_000]:
                raise ValueError("Перепутаны годы выручки")
        yield title, expected, actual


if __name__ == "__main__":
    rows = list(check())
    for name, expected, actual in rows:
        print(name, actual, "OK" if actual == expected else f"ожидалось {expected}")
    passed = sum(expected == actual for _, expected, actual in rows)
    print(f"Пройдено {passed}/{len(rows)}")
    raise SystemExit(int(passed != len(rows)))
