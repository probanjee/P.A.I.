"""Tests for PAI's Holographic Multi-Format Live Intelligence Dashboard."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core import intel_feed as _feed
from core.action_loader import discover_actions


USER_SAMPLE_NEWS = """Latest news: top world news today

1. Pope Leo, on Christmas Eve, appeals for unity in ‘complicated’ world  [NBC News]
   Leo, the first U.S.-born pope, did not mention any world conflicts in his sermon on Thursday but cited a 1964 Christmas message by the late 
   https://www.nbcnews.com/world/the-vatican/pope-leo-christmas-eve-appeals-unity-complicated-world-rcna616368

2. Malhotra, Desnoyers among six standouts in Team Canada's world junior...  [The Sporting News · via Yahoo Sports]
   With three wins in three tournament games, Canada enters the 2027 World Junior Championships with...
   https://sports.yahoo.com/college-sports/articles/malhotra-desnoyers-among-six-standouts-203624543.html

3. Boston Bruins Prospect Set to Compete in 2027 World Juniors; Full Tournament...  [Boston Bruins On SI · via Yahoo Sports]
   One Boston Bruins prospect will be competing in the 2027 IIHF World Junior Championship which starts...
   https://sports.yahoo.com/nhl/articles/boston-bruins-prospect-set-compete-110004619.html

4. Kylian Mbappe's Top 10 Goals, Ranked  [Complex · via Yahoo Sports]
   The all-time leading goal scorer in World Cup history celebrates his 28th birthday today. What are the 10 best goals of his career?
   https://sports.yahoo.com/soccer/articles/kylian-mbappes-top-10-goals-130005157.html

5. NBA games on TV today: Full schedule, times, channels, live streams to watch...  [The Sporting News · via Yahoo Sports]
   Here's everything you need to know to watch NBA games on Christmas Day, including TV channel and...
   https://sports.yahoo.com/nba/articles/nba-games-tv-today-full-052001824.html

6. George Michael Secretly Gave Away Millions. 10 Years After His Death, Friends...  [People via Yahoo News]
   When George Michael died on Christmas Day in 2016, the world discovered an entirely different side...
   https://www.yahoo.com/entertainment/celebrity/deaths-obituaries/articles/george-michael-secretly-gave-away-164500873.html

7. So Your Kid Owns SpaceX Stock in a Trump Account. Now What?  [Motley Fool · via Yahoo Finance]
   Like an early Christmas Santa, Elon Musk began dropping shares of SpaceX stock in American kids'...
   https://finance.yahoo.com/markets/stocks/articles/kid-owns-spacex-stock-trump-163501264.html

8. The Iran War Is Reshaping the Global Sulphur Market  [Oilprice.com · via Yahoo Finance]
   Disruptions to Middle Eastern sulphur exports have driven up fertiliser production costs and prompted countries to expand domestic productio
   https://finance.yahoo.com/markets/commodities/articles/iran-war-reshaping-global-sulphur-160000674.html
