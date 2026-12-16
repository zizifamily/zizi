"""Behaviour contracts for the weather lines, on a fixed Open-Meteo answer (no network)."""

import unittest
from datetime import datetime

from zizi_core import connect
from zizi_core import weather

HOURS = [f"2026-10-{d}T{h:02d}:00" for d in (25, 26) for h in range(24)]
FORECAST = {
    "current": {"temperature_2m": 9.4, "apparent_temperature": 7.1, "weather_code": 2, "wind_speed_10m": 11.0},
    "hourly": {
        "time": HOURS,
        "temperature_2m": [8.0 + (h % 24) / 4 for h in range(48)],
        # Rain tomorrow afternoon only.
        "precipitation_probability": [70 if t.startswith("2026-10-26T1") and int(t[11:13]) >= 12 else 0
                                      for t in HOURS],
        "precipitation": [0.5 if t.startswith("2026-10-26T1") and int(t[11:13]) >= 12 else 0.0 for t in HOURS],
        "weather_code": [61 if t.startswith("2026-10-26T1") and int(t[11:13]) >= 12 else 1 for t in HOURS],
    },
    "daily": {
        "time": ["2026-10-25", "2026-10-26", "2026-10-27"],
        "weather_code": [2, 61, 3], "temperature_2m_min": [6.2, 7.0, 5.0], "temperature_2m_max": [14.0, 15.4, 12.0],
        "precipitation_sum": [0.0, 3.0, 0.0], "precipitation_probability_max": [5, 70, 10],
        "wind_speed_10m_max": [15.0, 20.0, 9.0],
    },
}


class WeatherTest(unittest.TestCase):
    def setUp(self):
        weather._cache.clear()

    def lines(self):
        return weather.describe(FORECAST, "Bratislava", datetime(2026, 10, 25, 19, 30))

    def test_now_and_rest_of_today_come_from_the_data(self):
        lines = self.lines()
        self.assertEqual(lines[1], "Teraz: 9 °C (pocitovo 7 °C), polojasno, vietor 11 km/h.")
        today = lines[lines.index("Dnes (nedeľa 25.10.) ešte:") + 1]
        self.assertTrue(today.startswith("  večer:"), today)

    def test_tomorrows_rain_is_placed_in_the_afternoon(self):
        lines = self.lines()
        tomorrow = lines[lines.index("Zajtra (pondelok 26.10.):") + 1:][:3]
        self.assertIn("bez zrážok", tomorrow[0])
        self.assertIn("slabý dážď, zrážky 70 % (3.0 mm)", tomorrow[1])

    def test_forecast_is_fetched_once_per_quarter_hour(self):
        calls = []
        weather.fetch(48.1, 17.1, get=lambda url: calls.append(url) or FORECAST)
        weather.fetch(48.1, 17.1, get=lambda url: calls.append(url) or FORECAST)
        self.assertEqual(len(calls), 1)

    def test_no_network_is_a_clear_error(self):
        def offline(url):
            raise OSError("no route")
        with self.assertRaises(weather.WeatherError):
            weather.fetch(1.0, 2.0, get=offline)

    def test_home_defaults_to_bratislava_until_set(self):
        db = connect(":memory:")
        self.assertEqual(weather.home(db), weather.DEFAULT_HOME)
        weather.set_home(db, "Stupava", 48.27, 17.03)
        self.assertEqual(weather.home(db), ("Stupava", 48.27, 17.03))

    def test_weather_words_are_recognised_without_diacritics(self):
        for text in ("ake bude zajtra pocasie", "bude prsat?", "mam si zobrat dazdnik", "co si mam obliect"):
            self.assertTrue(weather.is_weather_question(text), text)
        self.assertFalse(weather.is_weather_question("kto patri do nasej rodiny"))


class PlaceTest(unittest.TestCase):
    PLACES = {"Košice": ("Košice", "SK"), "Žilina": ("Žilina", "SK"), "Žilinėliai": ("Žilinėliai", "LT"),
              "Zvolen": ("Zvolen", "SK"), "Wien": ("Wien", "AT")}

    def fake_geocoder(self, url):
        import urllib.parse
        name = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["name"][0]
        self.queries.append(name)
        # Like Open-Meteo: fuzzy, so an inflected form can return a wrong place with a similar name.
        hits = [n for n in self.PLACES if weather._plain(n).startswith(weather._plain(name)[:4])]
        return {"results": [{"name": n, "country": self.PLACES[n][1], "country_code": self.PLACES[n][1],
                             "latitude": 1.0, "longitude": 2.0} for n in hits]}

    def setUp(self):
        weather._places.clear()
        self.queries = []

    def test_inflected_slovak_town_is_found_in_its_base_form(self):
        for text, place in (("Bude zajtra pršať v Žiline?", "Žilina"), ("aké bude počasie v kosiciach", "Košice"),
                            ("Je vo Zvolene zima?", "Zvolen")):
            self.assertEqual(weather.place_in(text, get=self.fake_geocoder)[0].split(",")[0], place, text)

    def test_words_that_are_not_places_are_not_looked_up(self):
        self.assertIsNone(weather.place_in("Aké bude počasie cez víkend v noci?", get=self.fake_geocoder))
        self.assertIsNone(weather.place_in("Aké bude zajtra počasie?", get=self.fake_geocoder))
        self.assertEqual(self.queries, [])

    def test_no_network_means_home(self):
        def offline(url):
            raise OSError("no route")
        self.assertIsNone(weather.place_in("Prší v Žiline?", get=offline))
