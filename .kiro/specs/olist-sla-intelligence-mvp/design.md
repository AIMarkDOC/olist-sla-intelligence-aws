# Design Document

Feature: olist-sla-intelligence-mvp

## Overview

Este diseño transforma el dataset público de Olist ya ingerido en AWS (región us-east-2, cuenta 464642803087) en un MVP de inteligencia de SLA de entregas, 100% serverless, con cuatro entregables: (1) Pipeline_ETL en `etl/build_curated.py` + SQL versionado en `sql/`, (2) Lambda_API con Endpoint_Datos y Endpoint_Diagnostico, (3) Dashboard_Web estático en `app/frontend/` publicado en Amplify Hosting, y (4) Diagrama_Arquitectura en `docs/` incrustado en el README.

El diseño reutiliza tal cual la infraestructura existente y no la rediseña:

- Bucket S3 `olist-sla-datalake-464642803087` con prefijos `raw/` (8 CSV), `curated/` y `athena-results/`.
- Base de datos Glue `olist_sla_db` con las 8 tablas `raw_` catalogadas y consultables en Athena.

Problema de datos conocido que el diseño resuelve: `raw_orders` contiene la fila de encabezado ingerida como dato (99,442 filas); la Tabla_Curated de pedidos debe cerrar en exactamente 99,441 filas.

Decisiones obligatorias del usuario (incorporadas como decisiones de arquitectura, no renegociables):

1. **Lambda sin API Gateway**: exposición mediante una Function URL pública de Lambda con CORS habilitado, con enrutamiento interno entre `/api/dashboard` (Endpoint_Datos) y `/api/copilot` (Endpoint_Diagnostico).
2. **Bedrock en us-east-2**: uso de la API Converse con el inference profile `us.amazon.nova-micro-v1:0`, leyendo el identificador del modelo desde la variable de entorno `BEDROCK_MODEL_ID` para poder sustituirlo fácilmente.
3. **Carga web rápida + ahorro de escaneos Athena**: el ETL persiste bajo `athena-results/` el JSON del estado sin filtros (payload completo del dashboard), y la Lambda cachea también bajo `athena-results/` las combinaciones filtradas (clave derivada de la combinación de filtros), reutilizando resultados materializados en lugar de re-escannear Athena.
4. **Frontend en `app/frontend/`**: HTML, CSS y JavaScript vanilla con Chart.js, desplegable directamente en AWS Amplify Hosting sin paso de build (sin bundler ni framework).

## Architecture

### Vista general

Todos los componentes son serverless y viven en us-east-2: Amazon S3 (datalake), AWS Glue (catálogo), Amazon Athena (motor SQL), AWS Lambda (backend), Amazon Bedrock (copiloto) y AWS Amplify (hosting). No existe cómputo provisionado.

```mermaid
flowchart LR
    A[CSV locales data/raw/] -->|carga inicial ya realizada| B[S3 raw/ olist-sla-datalake-464642803087]
    B -->|catalogadas| C[Glue olist_sla_db / 8 Tablas_Raw]
    C -->|CTAS desde Athena| D[Pipeline_ETL etl/build_curated.py + sql/]
    D -->|escribe Parquet| E[S3 curated/]
    D -->|registra tablas| F[Glue olist_sla_db / Tablas_Curated]
    D -->|materializa JSON de KPIs| G[S3 athena-results/]
    E -->|consultas KPI| D
    F -->|consultas filtradas| H[Lambda_API Function URL]
    G -->|lectura cache/payload sin filtros| H
    H -->|/api/dashboard| I[Endpoint_Datos]
    H -->|/api/copilot| J[Endpoint_Diagnostico]
    J -->|Converse API us-east-2| K[Amazon Bedrock us.amazon.nova-micro-v1:0 via BEDROCK_MODEL_ID]
    I -->|JSON de SLA| L[Dashboard_Web app/frontend/ Chart.js]
    J -->|diagnóstico en español| L
    L -->|publicación| M[AWS Amplify Hosting URL pública]
```

### Flujo de datos

1. **ETL (una ejecución completa, por lotes)**: `etl/build_curated.py` lee las 8 Tablas_Raw de Athena (cada una como máximo una vez), descarta filas de encabezado duplicadas, deriva campos (`pedido_entregado`, `lead_time_real_dias`, `lead_time_estimado_dias`, `dias_retraso`, `ruta`), escribe Parquet comprimido bajo `curated/<tabla>/`, registra las Tablas_Curated en Glue mediante `sql/01_create_tables.sql` y calcula los KPIs con `sql/02_kpi_queries.sql`, materializando cada KPI como JSON bajo `athena-results/`, incluido el payload completo sin filtros del dashboard.
2. **Servicio (bajo demanda)**: la Lambda_API recibe HTTPS desde el navegador vía Function URL, enruta internamente por ruta (`/api/dashboard` o `/api/copilot`), valida filtros, sirve datos desde la caché materializada en `athena-results/` o, si no existe la combinación, ejecuta las consultas Athena solo sobre Tablas_Curated y persiste el resultado como nuevo artefacto de caché.
3. **Copiloto**: el Endpoint_Diagnostico construye un resumen compacto de KPIs (agregados + top 5 rutas/categorías/vendedores + caída de `review_score`), lo envía en una única invocación Converse al modelo `BEDROCK_MODEL_ID` (por defecto `us.amazon.nova-micro-v1:0`) y devuelve el diagnóstico en español.
4. **Presentación**: el Dashboard_Web estático consume la Function URL desde el navegador con CORS, renderiza cuatro gráficos Chart.js y el panel del copiloto, todo desplegado en Amplify Hosting.

### Decisiones de diseño y su justificación

| # | Decisión | Justificación |
|---|----------|---------------|
| D1 | Function URL de Lambda con CORS en lugar de API Gateway | Elimina un servicio y su costo/latencia; un solo dominio de función basta para dos rutas internas; CORS es configuración nativa de la Function URL |
| D2 | Enrutamiento interno por `rawPath` dentro de un único handler | Dos endpoints lógicos sin duplicar funciones ni permisos; simplifica IAM y despliegue |
| D3 | `BEDROCK_MODEL_ID` como variable de entorno (por defecto `us.amazon.nova-micro-v1:0`) con Converse API | Nova Micro es el modelo económico por token en us-east-2; el env var permite cambiar de modelo sin tocar código; Converse es la interfaz recomendada y portable entre modelos |
| D4 | Materialización del payload sin filtros por el ETL y caché de combinaciones filtradas por la Lambda bajo `athena-results/` | La primera carga del navegador lee un objeto JSON ya existente (sin escaneo Athena); los filtros repetidos tampoco escanean; las claves normalizadas garantizan reuso exacto |
| D5 | CTAS/`INSERT` desde Athena para escribir Parquet en `curated/` | Athena escribe Parquet particionado/comprimido sin cómputo provisionado; los tipos se declaran en el `CREATE TABLE` y el `SELECT CAST(...)` del CTAS |
| D6 | Frontend vanilla + Chart.js desde CDN en `app/frontend/`, sin build | Cero toolchain; Amplify Hosting publica la carpeta tal cual; reconstrucciones triviales (<15 min garantizado con holgura) |
| D7 | KPIs versionados como consultas con nombre en `sql/02_kpi_queries.sql`, cada una con su artefacto JSON nombrado | Trazabilidad requisito→consulta→artefacto; reejecución determinista auditable |
| D8 | Solo los seis servicios serverless permitidos | Alinea el MVP con las restricciones de costo y capa gratuita |
| D9 | Despliegue de la Lambda con un script Python+boto3 (`app/backend/deploy.py`) que empaqueta el zip, crea/actualiza rol y función en us-east-2, fija variables de entorno y publica la Function URL pública con CORS | Sin SAM/CloudFormation ni tooling adicional: menos pasos, ejecución única con credenciales locales y frugalidad de créditos; suficiente para una sola función |
| D10 | Estrategia de pruebas lean: unit tests pytest de ejemplo para los módulos puros y verificaciones de integración puntuales contra AWS real | El MVP debe entregarse rápido y gastando poco; las propiedades de corrección se conservan como anclas de trazabilidad verificadas por esos tests focalizados (sin suite Hypothesis/PBT) |

