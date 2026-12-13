import io
import json
import time
import zipfile
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "us-east-2"
ACCOUNT_ID = "464642803087"
BUCKET = "olist-sla-datalake-464642803087"
DATABASE = "olist_sla_db"
ROLE_NAME = "olist-sla-lambda-role"
FUNCTION_NAME = "olist-sla-api"
BEDROCK_MODEL_ID = "us.amazon.nova-micro-v1:0"

LAMBDA_FILE = Path(__file__).resolve().parent / "lambda_api.py"


def build_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(LAMBDA_FILE, arcname="lambda_api.py")
    return buf.getvalue()


def ensure_iam_role(iam) -> str:
    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }

    created = False
    try:
        role_arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
        print(f"  [OK] Rol IAM existente: {role_arn}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchEntity":
            raise
        role_arn = iam.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description="Rol serverless para Olist SLA API (S3, Glue, Athena, Bedrock)",
        )["Role"]["Arn"]
        created = True
        print(f"  [OK] Rol IAM creado: {role_arn}")

    iam.attach_role_policy(
        RoleName=ROLE_NAME,
        PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
    )

    inline_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "S3ListBucket",
                "Effect": "Allow",
                "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                "Resource": f"arn:aws:s3:::{BUCKET}",
            },
            {
                "Sid": "S3ReadCuratedAndResults",
                "Effect": "Allow",
                "Action": ["s3:GetObject"],
                "Resource": [
                    f"arn:aws:s3:::{BUCKET}/curated/*",
                    f"arn:aws:s3:::{BUCKET}/athena-results/*",
                ],
            },
            {
                "Sid": "S3WriteAthenaResults",
                "Effect": "Allow",
                "Action": ["s3:PutObject"],
                "Resource": f"arn:aws:s3:::{BUCKET}/athena-results/*",
            },
            {
                "Sid": "GlueCatalogRead",
                "Effect": "Allow",
                "Action": ["glue:GetDatabase", "glue:GetTable", "glue:GetTables", "glue:GetPartitions"],
                "Resource": [
                    f"arn:aws:glue:{REGION}:{ACCOUNT_ID}:catalog",
                    f"arn:aws:glue:{REGION}:{ACCOUNT_ID}:database/{DATABASE}",
                    f"arn:aws:glue:{REGION}:{ACCOUNT_ID}:table/{DATABASE}/*",
                ],
            },
            {
                "Sid": "AthenaQueryCurated",
                "Effect": "Allow",
                "Action": [
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:GetWorkGroup",
                    "athena:StopQueryExecution",
                ],
                "Resource": "*",
            },
            {
                "Sid": "BedrockConverseNovaMicro",
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                "Resource": [
                    f"arn:aws:bedrock:{REGION}:{ACCOUNT_ID}:inference-profile/{BEDROCK_MODEL_ID}",
                    "arn:aws:bedrock:*::foundation-model/amazon.nova-micro-v1:0",
                ],
            },
        ],
    }

    iam.put_role_policy(
        RoleName=ROLE_NAME,
        PolicyName="olist-sla-lambda-policy",
        PolicyDocument=json.dumps(inline_policy),
    )
    print("  [OK] Políticas IAM adjuntadas (S3 curated/athena-results, Glue, Athena, Bedrock)")

    if created:
        print("  Esperando 10 s a la propagación del rol IAM...")
        time.sleep(10)

    return role_arn


def wait_lambda_ready(lam):
    for _ in range(30):
        cfg = lam.get_function_configuration(FunctionName=FUNCTION_NAME)
        state = cfg.get("State", "Active")
        update = cfg.get("LastUpdateStatus", "Successful")
        if state == "Active" and update == "Successful":
            return
        if update == "Failed":
            raise RuntimeError(f"Error actualizando Lambda: {cfg.get('LastUpdateStatusReason')}")
        time.sleep(1.5)


def ensure_lambda(lam, role_arn: str, zip_bytes: bytes):
    env_vars = {
        "BUCKET": BUCKET,
        "DATABASE": DATABASE,
        "BEDROCK_MODEL_ID": BEDROCK_MODEL_ID,
        "S3_PREFIX_ATHENA_RESULTS": "athena-results",
        "MAX_PROMPT_CHARS": "4000",
    }

    try:
        lam.get_function(FunctionName=FUNCTION_NAME)
        lam.update_function_code(FunctionName=FUNCTION_NAME, ZipFile=zip_bytes)
        wait_lambda_ready(lam)
        lam.update_function_configuration(
            FunctionName=FUNCTION_NAME,
            Role=role_arn,
            Runtime="python3.12",
            Handler="lambda_api.lambda_handler",
            Timeout=30,
            MemorySize=512,
            Environment={"Variables": env_vars},
        )
        wait_lambda_ready(lam)
        print(f"  [OK] Función Lambda actualizada: {FUNCTION_NAME}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        lam.create_function(
            FunctionName=FUNCTION_NAME,
            Runtime="python3.12",
            Role=role_arn,
            Handler="lambda_api.lambda_handler",
            Code={"ZipFile": zip_bytes},
            Description="API serverless Olist SLA (Dashboard + Bedrock Copilot)",
            Timeout=30,
            MemorySize=512,
            Environment={"Variables": env_vars},
        )
        wait_lambda_ready(lam)
        print(f"  [OK] Función Lambda creada: {FUNCTION_NAME}")


def ensure_function_url(lam) -> str:
    cors_cfg = {
        "AllowOrigins": ["*"],
        "AllowMethods": ["GET", "POST"],
        "AllowHeaders": ["content-type"],
    }
    try:
        url = lam.update_function_url_config(
            FunctionName=FUNCTION_NAME,
            AuthType="NONE",
            Cors=cors_cfg,
        )["FunctionUrl"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        url = lam.create_function_url_config(
            FunctionName=FUNCTION_NAME,
            AuthType="NONE",
            Cors=cors_cfg,
        )["FunctionUrl"]

    for sid, kwargs in [
        (
            "PublicFunctionUrlInvokeUrl",
            {"Action": "lambda:InvokeFunctionUrl", "Principal": "*", "FunctionUrlAuthType": "NONE"},
        ),
        (
            "PublicFunctionUrlInvokeFn",
            {"Action": "lambda:InvokeFunction", "Principal": "*", "InvokedViaFunctionUrl": True},
        ),
    ]:
        try:
            lam.add_permission(FunctionName=FUNCTION_NAME, StatementId=sid, **kwargs)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceConflictException":
                raise

    print(f"  [OK] Lambda Function URL lista: {url}")
    return url


def main():
    print("=== Desplegando Backend Serverless en AWS (us-east-2) ===")
    iam = boto3.client("iam", region_name=REGION)
    lam = boto3.client("lambda", region_name=REGION)

    role_arn = ensure_iam_role(iam)
    zip_bytes = build_zip_bytes()
    ensure_lambda(lam, role_arn, zip_bytes)
    url = ensure_function_url(lam)

    print("\n=== ¡Despliegue completado! ===")
    print(f"URL pública: {url}")
    print("\nPrueba rápida:")
    print(f'  curl.exe -s "{url}api/dashboard"')
    print(f'  curl.exe -s -X POST "{url}api/copilot" -H "Content-Type: application/json" -d "{{}}"')


if __name__ == "__main__":
    main()