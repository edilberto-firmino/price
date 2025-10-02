from flask import Flask, request, jsonify, render_template
from ibge_population import fetch_municipality_code, fetch_population_series, compute_growth
from typing import Optional
from sidra_client import fetch_sidra_series
from overpass_client import find_city_area_id, get_neighborhoods, get_neighborhood_metrics, OverpassError
import requests

app = Flask(__name__)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/city')
def api_city():
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    years = request.args.get('years', '2010-2023')

    if not name and not request.args.get('code'):
        return jsonify({"error": "Parâmetro 'name' ou 'code' é obrigatório"}), 400

    code = None
    if request.args.get('code'):
        try:
            code = int(request.args['code'])
        except Exception:
            return jsonify({"error": "code inválido"}), 400
    else:
        code = fetch_municipality_code(name, uf)
        if code is None:
            return jsonify({"error": f"Município não encontrado: {name}{',' + uf if uf else ''}"}), 404

    try:
        series = fetch_population_series(code, years=years)
        if not series:
            return jsonify({"error": "Sem dados"}), 404
        series, summaries = compute_growth(series)
        summary = summaries[0] if summaries else None
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "ibge_code": code,
        "series": series,
        "summary": summary
    })


# --- Phase 1 extensions (stubs to be wired with correct SIDRA tables) ---
@app.route('/api/city/income')
def api_city_income():
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    years = request.args.get('years', '2010-2023')
    code: Optional[int] = None
    if request.args.get('code'):
        try:
            code = int(request.args['code'])
        except Exception:
            return jsonify({"error": "code inválido"}), 400
    else:
        code = fetch_municipality_code(name, uf)
    if not code:
        return jsonify({"error": "Município não encontrado"}), 404
    return jsonify({"error": "Renda per capita municipal (SIDRA) ainda não configurada (tabela/variável)", "ibge_code": code}), 501


@app.route('/api/city/gini')
def api_city_gini():
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    years = request.args.get('years', '2010-2023')
    code: Optional[int] = None
    if request.args.get('code'):
        try:
            code = int(request.args['code'])
        except Exception:
            return jsonify({"error": "code inválido"}), 400
    else:
        code = fetch_municipality_code(name, uf)
    if not code:
        return jsonify({"error": "Município não encontrado"}), 404
    return jsonify({"error": "Índice de Gini municipal (SIDRA) não mapeado ainda", "ibge_code": code}), 501


@app.route('/api/city/gdp')
def api_city_gdp():
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    # Para PIB dos Municípios (tabela 6784), alguns anos podem não estar disponíveis.
    # Forçamos 'all' para evitar 400 do SIDRA quando o cliente envia intervalo inválido.
    client_years = request.args.get('years', None)
    years = 'all'
    code: Optional[int] = None
    if request.args.get('code'):
        try:
            code = int(request.args['code'])
        except Exception:
            return jsonify({"error": "code inválido"}), 400
    else:
        code = fetch_municipality_code(name, uf)
    if not code:
        return jsonify({"error": "Município não encontrado"}), 404
    try:
        # Table 6784 (PIB dos Municípios): includes PIB total e PIB per capita.
        # Fetch all variables then filter by variable_name.
        rows = None
        try:
            rows = fetch_sidra_series(table=6784, variable=None, n6=code, years=years)
        except Exception:
            # Fallback já está em 'all'; mantemos exceção para tratamento abaixo
            rows = None
        if not rows:
            # Retorna estrutura vazia para ainda permitir exibir demais dados
            return jsonify({
                "ibge_code": code,
                "pib_total": {"series": [], "summary": None},
                "pib_per_capita": {"series": [], "summary": None}
            })

        # Identify variables by name fragments
        def is_pib_total(n: str) -> bool:
            n = (n or "").lower()
            # tolerante a variações (ex.: preços correntes)
            return ("produto interno bruto" in n or "pib " in n or n.startswith("pib")) and "per capita" not in n

        def is_pib_pc(n: str) -> bool:
            n = (n or "").lower()
            return ("produto interno bruto" in n or "pib" in n) and "per capita" in n

        pib_total = [r for r in rows if is_pib_total(r.get("variable_name"))]
        pib_pc = [r for r in rows if is_pib_pc(r.get("variable_name"))]

        def with_growth(sorted_rows):
            sorted_rows = sorted(sorted_rows, key=lambda r: r["year"])
            last = None
            for r in sorted_rows:
                if last is None:
                    r["yoy"] = None
                else:
                    pv = last["value"]
                    r["yoy"] = (r["value"] / pv - 1.0) if pv else None
                last = r
            # CAGR (últimos ~5 anos)
            cagr = None
            if len(sorted_rows) >= 2:
                window = sorted_rows[-6:] if len(sorted_rows) >= 6 else sorted_rows
                if len(window) >= 2:
                    start, end = window[0], window[-1]
                    periods = end["year"] - start["year"]
                    if periods > 0 and start["value"]:
                        cagr = (end["value"] / start["value"]) ** (1.0 / periods) - 1.0
            summary = None
            if sorted_rows:
                last_row = sorted_rows[-1]
                summary = {
                    "last_year": last_row["year"],
                    "last_value": last_row["value"],
                    "last_yoy": last_row.get("yoy"),
                    "cagr_5y": cagr,
                }
            return sorted_rows, summary

        pib_total_series, pib_total_summary = with_growth(pib_total)
        pib_pc_series, pib_pc_summary = with_growth(pib_pc)

        # Estimar série faltante usando população quando possível
        # 1) Se não houver per capita mas houver total
        if (not pib_pc_series) and pib_total_series:
            try:
                pop_series = fetch_population_series(code, years='all')
                pop_by_year = {r['year']: r['value'] for r in pop_series}
                est_pc = []
                for r in pib_total_series:
                    y = r['year']
                    popv = pop_by_year.get(y)
                    if popv:
                        est_pc.append({"year": y, "value": r['value'] / float(popv)})
                pib_pc_series, pib_pc_summary = with_growth(est_pc)
            except Exception:
                pass

        # 2) Se não houver total mas houver per capita
        if (not pib_total_series) and pib_pc_series:
            try:
                pop_series = fetch_population_series(code, years='all')
                pop_by_year = {r['year']: r['value'] for r in pop_series}
                est_total = []
                for r in pib_pc_series:
                    y = r['year']
                    popv = pop_by_year.get(y)
                    if popv:
                        est_total.append({"year": y, "value": r['value'] * float(popv)})
                pib_total_series, pib_total_summary = with_growth(est_total)
            except Exception:
                pass

        return jsonify({
            "ibge_code": code,
            "pib_total": {
                "series": pib_total_series,
                "summary": pib_total_summary,
            },
            "pib_per_capita": {
                "series": pib_pc_series,
                "summary": pib_pc_summary,
            }
        })
    except Exception as e:
        # Em falha de rede/SIDRA, retorna estrutura vazia para não bloquear UI
        return jsonify({
            "ibge_code": code if 'code' in locals() else None,
            "pib_total": {"series": [], "summary": None},
            "pib_per_capita": {"series": [], "summary": None}
        })