## Components and Interfaces

### 1. Pipeline_ETL (`etl/build_curated.py` + `etl/pure.py`)

Script Python con boto3 ejecutado localmente con credenciales de la cuenta. La lógica pura del pipeline (regla de exclusión de encabezados y expresiones SQL de los derivados de pedidos) vive en el módulo `etl/pure.py`, importado por `etl/build_curated.py`, de modo que es unit-testeable con pytest sin tocar AWS. Pasos idempotentes y abortables:

1. **Configuración**: constantes `REGION='us-east-2'`, `ACCOUNT='464642803087'`, `BUCKET='olist-sla-datalake-464642803087'`, `DATABASE='olist_sla_db'`, `OUTPUT='s3://olist-sla-datalake-464642803087/athena-results/etl/'`; cliente boto3 `athena`, `s3`, `glue`.
2. **Limpieza y construcción por tabla** (orden fijo: customers, orders, order_items, order_payments, order_reviews, products, sellers, translation):
   - Ejecuta en Athena un `CREATE TABLE curated_<tabla> AS SELECT ... FROM raw_<tabla> WHERE <primer_campo> <> '<nombre_primera_columna>'` con limpieza y coerciones robustas: toda columna string se normaliza quitando comillas dobles (`regexp_replace(<col>, '"', '')`, los CSV raw de Olist traen valores entrecomillados) y las columnas de fecha/timestamp y numéricas se transforman con `TRY_CAST(NULLIF(regexp_replace(<col>, '"', ''), '') AS <tipo>)` (fechas a `timestamp`, métricas a `double`/`bigint`; identificadores `string`), porque un `CAST` simple rompe ante fechas vacías y valores entrecomillados; una coerción fallida produce `NULL`, nunca un error de consulta. Escritura Parquet comprimido (`format='PARQUET', write_compression='SNAPPY'`) hacia `s3://.../curated/<tabla>/`.
   - Registra en stdout, por tabla, el número de filas excluidas por la regla de encabezado (mínimo 1 cuando el encabezado fue ingerido como dato) y cualquier exclusión adicional aplicada.
   - Para pedidos: además excluye toda fila con `order_id = 'order_id'`, deriva `pedido_entregado` como `TRY_CAST(NULLIF(regexp_replace(order_delivered_customer_date, '"', ''), '') AS timestamp) IS NOT NULL` (nulo-seguro ante cadenas de fecha vacías) y deriva `lead_time_real_dias`/`lead_time_estimado_dias`/`dias_retraso` con `date_diff` sobre esos mismos `TRY_CAST`, dejando los tres valores en `NULL` cuando alguna fecha origen está vacía; conserva todas las filas restantes (objetivo exacto: 99,441).
3. **Registro Glue**: los DDL de `sql/01_create_tables.sql` se ejecutan solo tras existir los datos Parquet; si el CTAS ya creó la tabla, el script verifica con `glue:GetTable` columnas/tipos/localización y solo crea o corrige lo que falte. Nunca queda una tabla registrada sin datos completos detrás.
4. **Verificación de conteos**: `SELECT COUNT(*) FROM curated_<tabla>` por tabla; concilia contra las filas locales de `data/raw/<csv>` menos encabezado menos excluidas registradas; diferencia debe ser 0; `curated_orders` debe dar exactamente 99,441.
5. **KPIs**: ejecuta en orden cada consulta nombrada de `sql/02_kpi_queries.sql` sobre Tablas_Curated, recupera resultados vía `athena:GetQueryResults`, serializa cada KPI a JSON (`athena-results/kpi_<nombre>.json`) y finalmente compone y escribe el payload completo sin filtros `athena-results/dashboard__nofilter.json`.
6. **Bitácora de costos**: imprime número total de consultas Athena ejecutadas y bytes escaneados por consulta (campo `Statistics.DataScannedInBytes`).
7. **Aborto**: cualquier fallo de lectura/escritura/registro/consulta lanza excepción en español citando tabla y paso; `sys.exit(código != 0)`; no se escribe ningún artefacto KPI parcial (los JSON se escriben solo tras recuperar resultados completos).

Interfaz CLI: `python etl/build_curated.py [--only-kpis]` (el modo `--only-kpis` reejecuta el paso 5 sobre Tablas_Curated existentes, útil para reproducibilidad).

### 2. Modelo de datos curated y registro Glue

Cada tabla vive en `curated/<tabla>/` con subpartición por snapshot (`etl_date=YYYYMMDD/`) para mantener idempotencia y trazabilidad sin sobrescribir a ciegas. Esquemas (columnas idénticas al CSV de origen en nombre y orden, más derivados):

- `curated_orders` (`string` ids; `timestamp` para `order_purchase_timestamp`, `order_approved_at`, `order_delivered_carrier_date`, `order_delivered_customer_date`, `order_estimated_delivery_date`, todos obtenidos con `TRY_CAST(NULLIF(regexp_replace(<col>, '"', ''), '') AS timestamp)`; `string` estados; derivados: `pedido_entregado boolean`, `lead_time_real_dias double`, `lead_time_estimado_dias double`, `dias_retraso double`, todos computados de forma nulo-segura sobre las fechas ya coercionadas y redondeados a 2 decimales en SQL: ante una fecha vacía la fila se conserva, `pedido_entregado` es falso y los lead times/`dias_retraso` quedan en `NULL`). 99,441 filas exactas.
- `curated_customers`: `customer_id`, `customer_unique_id`, `customer_zip_code_prefix string`, `customer_city`, `customer_state`.
- `curated_order_items`: ids `string`, `shipping_limit_date timestamp`, `price double`, `freight_value double`.
- `curated_order_payments`: ids `string`, `payment_sequential bigint`, `payment_type string`, `payment_installments bigint`, `payment_value double`.
- `curated_order_reviews`: ids `string`, `review_score bigint`, `review_comment_title string`, `review_comment_message string`, fechas `timestamp`.
- `curated_products`: `product_id string`, `product_category_name string`, métricas físicas `bigint`/`double`.
- `curated_sellers`: `seller_id string`, `seller_zip_code_prefix string`, `seller_city string`, `seller_state string`.
- `curated_product_category_name_translation`: `product_category_name string`, `product_category_name_english string`.

