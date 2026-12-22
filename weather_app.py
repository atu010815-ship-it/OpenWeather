"""CLI-приложение для получения текущей погоды через OpenWeather."""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv


load_dotenv()
API_KEY = os.getenv("API_KEY")

GEOCODING_URL = "https://api.openweathermap.org/geo/1.0/direct"
CURRENT_WEATHER_URL = "https://api.openweathermap.org/data/2.5/weather"
CACHE_FILE = Path(__file__).with_name("weather_cache.json")
RETRY_DELAYS = (1, 2, 4)  # Три повтора после первой попытки.
CACHE_MAX_AGE = timedelta(hours=3)
COUNTRY_NAMES_RU = {
    "AU": "Австралия",
    "AT": "Австрия",
    "AZ": "Азербайджан",
    "AM": "Армения",
    "BY": "Беларусь",
    "BE": "Бельгия",
    "BR": "Бразилия",
    "GB": "Великобритания",
    "DE": "Германия",
    "GR": "Греция",
    "GE": "Грузия",
    "EG": "Египет",
    "IN": "Индия",
    "ID": "Индонезия",
    "ES": "Испания",
    "IT": "Италия",
    "CA": "Канада",
    "KZ": "Казахстан",
    "CN": "Китай",
    "KG": "Кыргызстан",
    "LV": "Латвия",
    "LT": "Литва",
    "MD": "Молдова",
    "NL": "Нидерланды",
    "NZ": "Новая Зеландия",
    "NO": "Норвегия",
    "AE": "ОАЭ",
    "PL": "Польша",
    "PT": "Португалия",
    "RU": "Россия",
    "RS": "Сербия",
    "SG": "Сингапур",
    "SK": "Словакия",
    "TH": "Таиланд",
    "TR": "Турция",
    "TM": "Туркменистан",
    "UZ": "Узбекистан",
    "UA": "Украина",
    "US": "США",
    "FI": "Финляндия",
    "FR": "Франция",
    "CZ": "Чехия",
    "CH": "Швейцария",
    "SE": "Швеция",
    "JP": "Япония",
}


class WeatherAppError(Exception):
    """Ошибка, которую можно показать пользователю без traceback."""


class NetworkWeatherError(WeatherAppError):
    """Сеть или временный ответ API недоступны; можно попробовать кэш."""


def _request_json(url: str, params: dict[str, Any]) -> Any:
    """Выполняет запрос с повторами для 429 и временных сетевых ошибок."""
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            response = requests.get(url, params=params, timeout=15)
        except (requests.Timeout, requests.ConnectionError) as error:
            if attempt < len(RETRY_DELAYS):
                time.sleep(RETRY_DELAYS[attempt])
                continue
            raise NetworkWeatherError(
                "Не удалось подключиться к сервису погоды после нескольких попыток."
            ) from error
        except requests.RequestException as error:
            raise WeatherAppError(f"Ошибка запроса к сервису погоды: {error}") from error

        if response.status_code == 429:
            if attempt < len(RETRY_DELAYS):
                time.sleep(RETRY_DELAYS[attempt])
                continue
            raise NetworkWeatherError(
                "Сервис погоды временно ограничил число запросов (HTTP 429)."
            )

        if response.status_code == 401:
            raise WeatherAppError(
                "OpenWeather отклонил API_KEY. Проверьте ключ в файле .env."
            )

        if response.status_code != 200:
            message = ""
            try:
                message = response.json().get("message", "")
            except (ValueError, AttributeError):
                pass
            suffix = f" Ответ сервиса: {message}." if message else ""
            raise WeatherAppError(
                f"Сервис погоды вернул ошибку HTTP {response.status_code}.{suffix}"
            )

        try:
            return response.json()
        except ValueError as error:
            raise WeatherAppError("Сервис погоды вернул некорректный JSON.") from error

    raise NetworkWeatherError("Не удалось получить ответ от сервиса погоды.")


def _require_api_key() -> str:
    if not API_KEY:
        raise WeatherAppError(
            "Не найден API_KEY. Добавьте строку API_KEY=ваш_ключ в файл .env."
        )
    return API_KEY


def _normalized_name(value: str) -> str:
    return "".join(character.casefold() for character in value if character.isalnum())


