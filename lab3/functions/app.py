"""All Lambda handlers of the lab. Terraform points every function to one of them:

  authorizer  - checks x-api-key for API Gateway
  ingest      - POST /measurements: validate and put into SQS
  upload_url  - POST /uploads: presigned PUT URL for a camera image (bonus 7)
  process     - SQS trigger: rules for sensor_type, write to PostgreSQL and DynamoDB
  history     - GET /sensors/{sensor_id}/history
"""

import base64
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

import db
from processing import UnprocessableMessage, process_value

REGION = os.environ.get("AWS_REGION", "eu-north-1")
SENSOR_TYPES = ("temperature", "humidity", "illuminance", "camera")

# clients are created once per Lambda instance, not on every call
s3 = boto3.client("s3", region_name=REGION, endpoint_url=f"https://s3.{REGION}.amazonaws.com",
                  config=Config(signature_version="s3v4"))
sqs = boto3.client("sqs")
raw_table = boto3.resource("dynamodb").Table(os.environ.get("RAW_TABLE", "unused"))


# ---------- helpers ----------

def log(event, **fields):
    print(json.dumps({"event": event, **fields}, default=str))


def response(status, body):
    to_json = lambda o: float(o) if isinstance(o, Decimal) else str(o)  # noqa: E731
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(body, default=to_json, ensure_ascii=False)}


def read_body(event):
    body = event.get("body") or ""
    return base64.b64decode(body).decode() if event.get("isBase64Encoded") else body


def parse_time(value):
    ts = datetime.fromisoformat(value)
    if ts.utcoffset() is None:
        raise ValueError("no timezone")
    return ts.astimezone(timezone.utc)


def iso(ts):
    """2026-12-17T21:07:44.674Z - same length always, so string order == time order."""
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate(body):
    if not isinstance(body, dict):
        return ["body must be a JSON object"]
    errors = []
    if not isinstance(body.get("sensor_id"), str) or not 0 < len(body["sensor_id"]) <= 64:
        errors.append("sensor_id: required string, up to 64 chars")
    if body.get("sensor_type") not in SENSOR_TYPES:
        errors.append(f"sensor_type: must be one of {list(SENSOR_TYPES)}")
    if not is_number(body.get("value")):
        errors.append("value: required number")
    if not isinstance(body.get("unit"), str) or not body["unit"]:
        errors.append("unit: required string")
    loc = body.get("location")
    if not (isinstance(loc, dict) and is_number(loc.get("lat")) and is_number(loc.get("lon"))
            and -90 <= loc["lat"] <= 90 and -180 <= loc["lon"] <= 180):
        errors.append("location: object with numeric lat and lon required")
    try:
        parse_time(body.get("measured_at"))
    except (TypeError, ValueError):
        errors.append("measured_at: ISO 8601 timestamp in UTC required")
    if body.get("sensor_type") == "camera" and not str(body.get("object_key", "")).startswith("camera/"):
        errors.append("object_key: required for camera")
    return errors


# ---------- API Gateway ----------

def authorizer(event, _context):
    supplied = (event.get("headers") or {}).get("x-api-key", "")
    return {"isAuthorized": hmac.compare_digest(supplied.encode(), os.environ["API_KEY"].encode())}


def ingest(event, _context):
    raw = read_body(event)
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return response(400, {"error": "validation_failed", "details": ["body must be valid JSON"]})
    errors = validate(body)
    if errors:
        return response(400, {"error": "validation_failed", "details": errors})

    # no processing here: put the message into the queue as it came and answer right away
    result = sqs.send_message(
        QueueUrl=os.environ["QUEUE_URL"], MessageBody=raw,
        MessageAttributes={"sensor_type": {"DataType": "String", "StringValue": body["sensor_type"]}},
    )
    return response(202, {"message_id": result["MessageId"], "status": "queued"})


def upload_url(event, _context):
    try:
        body = json.loads(read_body(event) or "{}")
    except json.JSONDecodeError:
        body = {}
    sensor_id = str(body.get("sensor_id", ""))
    if not sensor_id.replace("-", "").replace("_", "").isalnum() or len(sensor_id) > 64:
        return response(400, {"error": "validation_failed", "details": ["sensor_id: [A-Za-z0-9_-], up to 64"]})

    now = datetime.now(timezone.utc)
    key = f"camera/{sensor_id}/{now:%Y/%m/%d}/{now:%H%M%S}-{uuid.uuid4().hex[:8]}.png"
    url = s3.generate_presigned_url(
        "put_object", Params={"Bucket": os.environ["BUCKET_NAME"], "Key": key, "ContentType": "image/png"},
        ExpiresIn=300,
    )
    return response(200, {"upload_url": url, "object_key": key, "expires_in": 300})


# ---------- SQS -> processing ----------

# last reading of every sensor seen by this instance: sensor_id -> (measured_at, value_si, is_anomaly)
_last = {}


def previous_value(sensor_id, measured_at):
    """Value to compare with. None if there is no previous reading or it was an anomaly itself
    (one spike should not make the next normal reading look like a jump)."""
    cached = _last.get(sensor_id)
    if cached and cached[0] < measured_at:
        value, was_anomaly = cached[1], cached[2]
    else:
        rows = db.run(db.PREVIOUS, sensor_id=sensor_id, measured_at=measured_at)
        if not rows:
            return None
        value, was_anomaly = rows[0]
    return None if was_anomaly else value