Derivado transversal **`ruta`**: se computa en SQL de los KPIs mediante join `curated_orders x curated_customers x curated_sellers x curated_order_items`, expresado como `seller_state || ' -> ' || customer_state`; no se materializa como columna para evitar duplicar pedidos en `curated_orders` (un pedido puede tener ítems de varios vendedores; la deduplicación `COUNT(DISTINCT order_id)` se hace dentro de cada KPI).

Registro Glue: `sql/01_create_tables.sql` contiene, por tabla, un `CREATE EXTERNAL TABLE olist_sla_db.curated_<tabla>(...) STORED AS PARQUET LOCATION 's3://olist-sla-datalake-464642803087/curated/<tabla>/'` ejecutable en Athena, con número de columnas igual al CSV de origen más los derivados definidos; el script lo usa o valida lo creado por CTAS.

### 3. Catálogo de consultas KPI (`sql/02_kpi_queries.sql`)

Cada KPI es una consulta con nombre (comentario `-- name: kpi_<nombre>`), función y artefacto materializado:

| Nombre de consulta | Contenido | Artefacto JSON (`athena-results/`) |
|---|---|---|
| `kpi_general` | Promedios de `lead_time_real_dias`, `lead_time_estimado_dias`, `dias_retraso` y Tasa_Retraso global sobre pedidos entregados | `kpi_general.json` |
| `kpi_rutas` | Por Ruta (seller_state→customer_state): pedidos entregados y Tasa_Retraso | `kpi_rutas.json` |
| `kpi_categorias` | Tasa_Retraso y `dias_retraso` promedio por categoría (traducción con fallback) | `kpi_categorias.json` |
| `kpi_vendedores` | Top 10 vendedores por Tasa_Retraso con umbral ≥30 entregados | `kpi_vendedores.json` |
| `kpi_reviews` | `review_score` promedio por grupo de retraso (a tiempo, 1–3, 4–7, ≥8) | `kpi_reviews.json` |

Reglas SQL compartidas (comunes a las variantes filtradas de la Lambda):

- Limpieza y coerciones: toda columna string leída de raw se normaliza con `regexp_replace(<col>, '"', '')` (stripping de comillas dobles, presentes en los CSV raw de Olist) y las columnas de fecha/timestamp y numéricas se coercionan con `TRY_CAST(NULLIF(<col>, '') AS <tipo>)`; los derivados de pedidos (`pedido_entregado`, lead times, `dias_retraso`) se calculan sobre esas expresiones nulo-seguras, de modo que una fecha vacía produce falso/`NULL` y nunca rompe la consulta.
- Base de pedidos entregados: `pedido_entregado = true AND order_delivered_customer_date IS NOT NULL`; los pedidos sin `order_delivered_customer_date` o sin `order_estimated_delivery_date` solo se excluyen de los KPIs que requieren esas fechas, nunca de la Tabla_Curated.
- `dias_retraso = ROUND(lead_time_real_dias - lead_time_estimado_dias, 2)` cuando ambos lead times son no nulos y `NULL` en caso contrario; pedidos tardíos: `dias_retraso > 0`.
- Tasa_Retraso: `ROUND(100.0 * COUNT_IF(dias_retraso > 0) / NULLIF(COUNT(*),0), 2)` con `COALESCE(..., 0)` para el caso total = 0.
- Rutas_Criticas: por ruta, pedidos entregados ≥30 y Tasa_Retraso estrictamente mayor que el promedio no ponderado de las rutas con ≥30 pedidos; `ORDER BY tasa_retardo DESC, pedidos DESC, ruta ASC`.
- Categorías: atribución única por pareja pedido-categoría (`SELECT DISTINCT order_id, product_category_name` desde ítems) y nombre de categoría = `COALESCE(t.product_category_name_english, p.product_category_name)`.
- Vendedores: atribución única por pareja pedido-vendedor (`DISTINCT order_id, seller_id`), umbral ≥30 entregados, `ORDER BY tasa_retardo DESC, seller_id ASC`, `LIMIT 10`.
- Reseñas: por pedido se toma la reseña más reciente (`ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY review_answer_timestamp DESC)`); grupos de retraso disjuntos y exhaustivos: `dias_retraso <= 0`, `BETWEEN 1 AND 3`, `BETWEEN 4 AND 7`, `>= 8`.

Cada KPI se materializa como JSON de salida propia bajo `athena-results/` identificable por nombre; la reejecución sobre las mismas Tablas_Curated produce los mismos valores (consultas puras, sin `CURRENT_TIMESTAMP` ni aleatoriedad). El ETL compone además `dashboard__nofilter.json` (payload completo, ver Data Models) para la carga inicial.

### 4. Lambda_API (`app/backend/lambda_api.py` + `app/backend/pure.py`, desplegada con `app/backend/deploy.py`)

Un único handler Python con Function URL (`AuthType: NONE`, CORS con `AllowOrigin: '*'`, métodos `GET,POST`, cabeceras `content-type`). El handler (`lambda_api.py`) contiene solo el despacho HTTP y los clientes boto3 (S3/Athena/Bedrock); toda la lógica pura — normalización de clave de caché, validación de filtros contra los universos del payload y construcción del resumen del copiloto con su cota de longitud — vive en `app/backend/pure.py`, importada por `lambda_api.py` y unit-testeable con pytest sin AWS.

**Estructura del handler**:

```
lambda_handler(event, context)
├── route = event['requestContext']['http']['path']  (o rawPath normalizado)
├── if route == '/api/dashboard' -> handle_dashboard(event)
├── elif route == '/api/copilot'   -> handle_copilot(event)
└── else -> 404 {"error": "Ruta no encontrada"}
handle_dashboard
├── parse_filters(query_params)      # customer_state, product_category, seller_state
├── validate_filters(filters)       # contra universos válidos del payload (ver abajo) -> 400 en español
├── cache_key = normalize(filters)  # 'nofilter' | '<k>=<v>|...' ordenado y normalizado
├── payload = read_cache('athena-results/dashboard_' + cache_key + '.json')
│   └── si existe: return 200 payload (cache-hit, sin Athena)
├── si filters == {}: payload = read_cache('dashboard__nofilter.json') (materializado por el ETL)
├── si no existe: run_kpi_queries(filters_variantes)  # solo Tablas_Curated, cada consulta ≤1 vez
│   ├── compose payload
│   ├── write_cache('dashboard_' + cache_key + '.json')  # reuso futuro
│   └── return 200 payload
└── errores Athena/timeout -> 502 en español
handle_copilot
├── filters = parse_filters(body JSON del POST o query_params)  # mismos tres filtros que el dashboard
├── validate_filters(filters)       # mismas reglas -> 400 en español
├── payload = payload_para(filters) # responde a la combinación visible en pantalla:
│   ├── cache_key = normalize(filters)
│   ├── read_cache('athena-results/dashboard_' + cache_key + '.json') si existe
│   ├── si filters == {} o el artefacto no está disponible: read_cache('dashboard__nofilter.json')
│   └── si tampoco existe: run_kpi_queries(filters_variantes) + write_cache  # cálculo una sola vez
├── summary = build_kpi_summary(payload, filters)  # <=4,000 caracteres, tops 5 + caída review_score
├── response = bedrock.converse(...)      # una única invocación, timeout 25 s
└── return 200 {"diagnostico": texto} | 502 en español
```

