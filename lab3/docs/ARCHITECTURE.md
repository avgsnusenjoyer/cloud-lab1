# Архітектура

```mermaid
flowchart LR
    subgraph Local[Локально]
      E[Емулятор: 3 датчики + камера<br/>Docker]
    end
    subgraph AWS
      GW[API Gateway HTTP API<br/>+ authorizer x-api-key]
      I[λ ingest]
      U[λ upload_url]
      Q[(SQS measurements)]
      DLQ[(SQS DLQ)]
      P[λ process<br/>тригер черги]
      H[λ history]
      DB[(RDS PostgreSQL<br/>measurements)]
      D[(DynamoDB<br/>сирі дані)]
      S3[(S3<br/>знімки камери)]
      L[CloudWatch Logs]
    end
    E -->|POST /measurements| GW --> I --> Q --> P
    Q -.3 невдачі.-> DLQ
    P --> DB
    P --> D
    E -->|POST /uploads| GW --> U
    E -->|PUT presigned URL| S3
    GW -->|GET /sensors/id/history| H
    H --> DB
    H --> D
    H -.presigned GET.-> S3
    I -.-> L
    P -.-> L
```

| Компонент | Сервіс AWS | Роль |
|---|---|---|
| Емулятор | (локально, Docker) | генерує вимірювання трьох датчиків і знімки камери |
| Шлюз | API Gateway (HTTP API) | публічна адреса, маршрути, обмеження частоти (200 req/s) |
| Авторизатор | Lambda `authorizer` | перевіряє `x-api-key`, рішення кешується на 5 хвилин |
| Приймач `ingest` | Lambda | перевіряє формат, кладе в чергу, відповідає 202/400 |
| Черга | SQS `measurements` + DLQ | буфер між приймачем і обробкою, повторна доставка, dead-letter після 3 спроб |
| Обробник `process` | Lambda, тригер SQS (пакет 10, до 2 паралельно) | правила за типом датчика, ідемпотентний запис у дві бази |
| Історія `history` | Lambda | `GET /sensors/{sensor_id}/history` |
| БД | RDS PostgreSQL 16 (`db.t4g.micro`) | таблиця `measurements` + індекс |
| Сирі дані | DynamoDB (on-demand) | кожне повідомлення як є, ключі `sensor_id` + `measured_at` |
| Знімки | S3 + Lambda `upload_url` | приватний бакет, доступ через presigned URL |
| Журнали | CloudWatch Logs | логи функцій і API |

Усі хмарні ресурси описані в `terraform/`. Код функцій лежить у `functions/`, `build.sh` збирає пакет,
який Terraform завантажує в усі п'ять функцій (в кожної свій handler).

**Мережа.** RDS і функції, яким потрібна база (`process`, `history`), живуть у приватних підмережах
VPC без NAT і інтернет-шлюзу. До DynamoDB і S3 вони ходять через безкоштовні gateway endpoints.
Решта функцій працює поза VPC.

**Секрети.** Ключ API і пароль бази генерує Terraform (`random_password`), вони лежать лише у state
і в змінних середовища функцій. У репозиторії їх немає.

Докладніше: [INGEST.md](INGEST.md), [PROCESSING.md](PROCESSING.md), [DATA.md](DATA.md),
[DLQ.md](DLQ.md), [NOSQL.md](NOSQL.md), [BLOB.md](BLOB.md).

## Вартість 1 млн повідомлень

Грубо, за цінами `eu-north-1` без free tier: API Gateway $1.00 + Lambda ingest ≈ $0.30 + SQS ≈ $0.50 +
Lambda process (пакети по 10) ≈ $0.12 + DynamoDB ≈ $0.63 ≈ **$2.6**. Окремо RDS `db.t4g.micro`
≈ $12 на місяць незалежно від навантаження, тому після здачі все видаляємо.