def save_raw(msg, message_id, received_at, raw):
    """Bonus 6: raw message in DynamoDB. Same key -> same item, so a repeat is harmless."""
    item = {
        "sensor_id": msg["sensor_id"], "measured_at": iso(parse_time(msg["measured_at"])),
        "sensor_type": msg["sensor_type"], "value": Decimal(str(msg["value"])), "unit": msg["unit"],
        "location": {k: Decimal(str(v)) for k, v in msg["location"].items()},
        "message_id": message_id, "received_at": iso(received_at), "raw": raw,
    }
    if msg.get("object_key"):
        item["object_key"] = msg["object_key"]
    raw_table.put_item(Item=item)


def handle_message(record):
    message_id = record["messageId"]
    received_at = datetime.fromtimestamp(int(record["attributes"]["SentTimestamp"]) / 1000, tz=timezone.utc)
    try:
        msg = json.loads(record["body"])
    except json.JSONDecodeError as exc:
        raise UnprocessableMessage("body is not valid JSON") from exc
    errors = validate(msg)
    if errors:
        raise UnprocessableMessage("; ".join(errors))

    save_raw(msg, message_id, received_at, record["body"])
    measured_at = parse_time(msg["measured_at"])
    value, previous = float(msg["value"]), None

    if msg["sensor_type"] == "camera":
        try:  # the image must really be in S3; take its size from S3, not from the message
            value = float(s3.head_object(Bucket=os.environ["BUCKET_NAME"], Key=msg["object_key"])["ContentLength"])
        except ClientError as exc:
            raise UnprocessableMessage(f"object {msg['object_key']} not found") from exc
    else:
        previous = previous_value(msg["sensor_id"], measured_at)

    r = process_value(msg["sensor_type"], value, msg["unit"], previous)
    inserted = db.run(
        db.INSERT, message_id=message_id, sensor_id=msg["sensor_id"], sensor_type=msg["sensor_type"],
        value=float(msg["value"]), unit=msg["unit"], value_si=r.value_si, unit_si=r.unit_si,
        delta=r.delta, is_anomaly=r.is_anomaly, anomaly_reason=r.anomaly_reason,
        lat=float(msg["location"]["lat"]), lon=float(msg["location"]["lon"]),
        object_key=msg.get("object_key"), measured_at=measured_at, received_at=received_at,
    )
    if _last.get(msg["sensor_id"], (measured_at,))[0] <= measured_at:
        _last[msg["sensor_id"]] = (measured_at, r.value_si, r.is_anomaly)

    if not inserted:
        log("duplicate_skipped", message_id=message_id, sensor_id=msg["sensor_id"], measured_at=msg["measured_at"])
    elif r.is_anomaly:
        log("anomaly", sensor_id=msg["sensor_id"], value_si=r.value_si, reason=r.anomaly_reason)


def process(event, _context):
    """Returns only failed messages: the rest of the batch is deleted from the queue,
    failed ones come back after the visibility timeout and go to the DLQ after 3 tries."""
    records = event.get("Records", [])
    failed = []
    for record in records:
        try:
            handle_message(record)
        except UnprocessableMessage as exc:
            failed.append(record["messageId"])
            log("unprocessable", message_id=record["messageId"], error=str(exc),
                receive_count=record["attributes"].get("ApproximateReceiveCount"))
        except Exception as exc:  # database / network problem: try again later
            failed.append(record["messageId"])
            db.reset()
            log("error", message_id=record["messageId"], error=repr(exc))
    log("batch_done", size=len(records), ok=len(records) - len(failed), failed=len(failed))
    return {"batchItemFailures": [{"itemIdentifier": m} for m in failed]}


# ---------- history ----------

def signed_get(key):
    return s3.generate_presigned_url("get_object", Params={"Bucket": os.environ["BUCKET_NAME"], "Key": key},
                                     ExpiresIn=600)


def history(event, _context):
    sensor_id = (event.get("pathParameters") or {}).get("sensor_id", "")
    qs = event.get("queryStringParameters") or {}
    try:
        to_ts = parse_time(qs["to"]) if qs.get("to") else datetime.now(timezone.utc)
        from_ts = parse_time(qs["from"]) if qs.get("from") else to_ts - timedelta(hours=1)
        limit = int(qs.get("limit", 100))
        if not 1 <= limit <= 1000 or from_ts > to_ts:
            raise ValueError
    except ValueError:
        return response(400, {"error": "validation_failed",
                              "details": ["from/to: ISO 8601 in UTC (e.g. 2026-12-17T10:00:00Z), from <= to; "
                                          "limit: 1..1000"]})

    if qs.get("source") == "dynamodb":  # bonus 6
        resp = raw_table.query(
            KeyConditionExpression=Key("sensor_id").eq(sensor_id) & Key("measured_at").between(iso(from_ts), iso(to_ts)),
            ScanIndexForward=False, Limit=limit,
        )
        items = [{k: v for k, v in it.items() if k != "raw"} for it in resp["Items"]]
    else:
        rows = db.run(db.HISTORY, sensor_id=sensor_id, from_ts=from_ts, to_ts=to_ts, limit=limit)
        items = [{
            "sensor_id": sensor_id, "sensor_type": r[1], "value": r[2], "unit": r[3],
            "value_si": r[4], "unit_si": r[5], "delta": r[6], "is_anomaly": r[7], "anomaly_reason": r[8],
            "location": {"lat": r[9], "lon": r[10]}, "object_key": r[11],
            "measured_at": iso(r[12]), "received_at": iso(r[13]) if r[13] else None,
            "processed_at": iso(r[14]), "message_id": r[0],
        } for r in rows]

    for item in items:
        if item.get("object_key"):
            item["image_url"] = signed_get(item["object_key"])  # bonus 7: temporary link to the image
        else:
            item.pop("object_key", None)
    return response(200, items)