@app.route('/api/city/score')
def api_city_score():
    """
    Índice composto (0-100) com base nos indicadores disponíveis:
    - População: last_yoy_growth, cagr_5y
    - PIB per capita: last_yoy, cagr_5y
    Pesos base: população 0.6, renda 0.4. YoY e CAGR dividem 50/50 em cada grupo.
    Re-normaliza pesos se alguma métrica não estiver disponível.
    """
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    years = request.args.get('years', '2010-2023')

    if not name and not request.args.get('code'):
        return jsonify({"error": "Parâmetro 'name' ou 'code' é obrigatório"}), 400

    code = None
    if request.args.get('code'):
        try:
            code = int(request.args['code'])
        except Exception:
            return jsonify({"error": "code inválido"}), 400
    else:
        code = fetch_municipality_code(name, uf)
        if code is None:
            return jsonify({"error": f"Município não encontrado: {name}{',' + uf if uf else ''}"}), 404

    def norm_pct(p):
        # Normaliza -5%..+5% para 0..1
        if p is None:
            return None
        try:
            v = float(p)
        except Exception:
            return None
        x = (v + 0.05) / 0.10
        if x < 0:
            x = 0.0
        if x > 1:
            x = 1.0
        return x

    # População
    pop_summary = None
    try:
        pop_series = fetch_population_series(code, years=years)
        pop_series, pop_summaries = compute_growth(pop_series)
        pop_summary = pop_summaries[0] if pop_summaries else None
    except Exception:
        pop_summary = None

    # PIB per capita (usar 'all' para robustez)
    gdp_pc_summary = None
    income_pc_estimated = False
    try:
        rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
        def is_pib_pc(n: str) -> bool:
            n = (n or "").lower()
            return "produto interno bruto per capita" in n
        gdp_pc = [r for r in rows if is_pib_pc(r.get("variable_name"))]
        gdp_pc_sorted = sorted(gdp_pc, key=lambda r: r["year"]) if gdp_pc else []
        last = None
        for r in gdp_pc_sorted:
            if last is None:
                r["yoy"] = None
            else:
                pv = last["value"]
                r["yoy"] = (r["value"] / pv - 1.0) if pv else None
            last = r
        cagr = None
        if len(gdp_pc_sorted) >= 2:
            window = gdp_pc_sorted[-6:] if len(gdp_pc_sorted) >= 6 else gdp_pc_sorted
            if len(window) >= 2:
                start, end = window[0], window[-1]
                periods = end["year"] - start["year"]
                if periods > 0 and start["value"]:
                    cagr = (end["value"] / start["value"]) ** (1.0 / periods) - 1.0
        if gdp_pc_sorted:
            last_row = gdp_pc_sorted[-1]
            gdp_pc_summary = {
                "last_year": last_row["year"],
                "last_value": last_row["value"],
                "last_yoy": last_row.get("yoy"),
                "cagr_5y": cagr,
            }
    except Exception:
        gdp_pc_summary = None

    # Fallback: estimar PIB per capita = PIB total / população (mesmo ano)
    if gdp_pc_summary is None:
        try:
            rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
            def is_pib_total(n: str) -> bool:
                n = (n or "").lower()
                return "produto interno bruto" in n and "per capita" not in n
            pib_total = [r for r in rows if is_pib_total(r.get("variable_name"))]
            # obter população pelos mesmos anos
            pop_series = fetch_population_series(code, years='all')
            pop_by_year = {r['year']: r['value'] for r in pop_series}
            # construir série per capita estimada
            est = []
            for r in pib_total:
                y = r['year']
                popv = pop_by_year.get(y)
                if popv:
                    est.append({"year": y, "value": r['value'] / float(popv)})
            est.sort(key=lambda r: r['year'])
            if est:
                last = None
                for r in est:
                    if last is None:
                        r['yoy'] = None
                    else:
                        pv = last['value']
                        r['yoy'] = (r['value'] / pv - 1.0) if pv else None
                    last = r
                cagr = None
                if len(est) >= 2:
                    window = est[-6:] if len(est) >= 6 else est
                    if len(window) >= 2:
                        start, end = window[0], window[-1]
                        periods = end['year'] - start['year']
                        if periods > 0 and start['value']:
                            cagr = (end['value'] / start['value']) ** (1.0 / periods) - 1.0
                last_row = est[-1]
                gdp_pc_summary = {
                    "last_year": last_row['year'],
                    "last_value": last_row['value'],
                    "last_yoy": last_row.get('yoy'),
                    "cagr_5y": cagr,
                }
                income_pc_estimated = True
        except Exception:
            pass

    # Score
    w_pop_group = 0.6
    w_income_group = 0.4
    groups = []
    if pop_summary:
        pop_yoy = norm_pct(pop_summary.get("last_yoy_growth"))
        pop_cagr = norm_pct(pop_summary.get("cagr_5y"))
        comps = []
        if pop_yoy is not None:
            comps.append(("pop_yoy", pop_yoy, 0.5))
        if pop_cagr is not None:
            comps.append(("pop_cagr", pop_cagr, 0.5))
        if comps:
            groups.append(("population", comps, w_pop_group))

    if gdp_pc_summary:
        inc_yoy = norm_pct(gdp_pc_summary.get("last_yoy"))
        inc_cagr = norm_pct(gdp_pc_summary.get("cagr_5y"))
        comps = []
        if inc_yoy is not None:
            comps.append(("income_yoy", inc_yoy, 0.5))
        if inc_cagr is not None:
            comps.append(("income_cagr", inc_cagr, 0.5))
        if comps:
            groups.append(("income", comps, w_income_group))

    total_group_weight = sum(g[2] for g in groups) or 1.0
    score01 = 0.0
    breakdown = []
    for gname, comps, gw in groups:
        gw_norm = gw / total_group_weight
        total_comp_w = sum(c[2] for c in comps) or 1.0
        g_score = 0.0
        comp_items = []
        for cname, cval, cw in comps:
            cw_norm = cw / total_comp_w
            g_score += cval * cw_norm
            comp_items.append({"metric": cname, "value_norm": cval, "weight": cw_norm * gw_norm})
        score01 += g_score * gw_norm
        breakdown.append({"group": gname, "weight": gw_norm, "score": g_score, "components": comp_items})

    score = round(score01 * 100.0, 2)
    grade10 = int(max(0, min(100, score)) // 10) * 10
    return jsonify({
        "ibge_code": code,
        "score": score,
        "grade10": grade10,
        "breakdown": breakdown,
        "population_summary": pop_summary,
        "income_pc_summary": gdp_pc_summary,
        "income_pc_estimated": income_pc_estimated,
    })


@app.route('/api/cities/compare')
def api_cities_compare():
    """
    Compara o potencial entre múltiplas cidades usando o mesmo índice composto de /api/city/score.
    Parâmetros:
      - cities: string no formato "Cidade,UF; Outra,UF; ..."
      - years: período para população (para PIB per capita, usa 'all')
    Retorna items ordenados por score decrescente com breakdown.
    """
    cities_arg = request.args.get('cities', '').strip()
    years = request.args.get('years', '2010-2023')
    if not cities_arg:
        return jsonify({"error": "Parâmetro 'cities' é obrigatório. Ex.: Fortaleza,CE; São Paulo,SP"}), 400

    def norm_pct(p):
        if p is None:
            return None
        try:
            v = float(p)
        except Exception:
            return None
        x = (v + 0.05) / 0.10
        if x < 0:
            x = 0.0
        if x > 1:
            x = 1.0
        return x

    def compute_score_for_code(code: int):
        # População
        pop_summary = None
        try:
            pop_series = fetch_population_series(code, years=years)
            pop_series, pop_summaries = compute_growth(pop_series)
            pop_summary = pop_summaries[0] if pop_summaries else None
        except Exception:
            pop_summary = None

        # PIB per capita
        gdp_pc_summary = None
        income_pc_estimated = False
        try:
            rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
            def is_pib_pc(n: str) -> bool:
                n = (n or "").lower()
                return "produto interno bruto per capita" in n
            gdp_pc = [r for r in rows if is_pib_pc(r.get("variable_name"))]
            gdp_pc_sorted = sorted(gdp_pc, key=lambda r: r["year"]) if gdp_pc else []
            last = None
            for r in gdp_pc_sorted:
                if last is None:
                    r["yoy"] = None
                else:
                    pv = last["value"]
                    r["yoy"] = (r["value"] / pv - 1.0) if pv else None
                last = r
            cagr = None
            if len(gdp_pc_sorted) >= 2:
                window = gdp_pc_sorted[-6:] if len(gdp_pc_sorted) >= 6 else gdp_pc_sorted
                if len(window) >= 2:
                    start, end = window[0], window[-1]
                    periods = end["year"] - start["year"]
                    if periods > 0 and start["value"]:
                        cagr = (end["value"] / start["value"]) ** (1.0 / periods) - 1.0
            if gdp_pc_sorted:
                last_row = gdp_pc_sorted[-1]
                gdp_pc_summary = {
                    "last_year": last_row["year"],
                    "last_value": last_row["value"],
                    "last_yoy": last_row.get("yoy"),
                    "cagr_5y": cagr,
                }
        except Exception:
            gdp_pc_summary = None

        # Fallback: estimar PIB per capita = PIB total / população
        if gdp_pc_summary is None:
            try:
                rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
                def is_pib_total(n: str) -> bool:
                    n = (n or "").lower()
                    return "produto interno bruto" in n and "per capita" not in n
                pib_total = [r for r in rows if is_pib_total(r.get("variable_name"))]
                pop_series = fetch_population_series(code, years='all')
                pop_by_year = {r['year']: r['value'] for r in pop_series}
                est = []
                for r in pib_total:
                    y = r['year']
                    popv = pop_by_year.get(y)
                    if popv:
                        est.append({"year": y, "value": r['value'] / float(popv)})
                est.sort(key=lambda r: r['year'])
                if est:
                    last = None
                    for r in est:
                        if last is None:
                            r['yoy'] = None
                        else:
                            pv = last['value']
                            r['yoy'] = (r['value'] / pv - 1.0) if pv else None
                        last = r
                    cagr = None
                    if len(est) >= 2:
                        window = est[-6:] if len(est) >= 6 else est
                        if len(window) >= 2:
                            start, end = window[0], window[-1]
                            periods = end['year'] - start['year']
                            if periods > 0 and start['value']:
                                cagr = (end['value'] / start['value']) ** (1.0 / periods) - 1.0
                    last_row = est[-1]
                    gdp_pc_summary = {
                        "last_year": last_row['year'],
                        "last_value": last_row['value'],
                        "last_yoy": last_row.get('yoy'),
                        "cagr_5y": cagr,
                    }
                    income_pc_estimated = True
            except Exception:
                pass

        # Score
        w_pop_group = 0.6
        w_income_group = 0.4
        groups = []
        if pop_summary:
            pop_yoy = norm_pct(pop_summary.get("last_yoy_growth"))
            pop_cagr = norm_pct(pop_summary.get("cagr_5y"))
            comps = []
            if pop_yoy is not None:
                comps.append(("pop_yoy", pop_yoy, 0.5))
            if pop_cagr is not None:
                comps.append(("pop_cagr", pop_cagr, 0.5))
            if comps:
                groups.append(("population", comps, w_pop_group))
        if gdp_pc_summary:
            inc_yoy = norm_pct(gdp_pc_summary.get("last_yoy"))
            inc_cagr = norm_pct(gdp_pc_summary.get("cagr_5y"))
            comps = []
            if inc_yoy is not None:
                comps.append(("income_yoy", inc_yoy, 0.5))
            if inc_cagr is not None:
                comps.append(("income_cagr", inc_cagr, 0.5))
            if comps:
                groups.append(("income", comps, w_income_group))
        total_group_weight = sum(g[2] for g in groups) or 1.0
        score01 = 0.0
        breakdown = []
        for gname, comps, gw in groups:
            gw_norm = gw / total_group_weight
            total_comp_w = sum(c[2] for c in comps) or 1.0
            g_score = 0.0
            comp_items = []
            for cname, cval, cw in comps:
                cw_norm = cw / total_comp_w
                g_score += cval * cw_norm
                comp_items.append({"metric": cname, "value_norm": cval, "weight": cw_norm * gw_norm})
            score01 += g_score * gw_norm
            breakdown.append({"group": gname, "weight": gw_norm, "score": g_score, "components": comp_items})
        score = round(score01 * 100.0, 2)
        return score, breakdown, pop_summary, gdp_pc_summary, income_pc_estimated

    # Parse lista de cidades
    items = []
    for token in cities_arg.split(';'):
        token = token.strip()
        if not token:
            continue
        parts = [p.strip() for p in token.split(',')]
        if len(parts) == 1:
            name, uf = parts[0], None
        else:
            name, uf = parts[0], parts[1]
        code = fetch_municipality_code(name, uf)
        if not code:
            items.append({
                "name": name,
                "uf": uf,
                "error": "Município não encontrado"
            })
            continue
        score, breakdown, pop_summary, gdp_pc_summary, income_pc_estimated = compute_score_for_code(code)
        grade10 = int(max(0, min(100, score)) // 10) * 10
        items.append({
            "name": name,
            "uf": uf,
            "ibge_code": code,
            "score": score,
            "grade10": grade10,
            "breakdown": breakdown,
            "population_summary": pop_summary,
            "income_pc_summary": gdp_pc_summary,
            "income_pc_estimated": income_pc_estimated,
        })

    # Ordena por score desc (itens com erro ficam no final)
    items_sorted = sorted(items, key=lambda x: x.get('score', -1), reverse=True)
    return jsonify({"items": items_sorted})


@app.route('/api/city/nearby')
def api_city_nearby():
    """Lista cidades vizinhas (municípios) dentro de um raio e calcula score comparável.
    Parâmetros: name, uf (opcional), radius_km=50, limit=10
    """
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    radius_km = float(request.args.get('radius_km', '50') or '50')
    limit = int(request.args.get('limit', '10') or '10')

    if not name and not request.args.get('code'):
        return jsonify({"error": "Parâmetro 'name' ou 'code' é obrigatório"}), 400

    # Resolve área e centro pelo Overpass
    try:
        area_id = find_city_area_id(name, uf)
    except OverpassError as e:
        return jsonify({"error": f"Falha ao consultar Overpass: {str(e)[:200]}"}), 503
    except Exception as e:
        return jsonify({"error": f"Erro ao localizar área da cidade: {str(e)[:200]}"}), 500
    if not area_id:
        return jsonify({"error": f"Área da cidade não encontrada no OSM: {name}"}), 404

    # Converter area_id para relation id (area = 3600000000 + rel)
    rel_id = int(area_id) - 3600000000

    import requests as _rq
    # Obter centro da cidade
    center_lat, center_lon = None, None
    q_center = f"""
    [out:json][timeout:40];
    rel({rel_id});
    out center;
    """
    try:
        r = _rq.post('https://overpass-api.de/api/interpreter', data={'data': q_center}, timeout=60)
        r.raise_for_status()
        jd = r.json()
        els = jd.get('elements', [])
        if els and 'center' in els[0]:
            center_lat = els[0]['center'].get('lat')
            center_lon = els[0]['center'].get('lon')
    except Exception:
        center_lat = center_lon = None

    if center_lat is None or center_lon is None:
        # Fallback: geocodificar via Nominatim (mesma lógica de /api/geocode)
        try:
            q = f"{name}{', ' + uf if uf else ''}, Brasil"
            headers = {"User-Agent": "CityExplorer/1.0 (+https://example.local)"}
            r = requests.get(
                'https://nominatim.openstreetmap.org/search',
                params={'q': q, 'format': 'json', 'limit': 1},
                headers=headers,
                timeout=20
            )
            r.raise_for_status()
            data = r.json()
            if isinstance(data, list) and data:
                it = data[0]
                center_lat = float(it.get('lat')) if it.get('lat') is not None else None
                center_lon = float(it.get('lon')) if it.get('lon') is not None else None
        except Exception:
            center_lat = center_lon = None
        if center_lat is None or center_lon is None:
            return jsonify({"error": "Não foi possível obter o centro da cidade para busca de vizinhas"}), 502

    # Buscar municípios no raio (admin_level=8)
    radius_m = int(radius_km * 1000)
    q_near = f"""
    [out:json][timeout:50];
    rel(around:{radius_m},{center_lat},{center_lon})[boundary=administrative][admin_level=8];
    out tags center;
    """
    try:
        r2 = _rq.post('https://overpass-api.de/api/interpreter', data={'data': q_near}, timeout=60)
        r2.raise_for_status()
        jd2 = r2.json()
        near = []
        for el in jd2.get('elements', []):
            tags = el.get('tags', {})
            nm = tags.get('name') or tags.get('official_name') or ''
            lat = (el.get('center') or {}).get('lat')
            lon = (el.get('center') or {}).get('lon')
            if not nm or lat is None or lon is None:
                continue
            near.append({"name": nm, "lat": lat, "lon": lon})
    except Exception as e:
        return jsonify({"error": f"Falha ao buscar vizinhas no Overpass: {str(e)[:200]}"}), 503

    # Haversine para ordenar por distância
    from math import radians, sin, cos, asin, sqrt
    def haversine(lat1, lon1, lat2, lon2):
        R = 6371.0
        dlat = radians(lat2-lat1)
        dlon = radians(lon2-lon1)
        a = sin(dlat/2)**2 + cos(radians(lat1))*cos(radians(lat2))*sin(dlon/2)**2
        c = 2*asin(sqrt(a))
        return R*c

    for it in near:
        it['distance_km'] = haversine(center_lat, center_lon, it['lat'], it['lon'])

    # Ordena por distância e limita
    near_sorted = sorted(near, key=lambda x: x['distance_km'])
    if near_sorted and near_sorted[0]['name'].lower() == name.lower():
        near_sorted = near_sorted[1:]
    if limit:
        near_sorted = near_sorted[:limit]

    # Resolver IBGE e computar score como em /api/cities/compare
    def norm_pct(p):
        if p is None:
            return None
        try:
            v = float(p)
        except Exception:
            return None
        x = (v + 0.05) / 0.10
        if x < 0: x = 0.0
        if x > 1: x = 1.0
        return x

    items = []
    for it in near_sorted:
        nm = it['name']
        # Não restringe por UF aqui para não perder vizinhas em estados limítrofes
        code = fetch_municipality_code(nm, None)
        if not code:
            items.append({"name": nm, "uf": uf, "distance_km": round(it['distance_km'],2), "error": "Município não encontrado"})
            continue
        # População
        pop_summary = None
        try:
            pop_series = fetch_population_series(code, years='2010-2023')
            pop_series, pop_summaries = compute_growth(pop_series)
            pop_summary = pop_summaries[0] if pop_summaries else None
        except Exception:
            pop_summary = None
        # PIB per capita
        gdp_pc_summary = None
        try:
            rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
            def is_pib_pc(n: str) -> bool:
                n = (n or '').lower()
                return ("produto interno bruto" in n or "pib" in n) and "per capita" in n
            gdp_pc = [r for r in rows if is_pib_pc(r.get('variable_name'))]
            gdp_pc_sorted = sorted(gdp_pc, key=lambda r: r['year']) if gdp_pc else []
            last = None
            for r in gdp_pc_sorted:
                if last is None:
                    r['yoy'] = None
                else:
                    pv = last['value']
                    r['yoy'] = (r['value']/pv - 1.0) if pv else None
                last = r
            cagr = None
            if len(gdp_pc_sorted) >= 2:
                window = gdp_pc_sorted[-6:] if len(gdp_pc_sorted) >= 6 else gdp_pc_sorted
                if len(window) >= 2:
                    start, end = window[0], window[-1]
                    periods = end['year'] - start['year']
                    if periods > 0 and start['value']:
                        cagr = (end['value']/start['value']) ** (1.0/periods) - 1.0
            if gdp_pc_sorted:
                last_row = gdp_pc_sorted[-1]
                gdp_pc_summary = {"last_year": last_row['year'], "last_value": last_row['value'], "last_yoy": last_row.get('yoy'), "cagr_5y": cagr}
        except Exception:
            gdp_pc_summary = None
        # Fallback estimado
        income_pc_estimated = False
        if gdp_pc_summary is None:
            try:
                rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
                def is_pib_total(n: str) -> bool:
                    n = (n or '').lower()
                    return ("produto interno bruto" in n or "pib" in n) and "per capita" not in n
                pib_total = [r for r in rows if is_pib_total(r.get('variable_name'))]
                pop_series = fetch_population_series(code, years='all')
                pop_by_year = {r['year']: r['value'] for r in pop_series}
                est = []
                for r in pib_total:
                    y = r['year']
                    pv = pop_by_year.get(y)
                    if pv:
                        est.append({"year": y, "value": r['value']/float(pv)})
                est.sort(key=lambda r: r['year'])
                if est:
                    last = None
                    for r in est:
                        if last is None:
                            r['yoy'] = None
                        else:
                            pv = last['value']
                            r['yoy'] = (r['value']/pv - 1.0) if pv else None
                        last = r
                    cagr = None
                    if len(est) >= 2:
                        window = est[-6:] if len(est) >= 6 else est
                        if len(window) >= 2:
                            start, end = window[0], window[-1]
                            periods = end['year'] - start['year']
                            if periods > 0 and start['value']:
                                cagr = (end['value']/start['value']) ** (1.0/periods) - 1.0
                    last_row = est[-1]
                    gdp_pc_summary = {"last_year": last_row['year'], "last_value": last_row['value'], "last_yoy": last_row.get('yoy'), "cagr_5y": cagr}
                    income_pc_estimated = True
            except Exception:
                pass

        # Score
        w_pop_group = 0.6
        w_income_group = 0.4
        groups = []
        if pop_summary:
            pop_yoy = norm_pct(pop_summary.get('last_yoy_growth'))
            pop_cagr = norm_pct(pop_summary.get('cagr_5y'))
            comps = []
            if pop_yoy is not None: comps.append(('pop_yoy', pop_yoy, 0.5))
            if pop_cagr is not None: comps.append(('pop_cagr', pop_cagr, 0.5))
            if comps: groups.append(('population', comps, w_pop_group))
        if gdp_pc_summary:
            inc_yoy = norm_pct(gdp_pc_summary.get('last_yoy'))
            inc_cagr = norm_pct(gdp_pc_summary.get('cagr_5y'))
            comps = []
            if inc_yoy is not None: comps.append(('income_yoy', inc_yoy, 0.5))
            if inc_cagr is not None: comps.append(('income_cagr', inc_cagr, 0.5))
            if comps: groups.append(('income', comps, w_income_group))
        total_group_weight = sum(g[2] for g in groups) or 1.0
        score01 = 0.0
        breakdown = []
        for gname, comps, gw in groups:
            gw_norm = gw / total_group_weight
            total_comp_w = sum(c[2] for c in comps) or 1.0
            g_score = 0.0
            comp_items = []
            for cname, cval, cw in comps:
                cw_norm = cw / total_comp_w
                g_score += cval * cw_norm
                comp_items.append({'metric': cname, 'value_norm': cval, 'weight': cw_norm * gw_norm})
            score01 += g_score * gw_norm
            breakdown.append({'group': gname, 'weight': gw_norm, 'score': g_score, 'components': comp_items})
        score = round(score01 * 100.0, 2)

        items.append({
            'name': nm,
            'uf': uf,
            'lat': it.get('lat'),
            'lon': it.get('lon'),
            'distance_km': round(it['distance_km'], 2),
            'score': score,
            'breakdown': breakdown,
            'population_summary': pop_summary,
            'income_pc_summary': gdp_pc_summary,
            'income_pc_estimated': income_pc_estimated,
        })

    # Ordena por score desc (mantendo distância para referência)
    items_sorted = sorted(items, key=lambda x: (x.get('score', -1), -x.get('distance_km', 0)), reverse=True)
    return jsonify({
        'city': name,
        'uf': uf,
        'center': {'lat': center_lat, 'lon': center_lon},
        'radius_km': radius_km,
        'items': items_sorted
    })


@app.route('/api/city/neighborhoods')
def api_city_neighborhoods():
    """Lista bairros (OSM) de uma cidade via Overpass."""
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    if not name and not request.args.get('code'):
        return jsonify({"error": "Parâmetro 'name' é obrigatório"}), 400
    try:
        # MVP: usa apenas o nome para buscar a área no OSM
        area_id = find_city_area_id(name, uf)
        if not area_id:
            return jsonify({"error": f"Área da cidade não encontrada no OSM: {name}"}), 404
        items = get_neighborhoods(area_id, limit=60)
        return jsonify({
            "city": name,
            "uf": uf,
            "area_id": area_id,
            "items": items,
        })
    except OverpassError as e:
        return jsonify({"error": f"Falha ao consultar Overpass: {str(e)[:200]}"}), 503
    except Exception as e:
        return jsonify({"error": f"Erro inesperado na consulta de bairros: {str(e)[:200]}"}), 500


@app.route('/api/neighborhoods/score')
def api_neighborhoods_score():
    """
    Calcula score por bairro usando proxies de desenvolvimento (amenities/conectividade) do OSM.
    Pesos (MVP): education 0.30, health 0.25, commerce 0.20, transport 0.15, green 0.10
    """
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    if not name:
        return jsonify({"error": "Parâmetro 'name' é obrigatório"}), 400
    try:
        area_id = find_city_area_id(name, uf)
    except OverpassError as e:
        return jsonify({"error": f"Falha ao consultar Overpass: {str(e)[:200]}"}), 503
    except Exception as e:
        return jsonify({"error": f"Erro ao localizar área da cidade: {str(e)[:200]}"}), 500
    if not area_id:
        return jsonify({"error": f"Área da cidade não encontrada no OSM: {name}"}), 404
    try:
        nbs = get_neighborhoods(area_id, limit=60)
    except OverpassError as e:
        return jsonify({"error": f"Falha ao listar bairros no Overpass: {str(e)[:200]}"}), 503
    except Exception as e:
        return jsonify({"error": f"Erro ao listar bairros: {str(e)[:200]}"}), 500
    # Coleta métricas
    records = []
    for nb in nbs:
        m = {}
        try:
            m = get_neighborhood_metrics(nb.get('osm_type'), nb.get('osm_id'))
        except Exception:
            m = {}
        rec = {
            "name": nb.get('name'),
            "osm_type": nb.get('osm_type'),
            "osm_id": nb.get('osm_id'),
            "lat": nb.get('lat'),
            "lon": nb.get('lon'),
            "metrics": m,
        }
        records.append(rec)

    # Normalização 0..1 por métrica (min-max entre bairros; se todos zeros, fica 0)
    keys = ["education", "health", "commerce", "transport", "green"]
    mins = {k: None for k in keys}
    maxs = {k: None for k in keys}
    for rec in records:
        m = rec.get('metrics', {})
        for k in keys:
            v = float(m.get(k, 0) or 0)
            mins[k] = v if mins[k] is None or v < mins[k] else mins[k]
            maxs[k] = v if maxs[k] is None or v > maxs[k] else maxs[k]

    def norm(k: str, v: float) -> float:
        lo, hi = mins[k], maxs[k]
        if lo is None or hi is None:
            return 0.0
        if hi <= lo:
            return 0.0
        x = (v - lo) / (hi - lo)
        if x < 0: x = 0.0
        if x > 1: x = 1.0
        return x

    # Pesos
    weights = {
        "education": 0.30,
        "health": 0.25,
        "commerce": 0.20,
        "transport": 0.15,
        "green": 0.10,
    }

    # Score
    items = []
    for rec in records:
        m = rec.get('metrics', {})
        normed = {k: norm(k, float(m.get(k, 0) or 0)) for k in keys}
        score01 = sum(normed[k] * weights[k] for k in keys)
        score = round(score01 * 100.0, 2)
        grade10 = int(max(0, min(100, score)) // 10) * 10
        items.append({
            "name": rec.get('name'),
            "lat": rec.get('lat'),
            "lon": rec.get('lon'),
            "score": score,
            "grade10": grade10,
            "breakdown": [{"metric": k, "value_norm": normed[k], "weight": weights[k]} for k in keys],
            "raw_metrics": m,
        })

    items_sorted = sorted(items, key=lambda x: x.get('score', 0), reverse=True)
    return jsonify({
        "city": name,
        "uf": uf,
        "items": items_sorted,
        "metric_mins": mins,
        "metric_maxs": maxs,
        "weights": weights,
    })

@app.route('/api/insights')
def api_insights():
    """Gera insights heurísticos a partir de população, PIB per capita e métricas OSM dos bairros.
    Não usa LLM externo; retorna bullets e destaques prontos para exibir na UI.
    """
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    years = request.args.get('years', '2010-2023')

    if not name and not request.args.get('code'):
        return jsonify({"error": "Parâmetro 'name' ou 'code' é obrigatório"}), 400

    # Resolve código IBGE
    code: Optional[int] = None
    if request.args.get('code'):
        try:
            code = int(request.args['code'])
        except Exception:
            return jsonify({"error": "code inválido"}), 400
    else:
        code = fetch_municipality_code(name, uf)
        if code is None:
            return jsonify({"error": f"Município não encontrado: {name}{',' + uf if uf else ''}"}), 404

    # População: YoY e CAGR
    pop_summary = None
    try:
        pop_series = fetch_population_series(code, years=years)
        pop_series, pop_summaries = compute_growth(pop_series)
        pop_summary = pop_summaries[0] if pop_summaries else None
    except Exception:
        pop_summary = None

    # PIB per capita: usar 'all' para robustez, com fallback estimado
    gdp_pc_summary = None
    try:
        rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
        def is_pib_pc(n: str) -> bool:
            n = (n or "").lower()
            return ("produto interno bruto" in n or "pib" in n) and "per capita" in n
        gdp_pc = [r for r in rows if is_pib_pc(r.get("variable_name"))]
        gdp_pc_sorted = sorted(gdp_pc, key=lambda r: r["year"]) if gdp_pc else []
        last = None
        for r in gdp_pc_sorted:
            if last is None:
                r["yoy"] = None
            else:
                pv = last["value"]
                r["yoy"] = (r["value"] / pv - 1.0) if pv else None
            last = r
        cagr = None
        if len(gdp_pc_sorted) >= 2:
            window = gdp_pc_sorted[-6:] if len(gdp_pc_sorted) >= 6 else gdp_pc_sorted
            if len(window) >= 2:
                start, end = window[0], window[-1]
                periods = end["year"] - start["year"]
                if periods > 0 and start["value"]:
                    cagr = (end["value"] / start["value"]) ** (1.0 / periods) - 1.0
        if gdp_pc_sorted:
            last_row = gdp_pc_sorted[-1]
            gdp_pc_summary = {
                "last_year": last_row["year"],
                "last_value": last_row["value"],
                "last_yoy": last_row.get("yoy"),
                "cagr_5y": cagr,
            }
    except Exception:
        gdp_pc_summary = None

    if gdp_pc_summary is None:
        # Fallback: estima via PIB total / população (mesmo ano)
        try:
            rows = fetch_sidra_series(table=6784, variable=None, n6=code, years='all')
            def is_pib_total(n: str) -> bool:
                n = (n or "").lower()
                return ("produto interno bruto" in n or "pib" in n) and "per capita" not in n
            pib_total = [r for r in rows if is_pib_total(r.get("variable_name"))]
            pop_series = fetch_population_series(code, years='all')
            pop_by_year = {r['year']: r['value'] for r in pop_series}
            est = []
            for r in pib_total:
                y = r['year']
                popv = pop_by_year.get(y)
                if popv:
                    est.append({"year": y, "value": r['value'] / float(popv)})
            est.sort(key=lambda r: r['year'])
            if est:
                last = None
                for r in est:
                    if last is None:
                        r['yoy'] = None
                    else:
                        pv = last['value']
                        r['yoy'] = (r['value'] / pv - 1.0) if pv else None
                    last = r
                cagr = None
                if len(est) >= 2:
                    window = est[-6:] if len(est) >= 6 else est
                    if len(window) >= 2:
                        start, end = window[0], window[-1]
                        periods = end['year'] - start['year']
                        if periods > 0 and start['value']:
                            cagr = (end['value'] / start['value']) ** (1.0 / periods) - 1.0
                last_row = est[-1]
                gdp_pc_summary = {
                    "last_year": last_row['year'],
                    "last_value": last_row['value'],
                    "last_yoy": last_row.get('yoy'),
                    "cagr_5y": cagr,
                }
        except Exception:
            pass

    # Bairros: score e destaques
    top_neighborhoods = []
    nb_error = None
    try:
        area_id = find_city_area_id(name, uf)
        if area_id:
            nbs = get_neighborhoods(area_id, limit=60)
            # Coleta métricas e computa score como em /api/neighborhoods/score
            records = []
            for nb in nbs:
                try:
                    m = get_neighborhood_metrics(nb.get('osm_type'), nb.get('osm_id'))
                except Exception:
                    m = {}
                records.append({
                    "name": nb.get('name'),
                    "lat": nb.get('lat'),
                    "lon": nb.get('lon'),
                    "metrics": m,
                })
            keys = ["education", "health", "commerce", "transport", "green"]
            mins = {k: None for k in keys}
            maxs = {k: None for k in keys}
            for rec in records:
                m = rec.get('metrics', {})
                for k in keys:
                    v = float(m.get(k, 0) or 0)
                    mins[k] = v if mins[k] is None or v < mins[k] else mins[k]
                    maxs[k] = v if maxs[k] is None or v > maxs[k] else maxs[k]
            def norm(k: str, v: float) -> float:
                lo, hi = mins[k], maxs[k]
                if lo is None or hi is None or hi <= lo:
                    return 0.0
                x = (v - lo) / (hi - lo)
                return 0.0 if x < 0 else (1.0 if x > 1 else x)
            weights = {"education": 0.30, "health": 0.25, "commerce": 0.20, "transport": 0.15, "green": 0.10}
            items = []
            for rec in records:
                m = rec.get('metrics', {})
                normed = {k: norm(k, float(m.get(k, 0) or 0)) for k in keys}
                score01 = sum(normed[k] * weights[k] for k in keys)
                # métrica dominante
                dom_k = max(keys, key=lambda k: normed[k] * weights[k])
                items.append({
                    "name": rec.get('name'),
                    "lat": rec.get('lat'),
                    "lon": rec.get('lon'),
                    "score": round(score01 * 100.0, 2),
                    "breakdown": [{"metric": k, "value_norm": normed[k], "weight": weights[k]} for k in keys],
                    "top_metric": dom_k,
                    "top_metric_norm": round(normed[dom_k] * 100.0, 1)
                })
            top_neighborhoods = sorted(items, key=lambda x: x.get('score', 0), reverse=True)[:10]
    except OverpassError as e:
        nb_error = f"Overpass: {str(e)[:120]}"
    except Exception as e:
        nb_error = f"Bairros: {str(e)[:120]}"

    # Heurísticas de insights (bullets prontos)
    bullets = []
    def fmt_pct(x):
        return None if x is None else round(x * 100.0, 2)
    if pop_summary:
        yoy = fmt_pct(pop_summary.get("last_yoy_growth"))
        cagr = fmt_pct(pop_summary.get("cagr_5y"))
        if yoy is not None:
            bullets.append(f"Crescimento populacional YoY: {yoy}% no último ano.")
        if cagr is not None:
            bullets.append(f"CAGR de população (~5 anos): {cagr}%.")
    if gdp_pc_summary:
        yoy = fmt_pct(gdp_pc_summary.get("last_yoy"))
        cagr = fmt_pct(gdp_pc_summary.get("cagr_5y"))
        if yoy is not None:
            bullets.append(f"PIB per capita YoY: {yoy}% no último ano.")
        if cagr is not None:
            bullets.append(f"PIB per capita CAGR (~5 anos): {cagr}%.")
    if top_neighborhoods:
        n = ", ".join([f"{it['name']} ({it['score']})" for it in top_neighborhoods if it.get('name')])
        if n:
            bullets.append(f"Bairros em destaque (score): {n}.")
    if nb_error:
        bullets.append(f"Observação sobre bairros: {nb_error}.")

    return jsonify({
        "ibge_code": code,
        "city": name,
        "uf": uf,
        "population_summary": pop_summary,
        "gdp_pc_summary": gdp_pc_summary,
        "top_neighborhoods": top_neighborhoods,
        "bullets": bullets,
    })

@app.route('/favicon.ico')
def favicon():
    # Evita 404 em navegadores pedindo /favicon.ico
    return ('', 204)


@app.route('/api/geocode')
def api_geocode():
    """Proxy simples de geocodificação via Nominatim para evitar CORS no front."""
    name = request.args.get('name', '').strip()
    uf = request.args.get('uf', '').strip() or None
    if not name:
        return jsonify({"error": "Parâmetro 'name' é obrigatório"}), 400
    q = f"{name}{', ' + uf if uf else ''}, Brasil"
    try:
        headers = {"User-Agent": "CityExplorer/1.0 (+https://example.local)"}
        r = requests.get(
            'https://nominatim.openstreetmap.org/search',
            params={'q': q, 'format': 'json', 'limit': 1},
            headers=headers,
            timeout=15
        )
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, list) or not data:
            return jsonify({}), 200
        it = data[0]
        lat = float(it.get('lat')) if it.get('lat') is not None else None
        lon = float(it.get('lon')) if it.get('lon') is not None else None
        bbox = it.get('boundingbox')
        bbox_parsed = None
        try:
            if bbox and len(bbox) == 4:
                bbox_parsed = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]
        except Exception:
            bbox_parsed = None
        return jsonify({"lat": lat, "lon": lon, "bbox": bbox_parsed})
    except Exception as e:
        return jsonify({"error": str(e)[:200]}), 502

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True)