"""


class TestIntelFeedParser(unittest.TestCase):
    def test_parses_all_eight_items_with_zero_links(self):
        items = _feed.parse_news_text(USER_SAMPLE_NEWS, default_category="general", topic="top world news today")
        self.assertEqual(len(items), 8)
        self.assertEqual(items[0].index, 1)
        self.assertIn("Pope Leo", items[0].title)
        self.assertEqual(items[0].source, "NBC News")
        self.assertEqual(items[6].category, "technology")  # SpaceX auto-classified
        self.assertEqual(items[7].category, "politics")    # Iran War auto-classified

        for it in items:
            self.assertNotIn("http://", it.title.lower())
            self.assertNotIn("https://", it.title.lower())
            self.assertNotIn("http://", it.snippet.lower())
            self.assertNotIn("https://", it.snippet.lower())
            self.assertNotIn("nbcnews.com", it.snippet.lower())
            self.assertNotIn("yahoo.com", it.snippet.lower())

        clean_bulk = _feed.strip_urls(USER_SAMPLE_NEWS)
        self.assertNotIn("https://", clean_bulk)

    def test_weather_snapshot_and_categories(self):
        sample_meteo = {
            "current": {
                "weather_code": 2,
                "temperature_2m": 18.4,
                "apparent_temperature": 17.9,
                "relative_humidity_2m": 64,
                "wind_speed_10m": 11.2,
                "precipitation": 0.0,
            },
            "daily": {
                "time": ["2026-12-26", "2026-12-27", "2026-12-28"],
                "weather_code": [2, 61, 0],
                "temperature_2m_max": [24.2, 22.0, 25.1],
                "temperature_2m_min": [14.1, 13.5, 13.0],
                "precipitation_probability_max": [10, 75, 5],
            },
        }
        snap = _feed.build_weather_snapshot("Kolkata, India", sample_meteo)
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["temp_c"], 18.4)
        self.assertEqual(len(snap["forecast"]), 3)
        self.assertEqual(snap["forecast"][0]["day_label"], "TODAY")
        self.assertTrue(len(snap["items"]) >= 2)
        self.assertEqual(
            {k for k, _ in _feed.INTEL_CATEGORIES},
            {"all", "general", "technology", "politics", "weather", "disaster"},
        )


class TestIntelDashboardWidgetAndAction(unittest.TestCase):
    def test_widget_formats_categories_zero_links_and_one_by_one_play(self):
        from PyQt6.QtWidgets import QApplication, QLabel
        from core.holo_news_widget import HoloIntelDashboardWidget

        app = QApplication.instance() or QApplication([])
        items = _feed.parse_news_text(USER_SAMPLE_NEWS)
        items.append(
            _feed.IntelItem(
                index=9,
                category="disaster",
                title="M5.6 Earthquake — Andaman Sea",
                snippet="USGS reported a magnitude 5.6 offshore tremor; no tsunami warning issued.",
                source="USGS SEISMIC",
                published="LIVE",
                severity="warning",
                media_type="alert",
            )
        )
        wx = _feed.build_weather_snapshot(
            "Kolkata, India",
            {
                "current": {"weather_code": 1, "temperature_2m": 18.2, "apparent_temperature": 17.5, "relative_humidity_2m": 62, "wind_speed_10m": 8.0},
                "daily": {"time": ["2026-12-26", "2026-12-27", "2026-12-28"], "weather_code": [1, 3, 0], "temperature_2m_max": [24.0, 23.0, 25.0], "temperature_2m_min": [13.0, 14.0, 13.0], "precipitation_probability_max": [5, 20, 0]},
            },
        )
        items.extend(wx["items"])
        _feed.reindex_items(items)

        clips = [
            _feed.IntelItem(index=i, category=it.category, title=it.title, snippet=it.snippet, source=it.source, duration="01:15", media_type="clip", clip_query=it.title).to_dict()
            for i, it in enumerate(items[:6], 1)
        ]

        w = HoloIntelDashboardWidget()
        w.resize(840, 540)
        w.set_bundle({
            "items": [it.to_dict() for it in items],
            "clips": clips,
            "weather": wx,
            "alerts": [it.to_dict() for it in items if it.category == "disaster"],
            "updated_at": "01:05:00",
        }, topic="TOP WORLD NEWS TODAY")
        w.show()
        app.processEvents()

        # Verify ZERO URLs appear on any label in newspaper, headlines, or clips view
        scratch = Path(r"C:\Users\prosu\.gemini\antigravity\brain\d6e4acac-b9e8-4939-a035-84909b672550\scratch")
        for fmt in ("newspaper", "headlines", "clips"):
            w.set_view_format(fmt)
            app.processEvents()
            app.processEvents()
            for lbl in w.findChildren(QLabel):
                txt = lbl.text().lower()
                self.assertNotIn("http://", txt)
                self.assertNotIn("https://", txt)
            if scratch.parent.exists():
                scratch.mkdir(parents=True, exist_ok=True)
                w.grab().save(str(scratch / f"holo_intel_{fmt}.png"))

        # Test one-by-one user-choice playback + Next / Prev
        played: list[dict] = []
        w.play_item_requested.connect(lambda d: played.append(d))
        w.set_view_format("newspaper")
        picked_4 = w.play_by_index(index=4)
        self.assertIsNotNone(picked_4)
        self.assertIn("Mbappe", picked_4["title"])
        w.play_next()
        self.assertEqual(played[-1]["index"], 5)
        w.play_previous()
        self.assertEqual(played[-1]["index"], 4)

        # Category filters
        w.set_category("disaster")
        self.assertEqual(len(w.visible_items()), 1)
        w.set_category("technology")
        self.assertTrue(any("SpaceX" in it["title"] for it in w.visible_items()))
        w.close()

    def test_intel_dashboard_action_tool_discovered(self):
        reg = discover_actions(_PAI_DIR / "actions")
        self.assertTrue(reg.has("intel_dashboard"))

        # Simulate player interface for play_item
        class _FakePlayer:
            def __init__(self):
                self.cmds = []

            def get_intel_state(self):
                return {"count": 2, "playing_index": 1}

            def control_intel_dashboard(self, cmd):
                self.cmds.append(cmd)
                return {
                    "index": cmd.get("item_index") or 2,
                    "category": "general",
                    "source": "NBC NEWS",
                    "title": "Pope Leo appeals for unity",
                    "snippet": "Christmas Eve message cited unity without mentioning conflicts.",
                }

        fp = _FakePlayer()
        out = reg.run("intel_dashboard", {"action": "play_item", "item_index": 1}, {"player": fp})
        self.assertIn("[PLAY_STORY #1]", out)
        self.assertNotIn("https://", out)

    def test_mainwindow_and_paiui_show_intel_news_end_to_end(self):
        from PyQt6.QtWidgets import QApplication
        import ui

        app = QApplication.instance() or QApplication([])
        win = ui.MainWindow(str(_PAI_DIR / "config" / "face.png"))
        pui = ui.PaiUI(win)
        pui.show_intel_news(USER_SAMPLE_NEWS, title="TOP WORLD NEWS TODAY", category="general", enrich_async=False)
        app.processEvents()
        st = pui.get_intel_state()
        self.assertTrue(st["visible"])
        self.assertEqual(st["count"], 8)
        picked = pui.control_intel_dashboard({"action": "play_item", "item_index": 4})
        self.assertEqual(picked["index"], 4)
        self.assertIn("Mbappe", picked["title"])
        win.close()


if __name__ == "__main__":
    unittest.main()
