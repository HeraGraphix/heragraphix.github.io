#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import unittest
import update_news as engine


def make_article(title, summary="", content=""):
    return {
        "id": "test_1",
        "title": title,
        "summary": summary or title,
        "content": content or f"{title} පිළිබඳ සම්පූර්ණ විස්තර.",
        "source_name": "අද දෙරණ",
        "source_url": "https://sinhala.adaderana.lk/news/1",
        "published_at_ms": 1700000000000,
    }


class TestUpdateNewsIntelligence(unittest.TestCase):
    def test_red_alert_in_summary_triggers_emergency(self):
        art = make_article(
            "කාලගුණ විද්‍යා දෙපාර්තමේන්තුවෙන් විශේෂ නිවේදනයක්",
            summary="දිස්ත්‍රික්ක 8කට නායයෑම් රතු නිවේදන නිකුත් කෙරේ",
        )
        scored = engine.calculate_importance(art)
        self.assertEqual(scored["importance_tier"], "emergency")

    def test_interpol_red_notice_does_not_trigger_emergency(self):
        art = make_article("අපරාධකරු අත්අඩංගුවට ගැනීමට ජාත්‍යන්තර රතු නිවේදන නිකුත් කෙරේ")
        scored = engine.calculate_importance(art)
        self.assertNotEqual(scored["importance_tier"], "emergency")

    def test_road_closure_triggers_notification(self):
        art = make_article("පස් කන්දක් කඩා වැටීමෙන් නුවර - කොළඹ ප්‍රධාන මාර්ගය වසා දැමේ")
        scored = engine.calculate_importance(art)
        self.assertIn(scored["importance_tier"], ("high", "urgent", "emergency"))

    def test_important_death_actor_not_blocked_as_fluff(self):
        art = make_article("ප්‍රවීණ රංගන ශිල්පී නළු කමල් අභාවප්‍රාප්ත වෙයි")
        self.assertTrue(engine.should_keep_article(art))
        scored = engine.calculate_importance(art)
        self.assertIn(scored["importance_tier"], ("high", "urgent"))

    def test_funeral_followup_does_not_trigger_death_alert(self):
        art = make_article("ප්‍රවීණ කලාකරුගේ අවසන් කටයුතු හෙට සිදු කෙරේ")
        scored = engine.calculate_importance(art)
        self.assertEqual(scored["importance_tier"], "feed_only")

    def test_storm_flood_reservoir_and_sea_alerts(self):
        storm = engine.calculate_importance(make_article("බෙංගාල බොක්කේ අඩු පීඩන කලාපය සුළි කුණාටුවක් දක්වා වර්ධනය වෙයි"))
        self.assertEqual(storm["importance_tier"], "emergency")

        flood = engine.calculate_importance(make_article("කැලණි ගඟ පිටාර ගලයි - ගංවතුර තත්ත්වයක්"))
        self.assertEqual(flood["importance_tier"], "emergency")

        tank = engine.calculate_importance(make_article("රාජාංගණය වැවේ වාන් දොරටු විවෘත කෙරේ"))
        self.assertEqual(tank["importance_tier"], "emergency")

        sea = engine.calculate_importance(make_article("මුහුද රළු වීම හේතුවෙන් ධීවර ප්‍රජාවට අනතුරු ඇඟවීම්"))
        self.assertEqual(sea["importance_tier"], "emergency")

    def test_temperature_and_earthquake_alerts(self):
        heat = engine.calculate_importance(make_article("දිවයිනේ ප්‍රදේශ රැසක උෂ්ණත්වය ඉහළ යාම පිළිබඳ අවවාදාත්මක නිවේදනයක්"))
        self.assertIn(heat["importance_tier"], ("high", "urgent", "emergency"))

        quake = engine.calculate_importance(make_article("ඉන්දියන් සාගරයේ භූමිකම්පාවක් - ශ්‍රී ලංකාවට සුනාමි අවදානමක් නැත"))
        self.assertEqual(quake["importance_tier"], "emergency")

    def test_war_fuel_inflation_and_state_loss(self):
        war = engine.calculate_importance(make_article("මැදපෙරදිග යුද්ධය උග්‍ර වෙයි - හෝමූස් සමුද්‍ර සන්ධියේ මිසයිල ප්‍රහාර"))
        self.assertIn(war["importance_tier"], ("high", "urgent"))

        fuel = engine.calculate_importance(make_article("තෙල් මිල සහ ඉන්ධන මිල අද මධ්‍යම රාත්‍රියේ සිට සංශෝධනය වෙයි"))
        self.assertIn(fuel["importance_tier"], ("high", "urgent"))

        inflation = engine.calculate_importance(make_article("මෙරට උද්ධමන වේගය ඉහළට - මහ බැංකු නවතම වාර්තාව"))
        self.assertIn(inflation["importance_tier"], ("high", "urgent"))

        state_loss = engine.calculate_importance(make_article("රාජ්‍ය ආයතනයකට රුපියල් කෝටි 120ක පාඩු - කෝප් කමිටු වාර්තාව"))
        self.assertIn(state_loss["importance_tier"], ("high", "urgent"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
