import os
import json
import re
import requests
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright
 
# =========================
# CONFIGURACIÓN
# =========================
DATA_PATH = "data/cetes.json"
BANXICO_TOKEN = "2a245effb487de0215dc2b5f5282695e9caeeb68d8f734130e940c87f60c8f00"
HEADERS = {"Bmx-Token": BANXICO_TOKEN}
SERIES_CETES = {
    "1_mes": "SF43936",
    "3_meses": "SF43939",
    "6_meses": "SF43942",
    "1_ano": "SF43945"
}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
 
# =========================
# FUNCIÓN CETES (BANXICO API)
# =========================
def obtener_tasa(serie_id):
    url = f"https://www.banxico.org.mx/SieAPIRest/service/v1/series/{serie_id}/datos/oportuno"
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)
        response.raise_for_status()
        data = response.json()
        dato = data["bmx"]["series"][0]["datos"][0]["dato"]
        if dato and dato != "N/E":
            return round(float(dato), 2)
    except Exception as e:
        print(f"Error en serie {serie_id}:", e)
    return None
 
# =========================
# FUNCIÓN BONDDIA (scraping HTML)
# =========================
def obtener_tasa_bonddia():
    url = "https://www.cetesdirecto.com/tablas/valores_gubernamentales/bonddia.html"
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        match = re.search(r'Rendimiento diario.*?(\d+\.\d+)\*', response.text, re.DOTALL | re.IGNORECASE)
        if match:
            return round(float(match.group(1)), 2)
    except Exception as e:
        print("Error obteniendo BONDDIA:", e)
    return None
 
# =========================
# FUNCIÓN NU (Playwright)
# =========================
def obtener_tasas_nu(browser):
    try:
        page = browser.new_page()
        page.goto("https://nu.com.mx/cuenta/rendimientos/", timeout=45000)
        page.wait_for_load_state("domcontentloaded", timeout=15000)
        page.wait_for_timeout(3000)
        for _ in range(8):
            page.mouse.wheel(0, 2000)
            page.wait_for_timeout(500)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(2000)
        contenido = page.locator("body").inner_text()
        page.close()
 
        def extraer(label):
            match = re.search(rf'({label}.{{0,80}}?(\d+\.\d+)\s*%)', contenido, re.IGNORECASE | re.DOTALL)
            return round(float(match.group(2)), 2) if match else None
 
        tasas = {
            "a_la_vista": extraer(r"a la vista"),
            "1_semana": extraer(r"7 días"),
            "1_mes": extraer(r"28 días"),
            "3_meses": extraer(r"90 días"),
            "6_meses": extraer(r"180 días"),
            "cajita_turbo": extraer(r"Turbo")
        }
        print("NU tasas detectadas:", tasas)
        return tasas
    except Exception as e:
        print("Error con NU:", e)
    return {"a_la_vista": None, "1_semana": None, "1_mes": None, "3_meses": None, "6_meses": None, "cajita_turbo": None}
 
# =========================
# FUNCIÓN DIDICUENTA (scraping HTML)
# =========================
def obtener_tasa_didi():
    url = "https://web.didiglobal.com/mx/jpsofiexpress/didi-cuenta/"
    try:
        response = requests.get(url, headers=UA, timeout=10)
        response.raise_for_status()
        html_limpio = re.sub(r'<!--.*?-->', '', response.text)
        match = re.search(r'Tasa fija anual.*?(\d+\.\d+|\d+)\s*%', html_limpio, re.IGNORECASE | re.DOTALL)
        if match:
            return round(float(match.group(1)), 2)
    except Exception as e:
        print("Error obteniendo DIDI:", e)
    return None
 
