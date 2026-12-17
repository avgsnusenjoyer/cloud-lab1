"""IoT sensor emulator.

Emulates three periodic sensors (temperature, humidity, illuminance) and an
optional camera. Every measurement is sent as a separate HTTP POST to the
ingest endpoint. Configuration comes from environment variables (or a .env
file next to the script / given by EMULATOR_ENV_FILE).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import signal
import struct
import sys
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

log = logging.getLogger("emulator")

MIN_INTERVAL_MS = 20
MAX_INTERVAL_MS = 100


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def load_env_file(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value not in (None, "") else default


@dataclass
class SensorSpec:
    sensor_id: str
    sensor_type: str
    unit: str
    interval_ms: int
    lat: float
    lon: float
    base: float
    noise: float
    low: float
    high: float
    current: float = field(init=False)
    last_ts: datetime | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.current = self.base

    def next_timestamp(self) -> str:
        """Strictly increasing per sensor, with ms precision.

        The wall clock may step backwards or stall (NTP correction, Docker Desktop VM
        clock sync). Two different readings with the same (sensor_id, measured_at)
        would be treated as one by the idempotent processor, so never reuse a value.
        """
        now = datetime.now(timezone.utc)
        ts = now.replace(microsecond=now.microsecond // 1000 * 1000)
        if self.last_ts is not None and ts <= self.last_ts:
            ts = self.last_ts + timedelta(milliseconds=1)
        self.last_ts = ts
        return to_iso(ts)

    def next_value(self, anomaly_rate: float) -> float:
        # Random walk pulled back to the base value, clamped to a physical range.
        self.current += random.gauss(0, self.noise) + (self.base - self.current) * 0.05
        self.current = min(max(self.current, self.low), self.high)
        value = self.current
        if random.random() < anomaly_rate:
            # Occasional spike, so the processing functions have something to flag.
            value = value + random.choice([-1, 1]) * (self.high - self.low)
        return round(value, 2)


@dataclass
class Config:
    api_base_url: str
    api_key: str
    duration_s: int
    log_every_s: int
    anomaly_rate: float
    max_in_flight: int
    max_attempts: int
    camera_interval_s: int
    sensors: list[SensorSpec]


def load_config() -> Config:
    load_env_file(Path(os.environ.get("EMULATOR_ENV_FILE", Path(__file__).with_name(".env"))))

    base_url = os.environ.get("API_BASE_URL", "").rstrip("/")
    api_key = os.environ.get("API_KEY", "")
    if not base_url or not api_key:
        sys.exit("API_BASE_URL and API_KEY must be set (see .env.example)")

    # Rivne, NUWM campus area; each sensor sits at a slightly different spot.
    lat0 = float(os.environ.get("BASE_LAT", "50.6199"))
    lon0 = float(os.environ.get("BASE_LON", "26.2516"))

    sensors = [
        SensorSpec("temp-001", "temperature", "C", env_int("TEMPERATURE_INTERVAL_MS", 50),
                   lat0 + 0.0010, lon0 + 0.0010, base=21.5, noise=0.05, low=-40, high=85),
        SensorSpec("hum-001", "humidity", "%", env_int("HUMIDITY_INTERVAL_MS", 70),
                   lat0 - 0.0010, lon0 + 0.0020, base=45.0, noise=0.2, low=0, high=100),
        SensorSpec("light-001", "illuminance", "lx", env_int("ILLUMINANCE_INTERVAL_MS", 100),
                   lat0 + 0.0020, lon0 - 0.0010, base=450.0, noise=5.0, low=0, high=100000),
    ]
    for s in sensors:
        if not MIN_INTERVAL_MS <= s.interval_ms <= MAX_INTERVAL_MS:
            sys.exit(f"{s.sensor_type} interval {s.interval_ms} ms is outside "
                     f"[{MIN_INTERVAL_MS}, {MAX_INTERVAL_MS}] ms")

    camera_interval = env_int("CAMERA_INTERVAL_S", 0)
    if camera_interval and not 10 <= camera_interval <= 30:
        sys.exit("CAMERA_INTERVAL_S must be 0 (disabled) or between 10 and 30")

    return Config(
        api_base_url=base_url,
        api_key=api_key,
        duration_s=env_int("DURATION_S", 300),
        log_every_s=env_int("LOG_EVERY_S", 5),
        anomaly_rate=float(os.environ.get("ANOMALY_RATE", "0.002")),
        max_in_flight=env_int("MAX_IN_FLIGHT", 64),
        max_attempts=max(1, env_int("MAX_ATTEMPTS", 5)),
        camera_interval_s=camera_interval,
        sensors=sensors,
    )


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def to_iso(ts: datetime) -> str:
    return ts.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_png(width: int = 320, height: int = 240) -> bytes:
    """Generate a small PNG (gradient + noise) without third-party libraries."""
    phase = random.random() * math.tau
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter type: none
        for x in range(width):
            r = int(127 + 127 * math.sin(x / 40 + phase))
            g = int(127 + 127 * math.sin(y / 30 + phase))
            b = random.randint(0, 255)
            rows += bytes((r, g, b))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


@dataclass
class Counters:
    sent: int = 0
    errors: int = 0
    retries: int = 0


# --------------------------------------------------------------------------
# Emulator
# --------------------------------------------------------------------------

class Emulator:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.counters: dict[str, Counters] = {s.sensor_id: Counters() for s in cfg.sensors}
        if cfg.camera_interval_s:
            self.counters["cam-001"] = Counters()
        self.stop = asyncio.Event()
        self.in_flight = asyncio.Semaphore(cfg.max_in_flight)
        self.tasks: set[asyncio.Task] = set()
        self.headers = {"x-api-key": cfg.api_key, "content-type": "application/json"}

    async def post_measurement(self, session: aiohttp.ClientSession, sensor_id: str, payload: dict) -> None:
        """Send one reading; retry transient failures (throttling 429/503, network).

        A retry repeats the same body, so if the first attempt actually reached the
        queue, the processor drops the copy by (sensor_id, measured_at).
        """
        counters = self.counters[sensor_id]
        try:
            for attempt in range(1, self.cfg.max_attempts + 1):
                try:
                    async with session.post(f"{self.cfg.api_base_url}/measurements",
                                            json=payload, headers=self.headers) as resp:
                        if resp.status == 202:
                            counters.sent += 1
                            return
                        body = await resp.text()
                        if resp.status not in (429, 500, 502, 503, 504) or attempt == self.cfg.max_attempts:
                            counters.errors += 1
                            log.warning("%s: HTTP %s %s", sensor_id, resp.status, body[:200])
                            return
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    if attempt == self.cfg.max_attempts:
                        counters.errors += 1
                        log.warning("%s: request failed: %r", sensor_id, exc)
                        return
                counters.retries += 1
                await asyncio.sleep(0.1 * 2 ** attempt * random.uniform(0.5, 1.5))
        finally:
            self.in_flight.release()

    def spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run_sensor(self, session: aiohttp.ClientSession, spec: SensorSpec) -> None:
        interval = spec.interval_ms / 1000
        next_at = time.monotonic()
        while not self.stop.is_set():
            payload = {
                "sensor_id": spec.sensor_id,
                "sensor_type": spec.sensor_type,
                "value": spec.next_value(self.cfg.anomaly_rate),
                "unit": spec.unit,
                "location": {"lat": spec.lat, "lon": spec.lon},
                "measured_at": spec.next_timestamp(),
            }
            await self.in_flight.acquire()
            # Fire and forget: the send period does not depend on response latency.
            self.spawn(self.post_measurement(session, spec.sensor_id, payload))
            next_at += interval
            delay = next_at - time.monotonic()
            if delay > 0:
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
            else:
                next_at = time.monotonic()  # we are late; do not burst to catch up

    async def run_camera(self, session: aiohttp.ClientSession) -> None:
        sensor_id = "cam-001"
        counters = self.counters[sensor_id]
        lat0, lon0 = self.cfg.sensors[0].lat, self.cfg.sensors[0].lon
        while not self.stop.is_set():
            try:
                image = make_png()
                # 1. Ask the API for a one-time presigned upload URL.
                async with session.post(f"{self.cfg.api_base_url}/uploads", headers=self.headers,
                                        json={"sensor_id": sensor_id, "content_type": "image/png"}) as resp:
                    resp.raise_for_status()
                    upload = await resp.json()
                # 2. Upload the image straight to object storage (no API key, the URL is the credential).
                async with session.put(upload["upload_url"], data=image,
                                       headers={"content-type": "image/png"}) as resp:
                    resp.raise_for_status()
                # 3. Only now send a regular measurement that references the object.
                await self.in_flight.acquire()
                await self.post_measurement(session, sensor_id, {
                    "sensor_id": sensor_id,
                    "sensor_type": "camera",
                    "value": len(image),
                    "unit": "bytes",
                    "location": {"lat": lat0, "lon": lon0},
                    "measured_at": utc_now_iso(),
                    "object_key": upload["object_key"],
                })
                log.info("%s: uploaded %s (%d bytes)", sensor_id, upload["object_key"], len(image))
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError) as exc:
                counters.errors += 1
                log.warning("%s: upload failed: %r", sensor_id, exc)
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.cfg.camera_interval_s)
            except asyncio.TimeoutError:
                pass

    def log_stats(self, elapsed: float, final: bool = False) -> None:
        parts = [f"{sid}: sent={c.sent} errors={c.errors} retries={c.retries}" for sid, c in self.counters.items()]
        total_sent = sum(c.sent for c in self.counters.values())
        total_err = sum(c.errors for c in self.counters.values())
        rate = total_sent / elapsed if elapsed > 0 else 0
        log.info("%s t=%.0fs total sent=%d errors=%d (%.1f msg/s) | %s",
                 "FINAL" if final else "stats", elapsed, total_sent, total_err, rate, " | ".join(parts))

    async def reporter(self, started: float) -> None:
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.cfg.log_every_s)
            except asyncio.TimeoutError:
                self.log_stats(time.monotonic() - started)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self.stop.set)

        log.info("target=%s duration=%ss sensors=%s camera=%s",
                 self.cfg.api_base_url, self.cfg.duration_s,
                 ", ".join(f"{s.sensor_id}({s.sensor_type}) every {s.interval_ms}ms" for s in self.cfg.sensors),
                 f"every {self.cfg.camera_interval_s}s" if self.cfg.camera_interval_s else "off")

        timeout = aiohttp.ClientTimeout(total=10)
        connector = aiohttp.TCPConnector(limit=self.cfg.max_in_flight)
        started = time.monotonic()
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
            workers = [asyncio.create_task(self.run_sensor(session, s)) for s in self.cfg.sensors]
            if self.cfg.camera_interval_s:
                workers.append(asyncio.create_task(self.run_camera(session)))
            workers.append(asyncio.create_task(self.reporter(started)))
            if self.cfg.duration_s > 0:
                loop.call_later(self.cfg.duration_s, self.stop.set)
            await self.stop.wait()
            await asyncio.gather(*workers, return_exceptions=True)
            if self.tasks:
                await asyncio.gather(*self.tasks, return_exceptions=True)
        self.log_stats(time.monotonic() - started, final=True)


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(Emulator(load_config()).run())


if __name__ == "__main__":
    main()
