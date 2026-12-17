# Лабораторна 3: обробка даних IoT-сенсорів serverless-засобами (AWS)

Емулятор датчиків надсилає вимірювання на публічний HTTP-приймач. Приймач кладе їх у чергу, функції
з черги обробляють дані та записують у PostgreSQL і DynamoDB, а окрема функція віддає історію датчика.
Камера завантажує знімки напряму в S3.

## Архітектура

```
Емулятор ──POST /measurements──> API Gateway ──> λ ingest ──> SQS ──> λ process ──> PostgreSQL (RDS)
   │                                                           └─3 невдачі─> DLQ     └──> DynamoDB
   ├──POST /uploads──> λ upload_url (presigned URL)
   └──PUT image ─────────────────────────────────────────────────────────> S3
GET /sensors/{id}/history ──> API Gateway ──> λ history ──> PostgreSQL | DynamoDB (+ S3 для камери)
```

Схему й опис компонентів див. у [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Публічна адреса приймача

```
https://6719wxlqej.execute-api.eu-north-1.amazonaws.com/measurements
```

(діє, поки інфраструктура не видалена; актуальну адресу дає `terraform output api_base_url`).
Ключ доступу в заголовку `x-api-key` видає `terraform output -raw api_key`, у репозиторії його немає.

## Структура проєкту

```
lab3/
├── emulator/      емулятор датчиків (Python, Dockerfile, README із запуском), local_receiver.py для перевірки без хмари
├── functions/     код функцій: app.py (authorizer, ingest, upload_url, process, history),
│                  processing.py (правила), db.py (PostgreSQL), build.sh (збірка пакета)
├── scripts/       check.py: показує наповнення бази через API
├── terraform/     уся інфраструктура: API, черга, функції, бази, S3
└── docs/          ARCHITECTURE, INGEST, PROCESSING, DATA, DLQ, NOSQL, BLOB + скріни в img/
```

## Як розгорнути

```
functions/build.sh
cd terraform
terraform init
terraform apply
```

Пакет функцій збирається окремо і підхоплюється Terraform. Створює все `terraform apply`, ~10 хвилин
(найдовше RDS). Таблиця в базі створюється функцією при першому підключенні.

## Як запустити емулятор

```
export API_BASE_URL=$(terraform -chdir=terraform output -raw api_base_url)
export API_KEY=$(terraform -chdir=terraform output -raw api_key)
docker build -t iot-emulator emulator
docker run --rm -e API_BASE_URL -e API_KEY -e DURATION_S=300 -e CAMERA_INTERVAL_S=15 iot-emulator
```

Параметри (інтервали 20–100 мс, камера) описано в [emulator/README.md](emulator/README.md).

## Перевірка

```
aws logs tail /aws/lambda/cloud-lab3-processor --follow          # обробка в реальному часі
API_BASE_URL=... API_KEY=... python scripts/check.py 5           # скільки рядків у базі
curl -H "x-api-key: <ключ>" "$API_BASE_URL/sensors/temp-001/history?limit=5"
```

## Результат прогону

Емулятор, 2 хв, три датчики з інтервалами 50/70/100 мс і камера раз на 15 с:

![емулятор](docs/img/emulator.png)

У базі стільки ж рядків, скільки надіслано, а затримка від черги до бази близько 0,4 с:

![наповнення бази](docs/img/data.png)

Усі п'ять функцій і налаштування тригера від черги:

![lambda](docs/img/lambda.png)

Скріни по кожному завданню — у документах: [INGEST](docs/INGEST.md), [PROCESSING](docs/PROCESSING.md),
[DATA](docs/DATA.md), [DLQ](docs/DLQ.md), [NOSQL](docs/NOSQL.md), [BLOB](docs/BLOB.md).

## Видалення ресурсів

Після здачі обов'язково: `terraform destroy` у папці `terraform/` (видалення функцій у VPC може тривати 10–20 хвилин).
