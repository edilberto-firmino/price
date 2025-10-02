#!/usr/bin/env python
"""Script de teste para os endpoints da API"""
import sys
from app import app

def test_api_city():
    """Testa endpoint /api/city"""
    with app.test_client() as client:
        print("Testando /api/city com Campinas,SP...")
        response = client.get('/api/city?name=Campinas&uf=SP&years=2020-2023')
        print(f"Status: {response.status_code}")
        if response.status_code == 200:
            data = response.get_json()
            print(f"Código IBGE: {data.get('ibge_code')}")
            print(f"Número de registros: {len(data.get('series', []))}")
            if data.get('summary'):
                print(f"Último ano: {data['summary'].get('last_year')}")
                print(f"População: {data['summary'].get('last_population')}")
                print(f"YoY: {data['summary'].get('last_yoy_growth')}")
                print(f"CAGR 5y: {data['summary'].get('cagr_5y')}")
            print("✓ Teste de população passou!")
        else:
            print(f"✗ Erro: {response.get_json()}")
            return False
    return True

def test_api_gdp():
    """Testa endpoint /api/city/gdp"""
    with app.test_client() as client:
        print("\nTestando /api/city/gdp com Campinas,SP...")
        response = client.get('/api/city/gdp?name=Campinas&uf=SP&years=all')
        print(f"Status: {response.status_code}")
        if response.status_code == 200:
            data = response.get_json()
            print(f"Código IBGE: {data.get('ibge_code')}")
            pib_total = data.get('pib_total', {})
            pib_pc = data.get('pib_per_capita', {})
            print(f"PIB Total - registros: {len(pib_total.get('series', []))}")
            print(f"PIB per capita - registros: {len(pib_pc.get('series', []))}")
            if pib_pc.get('summary'):
                print(f"PIB per capita último: R$ {pib_pc['summary'].get('last_value')}")
                print(f"PIB per capita YoY: {pib_pc['summary'].get('last_yoy')}")
            print("✓ Teste de PIB passou!")
        else:
            print(f"✗ Erro: {response.get_json()}")
            return False
    return True

if __name__ == '__main__':
    print("=== Testes da API ===\n")
    success = True
    
    try:
        if not test_api_city():
            success = False
    except Exception as e:
        print(f"✗ Erro no teste de população: {e}")
        success = False
    
    try:
        if not test_api_gdp():
            success = False
    except Exception as e:
        print(f"✗ Erro no teste de PIB: {e}")
        success = False
    
    print("\n=== Resultado ===")
    if success:
        print("✓ Todos os testes passaram!")
        sys.exit(0)
    else:
        print("✗ Alguns testes falharam")
        sys.exit(1)
