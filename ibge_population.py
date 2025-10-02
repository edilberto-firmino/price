import argparse
import sys
from typing import List, Dict, Optional, Tuple
import unicodedata
import requests
import csv

LOCALIDADES_API = "https://servicodados.ibge.gov.br/api/v1/localidades"
SIDRA_VALUES_API = "https://apisidra.ibge.gov.br/values"

# SIDRA defaults for population estimates by municipality
# Table 6579: População residente - Estimativas da população
# Variable 9324: População estimada
DEFAULT_SIDRA_TABLE = 6579
DEFAULT_SIDRA_VARIABLE = 9324


def _strip_accents(text: str) -> str:
    if not isinstance(text, str):
        return ""
    # Normalize and remove combining marks
    nfkd = unicodedata.normalize('NFD', text)
    return ''.join(ch for ch in nfkd if unicodedata.category(ch) != 'Mn')


def fetch_municipality_code(name: str, uf: Optional[str] = None) -> Optional[int]:
    """
    Resolve a municipality IBGE code from name (and optional UF acronym) using IBGE Localidades API.
    Strategy:
      - If UF provided, query /estados/{UF}/municipios and match by name.
      - Else, query /municipios?nome={name} to narrow results.
    Returns the 7-digit municipality code as int, or None if not found.
    """
    # Prepare normalized keys (accent-insensitive)
    name_clean = name.strip()
    name_lower = name_clean.lower()
    name_key = _strip_accents(name_clean).strip().lower()
    uf_upper = uf.strip().upper() if uf else None

    try:
        if uf_upper:
            # Get municipalities for the given UF only
            resp = requests.get(f"{LOCALIDADES_API}/estados/{uf_upper}/municipios", params={"orderBy": "nome"}, timeout=30)
            resp.raise_for_status()
            mun_list = resp.json()
        else:
            # Narrow by name using query param
            resp = requests.get(f"{LOCALIDADES_API}/municipios", params={"orderBy": "nome", "nome": name}, timeout=30)
            resp.raise_for_status()
            mun_list = resp.json()
    except Exception as e:
        print(f"Erro ao consultar Localidades IBGE: {e}", file=sys.stderr)
        return None

    candidates: List[Dict] = []
    for m in mun_list:
        m_name_raw = str(m.get("nome", "")).strip()
        m_name = m_name_raw.lower()
        m_key = _strip_accents(m_name_raw).lower()
        # Extract UF sigla from nested structure when present
        try:
            m_uf = str(((m.get("microrregiao") or {}).get("mesorregiao") or {}).get("UF", {}).get("sigla", "")).strip().upper()
        except Exception:
            m_uf = ""

        # If UF was specified, we already restricted to it; just match name
        if uf_upper:
            if m_key == name_key:
                candidates.append(m)
            elif name_key in m_key:
                candidates.append(m)
        else:
            # No UF specified: include UF in matching preference
            if m_key == name_key:
                candidates.append(m)
            elif name_key in m_key:
                candidates.append(m)

    if not candidates:
        return None

    # Sort: exact name first, then alphabetically
    candidates.sort(key=lambda x: (
        0 if _strip_accents(str(x.get("nome", "")).strip()).lower() == name_key else 1,
        str(x.get("nome", ""))
    ))

    try:
        code = int(candidates[0].get("id"))
        return code
    except Exception:
        return None


def fetch_population_series(ibge_code: int, years: Optional[str] = None,
                             table: int = DEFAULT_SIDRA_TABLE,
                             variable: int = DEFAULT_SIDRA_VARIABLE) -> List[Dict]:
    """
    Fetch population estimates for a municipality from SIDRA API.
    - ibge_code: 7-digit municipality code (n6 level)
    - years: SIDRA period parameter, e.g., "all", "2010-2023", "2018,2019,2020"
    Returns list of dicts with keys: year, value, ibge_code
    """
    if years is None:
        years = "all"

    # Use path-style endpoint; it's more reliable for SIDRA
    url = (
        f"{SIDRA_VALUES_API}/t/{table}/n6/{ibge_code}/p/{years}/v/{variable}?formato=json"
    )

    # Basic retry for transient issues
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
        raise RuntimeError(f"Erro ao consultar SIDRA (mun {ibge_code}): {last_err}")

    data = resp.json()
    # First row is header mapping
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError(f"Resposta inesperada do SIDRA para municipio {ibge_code}: {data}")

    rows: List[Dict] = []
    for item in data[1:]:
        try:
            year = int(item.get("D2C", "0"))
            # Value can come as string with thousand separators
            val_raw = item.get("V")
            if val_raw in ("-", None):
                continue
            value = int(str(val_raw).replace(".", "").replace(",", ".").split(".")[0])
            rows.append({"year": year, "value": value, "ibge_code": ibge_code})
        except Exception:
            continue

    # sort by year
    rows.sort(key=lambda r: r["year"])
    return rows