**Enrutamiento interno**: sin API Gateway; la Function URL entrega el path al handler y este decide Endpoint_Datos (`/api/dashboard`) o Endpoint_Diagnostico (`/api/copilot`). La respuesta siempre lleva cabeceras CORS (`Access-Control-Allow-Origin: *`, `Content-Type: application/json`), también en errores.

**Ejecución Athena y recuperación de resultados**: helper `run_query(sql)` con `athena:StartQueryExecution` (`ResultConfiguration.OutputLocation = s3://.../athena-results/lambda/`), sondeo `GetQueryExecution` hasta `SUCCEEDED/FAILED` con presupuesto de tiempo (plazo total del endpoint: 30 s; presupuesto Bedrock: 25 s), y `GetQueryResults` paginado. Las variantes filtradas de cada KPI son las mismas consultas de `sql/02_kpi_queries.sql` con predicados adicionales (`customer_state = ?`, categoría traducida = ?, `seller_state = ?`) inyectados de forma parametrizada/escapada en los joins pertinentes, manteniendo las reglas de orden y límites idénticos al estado sin filtros.

**Validación de filtros** (rechazo 400 antes de tocar Athena, con reglas idénticas en `/api/dashboard` y `/api/copilot`): los parámetros aceptados son exactamente `customer_state`, `product_category` y `seller_state`; se rechaza con 400 y mensaje en español citando el parámetro si el valor está vacío, tiene tipo/longitud anómala (p. ej. contiene caracteres no permitidos) o no pertenece al universo válido. Los universos válidos (`customer_states`, `seller_states`, `product_categories`) viajan como listas completas dentro del propio payload `dashboard__nofilter.json` escrito por el ETL (ver Data Models), de modo que no existen artefactos de universo separados: la Lambda los carga al arranque en frío (inicialización estática fuera del handler) leyendo ese único objeto y los cachea en memoria; si el artefacto aún no existiera, los deriva con una consulta de una sola fila sobre Tablas_Curated.

**Caché**: clave = combinación normalizada de filtros: orden canónico de parámetros (`customer_state`, `product_category`, `seller_state`), valores en minúsculas sin espacios y unión con `|`; sin filtros → sufijo `__nofilter`. Artefacto `athena-results/dashboard_<clave>.json`. Lectura con `s3:GetObject`; escritura solo tras componer el payload completo (nunca parcial). Un cache-hit devuelve byte a byte el mismo payload sin ejecutar Athena.

**Respuestas vacías**: combinación sin resultados → 200 con listas de rutas/categorías/vendedores vacías y valores numéricos de KPI ausentes (`null`), sin error.

**Configuración de la función**: runtime Python 3.12, memoria 512 MB, timeout 30 s (cubre Athena y Bedrock dentro de los presupuestos), variables de entorno `BUCKET`, `DATABASE`, `BEDROCK_MODEL_ID` (valor por defecto `us.amazon.nova-micro-v1:0`), `S3_PREFIX_ATHENA_RESULTS='athena-results/'`, `MAX_PROMPT_CHARS='4000'`, `MAX_LIST_ITEMS='10'`, `CROSS_ROUTE_LIMITS='rutas=10,categorias=10,vendedores=10'` (límite máximo de elementos por lista, igual en todas las respuestas del Endpoint_Datos). `/api/copilot` recibe los filtros en el cuerpo JSON del POST (mismas claves) o, en su defecto, en la query string.

### 5. Bedrock_Copilot (Endpoint_Diagnostico)

- Cliente `bedrock-runtime` de boto3 en us-east-2; **una única invocación** sin reintentos.
- **Converse API**: `bedrock-runtime.converse(modelId=os.environ['BEDROCK_MODEL_ID'], messages=[...], inferenceConfig={'maxTokens': 512, 'temperature': 0.2, 'topP': 0.9})`. El límite de 512 tokens de salida acota ~300 palabras en español; la longitud efectiva se controla además con la instrucción del prompt.
- **Contexto con filtros**: `/api/copilot` acepta los mismos filtros que el dashboard (`customer_state`, `product_category`, `seller_state`), los valida con las mismas reglas y construye el resumen a partir del payload de esa combinación exacta: lee `dashboard_<clave>.json` si ya está cacheado, lo computa con Athena si es la primera vez (persistiéndolo como caché para reuso futuro) y cae a `dashboard__nofilter.json` cuando no se envían filtros o el dato filtrado no está disponible, de modo que el diagnóstico responde a lo visible en pantalla.
- **Resumen compacto**: `build_kpi_summary(payload, filters)` produce texto estructurado (menos de 4,000 caracteres, verificado en código antes de enviar) con: una línea inicial con los filtros activos, KPI general (4 métricas), primeras 5 Rutas_Criticas, 5 categorías y 5 vendedores con mayor Tasa_Retraso, y la caída de `review_score` por grupo de retraso (1–3, 4–7, ≥8 respecto a entregas a tiempo). Cada elemento lleva su cifra exacta para que las acciones del modelo referencien métricas reales.
- **Prompt**: instrucción en español que exige: responder íntegramente en español, máximo 300 palabras, estructura "Resumen de hallazgos" seguida de una lista de 3 a 5 acciones concretas, cada acción referenciando al menos una ruta/categoría/vendedor/métrica del resumen, y ordenar las acciones de mayor a menor Tasa_Retraso del elemento referenciado.
- **Manejo**: respuesta vacía, throttling, error de servicio o timeout agotado (25 s) → 502 con mensaje en español, sin segunda invocación y sin afectar al Endpoint_Datos; si la respuesta supera 300 palabras, se devuelve tal cual (el control de longitud es solo prompt + límite de tokens).
- Extracción del texto: `response['output']['message']['content'][0]['text']`.

### 6. Dashboard_Web (`app/frontend/`)

Archivos estáticos sin build: `index.html`, `styles.css`, `app.js` y `config.js` (constante `API_BASE_URL` con la Function URL; editada una vez tras el despliegue). Chart.js se carga por CDN.

