-- name: kpi_general
SELECT
    COUNT(*) AS pedidos_entregados,
    ROUND(AVG(lead_time_real_dias), 2) AS lead_time_real_prom,
    ROUND(AVG(lead_time_estimado_dias), 2) AS lead_time_estimado_prom,
    ROUND(AVG(dias_retraso), 2) AS dias_retraso_prom,
    COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso
FROM olist_sla_db.curated_orders
WHERE pedido_entregado = true
  AND order_delivered_customer_date IS NOT NULL
  AND order_estimated_delivery_date IS NOT NULL;

-- name: kpi_rutas
WITH base AS (
    SELECT DISTINCT
        o.order_id,
        s.seller_state,
        c.customer_state,
        CONCAT(s.seller_state, ' -> ', c.customer_state) AS ruta,
        o.dias_retraso
    FROM olist_sla_db.curated_orders o
    JOIN olist_sla_db.curated_customers c ON o.customer_id = c.customer_id
    JOIN olist_sla_db.curated_order_items oi ON o.order_id = oi.order_id
    JOIN olist_sla_db.curated_sellers s ON oi.seller_id = s.seller_id
    WHERE o.pedido_entregado = true
      AND o.order_delivered_customer_date IS NOT NULL
      AND o.order_estimated_delivery_date IS NOT NULL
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
    HAVING COUNT(*) >= 30
),
promedio AS (
    SELECT AVG(tasa_retraso) AS tasa_prom_rutas FROM agg
)
SELECT
    a.ruta,
    a.seller_state,
    a.customer_state,
    a.pedidos_entregados,
    a.tasa_retraso,
    a.dias_retraso_prom,
    true AS critica
FROM agg a
CROSS JOIN promedio p
WHERE a.tasa_retraso > p.tasa_prom_rutas
ORDER BY a.tasa_retraso DESC, a.pedidos_entregados DESC, a.ruta ASC
LIMIT 10;

-- name: kpi_categorias
WITH base AS (
    SELECT DISTINCT
        o.order_id,
        COALESCE(
            NULLIF(TRIM(t.product_category_name_english), ''),
            NULLIF(TRIM(p.product_category_name), ''),
            'sin_categoria'
        ) AS categoria,
        o.dias_retraso
    FROM olist_sla_db.curated_orders o
    JOIN olist_sla_db.curated_order_items oi ON o.order_id = oi.order_id
    JOIN olist_sla_db.curated_products p ON oi.product_id = p.product_id
    LEFT JOIN olist_sla_db.curated_product_category_name_translation t
        ON p.product_category_name = t.product_category_name
    WHERE o.pedido_entregado = true
      AND o.order_delivered_customer_date IS NOT NULL
      AND o.order_estimated_delivery_date IS NOT NULL
)
SELECT
    categoria,
    COUNT(*) AS pedidos_entregados,
    COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso,
    ROUND(AVG(dias_retraso), 2) AS dias_retraso_prom
FROM base
GROUP BY categoria
ORDER BY tasa_retraso DESC, pedidos_entregados DESC, categoria ASC
LIMIT 10;

-- name: kpi_vendedores
WITH base AS (
    SELECT DISTINCT
        o.order_id,
        oi.seller_id,
        o.dias_retraso
    FROM olist_sla_db.curated_orders o
    JOIN olist_sla_db.curated_order_items oi ON o.order_id = oi.order_id
    WHERE o.pedido_entregado = true
      AND o.order_delivered_customer_date IS NOT NULL
      AND o.order_estimated_delivery_date IS NOT NULL
)
SELECT
    seller_id,
    COUNT(*) AS pedidos_entregados,
    COALESCE(ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*), 0), 2), 0.0) AS tasa_retraso
FROM base
GROUP BY seller_id
HAVING COUNT(*) >= 30
ORDER BY tasa_retraso DESC, seller_id ASC
LIMIT 10;

-- name: kpi_reviews
WITH latest_reviews AS (
    SELECT
        order_id,
        review_score,
        ROW_NUMBER() OVER (
            PARTITION BY order_id
            ORDER BY review_answer_timestamp DESC, review_creation_date DESC, review_id DESC
        ) AS rn
    FROM olist_sla_db.curated_order_reviews
    WHERE review_score IS NOT NULL
),
base AS (
    SELECT
        o.order_id,
        lr.review_score,
        CASE
            WHEN o.dias_retraso <= 0 THEN 'a_tiempo'
            WHEN o.dias_retraso > 0 AND o.dias_retraso <= 3 THEN 'retraso_1_3'
            WHEN o.dias_retraso > 3 AND o.dias_retraso <= 7 THEN 'retraso_4_7'
            ELSE 'retraso_8_mas'
        END AS grupo_retraso
    FROM olist_sla_db.curated_orders o
    JOIN latest_reviews lr ON o.order_id = lr.order_id AND lr.rn = 1
    WHERE o.pedido_entregado = true
      AND o.order_delivered_customer_date IS NOT NULL
      AND o.order_estimated_delivery_date IS NOT NULL
)
SELECT
    grupo_retraso,
    COUNT(*) AS pedidos,
    ROUND(AVG(CAST(review_score AS DOUBLE)), 2) AS review_score_prom
FROM base
GROUP BY grupo_retraso;