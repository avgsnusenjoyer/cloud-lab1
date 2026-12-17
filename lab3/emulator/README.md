# Емулятор датчиків

Три датчики і камера:

| датчик | тип | одиниця | інтервал (env) |
|---|---|---|---|
| `temp-001` | temperature | C | `TEMPERATURE_INTERVAL_MS`, за замовч. 50 |
| `hum-001` | humidity | % | `HUMIDITY_INTERVAL_MS`, 70 |
| `light-001` | illuminance | lx | `ILLUMINANCE_INTERVAL_MS`, 100 |
| `cam-001` | camera | bytes | `CAMERA_INTERVAL_S`, 0 = вимкнено |

Інтервал для звичайних датчиків — 20–100 мс, для камери — 10–30 с. Інше значення емулятор не прийме.
Адреса і ключ задаються в `API_BASE_URL` і `API_KEY` (приклад у `.env.example`).
Кожне вимірювання йде окремим `POST /measurements`. Значення — випадкове блукання, і зрідка
трапляється стрибок, щоб обробнику було що позначити як аномалію. При 429/5xx емулятор повторює
запит до 5 разів. Кожні `LOG_EVERY_S` секунд у лог пишеться, скільки надіслано і скільки помилок.

## Запуск

```bash
cp .env.example .env        # вписати API_BASE_URL і API_KEY

# python
pip install -r requirements.txt
python emulator.py

# docker
docker build -t iot-emulator .
docker run --rm --env-file .env iot-emulator
```

Без хмари можна перевірити на локальному приймачі, який має ті самі відповіді, що й справжній (202/400/403):

```bash
API_KEY=dev-key python local_receiver.py 8080
API_BASE_URL=http://127.0.0.1:8080 API_KEY=dev-key DURATION_S=15 python emulator.py
```

## Лог

Локальний приймач, інтервал температури 20 мс:

```
INFO stats t=4s total sent=302 errors=0 (74.9 msg/s) | temp-001: sent=202 errors=0 | hum-001: sent=58 errors=0 | light-001: sent=41 errors=0 | cam-001: sent=1 errors=0
INFO FINAL t=12s total sent=893 errors=0 (74.4 msg/s) | temp-001: sent=599 errors=0 | hum-001: sent=172 errors=0 | light-001: sent=120 errors=0 | cam-001: sent=2 errors=0
```

Хмара, 2 хв (скрін — у [README](../README.md)):

```
INFO FINAL t=120s total sent=5323 errors=0 (44.3 msg/s) | temp-001: sent=2400 errors=0 retries=22 | hum-001: sent=1715 errors=0 retries=13 | light-001: sent=1200 errors=0 retries=11 | cam-001: sent=8 errors=0 retries=0
```

З неправильним ключем усі запити рахуються як помилки:

```
WARNING hum-001: HTTP 403 {"message": "Forbidden"}
INFO FINAL t=2s total sent=0 errors=89 ...
```