- `index.html`: cabecera con título del proyecto en español, fila de filtros (`customer_state`, `product_category`, `seller_state`, cada `<select>` poblado desde las listas `customer_states`, `product_categories` y `seller_states` incluidas en el propio payload `dashboard__nofilter.json` entregado por el Endpoint_Datos, sin artefactos adicionales), cuatro `<canvas>` con títulos en español (Rutas críticas, Tasa de retraso por categoría, Top vendedores por tasa de retraso, `review_score` promedio por grupo de retraso), botón "Generar diagnóstico (Copiloto)" y panel `<div id="copilot-output">`.
- `app.js`: al cargar, `GET /api/dashboard` sin filtros (payload `dashboard__nofilter.json` vía Lambda) y render inicial, poblando los tres `<select>` desde las listas de universo del payload antes de habilitarlos; `applyFilters()` recalcula y actualiza los cuatro gráficos; indicador de carga (spinner/overlay) visible en <1 s tras cada interacción; botón de copiloto con estados loading/disabled que llama `POST /api/copilot` enviando en el cuerpo los filtros actualmente seleccionados y pinta el diagnóstico dentro de la página sin recargar ni tocar los gráficos; mensajes de error en español en un banner propio conservando la última vista renderizada; estado vacío con mensaje "No hay datos para los filtros seleccionados" en el área de gráficos manteniendo filtros operativos.
- Gráficos (Chart.js): (a) barras horizontales de 10 principales Rutas_Criticas ordenadas por Tasa_Retraso descendente; (b) barras de Tasa_Retraso por categoría; (c) barras de 10 vendedores con mayor Tasa_Retraso; (d) barras/lineal de `review_score` promedio por grupo de retraso (a tiempo, 1–3 días, 4–7 días, ≥8 días).
- Copia UI: íntegramente en español.

### 7. Diagrama_Arquitectura (`docs/architecture.png`)

Un único archivo de imagen renderizable por GitHub (`docs/architecture.png`), generado con Mermaid/diagram.net y exportado a PNG. Contiene los nodos etiquetados con flechas dirigidas en el orden: CSV locales `data/raw/` → S3 `raw/` → Glue `olist_sla_db` (8 Tablas_Raw) → Pipeline_ETL (`etl/` + `sql/`) → Parquet en S3 `curated/` → resultados KPI en S3 `athena-results/` → Lambda_API (Endpoint_Datos y Endpoint_Diagnostico) → Bedrock_Copilot → Dashboard_Web en Amplify_Hosting. Cada servicio aparece con su nombre visible (Amazon S3, AWS Glue, Amazon Athena, AWS Lambda, Amazon Bedrock, AWS Amplify), anotando región us-east-2, bucket `olist-sla-datalake-464642803087` y los prefijos `raw/`, `curated/`, `athena-results/`. El README lo incrusta con ruta relativa `docs/architecture.png`; si el archivo faltara, el README sigue renderizándose y muestra una nota textual de ausencia del diagrama.

### 8. Despliegue y publicación

- **Lambda + Function URL (serverless)**: script Python+boto3 `app/backend/deploy.py` ejecutado una vez con credenciales de la cuenta. Pasos: (1) empaqueta el código de `app/backend/` en un zip; (2) crea o actualiza el rol de ejecución de IAM con la política de mínimos de la sección 9; (3) crea o actualiza la función en us-east-2 (runtime Python 3.12, memoria 512 MB, timeout 30 s) subiendo el zip; (4) fija las variables de entorno (`BUCKET`, `DATABASE`, `BEDROCK_MODEL_ID` con valor por defecto `us.amazon.nova-micro-v1:0`, `S3_PREFIX_ATHENA_RESULTS`, `MAX_PROMPT_CHARS`, `MAX_LIST_ITEMS`, `CROSS_ROUTE_LIMITS`); y (5) crea/activa la Function URL pública (`AuthType: NONE`, CORS con `AllowOrigin: '*'`, métodos `GET,POST`, cabeceras `content-type`) e imprime la URL final. Sin SAM, sin CloudFormation y sin CLI adicional: solo Python + boto3. No se aprovisiona API Gateway ni ningún cómputo.
- **Amplify Hosting**: app conectada al repositorio con raíz del sitio en `app/frontend` (o `amplify.yml` mínimo en la raíz con `baseDirectory: app/frontend` y fase de build vacía), rama `main`; cada push a main dispara reconstrucción y republicación en la misma URL en <15 min; ante fallo de build, Amplify mantiene la última versión buena.
- **ETL**: ejecución manual/local con credenciales de la cuenta (documentada en README); Athena ejecuta el trabajo de transformación, sin cómputo propio.

### 9. Permisos IAM (bosquejo)

Rol de ejecución de la Lambda (y equivalente local del ETL, mínimamente ampliado para Glue):

- Lambda: `s3:GetObject` y `s3:ListBucket` sobre `arn:aws:s3:::olist-sla-datalake-464642803087` restringidos a los prefijos `athena-results/*` y `curated/*` — la lectura de `curated/*` es imprescindible porque, al ejecutar las consultas Athena de combinaciones de filtros nuevas, el acceso a los datos de las Tablas_Curated se autoriza con las credenciales del rol de la Lambda —, más `s3:PutObject` limitado a `athena-results/*` (lectura de caché/payload y escritura de caché). El ETL conserva además `s3:PutObject` sobre `curated/*` y `athena-results/*` (permisos ETL sin cambios).
- `glue:GetDatabase`, `glue:GetTable`, `glue:GetPartitions`, `glue:CreateTable` (solo ETL) sobre `olist_sla_db`.
- `athena:StartQueryExecution`, `athena:GetQueryExecution`, `athena:GetQueryResults`, `athena:GetWorkGroup`, `athena:StopQueryExecution`; ubicación de resultados `s3://olist-sla-datalake-464642803087/athena-results/` (subprefijos `etl/` y `lambda/`).
- `bedrock:InvokeModel` y `bedrock:InvokeModelWithResponseStream` sobre el ARN del inference profile regional `arn:aws:bedrock:us-east-2:464642803087:inference-profile/us.amazon.nova-micro-v1:0` y, junto a él, sobre el ARN del modelo base `arn:aws:bedrock:*::foundation-model/amazon.nova-micro-v1:0` (sin cuenta), porque los inference profiles `us.*` enrutan la invocación entre regiones de EE. UU. y la autorización puede resolverse contra el foundation-model en cualquiera de ellas; si se sustituye `BEDROCK_MODEL_ID`, el ARN del modelo equivalente se ajusta en el mismo `app/backend/deploy.py`.
- ETL adicional: `s3:PutObject` sobre `curated/*` y `athena-results/*`, y `glue:CreateTable`/`UpdateTable` en `olist_sla_db`.

### 10. Contención de costos

- Tablas_Raw escaneadas como máximo una vez por tabla en cada ejecución completa (una sola pasada CTAS por tabla); todos los KPIs y el Endpoint_Datos leen únicamente Parquet en `curated/` o resultados materializados en `athena-results/`.
- El payload sin filtros se materializa una vez por ejecución del ETL; las cargas iniciales del navegador no escanean Athena; las combinaciones de filtros repetidas se sirven de caché (una sola Athena por combinación nueva).
- Bedrock: modelo económico (Nova Micro), una invocación por diagnóstico, prompt ≤4,000 caracteres y `maxTokens` 512.
- Amplify Hosting dentro del nivel gratuito de publicación estática; Lambda medido en ms de invocación; Glue catálogo y Athena por-TB escaneado, minimizado por Parquet comprimido y materializaciones.
- Bitácora por ejecución: número total de consultas Athena y bytes escaneados por consulta (requisito verificable contra los límites anteriores).
- Despliegue y pruebas lean: la Lambda se publica con un único script boto3 (`app/backend/deploy.py`) y la suite de pruebas se limita a unit tests pytest y verificaciones de integración puntuales, sin stacks, toolchains ni suites PBT adicionales que consuman tiempo o créditos.

