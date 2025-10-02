import requests
from typing import List, Dict, Optional, Tuple

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
DEFAULT_TIMEOUT = 30

class OverpassError(Exception):
    pass

def query_overpass(q: str, timeout: int = DEFAULT_TIMEOUT) -> Dict:
    last_err: Optional[Exception] = None
    for url in OVERPASS_URLS:
        try:
            resp = requests.post(url, data={"data": q}, timeout=timeout)
            if resp.status_code != 200:
                last_err = OverpassError(f"Overpass HTTP {resp.status_code}: {resp.text[:200]}")
                continue
            data = resp.json()
            if "elements" not in data:
                last_err = OverpassError("Resposta do Overpass sem 'elements'")
                continue
            return data
        except Exception as e:
            last_err = e
            continue
    raise OverpassError(str(last_err) if last_err else "Falha no Overpass (sem detalhe)")


def _escape(s: str) -> str:
    return (s or "").replace('"', '\\"')


def _accent_insensitive_regex(text: str) -> str:
    """Build a regex that matches common Portuguese diacritics for each vowel.
    Example: 'sao paulo' -> 's[aáâãà]o p[áa]ulo' (simplified)
    """
    repl = {
        'a': '[aáàâã]', 'A': '[AÁÀÂÃ]',
        'e': '[eéèê]',   'E': '[EÉÈÊ]',
        'i': '[iíìî]',   'I': '[IÍÌÎ]',
        'o': '[oóòôõ]',  'O': '[OÓÒÔÕ]',
        'u': '[uúùû]',   'U': '[UÚÙÛ]',
        'c': '[cç]',     'C': '[CÇ]'
    }
    out = []
    for ch in text:
        out.append(repl.get(ch, ch))
    return ''.join(out)


def find_city_area_id(city_name: str, uf: Optional[str] = None) -> Optional[int]:
    """Tenta encontrar a relação administrativa da cidade no Brasil (admin_level 7/8).
    Se UF for passada, tenta filtrar por UF usando diversas tags comuns.
    Retorna o area_id (3600000000 + relation id) ou None.
    """
    name = _escape(city_name.strip())
    uf = (uf or '').strip().upper()

    # Base: restringe ao Brasil, e se UF presente, restringe ao estado
    base = """
    [out:json][timeout:25];
    area["ISO3166-1"="BR"][admin_level=2]->.br;
    """
    st_sel = ""
    if uf:
        uf_code = _escape(f"BR-{uf}")
        st_sel = f"area[\"ISO3166-2\"=\"{uf_code}\"]->.st;"
        area_ref = "area.st"
    else:
        area_ref = "area.br"

    # Regex tolerante a acentos, case-insensitive; tentar em múltiplas tags de nome
    name_re = _accent_insensitive_regex(name)
    name_filters = (
        f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"name\"~\"^{name_re}$\",i]; out ids;",
        f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"official_name\"~\"^{name_re}$\",i]; out ids;",
        f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"alt_name\"~\"^{name_re}$\",i]; out ids;",
        # contains match if exact fails
        f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"name\"~\"{name_re}\",i]; out ids;",
    )

    # tenta em sequência
    for filt in name_filters:
        q = f"{base}\n{st_sel}\n{filt}"
        try:
            data = query_overpass(q)
            rel_ids = [e["id"] for e in data.get("elements", []) if e.get("type") == "relation"]
            if rel_ids:
                return 3600000000 + rel_ids[0]
        except OverpassError:
            continue

    # Se UF foi informada, tentar filtros adicionais por UF
    if uf:
        uf_esc = _escape(uf)
        alt_filters = [
            f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"addr:state\"=\"{uf_esc}\"][\"name\"~\"{name_re}\",i]; out ids;",
            f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"is_in:state_code\"=\"{uf_esc}\"][\"name\"~\"{name_re}\",i]; out ids;",
            f"rel({area_ref})[\"boundary\"=\"administrative\"][\"type\"=\"boundary\"][\"admin_level\"~\"^(7|8)$\"][\"is_in:state\"=\"{uf_esc}\"][\"name\"~\"{name_re}\",i]; out ids;",
        ]
        for filt in alt_filters:
            q = f"{base}\n{st_sel}\n{filt}"
            try:
                data = query_overpass(q)
                rel_ids = [e["id"] for e in data.get("elements", []) if e.get("type") == "relation"]
                if rel_ids:
                    return 3600000000 + rel_ids[0]
            except OverpassError:
                continue

    # Fallback: busca ampla por nome no Brasil (sem admin_level), pega primeira relação
    q_fallback = f"""
    {base}
    {st_sel}
    rel({area_ref})["boundary"="administrative"]["name"~"{name_re}",i]; out ids;
    """
    try:
        data = query_overpass(q_fallback)
        rel_ids = [e["id"] for e in data.get("elements", []) if e.get("type") == "relation"]
        if rel_ids:
            return 3600000000 + rel_ids[0]
    except OverpassError:
        return None
    return None