def compute_growth(rows: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
    """
    Given a DataFrame with columns [year, value, ibge_code], compute:
    - yoy_growth: (value_t / value_{t-1}) - 1
    - cagr_5y for last window up to last year (if >= 6 points)
    Returns original df with added columns, and a summary row per municipality.
    """
    if not rows:
        return rows, []

    # sort by ibge_code then year
    rows.sort(key=lambda r: (r["ibge_code"], r["year"]))

    # compute yoy growth in-place
    last_by_code: Dict[int, Optional[Dict]] = {}
    for r in rows:
        code = r["ibge_code"]
        prev = last_by_code.get(code)
        if prev is None:
            r["yoy_growth"] = None
        else:
            pv = prev["value"]
            r["yoy_growth"] = (r["value"] / pv - 1.0) if pv else None
        last_by_code[code] = r

    # summaries per municipality
    summaries: List[Dict] = []
    # group rows by code
    by_code: Dict[int, List[Dict]] = {}
    for r in rows:
        by_code.setdefault(r["ibge_code"], []).append(r)

    for code, lst in by_code.items():
        lst.sort(key=lambda r: r["year"])  # ensure order
        # take last ~6 points to estimate approx 5y CAGR (based on annual data)
        window = lst[-6:] if len(lst) >= 6 else lst[:]
        if len(window) >= 2:
            start_val = window[0]["value"]
            end_val = window[-1]["value"]
            periods = window[-1]["year"] - window[0]["year"]
            if start_val and periods > 0:
                cagr_5y = (end_val / start_val) ** (1.0 / periods) - 1.0
            else:
                cagr_5y = None
        else:
            cagr_5y = None

        last_row = lst[-1]
        summaries.append({
            "ibge_code": code,
            "last_year": int(last_row["year"]),
            "last_population": int(last_row["value"]),
            "last_yoy_growth": float(last_row.get("yoy_growth")) if last_row.get("yoy_growth") is not None else None,
            "cagr_5y": float(cagr_5y) if cagr_5y is not None else None,
        })

    return rows, summaries


def parse_cities_arg(arg: str) -> List[Tuple[str, Optional[str]]]:
    """Parse cities argument like: "Campinas,SP; Feira de Santana,BA; Manaus,AM"""
    items = []
    for token in arg.split(";"):
        token = token.strip()
        if not token:
            continue
        parts = [p.strip() for p in token.split(",")]
        if len(parts) == 1:
            items.append((parts[0], None))
        else:
            items.append((parts[0], parts[1]))
    return items


def main():
    parser = argparse.ArgumentParser(description="Fetch IBGE population estimates and compute growth metrics")
    parser.add_argument("--cities", type=str, default="",
                        help="Lista de cidades: 'Cidade,UF; Cidade2,UF2' (UF opcional)")
    parser.add_argument("--codes", type=str, default="",
                        help="Lista de códigos IBGE n6 separados por vírgula (ex: 3550308,2927408)")
    parser.add_argument("--years", type=str, default="all",
                        help="Período SIDRA: 'all', '2010-2023', '2018,2019,2020'")
    parser.add_argument("--output", type=str, default="population_output.csv",
                        help="Arquivo CSV de saída com série e métricas")
    parser.add_argument("--table", type=int, default=DEFAULT_SIDRA_TABLE,
                        help="Tabela SIDRA (padrão: 6579 - estimativas)")
    parser.add_argument("--variable", type=int, default=DEFAULT_SIDRA_VARIABLE,
                        help="Variável SIDRA (padrão: 9324 - população estimada)")

    args = parser.parse_args()

    codes: List[int] = []

    if args.codes:
        for code in args.codes.split(","):
            code = code.strip()
            if code:
                try:
                    codes.append(int(code))
                except ValueError:
                    print(f"Código inválido ignorado: {code}")

    if args.cities:
        for name, uf in parse_cities_arg(args.cities):
            code = fetch_municipality_code(name, uf)
            if code is None:
                print(f"Não foi possível resolver município: {name}{',' + uf if uf else ''}", file=sys.stderr)
                continue
            codes.append(code)

    if not codes:
        print("Nenhum município informado. Use --cities ou --codes", file=sys.stderr)
        sys.exit(1)

    series_frames: List[List[Dict]] = []
    for code in sorted(set(codes)):
        try:
            df = fetch_population_series(code, years=args.years, table=args.table, variable=args.variable)
            if not df:
                print(f"Sem dados para {code}")
                continue
            series_frames.append(df)
        except Exception as e:
            print(f"Falha ao buscar série para {code}: {e}", file=sys.stderr)

    if not series_frames:
        print("Nenhuma série obtida", file=sys.stderr)
        sys.exit(2)

    # flatten
    series_rows: List[Dict] = [r for sub in series_frames for r in sub]
    series_rows, summary_rows = compute_growth(series_rows)

    # Save outputs
    # Merge summary onto last-year rows for compact CSV, but also include full series in a separate sheet-like CSV
    out_long = args.output
    out_summary = args.output.replace(".csv", "_summary.csv") if args.output.endswith(".csv") else args.output + "_summary.csv"

    # write CSVs
    # series columns
    series_cols = ["year", "value", "ibge_code", "yoy_growth"]
    with open(out_long, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=series_cols)
        writer.writeheader()
        for r in series_rows:
            writer.writerow({
                "year": r.get("year"),
                "value": r.get("value"),
                "ibge_code": r.get("ibge_code"),
                "yoy_growth": ("{:.6f}".format(r["yoy_growth"]) if isinstance(r.get("yoy_growth"), float) else "")
            })

    summary_cols = ["ibge_code", "last_year", "last_population", "last_yoy_growth", "cagr_5y"]
    with open(out_summary, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=summary_cols)
        writer.writeheader()
        for r in summary_rows:
            writer.writerow({
                "ibge_code": r.get("ibge_code"),
                "last_year": r.get("last_year"),
                "last_population": r.get("last_population"),
                "last_yoy_growth": ("{:.6f}".format(r["last_yoy_growth"]) if isinstance(r.get("last_yoy_growth"), float) else ""),
                "cagr_5y": ("{:.6f}".format(r["cagr_5y"]) if isinstance(r.get("cagr_5y"), float) else ""),
            })

    print(f"Séries salvas em: {out_long}")
    print(f"Resumo salvo em: {out_summary}")


if __name__ == "__main__":
    main()