# =========================
# FUNCIÓN OPENBANK (JSON endpoint + Playwright + respaldo verificado)
# =========================
# El anti-bot de Santander/Openbank (Akamai) suele bloquear las IPs de GitHub
# Actions y la UA headless, por lo que el scrape en vivo casi siempre falla
# desde el workflow y regresaba None (celda en blanco). Igual que Banco Plata,
# si el scrape en vivo no obtiene datos se usa este valor verificado a mano.
# ACTUALIZA a mano cuando Openbank cambie su oferta (verificado 07-sep-2026,
# vigente al 07-feb-2027, fuente: openbank.mx/cuenta-debito-open-plus):
#   - Open + (Apartados Open): 13% anual fijo sobre los PRIMEROS $30,000 con
#     una compra/pago/recarga al mes. El excedente rinde 7% (hasta $1M) y 6.5%.
OPENBANK_FALLBACK = 13.0
OPENBANK_TOPE = 30000  # solo informativo; el tope se muestra en la tabla del sitio
 
 
def obtener_tasa_openbank(browser=None):
    url_json = "https://www.openbank.mx/page-data/cuenta-debito-open-plus/page-data.json"
    url_html = "https://www.openbank.mx/cuenta-debito-open-plus"
    # UA real: NUNCA usar la UA por defecto de Chromium headless ("HeadlessChrome"),
    # el anti-bot de Openbank (Akamai/Santander) la bloquea al instante.
    UA_REAL = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
 
    def _extraer_tasa(texto):
        """Busca la tasa principal (apartado hasta $30,000) en el texto/JSON. Retorna float o None."""
        # Prioridad 1: titular exacto -> "hasta 13% de rendimiento anual fijo"
        m = re.search(r'hasta\s+(\d+(?:\.\d+)?)\s*%\s*de\s*rendimiento\s*anual\s*fijo', texto, re.IGNORECASE)
        if m:
            val = float(m.group(1))
            if 5 <= val <= 20:
                return val
        # Prioridad 2: tabla -> "Primeros $30,000 ... 13%" (acepta 30 o 40 mil por si cambian)
        m = re.search(r'[Pp]rimeros\s*\$?\s*(?:30|40)[,.]?000[^%]{0,60}?(\d+(?:\.\d+)?)\s*%', texto)
        if m:
            val = float(m.group(1))
            if 5 <= val <= 20:
                return val
        # Prioridad 3: "hasta X% de rendimiento"
        m = re.search(r'hasta\s+(\d+(?:\.\d+)?)\s*%\s*de\s*rendimiento', texto, re.IGNORECASE)
        if m:
            val = float(m.group(1))
            if 5 <= val <= 20:
                return val
        # Prioridad 4: "Gana X%" / "X% de rendimiento"
        for patron in (r'[Gg]ana\s+(?:hasta\s+)?(\d+(?:\.\d+)?)\s*%',
                       r'(\d+(?:\.\d+)?)\s*%\s*de\s*rendimiento'):
            m = re.search(patron, texto, re.IGNORECASE)
            if m:
                val = float(m.group(1))
                if 5 <= val <= 20:
                    return val
        return None
 
    # ===== Intento 1: Playwright con contexto + UA real (clave para evitar el bloqueo) =====
    if browser:
        context = None
        try:
            context = browser.new_context(
                user_agent=UA_REAL,
                locale="es-MX",
                viewport={"width": 1366, "height": 768},
                extra_http_headers={"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"},
            )
            page = context.new_page()
            # Homepage primero para que Akamai emita las cookies de sesión
            print("Openbank: visitando homepage para cookies...")
            page.goto("https://www.openbank.mx/", timeout=45000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            # Cargar el JSON desde el contexto del navegador (ya con cookies)
            print("Openbank: intentando JSON via Playwright fetch...")
            try:
                json_resp = page.evaluate("""async () => {
                    const r = await fetch('/page-data/cuenta-debito-open-plus/page-data.json',
                                          {headers: {'Accept': 'application/json'}});
                    return {status: r.status, text: r.ok ? await r.text() : ''};
                }""")
                print(f"Openbank Playwright fetch JSON status: {json_resp['status']}")
                if json_resp['status'] == 200 and json_resp['text']:
                    tasa = _extraer_tasa(json_resp['text'])
                    if tasa:
                        print(f"Openbank via Playwright JSON fetch: {tasa}%")
                        return tasa
            except Exception as e:
                print(f"Openbank Playwright fetch JSON error: {e}")
            # Fallback: navegar a la página del producto y leer el texto renderizado
            print("Openbank: navegando a página de producto...")
            page.goto(url_html, timeout=45000, wait_until="networkidle")
            page.wait_for_timeout(3000)
            for _ in range(3):
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(800)
            contenido = page.locator("body").inner_text()
            print(f"Openbank Playwright texto: {len(contenido)} chars")
            tasa = _extraer_tasa(contenido)
            if tasa:
                print(f"Openbank Playwright resultado: {tasa}%")
                return tasa
        except Exception as e:
            print("Error Openbank Playwright:", e)
        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass
 
    # ===== Intento 2: requests JSON (funciona fuera de GitHub Actions / IPs no bloqueadas) =====
    try:
        headers_ob = {
            "User-Agent": UA_REAL,
            "Accept": "application/json, text/html, */*",
            "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
            "Referer": "https://www.openbank.mx/",
        }
        response = requests.get(url_json, headers=headers_ob, timeout=15)
        print(f"Openbank requests JSON status: {response.status_code}")
        if response.status_code == 200:
            tasa = _extraer_tasa(response.text)
            if tasa:
                print(f"Openbank requests JSON: {tasa}%")
                return tasa
    except Exception as e:
        print("Error Openbank requests:", e)
 
    # ===== Respaldo: si todos los métodos en vivo fallaron, usar el valor verificado =====
    print(f"WARN: Openbank — scrape en vivo falló; usando respaldo OPENBANK_FALLBACK = {OPENBANK_FALLBACK}%")
    return OPENBANK_FALLBACK
 
# =========================
# FUNCIÓN MERCADO PAGO (requests + Playwright fallback)
# Tasa más alta condicionada
# =========================
def obtener_tasa_mercadopago(browser=None):
    # Intento 1: requests con página de rendimientos
    try:
        response = requests.get("https://www.mercadopago.com.mx/cuenta", headers=UA, timeout=10)
        response.raise_for_status()
        # Buscar patrón "hasta X%" o "X% anual"
        matches = re.findall(r'(\d+)\s*%', response.text)
        valores = [int(m) for m in matches if 7 <= int(m) <= 20]
        print("Mercado Pago (requests) valores:", valores)
        if valores:
            return float(max(valores))
    except Exception as e:
        print("Mercado Pago requests falló:", e)
 
    # Intento 2: Playwright
    if browser:
        try:
            page = browser.new_page()
            page.goto("https://www.mercadopago.com.mx/cuenta", timeout=30000)
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            page.wait_for_timeout(3000)
            for _ in range(4):
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(500)
            contenido = page.locator("body").inner_text()
            print("Mercado Pago texto extraído (preview):", contenido[:500])
            page.close()
            matches = re.findall(r'(\d+)\s*%', contenido)
            valores = [int(m) for m in matches if 7 <= int(m) <= 20]
            print("Mercado Pago (Playwright) valores:", valores)
            if valores:
                return float(max(valores))
        except Exception as e:
            print("Error Mercado Pago Playwright:", e)
    return None
 
# =========================
# FUNCIÓN REVOLUT (requests + Playwright con UA real + respaldo verificado)
# =========================
# Revolut publica en su página de "Rendimientos Diarios" la tasa en el HTML
# estático (titular + notas al pie). Pero desde las IPs de GitHub Actions su
# anti-bot suele bloquear `requests` (y la UA "HeadlessChrome" de Playwright),
# y antes el respaldo con Playwright NUNCA corría porque main() llamaba a esta
# función sin `browser`. Resultado: REVOLUT quedaba en None (celda vacía).
#
# Regla editorial: mostramos la TASA ANUAL FIJA, NUNCA la GAT. El parser busca
# solo frases de tasa fija ("tasa ... anual (fija) de hasta X%" y
# "Tasa X% anual fija antes de impuestos") e ignora las GAT de las notas.
#
# Respaldo verificado a mano (revolut.com/es-MX/instant-access-savings,
# 28-nov-2026): 15% anual fija en los PRIMEROS $25,000 (todos los planes;
# después del 1er mes requiere 4 compras de M$50 cada 30 días o plan de pago).
# Excedente: 7.00% (Estándar/Plus) · 7.30% Premium · 7.50% Metal · 7.80% Ultra.
# ACTUALIZA a mano cuando Revolut cambie su oferta.
REVOLUT_URL = "https://www.revolut.com/es-MX/instant-access-savings/"
REVOLUT_FALLBACK = 15.0
REVOLUT_TOPE = 25000  # solo informativo; el tope se muestra en la tabla del sitio


def _extraer_tasa_revolut(texto):
    """Devuelve la tasa anual FIJA más alta publicada por Revolut (no GAT), o None."""
    plano = re.sub(r'<[^>]+>', ' ', texto)
    plano = re.sub(r'&[^;]+;', ' ', plano)
    plano = re.sub(r'\s+', ' ', plano)
    candidatos = []
    # Titular: "tasa de interés anual (fija) de hasta 15%" / "Tasa anual fija de hasta 15%"
    for m in re.finditer(r'anual\s*\(?\s*fija\s*\)?\s*de\s*hasta\s*(\d+(?:\.\d+)?)\s*%', plano, re.IGNORECASE):
        candidatos.append(float(m.group(1)))
    # Notas al pie: "Tasa 15.00% anual fija antes de impuestos"
    for m in re.finditer(r'Tasa\s+(\d+(?:\.\d+)?)\s*%\s*anual\s+fija', plano, re.IGNORECASE):
        candidatos.append(float(m.group(1)))
    # "tasa anual fija del 15%"
    for m in re.finditer(r'tasa\s+anual\s+fija\s+del?\s+(\d+(?:\.\d+)?)\s*%', plano, re.IGNORECASE):
        candidatos.append(float(m.group(1)))
    validos = [v for v in candidatos if 5 <= v <= 20]
    return round(max(validos), 2) if validos else None


def obtener_tasa_revolut(browser=None):
    # ===== Intento 1: requests (funciona fuera de GitHub Actions) =====
    try:
        headers_rv = {
            "User-Agent": UA["User-Agent"],
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
        }
        response = requests.get(REVOLUT_URL, headers=headers_rv, timeout=15)
        print(f"Revolut requests status: {response.status_code}")
        if response.status_code == 200:
            tasa = _extraer_tasa_revolut(response.text)
            if tasa:
                print(f"Revolut (requests): {tasa}%")
                return tasa
    except Exception as e:
        print("Revolut requests falló:", e)

    # ===== Intento 2: Playwright con contexto + UA real (no "HeadlessChrome") =====
    if browser:
        context = None
        try:
            context = browser.new_context(
                user_agent=UA["User-Agent"],
                locale="es-MX",
                viewport={"width": 1366, "height": 900},
                extra_http_headers={"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"},
            )
            page = context.new_page()
            page.goto(REVOLUT_URL, timeout=45000, wait_until="domcontentloaded")
            try:
                page.wait_for_function(
                    "() => /anual\\s*\\(?fija/i.test(document.body.innerText)",
                    timeout=15000
                )
            except Exception:
                print("Revolut: timeout esperando la tasa; leyendo lo que haya...")
            for _ in range(4):
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(500)
            # Texto renderizado + HTML (las notas al pie pueden venir colapsadas)
            contenido = page.locator("body").inner_text() + " " + page.content()
            print("Revolut Playwright texto:", len(contenido), "chars | url:", page.url)
            tasa = _extraer_tasa_revolut(contenido)
            if tasa:
                print(f"Revolut (Playwright): {tasa}%")
                return tasa
        except Exception as e:
            print("Error Revolut Playwright:", e)
        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass

    # ===== Respaldo: valor verificado a mano =====
    print(f"WARN: Revolut — scrape en vivo falló; usando REVOLUT_FALLBACK = {REVOLUT_FALLBACK}%")
    return REVOLUT_FALLBACK
 
# =========================
# FUNCIÓN MIFEL (scraping HTML / JSON)
# =========================
def obtener_tasa_mifel():
    # Intentar primero la página de info
    url = "https://www.mifel.com.mx/info/cuenta-digital-mifel"
    try:
        response = requests.get(url, headers=UA, timeout=10)
        response.raise_for_status()
        # Buscar porcentajes como "10%", "10.00%"
        matches = re.findall(r'(\d+(?:\.\d+)?)\s*%', response.text)
        valores = [float(m) for m in matches if 5 <= float(m) <= 20]
        print("Mifel valores encontrados:", valores)
        if valores:
            # La tasa principal de la cuenta digital es 10%
            if 10.0 in valores:
                return 10.0
            return max(valores)
    except Exception as e:
        print("Error Mifel (info):", e)
 
    # Fallback: página principal de cuenta digital
    try:
        url2 = "https://www.mifel.com.mx/personas/cuentas/cuenta-digital"
        response = requests.get(url2, headers=UA, timeout=10)
        response.raise_for_status()
        matches = re.findall(r'(\d+(?:\.\d+)?)\s*%', response.text)
        valores = [float(m) for m in matches if 5 <= float(m) <= 20]
        print("Mifel (digital) valores:", valores)
        if valores:
            return max(valores)
    except Exception as e:
        print("Error Mifel (digital):", e)
    return None
 
# =========================
# FUNCIÓN SUPERTASAS / CREDICLUB (scraping SPA Framer)
# En sep-2026 Supertasas migró a Crediclub: las tasas ahora viven en
# https://crediclub.com/inversión  (con acento). El sitio es una SPA de Framer:
#   - El slug acentuado NO tiene archivo estático propio, así que un GET directo
#     o un reload a esa ruta REBOTA al home (el CDN sirve el fallback = home) y
#     NO trae las tasas. Por eso `requests` ya no sirve.
#   - Solo la navegación INTERNA renderiza las tasas: hay que abrir el HOME con
#     Playwright y hacer click en el enlace "Conocer más" (href con 'inversi'),
#     que dispara el router de Framer (pushState) y monta la página de inversión.
# El texto renderizado conserva el mismo formato de Supertasas (tasa y luego
# etiqueta), por lo que _parsear_texto_supertasas() sigue siendo válido:
#     9.20%  Plazo de 364 días
#     8.50%  Plazo de 364 días (Con intereses cada 28 días)  <- se ignora
#     8.30%  Plazo de 182 días
#     6.60%  Plazo de 91 días
#     6.40%  Plazo de 28 días
#     6.30%  A la Vista
# =========================
def _parsear_texto_supertasas(texto):
    """Parsea tasas de Supertasas desde texto plano (renderizado o tag-stripped)."""
    # Buscar pares: "X.XX%" seguido (con posible whitespace) de "Plazo de Y días" o "A la vista"
    pares = re.findall(
        r'(\d+\.\d+)\s*%\s*((?:Plazo de \d+ d[ií]as(?:\s*[\(,][^)]*\))?)|(?:A la vista))',
        texto, re.IGNORECASE
    )
    print("Supertasas pares encontrados:", pares)
 
    tasas_map = {}
    for tasa_str, label in pares:
        label_lower = label.lower()
        tasa = float(tasa_str)
        if 3 <= tasa <= 15:
            if 'a la vista' in label_lower:
                tasas_map.setdefault('a_la_vista', tasa)
            elif 'plazo de 28' in label_lower:
                tasas_map.setdefault('1_mes', tasa)
            elif 'plazo de 91' in label_lower:
                tasas_map.setdefault('3_meses', tasa)
            elif 'plazo de 182' in label_lower:
                tasas_map.setdefault('6_meses', tasa)
            elif 'plazo de 364' in label_lower and 'interes' not in label_lower:
                tasas_map.setdefault('1_ano', tasa)
 
    return {
        "a_la_vista": tasas_map.get('a_la_vista'),
        "1_mes": tasas_map.get('1_mes'),
        "3_meses": tasas_map.get('3_meses'),
        "6_meses": tasas_map.get('6_meses'),
        "1_ano": tasas_map.get('1_ano')
    }
 
# URL de la página de inversión de Crediclub (con acento). El link interno del
# home apunta a "./inversión"; el home siempre carga y desde ahí se navega.
CREDICLUB_HOME = "https://crediclub.com/"
CREDICLUB_INVERSION = "https://crediclub.com/inversión"
 
 
def obtener_tasas_supertasas(browser=None):
    """Obtiene las tasas de Crediclub (antes Supertasas) desde la SPA de Framer.
 
    Requiere Playwright: `requests` no sirve porque el GET directo a la ruta
    acentuada rebota al home. Se abre el HOME y se hace click en el enlace de
    inversión para que el router de Framer monte la página con las tasas.
    """
    resultado_vacio = {"a_la_vista": None, "1_mes": None, "3_meses": None, "6_meses": None, "1_ano": None}
 
    if not browser:
        print("Crediclub/Supertasas: se requiere Playwright (browser) para la SPA de Framer")
        return resultado_vacio
 
    context = None
    try:
        # Contexto con UA real + locale MX (evita variaciones de contenido)
        context = browser.new_context(
            user_agent=UA["User-Agent"],
            locale="es-MX",
            viewport={"width": 1366, "height": 900},
            extra_http_headers={"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"},
        )
        page = context.new_page()
 
        # 1) Cargar el HOME (siempre resuelve; la ruta directa de inversión rebota)
        page.goto(CREDICLUB_HOME, timeout=45000, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
 
        # 2) Click en el enlace de inversión ("Conocer más") -> router de Framer
        def _en_pagina_inversion():
            try:
                return bool(re.search(r'Plazo de 364', page.locator("body").inner_text())) \
                    or "/inversi" in page.url
            except Exception:
                return False
 
        clicked = False
        try:
            link = page.locator('a[href*="inversi"]').first
            link.wait_for(state="attached", timeout=10000)
            link.click(timeout=8000)
            clicked = True
        except Exception as e:
            print("Crediclub: click con locator falló, intento por JS:", e)
 
        if not clicked or not _en_pagina_inversion():
            # Fallback: click directo por JS sobre el primer <a> con 'inversi'
            try:
                page.evaluate("""() => {
                    const a = [...document.querySelectorAll('a')]
                        .find(x => (x.getAttribute('href') || '').includes('inversi'));
                    if (a) a.click();
                }""")
            except Exception as e:
                print("Crediclub: JS click falló:", e)
 
        # 3) Esperar a que aparezcan las tasas (texto 'Plazo de 364' o 'A la Vista')
        try:
            page.wait_for_function(
                "() => { const t = document.body.innerText; "
                "return t.includes('Plazo de 364') || /A la Vista/i.test(t); }",
                timeout=15000
            )
        except Exception:
            print("Crediclub: timeout esperando las tasas; leyendo lo que haya...")
 
        page.wait_for_timeout(1500)
        for _ in range(3):
            page.mouse.wheel(0, 1200)
            page.wait_for_timeout(400)
 
        contenido = page.locator("body").inner_text()
        print("Crediclub Playwright texto:", len(contenido), "chars | url:", page.url)
        tasas = _parsear_texto_supertasas(contenido)
        print("Crediclub/Supertasas detectadas:", tasas)
        return tasas
    except Exception as e:
        print("Error Crediclub/Supertasas Playwright:", e)
    finally:
        if context:
            try:
                context.close()
            except Exception:
                pass
 
    return resultado_vacio
 
# =========================
# FUNCIÓN FINSUS (scraping HTML)
# Las tasas están en el simulador del HTML
# =========================
def obtener_tasas_finsus(browser=None):
    url = "https://finsus.mx/personas/inversiones"
 
    def parsear_finsus(texto):
        """Intenta extraer pares monto-tasa del texto de Finsus."""
        # Método 1: regex directo
        pares = re.findall(r'\$([\d,]+\.\d+)\s+(\d+\.\d+)\s*%', texto)
        if pares:
            return pares
 
        # Método 2: line-by-line (robusto contra whitespace variado)
        lines = [l.strip() for l in texto.split('\n') if l.strip()]
        pares = []
        for i, line in enumerate(lines):
            # Buscar línea que sea solo un monto: $X,XXX.XX
            if re.match(r'^\$[\d,]+\.\d+$', line):
                monto = line[1:].replace(',', '')
                # Buscar tasa en las siguientes 3 líneas
                for j in range(i+1, min(i+4, len(lines))):
                    rate_match = re.match(r'^(\d+\.\d+)\s*%$', lines[j])
                    if rate_match:
                        pares.append((monto, rate_match.group(1)))
                        break
        if pares:
            print(f"Finsus line-by-line: {len(pares)} pares encontrados")
        return pares
 
    # Intento 1: requests
    html = None
    pares = []
    try:
        response = requests.get(url, headers=UA, timeout=10)
        response.raise_for_status()
        html = response.text
        pares = parsear_finsus(html)
        print(f"Finsus requests: {len(pares)} pares encontrados")
    except Exception as e:
        print("Finsus requests falló:", e)
 
    # Intento 2: si no hay pares, usar Playwright
    if not pares and browser:
        try:
            page = browser.new_page()
            page.goto(url, timeout=45000)
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            page.wait_for_timeout(5000)
            for _ in range(5):
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(500)
            html = page.locator("body").inner_text()
            print("Finsus usando Playwright, texto:", len(html), "chars")
            # Debug: mostrar fragmento del simulador
            sim_idx = html.find('$')
            if sim_idx > 0:
                print("Finsus Playwright muestra $:", repr(html[sim_idx:sim_idx+200]))
            else:
                print("Finsus Playwright: NO se encontró '$' en el texto")
                print("Finsus texto preview:", repr(html[:500]))
            page.close()
            pares = parsear_finsus(html)
            print(f"Finsus Playwright: {len(pares)} pares encontrados")
        except Exception as e:
            print("Error Finsus Playwright:", e)
 
    if not html:
        return {"a_la_vista": None, "7_dias": None, "1_mes": None, "3_meses": None, "6_meses": None, "1_ano": None, "tasa_principal": None}
 
    try:
        print("Finsus pares monto-tasa:", pares[:12])
 
        # Detectar el monto de inversión default desde el GAT section
        # "Rendimiento X.XX% anual" con plazo seleccionado
        gat_match = re.search(r'GAT\s*NOMINAL\s*(\d+\.\d+)%', html)
        plazo_sel_match = re.search(r'Selecciona un plazo\s*\n?\s*([\d,]+)\s*d', html)
 
        # Calcular plazo real: plazo = monto * 360 / (principal * tasa/100)
        # Primero necesitamos el principal. Usamos el par conocido del GAT:
        # Si el plazo seleccionado es 360 días con GAT 8.69%, y el monto es $43,450
        # entonces principal = monto * 360 / (plazo * tasa/100)
        principal = 500000  # Default de Finsus
        if gat_match and plazo_sel_match:
            gat_tasa = float(gat_match.group(1))
            plazo_sel = int(plazo_sel_match.group(1).replace(',', ''))
            # Buscar el par con esa tasa
            for monto_str, tasa_str in pares:
                if abs(float(tasa_str) - gat_tasa) < 0.01:
                    monto = float(monto_str.replace(',', ''))
                    principal = round(monto * 360 * 100 / (plazo_sel * gat_tasa))
                    print(f"Finsus principal detectado: ${principal:,.0f}")
                    break
 
        tasas_por_plazo = {}
        if pares:
            for monto_str, tasa_str in pares:
                monto = float(monto_str.replace(',', ''))
                tasa = float(tasa_str)
                if tasa < 3 or tasa > 15:
                    continue
                # Calcular plazo en días
                plazo_calc = round(monto * 360 * 100 / (principal * tasa))
                # Redondear a plazos conocidos de Finsus
                plazos_conocidos = [0, 7, 30, 90, 180, 360, 540, 600, 720, 1080, 1440, 1800]
                plazo_cercano = min(plazos_conocidos, key=lambda p: abs(p - plazo_calc))
                if abs(plazo_cercano - plazo_calc) <= 5:
                    tasas_por_plazo[plazo_cercano] = tasa
        else:
            print("Finsus: no se encontraron pares monto-tasa")
 
        print("Finsus tasas por plazo:", tasas_por_plazo)
 
        # Hero tasa como tasa_principal
        hero_match = re.search(r'[Gg]enera\s*(\d+\.\d+)%', html)
        meta_match = re.search(r'tasa del (\d+\.\d+)%', html, re.IGNORECASE)
        tasa_principal = None
        if hero_match:
            tasa_principal = round(float(hero_match.group(1)), 2)
        elif meta_match:
            tasa_principal = round(float(meta_match.group(1)), 2)
 
        # Obtener tasa a la vista desde la página de cuenta/ahorro
        tasa_vista = None
        try:
            resp_cuenta = requests.get("https://finsus.mx/personas/cuenta", headers=UA, timeout=10)
            resp_cuenta.raise_for_status()
            cuenta_text = resp_cuenta.text
            # Múltiples patrones para capturar la tasa desde HTML estático o meta tags
            patrones_vista = [
                r'[Gg]enera\s*(\d+\.\d+)\s*%',
                r'tasa del (\d+\.\d+)\s*%',
                r'[Rr]endimiento[^%]*?(\d+\.\d+)\s*%',
                r'con\s+(\d+\.\d+)\s*%\s*(?:\*?\s*de\s*)?rendimiento',
                r'Finsus\+?\s*(?:con\s+)?(\d+\.\d+)\s*%',
            ]
            for patron in patrones_vista:
                vista_match = re.search(patron, cuenta_text, re.IGNORECASE)
                if vista_match:
                    val = float(vista_match.group(1))
                    if 3 <= val <= 15:
                        tasa_vista = round(val, 2)
                        break
            print(f"Finsus cuenta a la vista: {tasa_vista}%")
        except Exception as e:
            print("Error Finsus cuenta:", e)
 
        tasas = {
            "a_la_vista": tasa_vista,
            "7_dias": tasas_por_plazo.get(7),
            "1_mes": tasas_por_plazo.get(30),
            "3_meses": tasas_por_plazo.get(90),
            "6_meses": tasas_por_plazo.get(180),
            "1_ano": tasas_por_plazo.get(360),
            "tasa_principal": tasa_principal
        }
        print("Finsus detectadas:", tasas)
        return tasas
    except Exception as e:
        print("Error Finsus:", e)
    return {"a_la_vista": None, "7_dias": None, "1_mes": None, "3_meses": None, "6_meses": None, "1_ano": None, "tasa_principal": None}
 
# =========================
# FUNCIÓN KLAR (requests + Playwright fallback)
# =========================
def obtener_tasa_klar(browser=None):
    """Extrae tasas de Klar desde su tabla de comparación de rendimientos.
 
    La página /inversion tiene una tabla estructurada con tasas por plazo:
    - Klar regular: Cuenta 3%, Flexible 6%, Fija 7d 6.10% ... 365d 6.50%
    - Klar Plus: Cuenta 5%, Flexible 8%, Fija 7d 8.10% ... 365d 8.50%
    - Inversión Max (Plus/Platino): 15%
    """
    url = "https://www.klar.mx/inversion"
    try:
        response = requests.get(url, headers=UA, timeout=10)
        response.raise_for_status()
        # Limpiar HTML tags para obtener texto plano (Webflow renderiza con JS pero
        # el contenido de la tabla está en el HTML estático)
        texto_raw = response.text
        texto = re.sub(r'<[^>]+>', '\n', texto_raw)
        texto = re.sub(r'\n{2,}', '\n', texto)
 
        # Extraer tasa máxima del hero: "Inversión Max: 15% de rendimiento"
        tasa_max = None
        max_match = re.search(r'Inversión Max[:\s]*(\d+(?:\.\d+)?)\s*%', texto, re.IGNORECASE)
        if max_match:
            tasa_max = float(max_match.group(1))
 
        # Fallback: buscar "hasta X% de rendimiento anual"
        if not tasa_max:
            hasta_match = re.search(r'hasta\s+(\d+(?:\.\d+)?)\s*%\s*de\s*rendimiento', texto, re.IGNORECASE)
            if hasta_match:
                val = float(hasta_match.group(1))
                if 8 <= val <= 16:
                    tasa_max = val
 
        # Extraer tasas por plazo — usar findall para obtener TODAS las ocurrencias
        # La tabla tiene dos secciones: Klar regular (primera) y Klar Plus/Platino (segunda)
        # Siempre tomamos la MAYOR tasa (Plus/Platino)
        tasas_plazo = {}
        plazo_patterns = [
            (r'Inversión Fija 7 días\s*\n\s*(\d+\.\d+)%', '7_dias'),
            (r'Inversión Fija 30 días\s*\n\s*(\d+\.\d+)%', '1_mes'),
            (r'Inversión Fija 90 días\s*\n\s*(\d+\.\d+)%', '3_meses'),
            (r'Inversión Fija 180 días\s*\n\s*(\d+\.\d+)%', '6_meses'),
            (r'Inversión Fija 365 días\s*\n\s*(\d+\.\d+)%', '1_ano'),
        ]
        for patron, clave in plazo_patterns:
            matches = re.findall(patron, texto)
            if matches:
                # Tomar la más alta (Plus/Platino)
                tasas_plazo[clave] = max(float(m) for m in matches)
 
        # Tasa flexible: tomar la mayor (Plus = 8%)
        flex_matches = re.findall(r'Inversión Flexible\s*\n\s*(\d+(?:\.\d+)?)\s*%', texto)
        if not flex_matches:
            flex_matches = re.findall(r'Inversiones\s*\n\s*(\d+(?:\.\d+)?)\s*%', texto)
        tasa_flexible = max(float(m) for m in flex_matches) if flex_matches else None
 
        # Cuenta: tomar la mayor (Plus = 5%)
        cuenta_matches = re.findall(r'Cuenta\s*\n\s*(\d+(?:\.\d+)?)\s*%', texto)
        tasa_cuenta = max(float(m) for m in cuenta_matches) if cuenta_matches else None
 
        # a_la_vista = tasa_max (Inversión Max 15%) ya que es disponible y el user quiere la mayor
        resultado = {
            "a_la_vista": tasa_max,
            "tasa_max": tasa_max,
            "cuenta": tasa_cuenta,
            "flexible": tasa_flexible,
            **tasas_plazo
        }
        print("Klar resultado:", resultado)
        return resultado
 
    except Exception as e:
        print("Error Klar:", e)
 
    # Fallback: Playwright (parsea tabla completa desde texto renderizado)
    if browser:
        try:
            page = browser.new_page()
            page.goto(url, timeout=30000)
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            page.wait_for_timeout(2000)
            for _ in range(3):
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(500)
            contenido = page.locator("body").inner_text()
            page.close()
 
            tasa_max = None
            max_match = re.search(r'Inversión Max[:\s]*(\d+(?:\.\d+)?)\s*%', contenido, re.IGNORECASE)
            if max_match:
                tasa_max = float(max_match.group(1))
            if not tasa_max:
                hasta_match = re.search(r'hasta\s+(\d+(?:\.\d+)?)\s*%\s*de\s*rendimiento', contenido, re.IGNORECASE)
                if hasta_match and 8 <= float(hasta_match.group(1)) <= 16:
                    tasa_max = float(hasta_match.group(1))
 
            # Tomar siempre las tasas Plus/Platino (mayor)
            tasas_plazo = {}
            plazo_patterns = [
                (r'Inversión Fija 7 días\s*\n\s*(\d+\.\d+)%', '7_dias'),
                (r'Inversión Fija 30 días\s*\n\s*(\d+\.\d+)%', '1_mes'),
                (r'Inversión Fija 90 días\s*\n\s*(\d+\.\d+)%', '3_meses'),
                (r'Inversión Fija 180 días\s*\n\s*(\d+\.\d+)%', '6_meses'),
                (r'Inversión Fija 365 días\s*\n\s*(\d+\.\d+)%', '1_ano'),
            ]
            for patron, clave in plazo_patterns:
                matches = re.findall(patron, contenido)
                if matches:
                    tasas_plazo[clave] = max(float(m) for m in matches)
 
            flex_matches = re.findall(r'(?:Inversión Flexible|Inversiones)\s*\n\s*(\d+(?:\.\d+)?)\s*%', contenido)
            tasa_flexible = max(float(m) for m in flex_matches) if flex_matches else None
 
            resultado = {
                "a_la_vista": tasa_max,
                "tasa_max": tasa_max,
                "flexible": tasa_flexible,
                **tasas_plazo
            }
            print("Klar Playwright resultado:", resultado)
            return resultado
        except Exception as e:
            print("Error Klar Playwright:", e)
 
    return {"a_la_vista": None, "tasa_max": None}
 
# Respaldo verificado a mano (fuente: bancoplata.mx/es/cuenta + comparadores
# independientes, 7-ago-2026). Banco Plata publica las tasas de Ahorro Fijo por
# plazo dentro de la app / letra chica, y desde GitHub Actions su CDN puede
# bloquear la IP. Si el scrape en vivo no obtiene datos, se usan estos valores.
# ACTUALIZA a mano cuando Plata cambie tasas:
#   - Flexible Plata+ (a la vista, sin tope): 9%  | Base: 7%
#   - Ultra (promo primeros $25,000, 60 días): 15%
#   - Ahorro Fijo Plata+  30/90/180/360 d: 9 / 9.25 / 9.5 / 11 %
#   - Ahorro Fijo base    30/90/180/360 d: 7 / 7.25 / 7.5 / 8 %
PLATA_FALLBACK = {
    "flexible": 9.0,        # Ahorro Flexible con Plata+ (a la vista, sin tope)
    "flexible_base": 7.0,   # Ahorro Flexible sin membresía
    "ultra_promo": 15.0,    # Ahorro Flexible Ultra: 15% primeros $25,000 x 60 días
    "1_mes": 9.0,           # Ahorro Fijo 30 días  (Plata+)
    "3_meses": 9.25,        # Ahorro Fijo 90 días  (Plata+)
    "6_meses": 9.5,         # Ahorro Fijo 180 días (Plata+)
    "1_ano": 11.0,          # Ahorro Fijo 360 días (Plata+)
}
 
# =========================
# FUNCIÓN BANCO PLATA (requests + Playwright fallback)
# La tabla usa el nivel Plata+ (la tasa más alta), igual que Klar.
# a_la_vista = 15% (Ultra, promo) como gancho; flexible sostenible = 9%.
# =========================
def obtener_tasas_plata(browser=None):
    url = "https://bancoplata.mx/es/cuenta"
 
    def _parsear(texto):
        """Extrae de la página oficial las tasas que sí viven en el HTML/letra chica.
        Devuelve dict parcial (solo lo que encuentre)."""
        # Quitar tags para texto plano robusto ante whitespace/markup variable
        plano = re.sub(r'<[^>]+>', ' ', texto)
        plano = re.sub(r'&[^;]+;', ' ', plano)
        plano = re.sub(r'\s+', ' ', plano)
        out = {}
 
        # Ultra (promo 15% primeros $25,000) — titular y letra chica
        if re.search(r'15\s*%\s*(?:en\s*tus\s*primeros|de\s*rendimiento)', plano, re.IGNORECASE) \
           or re.search(r'Tasa\s*Anual\s*Fija:\s*15\s*%', plano, re.IGNORECASE):
            out["ultra_promo"] = 15.0
 
        # Ahorro Flexible con Plata+ (sin tope): "9% sin monto máximo con Plata+"
        m = re.search(r'(\d+(?:\.\d+)?)\s*%\s*sin\s*monto\s*m[aá]ximo\s*con\s*Plata', plano, re.IGNORECASE)
        if m and 5 <= float(m.group(1)) <= 15:
            out["flexible"] = float(m.group(1))
 
        # Ahorro Flexible sin membresía: "7% sin monto máximo sin Plata+"
        m = re.search(r'(\d+(?:\.\d+)?)\s*%\s*sin\s*monto\s*m[aá]ximo\s*sin\s*Plata', plano, re.IGNORECASE)
        if m and 5 <= float(m.group(1)) <= 15:
            out["flexible_base"] = float(m.group(1))
 
        # Ahorro Fijo Plata+: rango "Con Plata+: 9%–11% · 30–360 días"
        m = re.search(r'Con\s*Plata\+?:?\s*(\d+(?:\.\d+)?)\s*%\s*[–-]\s*(\d+(?:\.\d+)?)\s*%', plano, re.IGNORECASE)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if 5 <= lo <= 15 and 5 <= hi <= 15:
                out["fijo_min"], out["fijo_max_plus"] = lo, hi
        return out
 
    detectadas = {}
    # ===== Intento 1: requests =====
    try:
        response = requests.get(url, headers=UA, timeout=15)
        print(f"Plata requests status: {response.status_code}")
        if response.status_code == 200:
            detectadas = _parsear(response.text)
            print("Plata (requests) detectadas:", detectadas)
    except Exception as e:
        print("Plata requests falló:", e)
 
    # ===== Intento 2: Playwright (si requests no trajo la flexible) =====
    if "flexible" not in detectadas and browser:
        try:
            page = browser.new_page()
            page.goto(url, timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            for _ in range(4):
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(500)
            contenido = page.locator("body").inner_text()
            page.close()
            pw = _parsear(contenido)
            print("Plata (Playwright) detectadas:", pw)
            detectadas.update(pw)
        except Exception as e:
            print("Error Plata Playwright:", e)
 
    # ===== Construir resultado: overlay del scrape en vivo sobre el respaldo =====
    flexible = detectadas.get("flexible", PLATA_FALLBACK["flexible"])
    flexible_base = detectadas.get("flexible_base", PLATA_FALLBACK["flexible_base"])
    ultra = detectadas.get("ultra_promo", PLATA_FALLBACK["ultra_promo"])
 
    # Plazos de Ahorro Fijo (Plata+): del respaldo salvo que el rango en vivo
    # confirme un cambio en los extremos (30d = mínimo, 360d = máximo).
    fijo_1_mes = PLATA_FALLBACK["1_mes"]
    fijo_1_ano = PLATA_FALLBACK["1_ano"]
    if "fijo_min" in detectadas:
        fijo_1_mes = detectadas["fijo_min"]
    if "fijo_max_plus" in detectadas:
        fijo_1_ano = detectadas["fijo_max_plus"]
 
    if not detectadas:
        print(f"WARN: Plata sin datos en vivo; usando PLATA_FALLBACK completo")
 
    resultado = {
        "a_la_vista": ultra,            # 15% Ultra (máx.), como gancho — igual que Klar
        "tasa_max": ultra,
        "flexible": flexible,           # 9% Plata+ sin tope (sostenible)
        "flexible_base": flexible_base, # 7% sin membresía
        "ultra_promo": ultra,           # 15% promo primeros $25,000 / 60 días
        "1_mes": fijo_1_mes,            # Ahorro Fijo 30 días  (Plata+)
        "3_meses": PLATA_FALLBACK["3_meses"],   # 90 días
        "6_meses": PLATA_FALLBACK["6_meses"],   # 180 días
        "1_ano": fijo_1_ano,            # Ahorro Fijo 360 días (Plata+)
    }
    print("Plata resultado:", resultado)
    return resultado
 
# =========================
# FUNCIÓN STORI (PDF oficial de costos y comisiones)
# =========================
# Stori publica en un PDF oficial la TASA DE INTERÉS ANUAL FIJA (la tasa REAL,
# no la GAT nominal). Esta es la fuente correcta según la regla editorial:
# mostramos la "tasa de rendimiento anual fija", NUNCA la GAT nominal.
# El PDF trae una tabla por plazo para "Stori Inversión Más":
#     Plazo | Tasa fija | GAT Nominal | GAT Real
#       30  |  6.83%    |   7.05%     |  2.75%
#       60  | 14.14%    |  15.00%     | 10.39%   <- promo Stori Pro (restricciones)
#       90  | 10.57%    |  11.00%     |  6.55%
#      180  |  9.76%    |  10.00%     |  5.59%
#      360  |  8.25%    |   8.25%     |  3.91%
# Y para "Stori Apartados" (a la vista): tasa fija 7.00%.
#
# Ventaja: el PDF es estático y estable (no SPA), así que `requests` basta.
# El parser toma SIEMPRE la primera columna numérica de cada fila (tasa fija),
# ignorando las columnas de GAT. Si el PDF cambia de URL/versión, actualizar
# STORI_PDF_URL y, como respaldo, STORI_FALLBACK.
STORI_PDF_URL = ("https://www.storicard.com/files/stori-cuentamas/"
                 "costos-y-comisiones-depositos.pdf?v=20260819")
 
# Respaldo verificado a mano (PDF oficial, tasa fija anual — 12-ago-2026,
# vigencia GAT 18-ago-2026 al 7-sep-2026). ACTUALIZA cuando cambie el PDF:
STORI_FALLBACK = {
    "a_la_vista": 7.00,   # Stori Apartados (rendimiento diario), tasa fija
    "1_mes": 6.83,        # 30 días
    "2_meses": 14.14,     # 60 días — PROMO exclusiva Stori Pro (restricciones)
    "3_meses": 10.57,     # 90 días
    "6_meses": 9.76,      # 180 días
    "1_ano": 8.25,        # 360 días
}
 
 
def obtener_tasas_stori(browser=None):
    """Extrae la TASA FIJA ANUAL (no GAT) de Stori desde su PDF oficial.
 
    El PDF de "Costos y Comisiones" trae la tabla de Stori Inversión Más con
    columnas [Plazo, Tasa fija, GAT Nominal, GAT Real]. Tomamos la Tasa fija
    (primera columna numérica de cada fila). Si el PDF no se puede leer, se
    usa STORI_FALLBACK.
    """
    import io
    try:
        # pdfplumber si está disponible; si no, pypdf; si no, respaldo.
        headers = {"User-Agent": UA["User-Agent"], "Accept": "application/pdf,*/*"}
        resp = requests.get(STORI_PDF_URL, headers=headers, timeout=20)
        resp.raise_for_status()
        pdf_bytes = resp.content
 
        texto = ""
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                for pagina in pdf.pages:
                    texto += (pagina.extract_text() or "") + "\n"
        except Exception:
            try:
                from pypdf import PdfReader
                lector = PdfReader(io.BytesIO(pdf_bytes))
                for pagina in lector.pages:
                    texto += (pagina.extract_text() or "") + "\n"
            except Exception as e:
                print("Stori: no se pudo extraer texto del PDF:", e)
                texto = ""
 
        if texto:
            tasas = _parsear_texto_stori(texto)
            # Validar que al menos tengamos la tasa a 1 año y una intermedia
            if tasas.get("1_ano") and tasas.get("3_meses"):
                print("Stori detectadas (PDF):", tasas)
                return tasas
            print("Stori: PDF leído pero parse incompleto; usando respaldo. Parcial:", tasas)
    except Exception as e:
        print("Error Stori PDF:", e)
 
    print(f"WARN: Stori — scrape del PDF falló; usando STORI_FALLBACK")
    return dict(STORI_FALLBACK)
 
 
def _parsear_texto_stori(texto):
    """Parsea la tabla de Stori Inversión Más: por cada plazo toma la TASA FIJA.
 
    Estrategia robusta a dos formatos:
      1) Filas de tabla:  '30 6.83% 7.05% 2.75%'  -> plazo=30, tasa_fija=6.83
      2) Bloques por plazo con 'Tasa de rendimiento anual fija X%'.
    """
    resultado = {
        "a_la_vista": None, "1_mes": None, "2_meses": None,
        "3_meses": None, "6_meses": None, "1_ano": None,
    }
    plazo_a_clave = {30: "1_mes", 60: "2_meses", 90: "3_meses",
                     180: "6_meses", 360: "1_ano"}
 
    # --- Formato 1: filas "PLAZO TASA% GATNOM% GATREAL%" (3 porcentajes seguidos) ---
    # Tomamos el PRIMER porcentaje de la fila (tasa fija anual).
    for m in re.finditer(
        r'(?m)^\s*(\d{2,3})\s+(\d+\.\d+)\s*%\s+(\d+\.\d+)\s*%\s+(\d+\.\d+)\s*%',
        texto
    ):
        plazo = int(m.group(1))
        tasa_fija = float(m.group(2))
        clave = plazo_a_clave.get(plazo)
        if clave and 3 <= tasa_fija <= 16:
            resultado[clave] = tasa_fija
 
    # --- Formato 2 (respaldo): "Plazo Stori Inversión + Ndías ... Tasa de rendimiento anual fija X%" ---
    for m in re.finditer(
        r'Inversi[oó]n\s*\+?\s*(\d{2,3})\s*d[ií]as.*?tasa\s+de\s+rendimiento\s+anual\s+fija\s+(\d+\.\d+)\s*%',
        texto, re.IGNORECASE | re.DOTALL
    ):
        plazo = int(m.group(1))
        tasa_fija = float(m.group(2))
        clave = plazo_a_clave.get(plazo)
        if clave and 3 <= tasa_fija <= 16 and resultado.get(clave) is None:
            resultado[clave] = tasa_fija
 
    # --- A la vista (Stori Apartados): "rendimiento diario ... Tasa de rendimiento anual fija 7.00%" ---
    m = re.search(
        r'(?:Apartados|rendimiento\s+diario).*?tasa\s+de\s+rendimiento\s+anual\s+fija\s+(\d+\.\d+)\s*%',
        texto, re.IGNORECASE | re.DOTALL
    )
    if m:
        val = float(m.group(1))
        if 3 <= val <= 12:
            resultado["a_la_vista"] = val
 
    return resultado
 
 
# =========================
# FUNCIÓN KUBO FINANCIERO (respaldo verificado; su tabla oficial es SPA/JS)
# =========================
# La página oficial de tasas de kubo (ley-transparencia/kubo-plazofijo-tasas)
# es una SPA que requiere JavaScript: un GET simple devuelve "activa JavaScript"
# sin datos. Por eso, igual que Openbank/Plata, se usa un respaldo verificado a
# mano y se intenta el scrape en vivo con Playwright (por si en el futuro la
# tabla queda en el HTML renderizado).
#
# Tasas verificadas (Tasas.mx corte 16-sep-2026, coincide con tabla oficial
# kubo.plazofijo vía iKiwi):
#   - 1 mes   (28 d):  7.60%
#   - 3 meses (91 d): 11.00%
#   - 6 meses (182 d): 9.10%
#   - 1 año  (360 d): 12.00%   <- mejor tasa, muy por encima de CETES
# OJO: la tasa de kubo sube con el monto invertido; estos valores son la mejor
# tasa disponible que reporta Tasas.mx (mismo criterio que las demás filas).
# kubo.ahorro (a la vista) rinde hasta 9%, pero su plazo fijo es lo destacable.
# ACTUALIZA a mano cuando kubo cambie tasas.
KUBO_TASAS_URL = "https://www.kubofinanciero.com/ley-transparencia/kubo-plazofijo-tasas"
KUBO_FALLBACK = {
    "a_la_vista": 9.00,   # kubo.ahorro, hasta 9% (disponibilidad inmediata)
    "1_mes": 7.60,        # 28 días
    "3_meses": 11.00,     # 91 días
    "6_meses": 9.10,      # 182 días
    "1_ano": 12.00,       # 360 días — mejor tasa
}
 
 
def obtener_tasas_kubo(browser=None):
    """Obtiene tasas de kubo.plazofijo. Intenta Playwright (SPA) y cae al respaldo.
 
    La tabla oficial vive en una SPA con JS; el scrape en vivo suele fallar desde
    GitHub Actions, así que NUNCA regresa None: si no obtiene datos usa
    KUBO_FALLBACK (patrón Openbank/Plata).
    """
    detectadas = {}
    if browser:
        context = None
        try:
            context = browser.new_context(
                user_agent=UA["User-Agent"],
                locale="es-MX",
                viewport={"width": 1366, "height": 900},
                extra_http_headers={"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"},
            )
            page = context.new_page()
            page.goto(KUBO_TASAS_URL, timeout=45000, wait_until="domcontentloaded")
            # La tabla se monta por JS; esperar a que aparezca algún '%'
            try:
                page.wait_for_function(
                    "() => /\\d+(\\.\\d+)?\\s*%/.test(document.body.innerText)",
                    timeout=15000
                )
            except Exception:
                print("Kubo: timeout esperando la tabla JS; leyendo lo que haya...")
            page.wait_for_timeout(1500)
            for _ in range(3):
                page.mouse.wheel(0, 1200)
                page.wait_for_timeout(400)
            contenido = page.locator("body").inner_text()
            print("Kubo Playwright texto:", len(contenido), "chars")
            detectadas = _parsear_texto_kubo(contenido)
            print("Kubo detectadas (Playwright):", detectadas)
        except Exception as e:
            print("Error Kubo Playwright:", e)
        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass
 
    # Overlay del scrape en vivo sobre el respaldo (solo pisa lo que sí detectó)
    resultado = dict(KUBO_FALLBACK)
    for k, v in detectadas.items():
        if v is not None:
            resultado[k] = v
    if not detectadas:
        print("WARN: Kubo sin datos en vivo; usando KUBO_FALLBACK completo")
    print("Kubo resultado:", resultado)
    return resultado
 
 
def _parsear_texto_kubo(texto):
    """Extrae de la tabla de kubo.plazofijo la tasa por plazo (28/91/182/365 d).
 
    kubo lista filas 'PLAZO d  TASA%'. Mapea a las claves de la tabla.
    Solo devuelve lo que encuentra (dict parcial); el resto lo pone el respaldo.
    """
    out = {}
    # Pares "N días ... X%" (admite '91 días 11.00%' o '91 d 11%')
    for m in re.finditer(r'(\d{2,3})\s*d[ií]?a?s?\s*[^%\d]{0,20}?(\d+(?:\.\d+)?)\s*%', texto, re.IGNORECASE):
        dias = int(m.group(1))
        tasa = float(m.group(2))
        if not (3 <= tasa <= 16):
            continue
        if dias in (28, 30):
            out.setdefault("1_mes", tasa)
        elif dias in (90, 91):
            out.setdefault("3_meses", tasa)
        elif dias in (180, 182):
            out.setdefault("6_meses", tasa)
        elif dias in (360, 364, 365):
            out.setdefault("1_ano", tasa)
    return out
 
 
# =========================
# FUNCIÓN LEVA INVIERTE (home muestra "hasta 14%"; tasas por plazo en la app)
# =========================
# La home de levainvierte.com muestra el titular "hasta 14.00%" en el HTML
# estático, pero las tasas por plazo viven en su calculadora/app (signup.*),
# renderizadas por JS. Se scrapea el titular con requests y, para los plazos,
# se usa un respaldo verificado (patrón Openbank/Plata/Kubo).
#
# Producto: Leva Invierte (SOFIPO Sociedad de Alternativas Económicas, SAE).
# Plazo fijo (sin liquidez a la vista). Tiene DOS niveles:
#   - Leva Invierte      (base): invierte desde $20,000
#   - Leva Invierte +   (Plata): invierte desde $100,000  <- USAMOS ESTE (tasas más altas)
# Igual que Klar/Plata usan su nivel Plus, la tabla muestra el nivel "+".
# Tasas verificadas del tabulador oficial de Leva (nivel "+", sep 2026):
#   -  3 meses:  9.50%
#   -  6 meses: 10.75%
#   - 12 meses: 13.00%
#   - 18 meses: 13.50%
#   - 24 meses: 14.00%  <- tasa máxima (la que anuncia "hasta 14%")
# (Nivel base, referencia: 3m 9.00 / 6m 10.25 / 12m 11.75 / 18m 12.25 / 24m 12.50)
# ACTUALIZA a mano cuando Leva cambie tasas.
LEVA_URL = "https://levainvierte.com/"
LEVA_FALLBACK = {
    # Leva es PLAZO FIJO: no lleva 'a_la_vista' ni 'tasa_max' (eso lo usarían
    # la tabla y el comparador como tasa a la vista, lo cual es engañoso).
    "titular_max": 14.00, # solo informativo (24 meses Leva +); no es "a la vista"
    "3_meses": 9.50,      # 90 días  (Leva +)
    "6_meses": 10.75,     # 180 días (Leva +)
    "1_ano": 13.00,       # 360 días (Leva +)
    "18_meses": 13.50,    # 540 días (Leva +)
    "2_anos": 14.00,      # 720 días (Leva +)
}
 
 
def obtener_tasas_leva(browser=None):
    """Obtiene tasas de Leva Invierte. Titular por requests; plazos por respaldo.
 
    NUNCA regresa None: si el titular no se puede leer, usa LEVA_FALLBACK.
    Nota: Leva es plazo fijo, NO tiene tasa 'a la vista'.
    """
    tasa_titular = None
    # ===== Intento: leer el titular "hasta X%" del HTML estático =====
    try:
        resp = requests.get(LEVA_URL, headers=UA, timeout=15)
        resp.raise_for_status()
        # Buscar "hasta 14.00%" / "hasta 14%" (titular del hero)
        m = re.search(r'hasta\s+(\d+(?:\.\d+)?)\s*%', resp.text, re.IGNORECASE)
        if m:
            val = float(m.group(1))
            if 8 <= val <= 16:
                tasa_titular = val
                print(f"Leva titular detectado: {tasa_titular}%")
    except Exception as e:
        print("Error Leva requests:", e)
 
    # ===== Intento Playwright: leer la calculadora/productos (signup) =====
    detectadas = {}
    if browser:
        try:
            page = browser.new_page()
            page.goto("https://signup.levainvierte.com/productos",
                      timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(3500)
            for _ in range(3):
                page.mouse.wheel(0, 1200)
                page.wait_for_timeout(500)
            contenido = page.locator("body").inner_text()
            page.close()
            detectadas = _parsear_texto_leva(contenido)
            print("Leva detectadas (Playwright):", detectadas)
        except Exception as e:
            print("Error Leva Playwright:", e)
 
    # Construir resultado: respaldo + overlay de lo detectado en vivo
    resultado = dict(LEVA_FALLBACK)
    for k, v in detectadas.items():
        if v is not None:
            resultado[k] = v
    # IMPORTANTE: Leva es plazo fijo y NO tiene tasa "a la vista". No emitimos
    # la clave 'tasa_max' porque el comparador y la tabla la usarían como tasa
    # "a la vista" (engañoso: esa tasa es a 24 meses). Guardamos el titular solo
    # como dato informativo en 'titular_max', que ninguna herramienta usa para
    # el plazo "a la vista".
    if tasa_titular:
        resultado["titular_max"] = tasa_titular
    if not detectadas and not tasa_titular:
        print("WARN: Leva sin datos en vivo; usando LEVA_FALLBACK completo")
    print("Leva resultado:", resultado)
    return resultado
 
 
def _parsear_texto_leva(texto):
    """Extrae pares plazo-tasa de la calculadora de Leva (si el JS los expone).
 
    La calculadora muestra DOS columnas por plazo: Leva Invierte (base) y
    Leva Invierte + (Plata, desde $100,000). Queremos SIEMPRE la del nivel "+",
    que es la más alta de cada plazo — así que por cada plazo nos quedamos con
    el MÁXIMO valor encontrado (igual criterio que Klar/Plata con su nivel Plus).
    """
    meses_a_clave = {3: "3_meses", 6: "6_meses", 12: "1_ano",
                     18: "18_meses", 24: "2_anos"}
    out = {}
    # Por cada fila "N meses ... tasaBase% ... tasa+%" capturamos TODAS las
    # tasas que aparecen tras el plazo (hasta el siguiente "meses") y nos
    # quedamos con la MÁS ALTA = nivel "+" (desde $100,000).
    tokens = re.split(r'(\d{1,2})\s*meses?', texto, flags=re.IGNORECASE)
    # tokens = [prefacio, plazo1, resto1, plazo2, resto2, ...]
    for i in range(1, len(tokens) - 1, 2):
        try:
            meses = int(tokens[i])
        except ValueError:
            continue
        clave = meses_a_clave.get(meses)
        if not clave:
            continue
        resto = tokens[i + 1]
        tasas = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)\s*%', resto)
                 if 8 <= float(x) <= 16]
        if tasas:
            out[clave] = max(tasas)  # nivel "+"
    return out
 
# =========================
# MAIN
# =========================
def main():
    os.makedirs("data", exist_ok=True)
 
    # Scrapers que funcionan con requests (sin Playwright)
    mp_tasa = obtener_tasa_mercadopago()
    klar_tasas = obtener_tasa_klar()
 
    # Scrapers que necesitan Playwright (React SPAs o sitios que bloquean requests)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"]
        )
 
        nu_tasas = obtener_tasas_nu(browser)
        finsus_tasas = obtener_tasas_finsus(browser)
        supertasas = obtener_tasas_supertasas(browser)
        openbank_tasa = obtener_tasa_openbank(browser)
        revolut_tasa = obtener_tasa_revolut(browser)
        plata_tasas = obtener_tasas_plata(browser)
        stori_tasas = obtener_tasas_stori(browser)
        kubo_tasas = obtener_tasas_kubo(browser)
        leva_tasas = obtener_tasas_leva(browser)
 
        browser.close()
 
    data = {
        "last_update": datetime.now(timezone.utc).isoformat(),
        "CETES": {
            "1_mes": obtener_tasa(SERIES_CETES["1_mes"]),
            "3_meses": obtener_tasa(SERIES_CETES["3_meses"]),
            "6_meses": obtener_tasa(SERIES_CETES["6_meses"]),
            "1_ano": obtener_tasa(SERIES_CETES["1_ano"])
        },
        "BONDDIA": {
            "a_la_vista": obtener_tasa_bonddia()
        },
        "NU": nu_tasas,
        "DIDICUENTA": {
            "a_la_vista": obtener_tasa_didi()
        },
        "OPENBANK": {
            "a_la_vista": openbank_tasa
        },
        "MERCADOPAGO": {
            "a_la_vista": mp_tasa
        },
        "REVOLUT": {
            "a_la_vista": revolut_tasa
        },
        "MIFEL": {
            "a_la_vista": obtener_tasa_mifel()
        },
        "SUPERTASAS": supertasas,
        "FINSUS": finsus_tasas,
        "KLAR": klar_tasas,
        "PLATA": plata_tasas,
        "STORI": stori_tasas,
        "KUBO": kubo_tasas,
        "LEVA": leva_tasas
    }
 
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
 
    print("✅ Todas las tasas actualizadas correctamente")
    print(json.dumps(data, indent=2, ensure_ascii=False))
 
if __name__ == "__main__":
    main()
