#!/usr/bin/env python3
"""Hlídač pracovních nabídek.

Projde Jobs.cz, Prace.cz, StartupJobs.cz a otevřená data Úřadu práce (MPSV),
vybere nabídky podle kriteria.yml a uloží je do docs/nabidky.json,
odkud je čte přehledová stránka docs/index.html.
"""
import datetime as dt
import gzip
import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urljoin

import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "docs" / "nabidky.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "cs,en;q=0.8"})
TIMEOUT = 60


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- zdroje

def alma_portal(base, path_tpl, dotazy, zdroj):
    """Jobs.cz a Prace.cz (oba provozuje Alma Career, stejné HTML)."""
    out = {}
    for q in dotazy:
        seen_q = set()
        for page in range(1, 8):
            url = base + path_tpl.format(q=requests.utils.quote(q), page=page)
            r = S.get(url, timeout=TIMEOUT)
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "lxml")
            arts = soup.select("article[id^=advert-], article.SearchResultCard")
            new = 0
            for a in arts:
                link = a.select_one("h2 a, a[data-testid=advert-link]")
                if not link:
                    continue
                aid = (a.get("id") or "").replace("advert-", "")
                if not aid:
                    m = re.search(r"([0-9a-f]{8}-[0-9a-f-]{27}|\d{6,})", link.get("href", ""))
                    aid = m.group(1) if m else link.get("href")
                if aid in seen_q:
                    continue
                seen_q.add(aid)
                new += 1
                firma = lokalita = ""
                for lab in a.select(".accessibility-hidden"):
                    t = clean(lab.get_text())
                    val = lab.find_next_sibling()
                    v = clean(val.get_text()) if val else ""
                    if t.startswith("Název firmy"):
                        firma = v
                    elif t.startswith("Lokalita"):
                        lokalita = v
                if not firma:
                    el = a.select_one("[translate=no], .SearchResultCard__footerItem span, img[alt]")
                    if el is not None:
                        firma = clean(el.get("alt") or el.get_text())
                if not lokalita:
                    el = a.select_one("[data-test=serp-locality]")
                    lokalita = clean(el.get_text()) if el else ""
                mzda_el = a.find(string=re.compile(r"Kč"))
                out[f"alma:{aid}"] = {
                    "zdroj": zdroj,
                    "titul": clean(link.get_text()),
                    "firma": firma,
                    "lokalita": lokalita,
                    "mzda": clean(mzda_el) if mzda_el and len(mzda_el) < 60 else "",
                    "url": urljoin(r.url, link.get("href")).split("?")[0]
                    if "/pd/" not in link.get("href", "") else urljoin(r.url, link.get("href")),
                }
            if new == 0 or len(arts) < 10:
                break
            time.sleep(1)
        time.sleep(1)
    return out


def jobs_cz(k):
    return alma_portal("https://www.jobs.cz", "/prace/praha/?q%5B%5D={q}&page={page}",
                       k["dotazy"], "Jobs.cz")


def prace_cz(k):
    return alma_portal("https://www.prace.cz", "/nabidky/praha/?keywords%5B%5D={q}&page={page}",
                       k["dotazy"], "Prace.cz")


def startupjobs(k):
    out = {}
    for page in range(1, 60):
        r = S.post(f"https://back.startupjobs.cz/api/search-offers?page={page}&itemsPerPage=100",
                   json={}, headers={"Accept": "application/json"}, timeout=TIMEOUT)
        r.raise_for_status()
        items = r.json()
        if not items:
            break
        for o in items:
            name = (o.get("name") or {})
            titul = name.get("cs") or name.get("en") or ""
            slug = (o.get("slug") or {}).get("cs") or ""
            locs = ", ".join(((l.get("name") or {}).get("cs") or "") for l in o.get("locations") or [])
            prefs = o.get("locationPreferences") or []
            sal = o.get("salary") or {}
            mzda = ""
            if isinstance(sal, dict) and (sal.get("min") or sal.get("max")):
                mzda = f"{sal.get('min') or ''}–{sal.get('max') or ''} {sal.get('currency') or ''}".strip()
            out[f"sj:{o['id']}"] = {
                "zdroj": "StartupJobs",
                "titul": clean(titul),
                "firma": clean((o.get("company") or {}).get("name")),
                "lokalita": locs + (" (remote)" if "remote" in prefs else ""),
                "mzda": mzda,
                "url": f"https://www.startupjobs.cz/nabidka/{o['id']}/{slug}",
            }
        if len(items) < 100:
            break
        time.sleep(1)
    return out


