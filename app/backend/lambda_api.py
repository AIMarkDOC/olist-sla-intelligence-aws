import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

REGION = os.environ.get("AWS_REGION", "us-east-2")
BUCKET = os.environ.get("BUCKET", "olist-sla-datalake-464642803087")
DATABASE = os.environ.get("DATABASE", "olist_sla_db")
BEDROCK_MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.amazon.nova-micro-v1:0")
RESULTS_PREFIX = os.environ.get("S3_PREFIX_ATHENA_RESULTS", "athena-results").strip("/")
ATHENA_OUTPUT = f"s3://{BUCKET}/{RESULTS_PREFIX}/lambda/"
MAX_PROMPT_CHARS = int(os.environ.get("MAX_PROMPT_CHARS", "4000"))

s3 = boto3.client("s3", region_name=REGION)
athena = boto3.client("athena", region_name=REGION)
bedrock = boto3.client(
    "bedrock-runtime",
    region_name=REGION,
    config=Config(connect_timeout=5, read_timeout=25, retries={"max_attempts": 1}),
)

_NOFILTER_CACHE = None


def json_response(status_code: int, payload: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(payload, ensure_ascii=False),
    }


def read_s3_json(key: str):
    try:
        obj = s3.get_object(Bucket=BUCKET, Key=key)
        return json.loads(obj["Body"].read().decode("utf-8"))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise


def write_s3_json(key: str, data: dict):
    s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )


def get_nofilter_payload() -> dict:
    global _NOFILTER_CACHE
    if _NOFILTER_CACHE is None:
        data = read_s3_json(f"{RESULTS_PREFIX}/dashboard__nofilter.json")
        if data is None:
            raise RuntimeError("No se encontró dashboard__nofilter.json en S3. Ejecuta primero etl/build_curated.py.")
        _NOFILTER_CACHE = data
    return _NOFILTER_CACHE


def parse_and_validate_filters(raw_params: dict):
    nofilter = get_nofilter_payload()
    universos = nofilter.get("universos", {})
    valid_cust = set(universos.get("customer_states", []))
    valid_sell = set(universos.get("seller_states", []))
    valid_cats = set(universos.get("product_categories", []))

    allowed_keys = {"customer_state", "product_category", "seller_state"}
    filters = {"customer_state": None, "product_category": None, "seller_state": None}

    if not raw_params:
        return filters, None

    for k, v in raw_params.items():
        if k not in allowed_keys:
            continue
        if v is None or not isinstance(v, str) or v.strip() == "":
            return None, f"Parámetro '{k}' vacío o malformado."
        val = v.strip()
        if k == "customer_state":
            val = val.upper()
            if val not in valid_cust:
                return None, f"Valor inválido para 'customer_state': '{val}' no existe en las tablas curated."
        elif k == "seller_state":
            val = val.upper()
            if val not in valid_sell:
                return None, f"Valor inválido para 'seller_state': '{val}' no existe en las tablas curated."
        elif k == "product_category":
            val = val.lower()
            if val not in valid_cats:
                return None, f"Valor inválido para 'product_category': '{val}' no existe en las tablas curated."
        filters[k] = val

    return filters, None


def build_cache_key(filters: dict) -> str:
    parts = []
    for k in ("customer_state", "product_category", "seller_state"):
        if filters.get(k):
            safe_val = re.sub(r"[^a-z0-9_\-]", "_", filters[k].lower())
            parts.append(f"{k}={safe_val}")
    return "__".join(parts) if parts else "nofilter"


def sql_escape(value: str) -> str:
    return value.replace("'", "''")


