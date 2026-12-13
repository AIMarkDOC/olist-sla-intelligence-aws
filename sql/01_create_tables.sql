DROP TABLE IF EXISTS olist_sla_db.curated_customers;
CREATE EXTERNAL TABLE olist_sla_db.curated_customers (
    customer_id STRING,
    customer_unique_id STRING,
    customer_zip_code_prefix STRING,
    customer_city STRING,
    customer_state STRING
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/customers/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_orders;
CREATE EXTERNAL TABLE olist_sla_db.curated_orders (
    order_id STRING,
    customer_id STRING,
    order_status STRING,
    order_purchase_timestamp TIMESTAMP,
    order_approved_at TIMESTAMP,
    order_delivered_carrier_date TIMESTAMP,
    order_delivered_customer_date TIMESTAMP,
    order_estimated_delivery_date TIMESTAMP,
    pedido_entregado BOOLEAN,
    lead_time_real_dias DOUBLE,
    lead_time_estimado_dias DOUBLE,
    dias_retraso DOUBLE
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/orders/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_order_items;
CREATE EXTERNAL TABLE olist_sla_db.curated_order_items (
    order_id STRING,
    order_item_id BIGINT,
    product_id STRING,
    seller_id STRING,
    shipping_limit_date TIMESTAMP,
    price DOUBLE,
    freight_value DOUBLE
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/order_items/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_order_payments;
CREATE EXTERNAL TABLE olist_sla_db.curated_order_payments (
    order_id STRING,
    payment_sequential BIGINT,
    payment_type STRING,
    payment_installments BIGINT,
    payment_value DOUBLE
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/order_payments/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_order_reviews;
CREATE EXTERNAL TABLE olist_sla_db.curated_order_reviews (
    review_id STRING,
    order_id STRING,
    review_score BIGINT,
    review_comment_title STRING,
    review_comment_message STRING,
    review_creation_date TIMESTAMP,
    review_answer_timestamp TIMESTAMP
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/order_reviews/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_products;
CREATE EXTERNAL TABLE olist_sla_db.curated_products (
    product_id STRING,
    product_category_name STRING,
    product_name_lenght BIGINT,
    product_description_lenght BIGINT,
    product_photos_qty BIGINT,
    product_weight_g DOUBLE,
    product_length_cm DOUBLE,
    product_height_cm DOUBLE,
    product_width_cm DOUBLE
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/products/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_sellers;
CREATE EXTERNAL TABLE olist_sla_db.curated_sellers (
    seller_id STRING,
    seller_zip_code_prefix STRING,
    seller_city STRING,
    seller_state STRING
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/sellers/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');

DROP TABLE IF EXISTS olist_sla_db.curated_product_category_name_translation;
CREATE EXTERNAL TABLE olist_sla_db.curated_product_category_name_translation (
    product_category_name STRING,
    product_category_name_english STRING
)
STORED AS PARQUET
LOCATION 's3://olist-sla-datalake-464642803087/curated/product_category_name_translation/'
TBLPROPERTIES ('parquet.compression'='SNAPPY');