def mpsv(k):
    r = S.get("https://data.mpsv.cz/od/soubory/volna-mista/volna-mista.json.gz", timeout=300)
    r.raise_for_status()
    raw = r.content
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    data = json.loads(raw)
    out = {}
    isco = tuple(k.get("isco_vzdy") or ())
    for v in data.get("polozky", []):
        misto = v.get("mistoVykonuPrace") or {}
        kraje = set()
        if (misto.get("obec") or {}).get("id") == "Obec/554782":
            kraje.add("Kraj/19")
        for p in misto.get("pracoviste") or []:
            kr = ((p.get("adresa") or {}).get("kraj") or {}).get("id")
            if kr:
                kraje.add(kr)
        if "Kraj/19" not in kraje:
            continue
        titul = ((v.get("pozadovanaProfese") or {}).get("cs")) or ""
        kod = ((v.get("profeseCzIsco") or {}).get("id") or "").split("/")[-1]
        od, do = v.get("mesicniMzdaOd"), v.get("mesicniMzdaDo")
        mzda = ""
        if od or do:
            mzda = (f"{od or ''}–{do or ''} Kč" if do and do != od else f"od {od} Kč")
        rec = {
            "zdroj": "Úřad práce",
            "titul": clean(titul),
            "firma": clean((v.get("zamestnavatel") or {}).get("nazev")),
            "lokalita": "Praha",
            "mzda": mzda,
            "url": v.get("urlAdresa") or
                   f"https://www.uradprace.cz/web/cz/vyhledani-volneho-mista#/volne-misto-detail/{v['portalId']}",
            "_isco": kod,
            "_popis": clean(((v.get("upresnujiciInformace") or {}).get("cs")) or "")[:400],
        }
        if isco and kod.startswith(isco):
            rec["_vzdy"] = True
        out[f"mpsv:{v['portalId']}"] = rec
    return out


ZDROJE = {"Jobs.cz": jobs_cz, "Prace.cz": prace_cz, "StartupJobs": startupjobs, "Úřad práce": mpsv}


# ---------------------------------------------------------------- výběr

def kategorie(titul, k):
    t = norm(titul)
    return [jm for jm, vzory in k["pozice"].items() if any(re.search(v, t) for v in vzory)]


def v_lokalite(lok, k):
    n = norm(lok)
    return any(norm(x) in n for x in k["lokalita"])


def main():
    k = yaml.safe_load((ROOT / "kriteria.yml").read_text(encoding="utf-8"))
    db = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {"nabidky": {}}
    nab = db["nabidky"]
    ted = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    stav = {}
    otisky = {norm(r["titul"]) + "|" + norm(r["firma"])[:25]: key
               for key, r in nab.items() if r.get("aktivni")}
    videno = {}  # klíč -> množina zdrojů, které nabídku v tomto běhu viděly
    for jm, fn in ZDROJE.items():
        try:
            t0 = time.time()
            vse = fn(k)
            pocet = 0
            for key, rec in vse.items():
                kat = kategorie(rec["titul"], k)
                if not kat and rec.get("_vzdy"):
                    kat = ["Úřad práce – média a PR"]
                if not kat:
                    continue
                if jm == "StartupJobs" and not v_lokalite(rec["lokalita"], k):
                    continue
                pocet += 1
                rec = {a: b for a, b in rec.items() if not a.startswith("_")}
                if vse[key].get("_popis"):
                    rec["popis"] = vse[key]["_popis"]
                rec["kategorie"] = kat
                # stejná nabídka na Jobs.cz i Prace.cz má jiné ID – sloučit podle názvu a firmy
                otisk = norm(rec["titul"]) + "|" + norm(rec["firma"])[:25]
                key = otisky.setdefault(otisk, key)
                old = nab.get(key)
                if old:
                    old.update(rec)
                    old["naposledy"] = ted
                else:
                    rec.update({"poprve": ted, "naposledy": ted})
                    nab[key] = rec
                videno.setdefault(key, set()).add(jm)
            stav[jm] = {"ok": True, "prohledano": len(vse), "vybrano": pocet,
                        "sekund": round(time.time() - t0)}
            log(f"{jm}: prohledáno {len(vse)}, vybráno {pocet}")
        except Exception as e:  # jeden rozbitý zdroj nesmí shodit ostatní
            stav[jm] = {"ok": False, "chyba": f"{type(e).__name__}: {e}"[:300]}
            log(f"{jm}: CHYBA {e}")
    selhaly = {j for j, v in stav.items() if not v["ok"]}
    for key, rec in nab.items():
        if key in videno:
            # zdroje sloučené (stejná nabídka bývá na Jobs.cz i Prace.cz)
            rec["zdroje"] = sorted(videno[key])
            rec["zdroj"] = " + ".join(rec["zdroje"])
            rec["aktivni"] = True
        elif set(rec.get("zdroje") or [rec["zdroj"]]) & selhaly:
            pass  # zdroj teď nefunguje, stav nabídky neměníme
        else:
            rec["aktivni"] = False
    # staré stažené nabídky po 60 dnech zahodit
    hranice = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=60)).isoformat()
    for key in [a for a, r in nab.items() if not r.get("aktivni") and r["naposledy"] < hranice]:
        del nab[key]
    db.update({"aktualizace": ted, "zdroje": stav, "kategorie": list(k["pozice"].keys())})
    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(db, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    if not any(s["ok"] for s in stav.values()):
        sys.exit("Žádný zdroj nefungoval.")


if __name__ == "__main__":
    main()