def run_athena_query(sql: str, deadline: float):
    resp = athena.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": DATABASE},
        ResultConfiguration={"OutputLocation": ATHENA_OUTPUT},
    )
    qid = resp["QueryExecutionId"]

    while True:
        if time.monotonic() > deadline:
            try:
                athena.stop_query_execution(QueryExecutionId=qid)
            except Exception:
                pass
            raise TimeoutError("La consulta en Athena excedió el tiempo máximo permitido.")
        status = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = status["Status"]["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            reason = status["Status"].get("StateChangeReason", "Error desconocido")
            raise RuntimeError(f"Consulta Athena fallida: {reason}")
        time.sleep(0.45)

    rows = []
    headers = None
    paginator = athena.get_paginator("get_query_results")
    for page in paginator.paginate(QueryExecutionId=qid):
        for idx, r in enumerate(page["ResultSet"]["Rows"]):
            vals = [col.get("VarCharValue") for col in r["Data"]]
            if headers is None and idx == 0:
                headers = vals
            else:
                rows.append(dict(zip(headers, vals)))
    return rows


def build_filtered_queries(filters: dict) -> dict:
    where_clauses = [
        "o.pedido_entregado = true",
        "o.order_delivered_customer_date IS NOT NULL",
        "o.order_estimated_delivery_date IS NOT NULL",
    ]
    if filters["customer_state"]:
        where_clauses.append(f"c.customer_state = '{sql_escape(filters['customer_state'])}'")
    if filters["seller_state"]:
        where_clauses.append(f"s.seller_state = '{sql_escape(filters['seller_state'])}'")
    if filters["product_category"]:
        where_clauses.append(
            "COALESCE(NULLIF(TRIM(t.product_category_name_english), ''), "
            "NULLIF(TRIM(p.product_category_name), ''), 'sin_categoria') = "
            f"'{sql_escape(filters['product_category'])}'"
        )
    where_sql = "\n      AND ".join(where_clauses)

    base_join = f"""
    FROM {DATABASE}.curated_orders o
    JOIN {DATABASE}.curated_customers c ON o.customer_id = c.customer_id
    JOIN {DATABASE}.curated_order_items oi ON o.order_id = oi.order_id
    JOIN {DATABASE}.curated_sellers s ON oi.seller_id = s.seller_id
    JOIN {DATABASE}.curated_products p ON oi.product_id = p.product_id
    LEFT JOIN {DATABASE}.curated_product_category_name_translation t
        ON p.product_category_name = t.product_category_name
    WHERE {where_sql}
    """

    q_general = f"""
    WITH filtered AS (
        SELECT DISTINCT
            o.order_id,
            o.lead_time_real_dias,
            o.lead_time_estimado_dias,
            o.dias_retraso
        {base_join}
    )
    SELECT
        COUNT(*) AS pedidos_entregados,
        ROUND(AVG(lead_time_real_dias), 2) AS lead_time_real_prom,
        ROUND(AVG(lead_time_estimado_dias), 2) AS lead_time_estimado_prom,
        ROUND(AVG(dias_retraso), 2) AS dias_retraso_prom,
        COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso
    FROM filtered
    """

    q_rutas = f"""
    WITH base AS (
        SELECT DISTINCT
            o.order_id,
            s.seller_state,
            c.customer_state,
            CONCAT(s.seller_state, ' -> ', c.customer_state) AS ruta,
            o.dias_retraso
        {base_join}
    ),
    agg AS (
        SELECT
            ruta,
            seller_state,
            customer_state,
            COUNT(*) AS pedidos_entregados,
            COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso,
            ROUND(AVG(dias_retraso), 2) AS dias_retraso_prom
        FROM base
        GROUP BY ruta, seller_state, customer_state
    ),
    promedio AS (
        SELECT AVG(tasa_retraso) AS tasa_prom FROM agg
    )
    SELECT
        a.ruta,
        a.seller_state,
        a.customer_state,
        a.pedidos_entregados,
        a.tasa_retraso,
        a.dias_retraso_prom,
        (a.tasa_retraso > p.tasa_prom) AS critica
    FROM agg a
    CROSS JOIN promedio p
    ORDER BY a.tasa_retraso DESC, a.pedidos_entregados DESC, a.ruta ASC
    LIMIT 10
    """

    q_categorias = f"""
    WITH base AS (
        SELECT DISTINCT
            o.order_id,
            COALESCE(
                NULLIF(TRIM(t.product_category_name_english), ''),
                NULLIF(TRIM(p.product_category_name), ''),
                'sin_categoria'
            ) AS categoria,
            o.dias_retraso
        {base_join}
    )
    SELECT
        categoria,
        COUNT(*) AS pedidos_entregados,
        COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso,
        ROUND(AVG(dias_retraso), 2) AS dias_retraso_prom
    FROM base
    GROUP BY categoria
    ORDER BY tasa_retraso DESC, pedidos_entregados DESC, categoria ASC
    LIMIT 10
    """

    q_vendedores = f"""
    WITH base AS (
        SELECT DISTINCT
            o.order_id,
            oi.seller_id,
            o.dias_retraso
        {base_join}
    )
    SELECT
        seller_id,
        COUNT(*) AS pedidos_entregados,
        COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso
    FROM base
    GROUP BY seller_id
    ORDER BY tasa_retraso DESC, pedidos_entregados DESC, seller_id ASC
    LIMIT 10
    """

    q_reviews = f"""
    WITH latest_reviews AS (
        SELECT
            order_id,
            review_score,
            ROW_NUMBER() OVER (
                PARTITION BY order_id
                ORDER BY review_answer_timestamp DESC, review_creation_date DESC, review_id DESC
            ) AS rn
        FROM {DATABASE}.curated_order_reviews
        WHERE review_score IS NOT NULL
    ),
    filtered AS (
        SELECT DISTINCT
            o.order_id,
            o.dias_retraso
        {base_join}
    ),
    base AS (
        SELECT
            f.order_id,
            lr.review_score,
            CASE
                WHEN f.dias_retraso <= 0 THEN 'a_tiempo'
                WHEN f.dias_retraso > 0 AND f.dias_retraso <= 3 THEN 'retraso_1_3'
                WHEN f.dias_retraso > 3 AND f.dias_retraso <= 7 THEN 'retraso_4_7'
                ELSE 'retraso_8_mas'
            END AS grupo_retraso
        FROM filtered f
        JOIN latest_reviews lr ON f.order_id = lr.order_id AND lr.rn = 1
    )
    SELECT
        grupo_retraso,
        COUNT(*) AS pedidos,
        ROUND(AVG(CAST(review_score AS DOUBLE)), 2) AS review_score_prom
    FROM base
    GROUP BY grupo_retraso
    """

    return {
        "kpi_general": q_general,
        "kpi_rutas": q_rutas,
        "kpi_categorias": q_categorias,
        "kpi_vendedores": q_vendedores,
        "kpi_reviews": q_reviews,
    }


def to_float(v):
    return None if v is None or v == "" else round(float(v), 2)


def to_int(v):
    return 0 if v is None or v == "" else int(float(v))


def get_dashboard_payload(filters: dict) -> dict:
    cache_key = build_cache_key(filters)
    if cache_key == "nofilter":
        return get_nofilter_payload()

    s3_key = f"{RESULTS_PREFIX}/dashboard_{cache_key}.json"
    cached = read_s3_json(s3_key)
    if cached is not None:
        return cached

    queries = build_filtered_queries(filters)
    deadline = time.monotonic() + 26.0
    results = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {name: pool.submit(run_athena_query, sql, deadline) for name, sql in queries.items()}
        for name, fut in futures.items():
            results[name] = fut.result()

    gen_row = results["kpi_general"][0] if results["kpi_general"] else {}
    pedidos_ent = to_int(gen_row.get("pedidos_entregados"))

    if pedidos_ent == 0:
        kpi_general = {
            "pedidos_entregados": 0,
            "lead_time_real_prom": None,
            "lead_time_estimado_prom": None,
            "dias_retraso_prom": None,
            "tasa_retraso": None,
        }
        rutas, categorias, vendedores = [], [], []
        reviews = {
            "a_tiempo": {"review_score_prom": None, "pedidos": 0},
            "retraso_1_3": {"review_score_prom": None, "pedidos": 0},
            "retraso_4_7": {"review_score_prom": None, "pedidos": 0},
            "retraso_8_mas": {"review_score_prom": None, "pedidos": 0},
        }
    else:
        kpi_general = {
            "pedidos_entregados": pedidos_ent,
            "lead_time_real_prom": to_float(gen_row.get("lead_time_real_prom")),
            "lead_time_estimado_prom": to_float(gen_row.get("lead_time_estimado_prom")),
            "dias_retraso_prom": to_float(gen_row.get("dias_retraso_prom")),
            "tasa_retraso": to_float(gen_row.get("tasa_retraso")),
        }
        rutas = [
            {
                "ruta": r["ruta"],
                "seller_state": r["seller_state"],
                "customer_state": r["customer_state"],
                "pedidos_entregados": to_int(r["pedidos_entregados"]),
                "tasa_retraso": to_float(r["tasa_retraso"]),
                "dias_retraso_prom": to_float(r["dias_retraso_prom"]),
                "critica": str(r.get("critica", "false")).lower() == "true",
            }
            for r in results["kpi_rutas"]
        ]
        categorias = [
            {
                "categoria": r["categoria"],
                "pedidos_entregados": to_int(r["pedidos_entregados"]),
                "tasa_retraso": to_float(r["tasa_retraso"]),
                "dias_retraso_prom": to_float(r["dias_retraso_prom"]),
            }
            for r in results["kpi_categorias"]
        ]
        vendedores = [
            {
                "seller_id": r["seller_id"],
                "pedidos_entregados": to_int(r["pedidos_entregados"]),
                "tasa_retraso": to_float(r["tasa_retraso"]),
            }
            for r in results["kpi_vendedores"]
        ]
        reviews = {
            "a_tiempo": {"review_score_prom": None, "pedidos": 0},
            "retraso_1_3": {"review_score_prom": None, "pedidos": 0},
            "retraso_4_7": {"review_score_prom": None, "pedidos": 0},
            "retraso_8_mas": {"review_score_prom": None, "pedidos": 0},
        }
        for r in results["kpi_reviews"]:
            grp = r["grupo_retraso"]
            if grp in reviews:
                reviews[grp] = {
                    "review_score_prom": to_float(r["review_score_prom"]),
                    "pedidos": to_int(r["pedidos"]),
                }

    payload = {
        "kpi_general": kpi_general,
        "rutas": rutas,
        "categorias": categorias,
        "vendedores": vendedores,
        "reviews_por_grupo": reviews,
        "universos": get_nofilter_payload().get("universos", {}),
        "meta": {
            "filtros": filters,
            "generado_en": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "cache_key": cache_key,
        },
    }
    write_s3_json(s3_key, payload)
    return payload


def build_copilot_prompt(payload: dict) -> str:
    g = payload["kpi_general"]
    f = payload.get("meta", {}).get("filtros", {})
    active = [f"{k}={v}" for k, v in f.items() if v]
    filtro_txt = ", ".join(active) if active else "Sin filtros (vista global de Olist)"

    top_rutas = payload.get("rutas", [])[:5]
    top_cats = payload.get("categorias", [])[:5]
    top_vends = payload.get("vendedores", [])[:5]
    rev = payload.get("reviews_por_grupo", {})

    base_score = rev.get("a_tiempo", {}).get("review_score_prom")

    def fmt_drop(key, label):
        item = rev.get(key, {})
        sc = item.get("review_score_prom")
        n = item.get("pedidos", 0)
        if sc is None:
            return f"- {label}: sin reseñas"
        drop = round(sc - base_score, 2) if base_score is not None else 0.0
        return f"- {label}: {sc}/5 ({n} pedidos, variación {drop:+.2f} pts vs a tiempo)"

    rutas_lines = "\n".join(
        f"- {r['ruta']}: {r['tasa_retraso']}% de retraso "
        f"({round(r['pedidos_entregados'] * (r['tasa_retraso'] or 0) / 100)} retrasados de {r['pedidos_entregados']} pedidos entregados)"
        for r in top_rutas
    ) or "- Sin rutas registradas"

    cats_lines = "\n".join(
        f"- {c['categoria']}: {c['tasa_retraso']}% de retraso "
        f"({round(c['pedidos_entregados'] * (c['tasa_retraso'] or 0) / 100)} retrasados de {c['pedidos_entregados']} pedidos entregados, "
        f"desviación prom {c['dias_retraso_prom']} días)"
        for c in top_cats
    ) or "- Sin categorías registradas"

    vends_lines = "\n".join(
        f"- {v['seller_id'][:10]}...: {v['tasa_retraso']}% de retraso "
        f"({round(v['pedidos_entregados'] * (v['tasa_retraso'] or 0) / 100)} retrasados de {v['pedidos_entregados']} pedidos entregados)"
        for v in top_vends
    ) or "- Sin vendedores registrados"

    prompt = f"""Eres un consultor senior de operaciones logísticas y SLA en e-commerce.
Reglas obligatorias:
- Todos los datos son del marketplace brasileño Olist. Los códigos de 2 letras son estados de Brasil (UF), NUNCA de Estados Unidos (por ejemplo: PR=Paraná, MS=Mato Grosso do Sul, MG=Minas Gerais, SP=São Paulo, RJ=Río de Janeiro, AL=Alagoas, MA=Maranhão, PA=Pará, CE=Ceará, BA=Bahía, SC=Santa Catarina, RS=Rio Grande do Sul, PE=Pernambuco, DF=Distrito Federal, ES=Espírito Santo). Usa el nombre brasileño correcto o solo la sigla.
- Interpretación de días de retraso promedio: un número negativo (ej. -12.69 días) indica que en promedio las entregas llegaron ANTICIPADAS antes de la fecha estimada; solo los pedidos con retraso > 0 días conforman la tasa de retraso real.

Redacta un diagnóstico ejecutivo ÍNTEGRAMENTE EN ESPAÑOL de máximo 300 palabras con esta estructura exacta:
1. Resumen de hallazgos (1 párrafo breve con las cifras clave, diferenciando entrega anticipada promedio vs. tasa de retraso real).
2. Acciones concretas (lista numerada de 3 a 5 acciones ordenadas de mayor a menor tasa de retraso del elemento que referencian; cada acción debe citar explícitamente al menos una ruta, categoría, vendedor o métrica de los datos).

Contexto analizado: {filtro_txt}
KPI General:
- Pedidos entregados: {g.get('pedidos_entregados')}
- Lead time real promedio: {g.get('lead_time_real_prom')} días
- Lead time estimado promedio: {g.get('lead_time_estimado_prom')} días
- Desviación promedio vs. estimado (negativo = anticipado): {g.get('dias_retraso_prom')} días
- Tasa de retraso real (pedidos > 0 días tarde): {g.get('tasa_retraso')}%

Top 5 Rutas críticas:
{rutas_lines}

Top 5 Categorías con mayor retraso:
{cats_lines}

Top 5 Vendedores con mayor retraso:
{vends_lines}

Impacto en review_score (base a tiempo: {base_score}/5):
{fmt_drop('retraso_1_3', 'Retraso 1 a 3 días')}
{fmt_drop('retraso_4_7', 'Retraso 4 a 7 días')}
{fmt_drop('retraso_8_mas', 'Retraso 8+ días')}
"""
    return prompt[:MAX_PROMPT_CHARS]


def handle_dashboard(event: dict) -> dict:
    raw_params = event.get("queryStringParameters") or {}
    filters, err = parse_and_validate_filters(raw_params)
    if err:
        return json_response(400, {"error": err})
    try:
        payload = get_dashboard_payload(filters)
        return json_response(200, payload)
    except Exception as exc:
        return json_response(502, {"error": f"No se pudieron obtener los datos desde Athena/S3: {exc}"})


def handle_copilot(event: dict) -> dict:
    raw_params = dict(event.get("queryStringParameters") or {})
    body_str = event.get("body")
    if body_str:
        try:
            body_json = json.loads(body_str)
            if isinstance(body_json, dict):
                for k in ("customer_state", "product_category", "seller_state"):
                    if body_json.get(k):
                        raw_params[k] = str(body_json[k])
        except Exception:
            return json_response(400, {"error": "El cuerpo de la solicitud debe ser JSON válido."})

    filters, err = parse_and_validate_filters(raw_params)
    if err:
        return json_response(400, {"error": err})

    try:
        payload = get_dashboard_payload(filters)
    except Exception as exc:
        return json_response(502, {"error": f"No se pudieron cargar los KPIs para el diagnóstico: {exc}"})

    if payload["kpi_general"].get("pedidos_entregados", 0) == 0:
        return json_response(
            200,
            {
                "diagnostico": "No existen pedidos entregados para la combinación de filtros seleccionada. Ajusta o limpia los filtros para generar un diagnóstico operativo."
            },
        )

    prompt = build_copilot_prompt(payload)
    try:
        response = bedrock.converse(
            modelId=BEDROCK_MODEL_ID,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 512, "temperature": 0.2, "topP": 0.9},
        )
        blocks = response.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks).strip()
        if not text:
            return json_response(502, {"error": "Amazon Bedrock devolvió una respuesta vacía."})
        return json_response(200, {"diagnostico": text, "modelo": BEDROCK_MODEL_ID})
    except Exception as exc:
        return json_response(502, {"error": f"Error al invocar Amazon Bedrock ({BEDROCK_MODEL_ID}): {exc}"})


def lambda_handler(event, context):
    path = (
        event.get("rawPath")
        or event.get("requestContext", {}).get("http", {}).get("path")
        or "/"
    ).rstrip("/") or "/"

    if path == "/":
        return json_response(200, {"status": "ok", "endpoints": ["/api/dashboard", "/api/copilot"]})
    if path == "/api/dashboard":
        return handle_dashboard(event)
    if path == "/api/copilot":
        return handle_copilot(event)
    return json_response(404, {"error": f"Ruta no encontrada: {path}"})