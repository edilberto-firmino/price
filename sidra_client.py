from typing import List, Dict, Optional
import requests
import re

SIDRA_VALUES_API = "https://apisidra.ibge.gov.br/values"

def fetch_sidra_series(table: int, variable: Optional[int], n6: int, years: str = "all") -> List[Dict]:
    """
    Generic SIDRA fetch by table, variable, municipality (n6) and period.
    Returns list of dicts: {year, value, ibge_code}
    """
    if variable is None:
        url = f"{SIDRA_VALUES_API}/t/{table}/n6/{n6}/p/{years}?formato=json"
    else:
        url = f"{SIDRA_VALUES_API}/t/{table}/n6/{n6}/p/{years}/v/{variable}?formato=json"

    last_err: Optional[Exception] = None
    for _ in range(3):
        try:
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            break
        except Exception as e:
            last_err = e
            continue
    else:
        raise RuntimeError(f"Erro ao consultar SIDRA: {last_err}")

    data = resp.json()
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError(f"Resposta inesperada do SIDRA: {data}")

    # Detect year column dynamically: find DxC that looks like a 4-digit year
    header = data[0] if isinstance(data[0], dict) else {}
    year_key = None
    for k in sorted(item for item in header.keys() if re.match(r"D\d+C$", item)):
        # pick the first DxC that in rows contains a 4-digit year
        for it in data[1:5]:
            yc = it.get(k)
            if isinstance(yc, str) and re.fullmatch(r"\d{4}", yc):
                year_key = k
                break
        if year_key:
            break
    if not year_key:
        year_key = "D2C"

    def extract_variable_name(it: Dict) -> str:
        # scan DxN fields and pick one containing PIB tokens
        name_fields = [kk for kk in it.keys() if re.match(r"D\d+N$", kk)]
        candidates = []
        for nf in name_fields:
            val = (it.get(nf) or "").lower()
            if "produto interno bruto" in val or "pib" in val:
                candidates.append(it.get(nf) or "")
        if candidates:
            # prefer the one mentioning per capita explicitly when present
            pcs = [c for c in candidates if "per capita" in c.lower()]
            return pcs[0] if pcs else candidates[0]
        # fallback to D3N or any DxN
        return it.get("D3N") or (name_fields and it.get(name_fields[0]) or "")

    rows: List[Dict] = []
    for item in data[1:]:
        try:
            yraw = item.get(year_key, "0")
            year = int(str(yraw))
            val_raw = item.get("V")
            if val_raw in ("-", None):
                continue
            s = str(val_raw).replace(".", "").replace(",", ".")
            value = float(s)
            var_name = extract_variable_name(item)
            var_code = item.get("D3C") or ""
            rows.append({
                "year": year,
                "value": value,
                "ibge_code": n6,
                "variable_name": var_name,
                "variable_code": var_code
            })
        except Exception:
            continue
    rows.sort(key=lambda r: r["year"]) 
    return rows