def get_neighborhoods(city_area_id: int, limit: int = 20) -> List[Dict]:
    """Busca bairros dentro da área da cidade.
    1) place=suburb|neighbourhood (somente relations/ways)
    2) fallback: limites administrativos admin_level 9/10 (relations)
    """
    def _collect(elements) -> List[Dict]:
        items: List[Dict] = []
        seen = set()
        for e in elements:
            # aceitar relation, way e node (node usará métrica via raio)
            name = (e.get("tags", {}) or {}).get("name")
            if not name:
                continue
            uid = f"{e.get('type')}:{e.get('id')}"
            if uid in seen:
                continue
            seen.add(uid)
            center = e.get("center") or {}
            if not center:
                # para node, usar campos lat/lon diretos
                if e.get("type") == "node":
                    center = {"lat": e.get("lat"), "lon": e.get("lon")}
            items.append({
                "osm_type": e.get("type"),
                "osm_id": e.get("id"),
                "name": name,
                "lat": center.get("lat"),
                "lon": center.get("lon"),
            })
        return items

    # 1) place-based (mais tipos de lugares comuns para bairros)
    q1 = f"""
    [out:json][timeout:40];
    area({city_area_id})->.city;
    (
      nwr["place"~"^(suburb|neighbourhood|quarter|district|borough)$"](area.city);
    );
    out center tags ids;
    """
    data1 = query_overpass(q1)
    items = _collect(data1.get("elements", []))
    if items:
        return items[:limit]

    # 2) fallback: administrative boundaries likely used for bairros
    q2 = f"""
    [out:json][timeout:40];
    area({city_area_id})->.city;
    rel(area.city)["boundary"="administrative"]["admin_level"~"^(9|10)$"]; out center tags ids;
    """
    data2 = query_overpass(q2)
    items2 = _collect(data2.get("elements", []))
    return items2[:limit]


def _area_from_element(osm_type: str, osm_id: int) -> Optional[int]:
    # Converte relation->area e way->area (com map_to_area)
    if osm_type == "relation":
        return 3600000000 + int(osm_id)
    # Para way/node precisamos map_to_area em query
    return None


def get_neighborhood_metrics(osm_type: str, osm_id: int) -> Dict:
    """Conta amenities por bairro.
    - relation/way: usa map_to_area
    - node: usa uma área circular (around) de 800m
    """
    if osm_type in ("relation", "way"):
        q = f"""
        [out:json][timeout:40];
        {osm_type}({osm_id});
        map_to_area -> .a;
        // educação
        nwr(area.a)[amenity~"^(school|college|university)$"]; out count;
        // saúde
        nwr(area.a)[amenity~"^(hospital|clinic|doctors|pharmacy)$"]; out count;
        // comércio básico
        nwr(area.a)[amenity~"^(supermarket|bank|atm)$"]; out count;
        // transporte
        nwr(area.a)[highway=bus_stop]; out count;
        nwr(area.a)[railway~"^(station)$"]; out count;
        nwr(area.a)[railway=subway_entrance]; out count;
        // áreas verdes
        nwr(area.a)[leisure=park]; out count;
        """
    elif osm_type == "node":
        # raio de 1200m ao redor do ponto do bairro
        q = f"""
        [out:json][timeout:40];
        node({osm_id})->.p;
        // educação
        nwr(around.p:1200)[amenity~"^(school|college|university)$"]; out count;
        // saúde
        nwr(around.p:1200)[amenity~"^(hospital|clinic|doctors|pharmacy)$"]; out count;
        // comércio básico
        nwr(around.p:1200)[amenity~"^(supermarket|bank|atm)$"]; out count;
        // transporte
        nwr(around.p:1200)[highway=bus_stop]; out count;
        nwr(around.p:1200)[railway~"^(station)$"]; out count;
        nwr(around.p:1200)[railway=subway_entrance]; out count;
        // áreas verdes
        nwr(around.p:1200)[leisure=park]; out count;
        """
    else:
        return {}

    data = query_overpass(q)
    vals: List[int] = []
    for e in data.get("elements", []):
        t = e.get("tags", {})
        try:
            vals.append(int(t.get("total", 0)))
        except Exception:
            continue
    while len(vals) < 7:
        vals.append(0)
    return {
        "education": vals[0],
        "health": vals[1],
        "commerce": vals[2],
        "transport": vals[3] + vals[4] + vals[5],
        "green": vals[6],
    }