## Data Models

### Tablas Parquet curated

Descritas en la sección de componentes: 8 tablas `curated_<tabla>` en `olist_sla_db`, columnas idénticas al CSV de origen (mismos nombres) más los derivados. Derivados de pedidos: `pedido_entregado boolean`, `lead_time_real_dias double`, `lead_time_estimado_dias double`, `dias_retraso double` (todos redondeados a 2 decimales y nulo-seguros: una fecha origen vacía deja la fila conservada con `pedido_entregado` falso y los lead times/`dias_retraso` en `NULL`; los KPIs recalculan `dias_retraso` también en SQL para los pedidos que conservan la fila pero quedan fuera de KPIs con fecha faltante). Formato `PARQUET`, compresión `SNAPPY`, ubicación `curated/<tabla>/etl_date=<YYYYMMDD>/`.

### Contrato del payload del Endpoint_Datos (`dashboard_<clave>.json`)

```json
{
  "kpi_general": {
    "lead_time_real_prom": 12.09,
    "lead_time_estimado_prom": 13.51,
    "dias_retraso_prom": -1.42,
    "tasa_retraso": 7.81,
    "pedidos_entregados": 96478
  },
  "rutas": [
    {"ruta": "SP -> RJ", "seller_state": "SP", "customer_state": "RJ",
     "pedidos_entregados": 1024, "tasa_retraso": 15.30, "dias_retraso_prom": 2.11,
     "critica": true}
  ],
  "categorias": [
    {"categoria": "health_beauty", "pedidos_entregados": 900,
     "tasa_retraso": 9.90, "dias_retraso_prom": 1.85}
  ],
  "vendedores": [
    {"seller_id": "xxxx", "pedidos_entregados": 42, "tasa_retraso": 33.33}
  ],
  "reviews_por_grupo": {
    "a_tiempo": {"review_score_prom": 4.21, "pedidos": 50000},
    "retraso_1_3": {"review_score_prom": 3.55, "pedidos": 3000},
    "retraso_4_7": {"review_score_prom": 3.10, "pedidos": 1500},
    "retraso_8_mas": {"review_score_prom": 2.65, "pedidos": 900}
  },
  "customer_states": ["SP", "RJ", "MG"],
  "seller_states": ["SP", "MG", "PR"],
  "product_categories": ["health_beauty", "computers_accessories", "furniture_decor"],
  "meta": {"filtros": {"customer_state": null, "product_category": null, "seller_state": null},
            "generado_en": "2024-01-01T00:00:00Z", "cache_key": "nofilter"}
}
```

Listas ordenadas por `tasa_retraso` descendente, limitadas todas al mismo número máximo de elementos (10) en todas las respuestas del Endpoint_Datos. Estado sin resultados: listas `[]` y valores numéricos `null`. Las listas de universo (`customer_states`, `seller_states`, `product_categories`) se incluyen completas en `dashboard__nofilter.json`: sirven tanto para poblar los tres `<select>` del frontend como universos válidos de la validación de filtros en la Lambda; en los payloads filtrados pueden omitirse para ahorrar bytes, pues el frontend los obtiene de la carga inicial.

### Artefactos de caché bajo `athena-results/`

- `kpi_general.json`, `kpi_rutas.json`, `kpi_categorias.json`, `kpi_vendedores.json`, `kpi_reviews.json` (uno por KPI, escritos por el ETL).
- `dashboard__nofilter.json` (payload completo sin filtros, escrito por el ETL).
- `dashboard_<clave>.json` (payloads filtrados, escritos por la Lambda; clave normalizada, p. ej. `customer_state=sp|seller_state=mg`).
- No existen artefactos de universo separados (`universe_states.json`/`universe_categories.json` quedan descartados): las listas `customer_states`, `seller_states` y `product_categories` viajan completas dentro de `dashboard__nofilter.json` y alimentan tanto los tres `<select>` del frontend como la validación de filtros de la Lambda.

### Respuesta del Endpoint_Diagnostico

```json
{"diagnostico": "<texto en español, resumen + 3-5 acciones>"}
```

Errores (ambos endpoints): `{"error": "<mensaje en español>"}` con código 400/404/502 según corresponda.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Las propiedades siguientes se conservan como anclas formales de trazabilidad hacia los requisitos. Para la velocidad del MVP y la frugalidad de créditos no se exige una suite Hypothesis/PBT: cada propiedad se verifica mediante pruebas unitarias pytest de ejemplo sobre los módulos puros (`etl/pure.py`, `app/backend/pure.py`) y verificaciones de integración puntuales contra AWS real, según el mapa que cierra esta sección. Tras el prework y la reflexión de redundancia, las propiedades únicas son:

### Property 1: Limpieza universal de filas de encabezado

*For any* tabla fuente y *for any* conjunto de filas, cada fila se conserva en la Tabla_Curated si y solo si el valor de su primer campo no es igual al nombre de la primera columna del CSV de origen correspondiente; la regla se aplica igual en las 8 fuentes y el conteo de filas excluidas se reporta por tabla.

**Validates: Requirements 1.1, 1.2**

### Property 2: Derivación booleana de pedido_entregado

*For any* fila de pedido, la fila se conserva siempre en la Tabla_Curated de pedidos y el campo derivado `pedido_entregado` es verdadero si y solo si `order_delivered_customer_date` tiene valor no vacío y coercible a `timestamp` (`TRY_CAST(NULLIF(...))` tras stripping de comillas dobles), y falso en caso contrario.

**Validates: Requirements 1.8, 2.10**

### Property 3: Conciliación de conteos cierra a cero

*For any* tabla curated, el conteo de filas devuelto por Athena es igual al número de filas de datos del CSV local en `data/raw/` (excluyendo el encabezado) menos las filas descartadas registradas por el script para esa tabla, con diferencia exactamente 0; para pedidos el conteo es exactamente 99,441.

**Validates: Requirements 1.5, 1.6**

### Property 4: Fórmulas y redondeo de tiempos de entrega

*For any* par de timestamps de compra y entrega/estimación, `lead_time_real_dias` y `lead_time_estimado_dias` son la diferencia en días calendario redondeada a dos decimales, y `dias_retraso` es exactamente la resta de ambos valores ya redondeada a dos decimales; todas las derivaciones usan coerciones nulo-seguras (`regexp_replace` de comillas dobles seguido de `TRY_CAST(NULLIF(...))`), de modo que una fecha o numérico vacío produce `NULL`/falso y nunca un error de cast.

**Validates: Requirements 2.1**

### Property 5: Tasa_Retraso acotada con división por cero definida

*For any* grupo (ruta, categoría o vendedor) con cualquier composición de pedidos entregados, la Tasa_Retraso es un valor en [0, 100] con dos decimales, y cuando el total de pedidos entregados del grupo es 0 la Tasa_Retraso es exactamente 0.

**Validates: Requirements 2.2, 2.3**

### Property 6: Ranking determinista con umbral y desempates

