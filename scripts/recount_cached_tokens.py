"""Пересчёт токенов для сохранённых ответов LLM, у которых затраты не были записаны.

Кэш ЧП2 (Qwen3-30B-A3B) сохранял только ответ модели, без числа токенов. У всех моделей
семейства Qwen3 один токенизатор и один шаблон чата, поэтому точное число токенов можно
получить у любой локальной модели Qwen3 через Ollama:

- токены промпта — `prompt_eval_count` запроса /api/chat с теми же system/user и think=false;
- токены ответа  — `prompt_eval_count` запроса /api/generate с raw=true на сохранённый текст ответа.

Результат записывается в поле `usage_recount` файла кэша; `parsed` и `raw_reply` не меняются.
Время генерации так не восстановить — для него нужен живой прогон исходной модели.

Пример:
    python3 scripts/recount_cached_tokens.py --model qwen3:30b-a3b \\
        --tokenizer-model qwen3:4b --llm-url http://localhost:11434
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import creditlens.llm_extract as llm_extract  # noqa: E402
from creditlens.contracts import strict_json  # noqa: E402
from creditlens.ingest import utc_now_iso  # noqa: E402
from creditlens.pipeline import run_dossier_pipeline  # noqa: E402

DOSSIERS_DIR = REPO_ROOT / "data" / "dossiers"
CACHE_DIR = REPO_ROOT / "data" / "validation" / "llm_cache"


def _post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode("utf-8"))


def count_prompt_tokens(
    base_url: str, model: str, system_prompt: str, user_prompt: str, num_ctx: int
) -> int:
    data = _post(
        f"{base_url.rstrip('/')}/api/chat",
        {
            "model": model,
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_predict": 1, "num_ctx": num_ctx},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
    )
    return int(data["prompt_eval_count"])


def count_text_tokens(base_url: str, model: str, text: str, num_ctx: int) -> int:
    data = _post(
        f"{base_url.rstrip('/')}/api/generate",
        {
            "model": model,
            "stream": False,
            "raw": True,
            "prompt": text,
            "options": {"num_predict": 1, "num_ctx": num_ctx},
        },
    )
    # +1 токен конца ответа <|im_end|>, который модель генерирует последним
    return int(data["prompt_eval_count"]) + 1


def collect_cached_prompts(model: str) -> dict[Path, tuple[str, str]]:
    """Прогоняет пайплайн из кэша и запоминает промпты каждого использованного файла кэша."""
    seen: dict[Path, tuple[str, str]] = {}
    original = llm_extract.cached_llm_call

    def spy(kind, cache_key_material, system_prompt, user_prompt, *, cache_dir, **kwargs):  # type: ignore[no-untyped-def]
        key = hashlib.sha256(cache_key_material.encode("utf-8")).hexdigest()[:20]
        if cache_dir is not None:
            path = cache_dir / f"llm_{kind}_{key}.json"
            if path.exists():
                seen[path] = (system_prompt, user_prompt)
        return original(
            kind, cache_key_material, system_prompt, user_prompt, cache_dir=cache_dir, **kwargs
        )

    llm_extract.cached_llm_call = spy
    try:
        for dossier in sorted(p for p in DOSSIERS_DIR.iterdir() if p.is_dir()):
            run_dossier_pipeline(
                dossier, mode="llm", cache_dir=CACHE_DIR, allow_cache_only=True, llm_model=model
            )
    finally:
        llm_extract.cached_llm_call = original
    return seen


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", default="qwen3:30b-a3b", help="Модель, чьи ответы лежат в кэше")
    parser.add_argument(
        "--tokenizer-model",
        default="qwen3:4b",
        help="Локальная модель того же семейства для подсчёта",
    )
    parser.add_argument("--llm-url", default="http://localhost:11434")
    parser.add_argument(
        "--original-num-ctx", type=int, default=8192, help="Контекст, с которым шли исходные вызовы"
    )
    parser.add_argument(
        "--count-num-ctx",
        type=int,
        default=16384,
        help="Контекст для подсчёта (должен вмещать промпт)",
    )
    parser.add_argument(
        "--force", action="store_true", help="Пересчитать, даже если usage_recount уже есть"
    )
    args = parser.parse_args()

    prompts = collect_cached_prompts(args.model)
    print(f"Файлов кэша, использованных пайплайном: {len(prompts)}")
    for path, (system_prompt, user_prompt) in sorted(prompts.items()):
        entry = strict_json(path.read_text(encoding="utf-8"))
        if entry.get("usage") and not args.force:
            print(f"  {path.name}: затраты записаны при живом вызове, пропуск")
            continue
        if entry.get("usage_recount") and not args.force:
            print(f"  {path.name}: уже пересчитан, пропуск")
            continue
        p_tok = count_prompt_tokens(
            args.llm_url, args.tokenizer_model, system_prompt, user_prompt, args.count_num_ctx
        )
        c_tok = count_text_tokens(
            args.llm_url, args.tokenizer_model, entry.get("raw_reply", ""), args.count_num_ctx
        )
        entry["usage_recount"] = {
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            "method": "ollama prompt_eval_count, тот же токенизатор семейства Qwen3",
            "tokenizer_model": args.tokenizer_model,
            "context_limit": args.original_num_ctx,
            "context_truncated": p_tok + c_tok >= args.original_num_ctx,
            "recounted_at": utc_now_iso(),
        }
        path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
        flag = "  ОБРЕЗКА КОНТЕКСТА" if entry["usage_recount"]["context_truncated"] else ""
        print(f"  {path.name}: промпт {p_tok}, ответ {c_tok}{flag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
