"""Clima con detección automática de ubicación (sección 9).

- Sin API key: usa Open-Meteo (gratis, sin key) y geolocalización por IP.
- Con WEATHER_API_KEY: usa OpenWeatherMap.
"""

import json
import logging
import re
import time
import urllib.request
from functools import lru_cache
from urllib.parse import urlencode

from config import Config

log = logging.getLogger("integrations.weather")

try:
    import geocoder

    _HAS_GEOCODER = True
except Exception:
    _HAS_GEOCODER = False


@lru_cache(maxsize=4)
def _ip_location(hour: int) -> tuple[float, float, str] | None:
    try:
        if _HAS_GEOCODER:
            g = geocoder.ip("me", timeout=2)
            if g.latlng:
                return g.latlng[0], g.latlng[1], g.city or "tu zona"
    except Exception as e:
        log.warning("No pude detectar ubicación: %s", e)
    return None


def _my_location() -> tuple[float, float]:
    location = _ip_location(int(time.time() // 3600))
    return location[:2] if location else (40.4168, -3.7038)


def _request_data(endpoint: str, params: dict, timeout: float) -> dict:
    with urllib.request.urlopen(f"{endpoint}?{urlencode(params)}", timeout=timeout) as response:
        return json.load(response)


@lru_cache(maxsize=64)
def _city_location(city: str) -> tuple[float, float, str] | None:
    data = _request_data("https://geocoding-api.open-meteo.com/v1/search",
                         {"name": city, "language": "es", "count": 1}, 2.5)
    if not data.get("results"):
        return None
    place = data["results"][0]
    return place["latitude"], place["longitude"], place["name"]


@lru_cache(maxsize=64)
def _open_meteo(lat: float, lon: float, units: str, bucket: int) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto",
        "forecast_days": 3,
    }
    if units == "imperial":
        params["temperature_unit"] = "fahrenheit"
    return _request_data("https://api.open-meteo.com/v1/forecast", params, 4)


_WEATHER_QUERY = re.compile(
    r"(?:(?:jarvis|yárvis)[, ]+)?(?:(?:dime|consulta|muestra|m[uú]estrame)\s+)?"
    r"(?:(?:(?:qu[eé]|el)\s+)?tiempo(?:\s+(?:va\s+a\s+hacer|har[aá]|hace|se\s+espera))?"
    r"|(?:el\s+)?(?:pron[oó]stico(?:\s+del\s+tiempo)?|clima)"
    r"|(?:va\s+a\s+llover|llover[aá]|llueve))"
    r"(?:\s+(?P<day>pasado\s+ma[ñn]ana|ma[ñn]ana|hoy))?"
    r"(?:\s+en\s+(?P<city>[\wÀ-ÿ' -]{2,64}?(?:,\s*[\wÀ-ÿ -]{2,32})?))?",
    re.IGNORECASE,
)


def answer(text: str) -> str | None:
    text = " ".join(text.strip(" ¿?¡!., ").split())
    text = re.sub(r"[, ]+por favor$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(\s+en\s+.+?)\s+(pasado ma[ñn]ana|ma[ñn]ana|hoy)$", r" \2\1", text, flags=re.IGNORECASE)
    match = _WEATHER_QUERY.fullmatch(text)
    if not match:
        return None
    day = (match["day"] or "hoy").lower().replace("manana", "mañana")
    city = match["city"]
    if city and re.search(r"\b(?:y\s+(?:abre|cierra|busca|dime)|luego|despu[eé]s)\b", city, re.I):
        return None
    try:
        # Sin ciudad: la de la IP; si no se detecta, Madrid (en vez de preguntar).
        location = (_city_location(city.casefold()) if city
                    else _ip_location(int(time.time() // 3600)) or (*_my_location(), "tu zona"))
        if not location:
            return (f"No encontré «{city}». Prueba con el nombre de la ciudad."
                    if city else "Dime en qué ciudad quieres consultar el tiempo.")
        lat, lon, name = location
        data = _open_meteo(lat, lon, Config.WEATHER_UNIT, int(time.time() // 600))
        days = data["daily"]
        index = {"hoy": 0, "mañana": 1, "pasado mañana": 2}[day]
        date = days["time"][index]
        description = _code_to_desc(days["weather_code"][index])
        low = round(days["temperature_2m_min"][index])
        high = round(days["temperature_2m_max"][index])
        rain = days["precipitation_probability_max"][index]
        unit = "°F" if Config.WEATHER_UNIT == "imperial" else "°C"
        result = f"{day.capitalize()} en {name} ({date[8:10]}/{date[5:7]}), {description}. Mínima de {low} {unit} y máxima de {high} {unit}."
        if rain is not None:
            result += f" Probabilidad de precipitación del {rain} %."
        return result
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        log.warning("Pronóstico directo no disponible: %s", exc)
        return "El servicio del tiempo no respondió. Prueba de nuevo en un momento."


def get_weather(**kwargs) -> dict:
    """Devuelve dict con condiciones actuales + predicción del día."""
    lat, lon = _my_location()
    unit = Config.WEATHER_UNIT
    try:
        if Config.WEATHER_API_KEY:
            url = (
                f"https://api.openweathermap.org/data/2.5/weather?lat={lat}&lon={lon}"
                f"&units={unit}&lang=es&appid={Config.WEATHER_API_KEY}"
            )
            with urllib.request.urlopen(url, timeout=15) as resp:
                d = json.loads(resp.read())
            temp = d["main"]["temp"]
            desc = d["weather"][0]["description"]
            feels = d["main"]["feels_like"]
            hum = d["main"]["humidity"]
            wind = d["wind"]["speed"]
            return {
                "source": "openweathermap",
                "lat": lat,
                "lon": lon,
                "description": desc,
                "temperature": temp,
                "feels_like": feels,
                "humidity": hum,
                "wind_kmh": wind,
            }
        # Open-Meteo
        d = _open_meteo(lat, lon, unit, int(time.time() // 600))
        cur = d["current"]
        desc = _code_to_desc(cur["weather_code"])
        return {
            "source": "open-meteo",
            "lat": lat,
            "lon": lon,
            "description": desc,
            "temperature": cur["temperature_2m"],
            "feels_like": cur["apparent_temperature"],
            "humidity": cur["relative_humidity_2m"],
            "wind_kmh": cur["wind_speed_10m"],
            "max": d["daily"]["temperature_2m_max"][0],
            "min": d["daily"]["temperature_2m_min"][0],
        }
    except Exception as e:
        log.warning("Clima falló: %s", e)
        raise RuntimeError("No pude consultar el clima ahora mismo.")


def _code_to_desc(code: int) -> str:
    codes = {
        0: "cielo despejado",
        1: "mayormente despejado",
        2: "parcialmente nublado",
        3: "nublado",
        45: "niebla",
        48: "niebla con escarcha",
        51: "llovizna ligera",
        53: "llovizna",
        55: "llovizna intensa",
        61: "lluvia ligera",
        63: "lluvia",
        65: "lluvia intensa",
        71: "nevada ligera",
        73: "nevada",
        75: "nevada intensa",
        80: "chubascos ligeros",
        81: "chubascos",
        82: "chubascos fuertes",
        95: "tormenta",
        96: "tormenta con granizo",
        99: "tormenta intensa",
    }
    return codes.get(code, f"código {code}")