*For any* conjunto de rutas (o de vendedores) con métricas arbitrarias, el resultado incluye solo los grupos con al menos 30 pedidos entregados y Tasa_Retraso estrictamente superior al promedio no ponderado entre los que superan el umbral, ordenado por Tasa_Retraso descendente con desempates por pedidos entregados descendente y luego identificador ascendente; la operación de ranking es idempotente (aplicarla dos veces produce el mismo orden) y coincide con una implementación de referencia ingenua.

**Validates: Requirements 2.4, 2.6**

### Property 7: Partición exhaustiva y disjunta de grupos de retraso con reseña más reciente

*For any* pedido entregado con reseña, el pedido pertenece a exactamente uno de los grupos a tiempo (≤0), 1–3, 4–7 o ≥8 días de retraso, contribuye con un único `review_score` (el de su reseña más reciente) y a ningún pedido sin reseña se le imputa un `review_score`; los pedidos sin reseña permanecen en todos los demás KPIs de SLA.

**Validates: Requirements 2.7, 2.11**

### Property 8: Atribución única pedido-categoría con fallback de traducción

*For any* pedido entregado con cualquier multiconjunto de ítems, el pedido se atribuye a cada categoría distinta presente en sus ítems exactamente una vez por pareja pedido-categoría, y el nombre reportado de cada categoría es su traducción al inglés cuando existe en la tabla de traducción y el valor original de `product_category_name` en caso contrario.

**Validates: Requirements 2.5**

### Property 9: Exclusión parcial por campos faltantes

*For any* pedido entregado, la ausencia de `order_delivered_customer_date` o de `order_estimated_delivery_date` excluye al pedido únicamente de los KPIs de SLA que requieren esas fechas, conservándolo en la Tabla_Curated de pedidos.

**Validates: Requirements 2.10, 1.8**

### Property 10: Prompt del copiloto acotado y completo

*For any* payload válido del Endpoint_Datos, el resumen de KPIs construido tiene una longitud de a lo sumo 4,000 caracteres y contiene los agregados generales, las 5 primeras Rutas_Criticas, 5 categorías y 5 vendedores con mayor Tasa_Retraso, y la caída de `review_score` de los tres grupos de retraso.

**Validates: Requirements 4.1, 7.3**

### Property 11: Validación de filtros rechaza todo valor inválido

*For any* valor de filtro que no corresponde a un estado del cliente, una categoría de producto o un `seller_state` presente en las Tablas_Curated, o que está malformado o vacío, el Endpoint_Datos responde 400 con un mensaje de error en español que identifica el parámetro rechazado, sin ejecutar ninguna consulta en Athena; todo valor del universo válido se acepta. Los universos provienen de las listas `customer_states`/`seller_states`/`product_categories` incluidas en `dashboard__nofilter.json`, y la misma regla de aceptación/rechazo se aplica a los filtros recibidos por `/api/copilot`.

**Validates: Requirements 3.5**

### Property 12: Cache-hit devuelve payload idéntico sin nueva consulta

*For any* combinación de filtros ya calculada (incluida la combinación vacía), una solicitud sucesiva con la misma combinación normalizada devuelve el mismo payload exacto respondiendo desde los resultados materializados bajo `athena-results/`, sin ejecutar ninguna consulta de barrido en Athena; y para toda combinación aceptada de filtros, la respuesta recalcula cada agregado considerando únicamente los pedidos que cumplen simultáneamente todos los filtros recibidos.

**Validates: Requirements 3.1, 7.5**

### Property 13: El diagnóstico refleja los filtros activos

*For any* combinación aceptada de filtros enviada a `/api/copilot` (incluida la combinación vacía), el resumen de KPIs enviado a Bedrock se construye a partir del payload de esa combinación exacta — leído de `dashboard_<clave>.json` si está cacheado, computado una sola vez en caso contrario — con caída a `dashboard__nofilter.json` cuando no se envían filtros o el dato filtrado no está disponible.

**Validates: Requirements 4.1, 3.1**

### Mapa de propiedades a pruebas lean (sin suite PBT)

| Propiedad | Verificación lean que la cubre |
|---|---|
| Property 1 — Limpieza universal de encabezados | Unit U1 + integración I2 |
| Property 2 — `pedido_entregado` | Unit U2 (incluye fecha vacía) |
| Property 3 — Conciliación de conteos | Integración I1 (99,441 pedidos) e I2 |
| Property 4 — Fórmulas, redondeo y coerciones nulo-seguras | Unit U2 y U6 |
| Property 5 — Tasa_Retraso acotada, división por cero = 0 | Unit U2 |
| Property 6 — Ranking determinista con umbral/desempates | Unit U2 |
| Property 7 — Partición de grupos de retraso y reseña más reciente | Unit U2 |
| Property 8 — Atribución única pedido-categoría con fallback | Unit U2 + integración I4 |
| Property 9 — Exclusión parcial por campos faltantes | Unit U2 |
| Property 10 — Prompt acotado y completo | Unit U3 (límite de 4,000 caracteres) |
| Property 11 — Validación de filtros | Unit U4 |
| Property 12 — Cache-hit idéntico sin nueva consulta | Unit U5 + integración I4 |
| Property 13 — Diagnóstico con filtros activos | Unit U3/U5 + integración I6 |

## Error Handling

- **ETL**: fallo al leer una Tabla_Raw, escribir en `curated/`, registrar en Glue o ejecutar Athena → excepción con mensaje en español citando tabla y paso, salida con código distinto de cero, y ninguna Tabla_Curated parcialmente registrada (el registro Glue ocurre tras la escritura completa; los artefactos KPI se escriben solo tras recuperar resultados completos). Fallo de una consulta KPI → se registra la consulta fallida y se aborta sin escribir resultados parciales bajo `athena-results/`.
- **Endpoint_Datos**: filtro inválido/malformado/vacío → 400 con mensaje en español citando el parámetro, sin ejecutar Athena; fallo o timeout (30 s) de Athena → 502 con mensaje en español, sin datos parciales y sin reintentos; combinación sin resultados → 200 con listas vacías y KPI ausentes; ruta desconocida → 404 en español; toda respuesta incluye cabeceras CORS.
- **Endpoint_Diagnostico**: filtro inválido/malformado/vacío en `/api/copilot` → 400 con mensaje en español citando el parámetro, sin invocar Bedrock; throttling, error de servicio, timeout (25 s) o respuesta vacía de Bedrock → 502 con mensaje en español, una única invocación y sin afectar al Endpoint_Datos; respuesta mayor a 300 palabras → se devuelve tal cual sin error.
- **Dashboard_Web**: error o indisponibilidad del Endpoint_Datos → mensaje de error en español en la propia página conservando la última vista de gráficos correcta; error del Endpoint_Diagnostico → mensaje en español manteniendo gráficos y filtros operativos sin recargar; filtros sin resultados → mensaje de vacío manteniendo controles operativos.
- **Amplify**: fallo de reconstrucción → la última versión publicada correctamente permanece en la misma URL.
- **README**: ausencia del diagrama o referencia rota → el resto del README sigue renderizándose con una nota textual de la ausencia.

## Testing Strategy