def get_coordinates(city: str) -> tuple[float, float]:
    """Возвращает координаты выбранного города, уточняя страну при совпадениях."""
    city = city.strip()
    if not city:
        raise WeatherAppError("Название города не должно быть пустым.")

    result = _request_json(
        GEOCODING_URL,
        {"q": city, "limit": 5, "lang": "ru", "appid": _require_api_key()},
    )
    if not isinstance(result, list) or not result:
        raise WeatherAppError(f"Город «{city}» не найден.")

    # Geocoding может включать fuzzy-совпадения, не относящиеся к введённому
    # городу. Если есть точные совпадения среди имён и local_names, оставляем их.
    query = _normalized_name(city)
    exact_matches = []
    for place in result:
        names = [place.get("name", "")]
        local_names = place.get("local_names", {})
        if isinstance(local_names, dict):
            names.extend(local_names.values())
        if any(isinstance(name, str) and _normalized_name(name) == query for name in names):
            exact_matches.append(place)
    if exact_matches:
        result = exact_matches
    else:
        # При отсутствии точного варианта оставляем лучший результат API.
        result = result[:1]

    unique_results = []
    seen_places = set()
    for place in result:
        key = (place.get("lat"), place.get("lon"), place.get("country"))
        if key not in seen_places:
            seen_places.add(key)
            unique_results.append(place)
    result = unique_results

    if len(result) > 1:
        print(f"Найдено несколько вариантов для города «{city}»:")
        for index, place in enumerate(result, start=1):
            name = place.get("local_names", {}).get("ru") or place.get("name", city)
            country_code = place.get("country", "")
            country = COUNTRY_NAMES_RU.get(country_code, country_code or "страна не указана")
            state = place.get("state")
            region = f", {state}" if state else ""
            print(f"{index} — {name}{region}, {country}")

        while True:
            choice = input("Выберите номер города: ").strip()
            try:
                selected_index = int(choice) - 1
            except ValueError:
                selected_index = -1
            if 0 <= selected_index < len(result):
                result = [result[selected_index]]
                break
            print(f"Введите число от 1 до {len(result)}.")

    try:
        return float(result[0]["lat"]), float(result[0]["lon"])
    except (KeyError, TypeError, ValueError, IndexError) as error:
        raise WeatherAppError("Сервис геокодинга вернул некорректные координаты.") from error


def get_weather_by_coordinates(lat: float, lon: float) -> dict:
    """Возвращает ответ Current Weather API для заданных координат."""
    result = _request_json(
        CURRENT_WEATHER_URL,
        {
            "lat": lat,
            "lon": lon,
            "units": "metric",
            "lang": "ru",
            "appid": _require_api_key(),
        },
    )
    if not isinstance(result, dict):
        raise WeatherAppError("Сервис погоды вернул некорректный ответ.")
    return result


def _save_cache(city: str, lat: float, lon: float, weather: dict) -> None:
    cache = {
        "city": city,
        "lat": lat,
        "lon": lon,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "weather": weather,
    }
    try:
        CACHE_FILE.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as error:
        print(f"Предупреждение: не удалось сохранить кэш погоды: {error}")


def _load_fresh_cache() -> dict | None:
    try:
        cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        fetched_at = datetime.fromisoformat(cache["fetched_at"])
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - fetched_at.astimezone(timezone.utc)
        if age < timedelta(0) or age >= CACHE_MAX_AGE:
            return None
        if not isinstance(cache.get("weather"), dict):
            return None
        return cache
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _print_weather(city: str, weather: dict) -> None:
    try:
        temperature = float(weather["main"]["temp"])
        description = weather["weather"][0]["description"]
    except (KeyError, IndexError, TypeError, ValueError):
        print("Не удалось прочитать температуру и описание погоды в ответе API.")
        return
    print(f"Погода в {city}: {temperature:.1f}°C, {description}")
    details = weather.get("main", {})
    if "feels_like" in details:
        print(f"Ощущается как: {details['feels_like']:.1f}°C")
    if "pressure" in details:
        print(f"Атмосферное давление: {details['pressure']} гПа")
    if "humidity" in details:
        print(f"Влажность: {details['humidity']}%")
    if "temp_min" in details and "temp_max" in details:
        print(
            "Минимум–максимум сейчас по городу: "
            f"{details['temp_min']:.1f}–{details['temp_max']:.1f}°C"
        )


def _show_cached_weather_if_accepted() -> None:
    cache = _load_fresh_cache()
    if cache is None:
        print("Свежих данных в кэше нет (кэш хранится не более 3 часов).")
        return

    answer = input("Показать последний успешный ответ из кэша? (д/н): ").strip().lower()
    if answer in {"д", "да", "y", "yes"}:
        fetched_at = cache["fetched_at"]
        print(f"Данные из кэша от {fetched_at}:")
        _print_weather(cache["city"], cache["weather"])


def _read_float(prompt: str) -> float | None:
    try:
        return float(input(prompt).strip())
    except ValueError:
        print("Введите координату числом, например 55.7558.")
        return None


def main() -> None:
    """Запускает интерактивное меню приложения."""
    print("Добро пожаловать!")
    print("Эта программа определяет текущую погоду на момент запроса.")

    while True:
        print("\n1 — по городу\n2 — по координатам\n0 — выход")
        mode = input("Выберите режим: ").strip()
        if mode == "0":
            print("До свидания!")
            return
        if mode not in {"1", "2"}:
            print("Выберите 1, 2 или 0.")
            continue

        try:
            if mode == "1":
                city = input("Введите город: ").strip()
                lat, lon = get_coordinates(city)
            else:
                lat = _read_float("Введите широту: ")
                if lat is None:
                    continue
                lon = _read_float("Введите долготу: ")
                if lon is None:
                    continue
                city = ""

            weather = get_weather_by_coordinates(lat, lon)
            city = city or weather.get("name") or f"{lat}, {lon}"
            _save_cache(city, lat, lon, weather)
            _print_weather(city, weather)
        except NetworkWeatherError as error:
            print(f"Ошибка сети: {error}")
            _show_cached_weather_if_accepted()
        except WeatherAppError as error:
            print(f"Ошибка: {error}")
        except (EOFError, KeyboardInterrupt):
            print("\nРабота приложения остановлена.")
            return


if __name__ == "__main__":
    main()
