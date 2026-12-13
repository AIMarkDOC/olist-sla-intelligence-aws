import argparse
import csv
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import boto3
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

REGION = "us-east-2"
BUCKET = "olist-sla-datalake-464642803087"
DATABASE = "olist_sla_db"
ATHENA_OUTPUT = f"s3://{BUCKET}/athena-results/etl/"
ATHENA_RESULTS_PREFIX = "athena-results"

ROOT_DIR = Path(__file__).resolve().parent.parent
SQL_CREATE_PATH = ROOT_DIR / "sql" / "01_create_tables.sql"
SQL_KPI_PATH = ROOT_DIR / "sql" / "02_kpi_queries.sql"
LOCAL_RAW_DIR = ROOT_DIR / "data" / "raw"

TABLES_CONFIG = [
    {
        "name": "customers",
        "raw_table": "raw_customers",
        "curated_table": "curated_customers",
        "local_csv": "olist_customers_dataset.csv",
        "schema": pa.schema([
            ("customer_id", pa.string()),
            ("customer_unique_id", pa.string()),
            ("customer_zip_code_prefix", pa.string()),
            ("customer_city", pa.string()),
            ("customer_state", pa.string()),
        ]),
        "timestamps": [],
        "ints": [],
        "floats": [],
    },
    {
        "name": "orders",
        "raw_table": "raw_orders",
        "curated_table": "curated_orders",
        "local_csv": "olist_orders_dataset.csv",
        "schema": pa.schema([
            ("order_id", pa.string()),
            ("customer_id", pa.string()),
            ("order_status", pa.string()),
            ("order_purchase_timestamp", pa.timestamp("ms")),
            ("order_approved_at", pa.timestamp("ms")),
            ("order_delivered_carrier_date", pa.timestamp("ms")),
            ("order_delivered_customer_date", pa.timestamp("ms")),
            ("order_estimated_delivery_date", pa.timestamp("ms")),
            ("pedido_entregado", pa.bool_()),
            ("lead_time_real_dias", pa.float64()),
            ("lead_time_estimado_dias", pa.float64()),
            ("dias_retraso", pa.float64()),
        ]),
        "timestamps": [
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        "ints": [],
        "floats": [],
    },
    {
        "name": "order_items",
        "raw_table": "raw_order_items",
        "curated_table": "curated_order_items",
        "local_csv": "olist_order_items_dataset.csv",
        "schema": pa.schema([
            ("order_id", pa.string()),
            ("order_item_id", pa.int64()),
            ("product_id", pa.string()),
            ("seller_id", pa.string()),
            ("shipping_limit_date", pa.timestamp("ms")),
            ("price", pa.float64()),
            ("freight_value", pa.float64()),
        ]),
        "timestamps": ["shipping_limit_date"],
        "ints": ["order_item_id"],
        "floats": ["price", "freight_value"],
    },
    {
        "name": "order_payments",
        "raw_table": "raw_order_payments",
        "curated_table": "curated_order_payments",
        "local_csv": "olist_order_payments_dataset.csv",
        "schema": pa.schema([
            ("order_id", pa.string()),
            ("payment_sequential", pa.int64()),
            ("payment_type", pa.string()),
            ("payment_installments", pa.int64()),
            ("payment_value", pa.float64()),
        ]),
        "timestamps": [],
        "ints": ["payment_sequential", "payment_installments"],
        "floats": ["payment_value"],
    },
    {
        "name": "order_reviews",
        "raw_table": "raw_order_reviews",
        "curated_table": "curated_order_reviews",
        "local_csv": "olist_order_reviews_dataset.csv",
        "schema": pa.schema([
            ("review_id", pa.string()),
            ("order_id", pa.string()),
            ("review_score", pa.int64()),
            ("review_comment_title", pa.string()),
            ("review_comment_message", pa.string()),
            ("review_creation_date", pa.timestamp("ms")),
            ("review_answer_timestamp", pa.timestamp("ms")),
        ]),
        "timestamps": ["review_creation_date", "review_answer_timestamp"],
        "ints": ["review_score"],
        "floats": [],
    },
    {
        "name": "products",
        "raw_table": "raw_products",
        "curated_table": "curated_products",
        "local_csv": "olist_products_dataset.csv",
        "schema": pa.schema([
            ("product_id", pa.string()),
            ("product_category_name", pa.string()),
            ("product_name_lenght", pa.int64()),
            ("product_description_lenght", pa.int64()),
            ("product_photos_qty", pa.int64()),
            ("product_weight_g", pa.float64()),
            ("product_length_cm", pa.float64()),
            ("product_height_cm", pa.float64()),
            ("product_width_cm", pa.float64()),
        ]),
        "timestamps": [],
        "ints": ["product_name_lenght", "product_description_lenght", "product_photos_qty"],
        "floats": ["product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"],
    },
    {
        "name": "sellers",
        "raw_table": "raw_sellers",
        "curated_table": "curated_sellers",
        "local_csv": "olist_sellers_dataset.csv",
        "schema": pa.schema([
            ("seller_id", pa.string()),
            ("seller_zip_code_prefix", pa.string()),
            ("seller_city", pa.string()),
            ("seller_state", pa.string()),
        ]),
        "timestamps": [],
        "ints": [],
        "floats": [],
    },
    {
        "name": "product_category_name_translation",
        "raw_table": "raw_product_category_name_translation",
        "curated_table": "curated_product_category_name_translation",
        "local_csv": "product_category_name_translation.csv",
        "schema": pa.schema([
            ("product_category_name", pa.string()),
            ("product_category_name_english", pa.string()),
        ]),
        "timestamps": [],
        "ints": [],
        "floats": [],
    },
]

athena_metrics = []


def run_athena_query(athena_client, sql: str, label: str, fetch: bool = False):
    try:
        resp = athena_client.start_query_execution(
            QueryString=sql,
            QueryExecutionContext={"Database": DATABASE},
            ResultConfiguration={"OutputLocation": ATHENA_OUTPUT},
        )
        qid = resp["QueryExecutionId"]
        while True:
            status = athena_client.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
            state = status["Status"]["State"]
            if state == "SUCCEEDED":
                scanned = status.get("Statistics", {}).get("DataScannedInBytes", 0)
                athena_metrics.append({"label": label, "query_id": qid, "bytes_scanned": scanned})
                break
            if state in ("FAILED", "CANCELLED"):
                reason = status["Status"].get("StateChangeReason", "Error desconocido")
                raise RuntimeError(f"Athena falló en '{label}': {reason}")
            time.sleep(0.7)

        if not fetch:
            return []

        rows = []
        headers = None
        paginator = athena_client.get_paginator("get_query_results")
        for page in paginator.paginate(QueryExecutionId=qid):
            for idx, r in enumerate(page["ResultSet"]["Rows"]):
                vals = [col.get("VarCharValue") for col in r["Data"]]
                if headers is None and idx == 0:
                    headers = vals
                else:
                    rows.append(dict(zip(headers, vals)))
        return rows
    except Exception as exc:
        raise RuntimeError(f"Error ejecutando consulta Athena ({label}): {exc}") from exc


def get_raw_csv_bytes_from_glue(glue_client, s3_client, raw_table: str) -> bytes:
    table_info = glue_client.get_table(DatabaseName=DATABASE, Name=raw_table)["Table"]
    location = table_info["StorageDescriptor"]["Location"]
    parsed = urlparse(location)
    src_bucket = parsed.netloc
    prefix = parsed.path.lstrip("/")

    if prefix.endswith(".csv"):
        key = prefix
    else:
        listed = s3_client.list_objects_v2(Bucket=src_bucket, Prefix=prefix)
        csv_keys = [obj["Key"] for obj in listed.get("Contents", []) if obj["Key"].lower().endswith(".csv")]
        if not csv_keys:
            raise RuntimeError(f"No se encontró ningún archivo CSV en {location} para {raw_table}")
        key = csv_keys[0]

    return s3_client.get_object(Bucket=src_bucket, Key=key)["Body"].read()


def clean_and_convert_table(cfg: dict, raw_bytes: bytes):
    df = pd.read_csv(io.BytesIO(raw_bytes), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df.columns = [c.strip().strip('"') for c in df.columns]

    first_col = df.columns[0]
    dup_header_mask = df[first_col].str.strip() == first_col
    extra_header_rows = int(dup_header_mask.sum())
    if extra_header_rows > 0:
        df = df[~dup_header_mask].copy()

    # Contabiliza la fila de encabezado CSV (excluida al parsear) + encabezados duplicados internos
    excluded_header_total = 1 + extra_header_rows

    if cfg["name"] == "orders":
        df = df[df["order_id"].str.strip() != "order_id"].copy()

    for col in cfg["timestamps"]:
        df[col] = pd.to_datetime(df[col].replace("", None), errors="coerce")
    for col in cfg["ints"]:
        df[col] = pd.to_numeric(df[col].replace("", None), errors="coerce").astype("Int64")
    for col in cfg["floats"]:
        df[col] = pd.to_numeric(df[col].replace("", None), errors="coerce").astype("float64")

    non_string_cols = set(cfg["timestamps"] + cfg["ints"] + cfg["floats"])
    for col in df.columns:
        if col not in non_string_cols:
            df[col] = df[col].replace("", None)

    if cfg["name"] == "orders":
        df["pedido_entregado"] = df["order_delivered_customer_date"].notna()
        valid_dates = (
            df["pedido_entregado"]
            & df["order_estimated_delivery_date"].notna()
            & df["order_purchase_timestamp"].notna()
        )
        df["lead_time_real_dias"] = float("nan")
        df["lead_time_estimado_dias"] = float("nan")
        df["dias_retraso"] = float("nan")
        df.loc[valid_dates, "lead_time_real_dias"] = (
            (df.loc[valid_dates, "order_delivered_customer_date"] - df.loc[valid_dates, "order_purchase_timestamp"])
            .dt.total_seconds()
            / 86400.0
        ).round(2)
        df.loc[valid_dates, "lead_time_estimado_dias"] = (
            (df.loc[valid_dates, "order_estimated_delivery_date"] - df.loc[valid_dates, "order_purchase_timestamp"])
            .dt.total_seconds()
            / 86400.0
        ).round(2)
        df.loc[valid_dates, "dias_retraso"] = (
            df.loc[valid_dates, "lead_time_real_dias"] - df.loc[valid_dates, "lead_time_estimado_dias"]
        ).round(2)

    expected_cols = [f.name for f in cfg["schema"]]
    df = df[expected_cols]
    pa_table = pa.Table.from_pandas(df, schema=cfg["schema"], preserve_index=False, safe=False)
    buf = io.BytesIO()
    pq.write_table(pa_table, buf, compression="snappy")
    return buf.getvalue(), len(df), excluded_header_total, extra_header_rows


def upload_curated_parquet(s3_client, table_name: str, parquet_bytes: bytes):
    prefix = f"curated/{table_name}/"
    existing = s3_client.list_objects_v2(Bucket=BUCKET, Prefix=prefix)
    for obj in existing.get("Contents", []):
        s3_client.delete_object(Bucket=BUCKET, Key=obj["Key"])
    s3_client.put_object(Bucket=BUCKET, Key=f"{prefix}data.parquet", Body=parquet_bytes)


def count_local_csv_rows(local_csv_name: str):
    path = LOCAL_RAW_DIR / local_csv_name
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        next(reader, None)
        return sum(1 for _ in reader)


def parse_named_sql(path: Path) -> dict:
    queries = {}
    current_name = None
    lines = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        if raw_line.strip().startswith("-- name:"):
            if current_name and lines:
                queries[current_name] = "\n".join(lines).strip().rstrip(";")
            current_name = raw_line.split(":", 1)[1].strip()
            lines = []
        elif current_name:
            lines.append(raw_line)
    if current_name and lines:
        queries[current_name] = "\n".join(lines).strip().rstrip(";")
    return queries


def to_float(v):
    return None if v is None or v == "" else round(float(v), 2)


def to_int(v):
    return 0 if v is None or v == "" else int(float(v))


def build_curated_layer(glue_client, s3_client, athena_client):
    print("=== [1/3] Construyendo capa curated/ en Parquet ===")
    discarded_map = {}

    for cfg in TABLES_CONFIG:
        tname = cfg["name"]
        try:
            raw_bytes = get_raw_csv_bytes_from_glue(glue_client, s3_client, cfg["raw_table"])
            parquet_bytes, row_count, excluded_header_total, extra_dup = clean_and_convert_table(cfg, raw_bytes)
            upload_curated_parquet(s3_client, tname, parquet_bytes)
            discarded_map[tname] = extra_dup
            print(
                f"  [OK] {cfg['curated_table']}: {row_count:,} filas escritas en s3://{BUCKET}/curated/{tname}/ "
                f"(encabezados excluidos: {excluded_header_total}, duplicados internos: {extra_dup})"
            )
        except Exception as exc:
            raise RuntimeError(f"Fallo en tabla '{tname}' durante paso de limpieza/escritura Parquet: {exc}") from exc

    print("\n=== [2/3] Registrando tablas curated_ en Glue/Athena y conciliando conteos ===")
    ddl_statements = [s.strip() for s in SQL_CREATE_PATH.read_text(encoding="utf-8").split(";") if s.strip()]
    for idx, stmt in enumerate(ddl_statements, start=1):
        run_athena_query(athena_client, stmt, label=f"ddl_{idx}", fetch=False)

    for cfg in TABLES_CONFIG:
        tname = cfg["name"]
        ctable = cfg["curated_table"]
        rows = run_athena_query(athena_client, f"SELECT COUNT(*) AS total FROM {DATABASE}.{ctable}", label=f"count_{tname}", fetch=True)
        athena_count = to_int(rows[0]["total"])
        local_count = count_local_csv_rows(cfg["local_csv"])
        if tname == "orders" and athena_count != 99441:
            raise RuntimeError(f"Validación fallida en curated_orders: esperado 99,441 y Athena retornó {athena_count}")
        if local_count is not None:
            expected = local_count - discarded_map.get(tname, 0)
            diff = athena_count - expected
            if diff != 0:
                raise RuntimeError(f"Conciliación fallida en {ctable}: Athena={athena_count}, esperado={expected}, dif={diff}")
            print(f"  [OK] {ctable}: Athena={athena_count:,} | CSV local={local_count:,} | dif=0")
        else:
            print(f"  [OK] {ctable}: Athena={athena_count:,}")


def run_kpis_and_materialize(s3_client, athena_client):
    print("\n=== [3/3] Ejecutando KPIs en Athena y materializando JSONs en athena-results/ ===")
    queries = parse_named_sql(SQL_KPI_PATH)
    raw_results = {}

    for kpi_name, sql in queries.items():
        raw_results[kpi_name] = run_athena_query(athena_client, sql, label=kpi_name, fetch=True)
        print(f"  [OK] {kpi_name}: {len(raw_results[kpi_name])} filas")

    # Universos completos para poblar los <select> del frontend y validar filtros en Lambda
    u_cust = run_athena_query(
        athena_client,
        f"SELECT DISTINCT customer_state FROM {DATABASE}.curated_customers WHERE customer_state IS NOT NULL ORDER BY customer_state",
        label="universe_customer_states",
        fetch=True,
    )
    u_sell = run_athena_query(
        athena_client,
        f"SELECT DISTINCT seller_state FROM {DATABASE}.curated_sellers WHERE seller_state IS NOT NULL ORDER BY seller_state",
        label="universe_seller_states",
        fetch=True,
    )
    u_cats = run_athena_query(
        athena_client,
        f"""
        SELECT DISTINCT
            COALESCE(NULLIF(TRIM(t.product_category_name_english), ''), NULLIF(TRIM(p.product_category_name), ''), 'sin_categoria') AS categoria
        FROM {DATABASE}.curated_products p
        LEFT JOIN {DATABASE}.curated_product_category_name_translation t
            ON p.product_category_name = t.product_category_name
        ORDER BY categoria
        """,
        label="universe_categories",
        fetch=True,
    )

    gen_row = raw_results["kpi_general"][0]
    kpi_general = {
        "pedidos_entregados": to_int(gen_row["pedidos_entregados"]),
        "lead_time_real_prom": to_float(gen_row["lead_time_real_prom"]),
        "lead_time_estimado_prom": to_float(gen_row["lead_time_estimado_prom"]),
        "dias_retraso_prom": to_float(gen_row["dias_retraso_prom"]),
        "tasa_retraso": to_float(gen_row["tasa_retraso"]),
    }

    kpi_rutas = [
        {
            "ruta": r["ruta"],
            "seller_state": r["seller_state"],
            "customer_state": r["customer_state"],
            "pedidos_entregados": to_int(r["pedidos_entregados"]),
            "tasa_retraso": to_float(r["tasa_retraso"]),
            "dias_retraso_prom": to_float(r["dias_retraso_prom"]),
            "critica": True,
        }
        for r in raw_results["kpi_rutas"]
    ]

    kpi_categorias = [
        {
            "categoria": r["categoria"],
            "pedidos_entregados": to_int(r["pedidos_entregados"]),
            "tasa_retraso": to_float(r["tasa_retraso"]),
            "dias_retraso_prom": to_float(r["dias_retraso_prom"]),
        }
        for r in raw_results["kpi_categorias"]
    ]

    kpi_vendedores = [
        {
            "seller_id": r["seller_id"],
            "pedidos_entregados": to_int(r["pedidos_entregados"]),
            "tasa_retraso": to_float(r["tasa_retraso"]),
        }
        for r in raw_results["kpi_vendedores"]
    ]

    kpi_reviews = {
        "a_tiempo": {"review_score_prom": None, "pedidos": 0},
        "retraso_1_3": {"review_score_prom": None, "pedidos": 0},
        "retraso_4_7": {"review_score_prom": None, "pedidos": 0},
        "retraso_8_mas": {"review_score_prom": None, "pedidos": 0},
    }
    for r in raw_results["kpi_reviews"]:
        grp = r["grupo_retraso"]
        if grp in kpi_reviews:
            kpi_reviews[grp] = {
                "review_score_prom": to_float(r["review_score_prom"]),
                "pedidos": to_int(r["pedidos"]),
            }

    universos = {
        "customer_states": [r["customer_state"] for r in u_cust if r.get("customer_state")],
        "seller_states": [r["seller_state"] for r in u_sell if r.get("seller_state")],
        "product_categories": [r["categoria"] for r in u_cats if r.get("categoria")],
    }

    dashboard_payload = {
        "kpi_general": kpi_general,
        "rutas": kpi_rutas,
        "categorias": kpi_categorias,
        "vendedores": kpi_vendedores,
        "reviews_por_grupo": kpi_reviews,
        "universos": universos,
        "meta": {
            "filtros": {"customer_state": None, "product_category": None, "seller_state": None},
            "generado_en": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "cache_key": "nofilter",
        },
    }

    # Escritura atómica al final (sin artefactos parciales si alguna consulta falló)
    artifacts = {
        "kpi_general.json": kpi_general,
        "kpi_rutas.json": kpi_rutas,
        "kpi_categorias.json": kpi_categorias,
        "kpi_vendedores.json": kpi_vendedores,
        "kpi_reviews.json": kpi_reviews,
        "dashboard__nofilter.json": dashboard_payload,
    }
    for filename, data in artifacts.items():
        key = f"{ATHENA_RESULTS_PREFIX}/{filename}"
        s3_client.put_object(
            Bucket=BUCKET,
            Key=key,
            Body=json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
    print(f"  [OK] {len(artifacts)} artefactos JSON escritos en s3://{BUCKET}/{ATHENA_RESULTS_PREFIX}/")
    print("\n--- Resumen KPI General (Athena) ---")
    print(json.dumps(kpi_general, indent=2, ensure_ascii=False))
    print("\n--- Impacto en review_score ---")
    print(json.dumps(kpi_reviews, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="ETL Olist SLA -> Parquet curated + KPIs Athena")
    parser.add_argument("--only-kpis", action="store_true", help="Reejecuta únicamente las consultas KPI sobre curated_")
    args = parser.parse_args()

    s3_client = boto3.client("s3", region_name=REGION)
    glue_client = boto3.client("glue", region_name=REGION)
    athena_client = boto3.client("athena", region_name=REGION)

    try:
        if not args.only_kpis:
            build_curated_layer(glue_client, s3_client, athena_client)
        run_kpis_and_materialize(s3_client, athena_client)

        total_bytes = sum(m["bytes_scanned"] for m in athena_metrics)
        print("\n=== Bitácora de costos Athena ===")
        print(f"Total consultas ejecutadas: {len(athena_metrics)}")
        print(f"Total datos escaneados: {total_bytes / (1024 * 1024):.3f} MB ({total_bytes:,} bytes)")
    except Exception as exc:
        print(f"\n[ERROR] Ejecución abortada: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()