Enfoque lean orientado a la velocidad del MVP y la frugalidad de créditos: pruebas unitarias pytest de ejemplo sobre los módulos puros y verificaciones de integración puntuales contra AWS real. No se usa Hypothesis/PBT; la cobertura de las antiguas propiedades de corrección queda asegurada por el mapa de la sección Correctness Properties.

**Pruebas unitarias (pytest, ejemplo-based, sobre `etl/pure.py` y `app/backend/pure.py`)**:

- U1 — Limpieza de encabezados: filas cuyo primer campo iguala el nombre de la primera columna se excluyen, las demás se conservan, y el contador de exclusiones se reporta por tabla (Req 1.1, 1.2).
- U2 — Campos derivados y fórmulas: `pedido_entregado` ante fecha vacía/no vacía; lead times y `dias_retraso` con redondeo a 2 decimales y caso de fecha vacía (fila conservada, derivados `NULL`); Tasa_Retraso dentro de [0,100] y grupo con 0 pedidos → 0; ranking de rutas/vendedores con umbral ≥30, orden y desempates sobre ejemplos fijos; partición exhaustiva y disjunta de grupos de retraso con selección de la reseña más reciente; atribución única pedido-categoría con fallback de traducción; pedidos sin fecha estimada/entrega conservados en la tabla y excluidos solo de los KPIs que las requieren (Req 1.8, 2.1–2.7, 2.10, 2.11).
- U3 — Resumen del copiloto: `build_kpi_summary(payload, filters)` incluye agregados generales, tops 5 y caída de `review_score`, anota los filtros activos y cabe siempre en 4,000 caracteres (Req 4.1, 7.3).
- U4 — Validación de filtros: acepta valores presentes en las listas `customer_states`/`seller_states`/`product_categories` del payload y rechaza vacíos, malformados y fuera de universo con mensaje en español citando el parámetro, tanto para dashboard como para copilot (Req 3.5).
- U5 — Normalización de clave de caché: sin filtros → sufijo `__nofilter`; con filtros → orden canónico de parámetros, valores en minúsculas sin espacios, unión con `|`; idempotente ante permutaciones del mismo conjunto de filtros (Req 7.5).
- U6 — Coerciones SQL robustas: las expresiones emitidas aplican `regexp_replace(<col>, '"', '')` y `TRY_CAST(NULLIF(<col>, '') AS <tipo>)` en columnas de fecha/timestamp y numéricas, de modo que valores entrecomillados y fechas vacías del CSV raw producen valor limpio/`NULL` y nunca errores de cast (Req 1.3).

**Verificaciones de integración (contra AWS real, ejecuciones puntuales)**:

- I1 — `SELECT COUNT(*) FROM curated_orders` devuelve exactamente 99,441 y no existe ninguna fila con `order_id = 'order_id'` (Req 1.1, 1.5).
- I2 — Conciliación de conteos por tabla contra las filas de los CSV locales menos exclusiones registradas por el script, diferencia 0 (Req 1.2, 1.6).
- I3 — Registro Glue: tablas `curated_<tabla>` presentes en `olist_sla_db` con columnas/tipos/localización correctos y Parquet comprimido bajo `curated/` (Req 1.3, 1.4).
- I4 — Determinismo de artefactos: reejecutar el paso de KPIs (`python etl/build_curated.py --only-kpis`) reproduce los mismos valores en `kpi_*.json` y `dashboard__nofilter.json`, incluida la presencia de las listas de universo (Req 2.8, 7.5).
- I5 — Function URL `/api/dashboard` con y sin filtros responde 200 en <30 s; el payload sin filtros incluye `customer_states`, `seller_states` y `product_categories`; una combinación sin resultados responde 200 con listas `[]` y KPI ausentes sin error (Req 3.1–3.4).
- I6 — `/api/copilot` con y sin filtros devuelve un diagnóstico íntegramente en español con resumen y 3–5 acciones en <30 s, respondiendo a la combinación de filtros enviada (Req 4.1, 4.3).
- I7 — Bitácora Athena: número total de consultas y bytes escaneados por consulta en cada ejecución completa, y Tablas_Raw escaneadas como máximo una vez por tabla (Req 7.4, 7.6).

**Aceptación manual del frontend (checklist breve)**:

- Carga inicial <40 s con vista general de KPIs, cuatro gráficos con títulos en español y los tres `<select>` poblados desde las listas del payload (Req 5.1, 5.3); aplicar/cambiar filtros con indicador de carga y actualización de gráficos <40 s (Req 5.2); botón de copiloto con indicador <1 s, deshabilitado durante la solicitud y diagnóstico dentro de la propia página (Req 4.5, 5.4); mensajes de vacío y de error en español conservando filtros y gráficos operativos (Req 5.5, 5.7, 5.8); existencia de `docs/architecture.png`, nodos/servicios anotados y ruta relativa resuelta en el README con estructura de carpetas e instrucciones de ETL y publicación (Req 6.1–6.6); reconstrucción de Amplify desde main en <15 min conservando la última versión buena ante fallo (Req 5.6, 5.9); inventario de que el despliegue usa únicamente los seis servicios serverless (Req 7.1, 7.2).

## Trazabilidad de requisitos a componentes de diseño

| Requisito | Componentes de diseño que lo satisfacen |
|---|---|
| 1. Limpieza y tablas curated | Pipeline_ETL (sección Componentes 1: `etl/build_curated.py` + `etl/pure.py`) con limpieza de comillas dobles y coerciones `TRY_CAST(NULLIF(...))`, modelo curated y registro Glue (sección 2), `sql/01_create_tables.sql`; pruebas U1, U2, U6, I1–I3 (Properties 1–3, 9) |
| 2. KPIs de SLA en Athena | Catálogo de consultas KPI (sección 3) con reglas SQL nulo-seguras, `sql/02_kpi_queries.sql`, artefactos `kpi_*.json`; pruebas U2, I4 (Properties 4–9) |
| 3. Endpoint de datos | Lambda_API (sección 4: `app/backend/lambda_api.py` + `app/backend/pure.py`) con Function URL y enrutamiento `/api/dashboard`, caché `dashboard_<clave>.json` bajo `athena-results/`, universos dentro del payload sin filtros; pruebas U4, U5, I5 (Properties 11–12) |
| 4. Endpoint de diagnóstico con Bedrock | Bedrock_Copilot (sección 5) con contexto filtrado, Converse API y `BEDROCK_MODEL_ID` (por defecto `us.amazon.nova-micro-v1:0`); pruebas U3, I6 (Properties 10, 13) |
| 5. Dashboard en Amplify | Dashboard_Web (sección 6) en `app/frontend/` sin build, con selects poblados desde las listas del payload y copiloto que envía los filtros activos, publicación Amplify (sección 8); checklist manual de aceptación |
| 6. Diagrama de arquitectura | Diagrama_Arquitectura (sección 7) `docs/architecture.png` + README con ruta relativa; checklist manual |
| 7. Restricciones serverless y costo | Decisiones D1–D10, permisos IAM (sección 9) incluida lectura de `curated/*` y ARNs Bedrock us-east-2 + foundation-model, contención de costos (sección 10), despliegue con `app/backend/deploy.py`; pruebas I7 y checklist manual (Properties 10, 12) |
