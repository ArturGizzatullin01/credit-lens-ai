"""Скрипт разовой выгрузки реальных публичных компаний из ГИР БО и ЕГРЮЛ."""

import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

GIRBO = "https://bo.nalog.gov.ru"
EGRUL = "https://egrul.nalog.ru"

QUERIES = [
    "3812006989",
    "инжиниринг",
    "логистика",
    "электросеть",
    "стройпроект",
    "агропром",
    "фарма",
    "техносервис",
    "металлопрокат",
    "пищепром",
    "автотранс",
    "телеком",
]


def req_bytes(url: str, data: bytes | None = None, timeout: int = 20) -> bytes:
    r = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return resp.read()


def get_json(url: str, data: bytes | None = None):
    return json.loads(req_bytes(url, data=data).decode("utf-8"))


def main() -> int:
    out_root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/creditlens_cp2_fetch")
    out_root.mkdir(parents=True, exist_ok=True)
    seen = {"7714426397"}
    selected = []

    for q in QUERIES:
        if len(selected) >= 7:
            break
        try:
            qs = urllib.parse.urlencode({"query": q, "page": 0})
            s = get_json(f"{GIRBO}/advanced-search/organizations/search?{qs}")
            for row in s.get("content") or []:
                inn = re.sub(r"</?strong>", "", str(row.get("inn", "")), flags=re.I)
                if not re.fullmatch(r"\d{10}", inn) or inn in seen:
                    continue
                org_id = row.get("id")
                card = get_json(f"{GIRBO}/nbo/organizations/{org_id}")
                if not card.get("active") or card.get("isCb"):
                    continue
                bfo = get_json(f"{GIRBO}/nbo/organizations/{org_id}/bfo/")
                period = (
                    "2025"
                    if any(x.get("period") == "2025" for x in bfo)
                    else ("2024" if any(x.get("period") == "2024" for x in bfo) else None)
                )
                if not period:
                    continue
                ann = [x for x in bfo if x.get("period") == period]
                if len(ann) != 1:
                    continue
                corrs = [
                    tc.get("correction")
                    for tc in ann[0].get("typeCorrections") or []
                    if tc.get("correction")
                    and tc["correction"].get("financialResult")
                    and tc["correction"].get("balance")
                ]
                if len(corrs) != 1:
                    continue
                c = corrs[0]
                fr, bal = c["financialResult"], c["balance"]
                req_keys = ("current2110", "previous2110", "current2400", "previous2400")
                if any(fr.get(k) is None for k in req_keys) or bal.get("current1600") is None:
                    continue
                corr_id = c["id"]
                pdf_bytes = req_bytes(f"{GIRBO}/download/bfo/pdf/{corr_id}", timeout=30)
                if not pdf_bytes.startswith(b"%PDF-"):
                    continue

                ebody = urllib.parse.urlencode(
                    {"query": inn, "region": "", "PreventChromeAutocomplete": ""}
                ).encode()
                es = get_json(f"{EGRUL}/", data=ebody)
                stoken = es.get("t")
                erows = None
                for _ in range(8):
                    er = get_json(f"{EGRUL}/search-result/{stoken}")
                    if "rows" in er:
                        erows = er["rows"]
                        break
                    time.sleep(0.8)
                if not erows:
                    continue
                em = [r for r in erows if r.get("i") == inn]
                if len(em) != 1:
                    continue
                vtoken = em[0]["t"]
                get_json(f"{EGRUL}/vyp-request/{vtoken}")
                epdf = None
                for _ in range(8):
                    vst = get_json(f"{EGRUL}/vyp-status/{vtoken}")
                    if vst.get("status") == "ready":
                        epdf = req_bytes(f"{EGRUL}/vyp-download/{vtoken}", timeout=30)
                        break
                    time.sleep(0.8)
                if not epdf or not epdf.startswith(b"%PDF-"):
                    continue

                cdir = out_root / inn
                cdir.mkdir(exist_ok=True)
                (cdir / "girbo_card.json").write_text(
                    json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                (cdir / "girbo_bfo.json").write_text(
                    json.dumps(bfo, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                (cdir / f"girbo_{period}.pdf").write_bytes(pdf_bytes)
                (cdir / f"egrul_{inn}.pdf").write_bytes(epdf)
                seen.add(inn)
                info = {
                    "inn": inn,
                    "name": card.get("shortName") or card.get("fullName"),
                    "period": period,
                    "org_id": org_id,
                    "corr_id": corr_id,
                    "rev_cur": fr["current2110"],
                    "rev_prev": fr["previous2110"],
                    "net_cur": fr["current2400"],
                    "net_prev": fr["previous2400"],
                    "assets_cur": bal["current1600"],
                    "girbo_pdf_len": len(pdf_bytes),
                    "egrul_pdf_len": len(epdf),
                }
                selected.append(info)
                print("SAVED:", json.dumps(info, ensure_ascii=False), flush=True)
                break
        except Exception as e:
            print("WARN", q, repr(e), flush=True)

    (out_root / "manifest.json").write_text(
        json.dumps(selected, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("DONE COUNT:", len(selected))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
