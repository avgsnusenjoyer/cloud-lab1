"""Processing rules per sensor type (pure functions).

An anomaly is stored with is_anomaly = true. A message that can not be
interpreted at all (unknown unit, ...) raises UnprocessableMessage -> retries -> DLQ.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

MAX_IMAGE_BYTES = 1024 * 1024


class UnprocessableMessage(Exception):
    """The message is well-formed JSON but violates a business rule."""


@dataclass
class ProcessedMeasurement:
    value_si: float          # value converted to the canonical unit
    unit_si: str             # canonical unit for the sensor type
    delta: float | None      # difference with the previous measurement (SI)
    is_anomaly: bool
    anomaly_reason: str | None


# ---- temperature: convert to Celsius, range check, jump detection ---------

_TEMP_CONVERSIONS: dict[str, Callable[[float], float]] = {
    "c": lambda v: v,
    "°c": lambda v: v,
    "celsius": lambda v: v,
    "f": lambda v: (v - 32) * 5 / 9,
    "°f": lambda v: (v - 32) * 5 / 9,
    "fahrenheit": lambda v: (v - 32) * 5 / 9,
    "k": lambda v: v - 273.15,
    "kelvin": lambda v: v - 273.15,
}
TEMP_RANGE = (-40.0, 85.0)      # operating range of a typical digital sensor
TEMP_MAX_JUMP = 5.0             # °C between two consecutive readings


def process_temperature(value: float, unit: str, previous: float | None) -> ProcessedMeasurement:
    convert = _TEMP_CONVERSIONS.get(unit.strip().lower())
    if convert is None:
        raise UnprocessableMessage(f"unsupported temperature unit {unit!r}")
    celsius = round(convert(value), 3)
    delta = None if previous is None else round(celsius - previous, 3)
    reason = None
    if not TEMP_RANGE[0] <= celsius <= TEMP_RANGE[1]:
        reason = f"out of range {TEMP_RANGE}"
    elif delta is not None and abs(delta) > TEMP_MAX_JUMP:
        reason = f"jump of {delta:+.2f} C since previous reading"
    return ProcessedMeasurement(celsius, "C", delta, reason is not None, reason)


# ---- humidity: relative humidity in percent, 0..100 -------------------------

HUMIDITY_MAX_JUMP = 15.0


def process_humidity(value: float, unit: str, previous: float | None) -> ProcessedMeasurement:
    u = unit.strip().lower()
    if u in ("%", "%rh", "percent"):
        pct = value
    elif u in ("ratio", "fraction"):
        pct = value * 100
    else:
        raise UnprocessableMessage(f"unsupported humidity unit {unit!r}")
    pct = round(pct, 3)
    delta = None if previous is None else round(pct - previous, 3)
    reason = None
    if not 0 <= pct <= 100:
        reason = "relative humidity outside [0, 100] %"
    elif delta is not None and abs(delta) > HUMIDITY_MAX_JUMP:
        reason = f"jump of {delta:+.2f} % since previous reading"
    return ProcessedMeasurement(pct, "%", delta, reason is not None, reason)


# ---- illuminance: lux, non-negative, relative jump --------------------------

LUX_PER_FOOT_CANDLE = 10.7639
LUX_RANGE = (0.0, 120_000.0)    # direct sunlight is ~100k lx


def process_illuminance(value: float, unit: str, previous: float | None) -> ProcessedMeasurement:
    u = unit.strip().lower()
    if u in ("lx", "lux"):
        lux = value
    elif u in ("fc", "foot-candle", "footcandle"):
        lux = value * LUX_PER_FOOT_CANDLE
    else:
        raise UnprocessableMessage(f"unsupported illuminance unit {unit!r}")
    lux = round(lux, 3)
    delta = None if previous is None else round(lux - previous, 3)
    reason = None
    if not LUX_RANGE[0] <= lux <= LUX_RANGE[1]:
        reason = f"out of range {LUX_RANGE}"
    elif delta is not None and previous is not None and previous > 50 and abs(delta) > 10 * previous:
        reason = "illuminance changed more than 10x since previous reading"
    return ProcessedMeasurement(lux, "lx", delta, reason is not None, reason)


# ---- camera: value is the image size in bytes --------------------------------

def process_camera(value: float, unit: str, previous: float | None) -> ProcessedMeasurement:
    if unit.strip().lower() not in ("bytes", "b"):
        raise UnprocessableMessage(f"unsupported camera unit {unit!r}")
    reason = None
    if value <= 0:
        reason = "empty image"
    elif value > MAX_IMAGE_BYTES:
        reason = "image larger than 1 MB"
    return ProcessedMeasurement(float(value), "bytes", None, reason is not None, reason)


HANDLERS: dict[str, Callable[[float, str, float | None], ProcessedMeasurement]] = {
    "temperature": process_temperature,
    "humidity": process_humidity,
    "illuminance": process_illuminance,
    "camera": process_camera,
}


def process_value(sensor_type: str, value: float, unit: str, previous: float | None) -> ProcessedMeasurement:
    """Dispatcher: pick the rule set by sensor_type."""
    handler = HANDLERS.get(sensor_type)
    if handler is None:
        raise UnprocessableMessage(f"unknown sensor_type {sensor_type!r}")
    return handler(value, unit, previous)
