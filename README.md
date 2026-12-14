# Olist SLA Intelligence — Plataforma Serverless de Analítica Logística e IA en AWS

**Reto 2: Inteligencia de Datos** | **Autor:** Mark Roderick Rodriguez Rosales (`AIMarkDOC`)  
**Demo en vivo (AWS Amplify):** https://olist-sla-intelligence-aws.amplify.app  
**API Serverless (AWS Lambda Function URL):** `https://4457tvmxfrqcxsleeg2h24yy5y0dilmc.lambda-url.us-east-2.on.aws/`  
**Región AWS:** `us-east-2` (Ohio)

---

## 1. Problema de negocio

En operaciones de e-commerce y marketplaces como **Olist** (Brasil), los retrasos en la entrega impactan directamente la satisfacción del cliente (`review_score`), mientras que los plazos estimados excesivamente conservadores reducen la conversión. Este proyecto implementa una plataforma **100% serverless en AWS** que permite a gerencia y equipos de operaciones:

* Monitorear el cumplimiento de SLA (`lead time` real vs. estimado y tasa de retraso) sobre **96,476 pedidos entregados**.
* Filtrar en tiempo real por **estado del cliente (UF)**, **estado del vendedor (UF)** y **categoría de producto**.
* Identificar rutas críticas, categorías problemáticas, vendedores con mayor incumplimiento y la caída cuantitativa del `review_score`.
* Generar un **diagnóstico ejecutivo y plan de acciones priorizado en español** mediante **Amazon Bedrock (Amazon Nova Micro)** sobre la vista exacta que el usuario está analizando.

---

## 2. Arquitectura Serverless en AWS

```mermaid
flowchart LR
    subgraph DataLayer["1. Data Lake & Analítica SQL"]
        S3[("Amazon S3<br/>8 Tablas Parquet + Caché JSON")]
        Glue["AWS Glue Data Catalog"]
        Athena["Amazon Athena<br/>Consultas SQL Serverless"]
        S3 <--> Glue
        Glue --> Athena
        S3 <--> Athena
    end

    subgraph ComputeAI["2. API Backend & IA Generativa (us-east-2)"]
        Lambda["AWS Lambda (Python / Boto3)<br/>Function URL: /api/dashboard y /api/copilot"]
        Bedrock["Amazon Bedrock<br/>Amazon Nova Micro"]
        Lambda <--> S3
        Lambda <--> Athena
        Lambda <--> Bedrock
    end

    subgraph Presentation["3. Capa de Presentación"]
        Amplify["AWS Amplify Hosting<br/>HTML / CSS / JS Vanilla + Chart.js"]
        User(("Gerencia / Operaciones SLA"))
        User <--> Amplify
        Amplify <--> Lambda
    end