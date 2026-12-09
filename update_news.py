#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hera News Automation Engine for GitHub Actions & Local Execution
- Fetches news from 3 trusted fast digital broadcasters: News 1st, ITN News, Ada Derana
- High-precision Sinhala News Intelligence & Smart Notification Filter
- Breaking Match Toss & Sports Deciders detection
- Guaranteed https image extraction & full article body extraction
- True publication timestamp extraction with strict chronological sorting (Newest to Oldest)
- Realtime Database sync (news/items, news/feed, news/meta)
- Firebase Cloud Messaging (FCM) topic 'news' notification with Hera Keyboard Flutter payload
- Generates news.json for GitHub Pages
"""

import os
import sys
import re
import json
import html
import time
import email.utils
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

SL_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
NEWS_JSON_FILE = "news.json"
STATE_FILE = ".news_engine_state.json"

SINHALA_MONTHS = {
    "ජනවාරි": 1, "පෙබරවාරි": 2, "මාර්තු": 3, "අප්‍රේල්": 4,
    "මැයි": 5, "ජූනි": 6, "ජූලි": 7, "අගෝස්තු": 8,
    "සැප්තැම්බර්": 9, "ඔක්තෝබර්": 10, "නොවැම්බර්": 11, "දෙසැම්බර්": 12
}

HERA_CONFIG = {
    "project_id": "hera-keyboard",
    "database_url": "https://hera-keyboard-default-rtdb.firebaseio.com",
    "topic": "news",
    "retention_hours": 72,
    "max_feed_items": 100,
    "max_json_items": 100,
    "max_notifications_per_day": 15,
    "max_notifications_per_hour": 3,
    "minimum_scan_gap_minutes": 7,
    "high_priority_gap_minutes": 20,
    "urgent_gap_minutes": 3,
    "high_priority_threshold": 55,
    "urgent_threshold": 80
}

HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update({
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8',
    'Accept-Language': 'si,en-US;q=0.9,en;q=0.8',
})

def get_now_sl():
    return datetime.now(SL_TIMEZONE)

def http_get(url, timeout=20):
    # 1. Primary: curl_cffi with Chrome/Safari browser TLS impersonation
    try:
        from curl_cffi import requests as cffi_requests
        for profile in ('chrome124', 'chrome120', 'safari17_0'):
            try:
                resp = cffi_requests.get(
                    url,
                    impersonate=profile,
                    timeout=timeout,
                    verify=True,
                    headers={'Accept-Language': 'si,en-US;q=0.9,en;q=0.8'}
                )
                if resp.status_code == 200 and resp.content:
                    try:
                        return resp.content.decode('utf-8')
                    except Exception:
                        return resp.text
                print(f"cffi notice ({profile}): GET {url} status {resp.status_code}")
                if resp.status_code in (404, 410):
                    return None
            except Exception as e:
                print(f"cffi notice ({profile}): GET {url} error: {e}")
    except Exception as e:
        print(f"cffi import notice: {e}")

    # 2. Fallback: Standard requests Session
    try:
        resp = HTTP_SESSION.get(url, timeout=timeout)
        if resp.status_code == 200:
            if resp.content:
                try:
                    return resp.content.decode('utf-8')
                except Exception:
                    return resp.text
    except Exception:
        pass

    # 3. Fallback: curl CLI (fail on HTTP >= 400 so 403 challenge pages are not returned)
    try:
        import subprocess
        cmd = ['curl', '-s', '-f', '-L', '--compressed', '--max-time', str(timeout), url]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='ignore')
        if res.returncode == 0 and res.stdout and len(res.stdout.strip()) > 20:
            return res.stdout
    except Exception:
        pass

    return None

def clean_text(text):
    if not text:
        return ""
    text = html.unescape(str(text))
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'^\s*\d{1,2}-\d{1,2}-\d{4}\s*\|\s*\d{1,2}:\d{2}\s*(?:AM|PM)\s*', '', text, flags=re.I)
    text = re.sub(r'\s*COLOMBO\s*\(\s*News\s*1st\s*\)\s*-\s*', '', text, flags=re.I)
    text = re.sub(r'\s*-\s*ශ්‍රී ලංකා ප්‍රවෘත්ති.*$', '', text)
    text = re.sub(r'Listen to this Audio\s*(?:AI Generated)?', '', text, flags=re.I)
    text = text.replace('\xa0', ' ')
    text = re.sub(r'\s+', ' ', text).strip()
    return re.sub(r'[\s.\-–—:|]+$', '', text).strip()

def normalize_image_url(url):
    clean = str(url or "").strip()
    if not clean:
        return ""
    clean = re.sub(r'^http://', 'https://', clean, flags=re.I)
    if not clean.lower().startswith('https://'):
        return ""
    return clean.replace(' ', '%20')

def title_tokens(title):
    cleaned = re.sub(r'[^\u0D80-\u0DFFa-zA-Z0-9\s]', ' ', str(title or '')).lower()
    stopwords = {
        'සහ', 'හා', 'හෝ', 'එක්', 'අද', 'හෙට', 'සිට', 'සඳහා', 'බව', 'යයි',
        'වෙයි', 'කරයි', 'මහතා', 'වෙත', 'ගැන', 'ලෙස', 'යන', 'මෙම'
    }
    return {word for word in cleaned.split() if len(word) >= 3 and word not in stopwords}

def token_similarity(left, right):
    if not left or not right:
        return 0.0
    shared = len(left.intersection(right))
    return shared / min(len(left), len(right))

def has_sri_lanka_context(text):
    return bool(re.search(
        r'(ශ්‍රී\s*ලංකා|ශ්‍රීලංකා|ලංකාව|මෙරට|දිවයින|කොළඹ|රුපියල්|ලංකා\s*කණ්ඩායම|අපේ\s*රට|නැගී\s*එන\s*තරු|සිංහයින්)',
        str(text or ''),
        re.I,
    ))

def is_foreign_only(text):
    value = str(text or '')
    foreign_marker = bool(re.search(
        r'(විදෙස්\s*මාධ්‍ය|විදේශීය|ඉන්දියාව|ඉන්දියාවේ|පාකිස්තානය|පාකිස්තාන|'
        r'ඇමරිකාව|ඇමරිකාවේ|අමෙරිකාව|අමෙරිකාවේ|කැලිෆෝනියා|හොන්ඩුරාස්|'
        r'රුසියාව|රුසියාවේ|යුක්රේන|ඊශ්‍රායල|ගාසා|චීනය|ස්පාඤ්ඤ|මැදපෙරදිග|හෝමූස්|'
        r'බ්‍රිතාන්‍ය|ප්‍රංශය|ජපානය|කොරියාව|ඔස්ට්‍රේලියාව|යුරෝපය|අප්‍රිකාව|'
        r'ලොව|ලෝකයේ|ගෝලීය)',
        value,
        re.I,
    ))
    return foreign_marker and not has_sri_lanka_context(value)

def has_significant_public_event(text):
    return bool(re.search(
        r'(අභාවප්‍රාප්ත|දිවියෙන්\s*සමුගනී|අපවත්\s*වෙයි|අවසන්\s*හුස්ම|මිය\s*යයි|ජීවිතක්ෂයට|'
        r'රෝහල්ගත|අත්අඩංගුවට|සිරදඬුවම්|ඉල්ලා\s*අස්වෙයි|ධුරයෙන්\s*ඉවත්|වැඩ\s*තහනම්|'
        r'ජාතික\s*සම්මාන|ලෝක\s*වාර්තාව)',
        str(text or ''),
        re.I,
    ))

def is_relevant_foreign_news(text):
    value = str(text or '')
    return bool(re.search(
        r'(ලොව\s*විශාලතම|ලෝකයේ\s*විශාලතම|ගෝලීය|ජාත්‍යන්තර\s*හදිසි|'
        r'ලෝක\s*කුසලාන|ඔලිම්පික්|සුනාමි|භූමිකම්පා|භූ\s*කම්පන|භූ\s*චලන|වසංගත|'
        r'තෙල්\s*මිල|බොරතෙල්\s*මිල|ජාත්‍යන්තර\s*වෙළඳපොළ|දැවැන්ත\s*සයිබර්|හැක්\s*කිරීම|'
        r'යුද්ධය\s*(?:උග්‍ර|ඇරඹේ|තීව්‍ර)|මිසයිල\s*ප්‍රහාර|ගුවන්\s*ප්‍රහාර|හෝමූස්)',
        value,
        re.I,
    ))

def is_blocked_fluff(text):
    value = str(text or '')
    if has_significant_public_event(value):
        return False
    return bool(re.search(
        r'(ලග්න\s*පලාපල|කේන්දර|ජ්‍යොතිෂ|රාහු\s*කාලය|ලොතරැයි|'
        r'වෙළඳ\s*දැන්වීම|වට්ටම්\s*දීමනා|ඕපාදූප|ගොසිප්|gossip|'
        r'නළු\s*නිළි|විවාහ\s*ගිවිස|දික්කසාද)',
        value,
        re.I,
    ))

def is_political_fluff(text):
    return bool(re.search(
        r'(පාර්ලිමේන්තුවේ\s*(උණුසුම්|කසුකුසුව|බහින්බස්|ගෝෂා|කෑකෝ|විරෝධතා|ලණු)|'
        r'එකිනෙකාට\s*(චෝදනා|දොස්)|මඩ\s*ප්‍රහාර|දේශපාලන\s*(වාග්\s*සටන්|ඕපාදූප|පොරය|ගොසිප්)|'
        r'මන්ත්‍රීවරු\s*ගහගනී|සභාව\s*කල්\s*තබයි|සභාවේ\s*උණුසුම්|කුණුහරුප|අභියෝග\s*කරයි)',
        str(text or ''),
        re.I
    ))

def is_political_statement_or_speech(text):
    return bool(re.search(
        r'(අමාත්‍ය\s+[^\n–—]+(?:පවසයි|කියයි|සඳහන්\s*කරයි|අවධාරණය|පෙන්වා\s*දෙයි)|'
        r'අමාත්‍යවරයා\s*(?:පවසයි|කියයි|සඳහන්)|'
        r'මන්ත්‍රී\s+[^\n–—]+(?:පවසයි|කියයි)|'
        r'මන්ත්‍රීවරයා\s*(?:පවසයි|කියයි)|'
        r'මාධ්‍ය\s*හමුවකදී\s*පවසයි|මාධ්‍ය\s*හමුවේ\s*කියයි|ප්‍රවෘත්ති\s*සාකච්ඡාවේදී\s*(?:පවසයි|කියයි)|'
        r'ජනහමුවක්\s*අමතමින්|රැලියක්\s*අමතමින්|දේශපාලන\s*(?:පක්ෂ|වේදිකා|සන්ධාන|පොරය|ගොසිප්)|'
        r'සමගි\s*ජන\s*බලවේග|ජාතික\s*ජන\s*බලවේග|ශ්‍රී\s*ලංකා\s*පොදුජන|එක්සත්\s*ජාතික|'
        r'විපක්ෂ\s*නායක\s*(?:පවසයි|කියයි)|ආණ්ඩුවේ\s*අපේක්ෂාව|හිටපු\s*(?:ජනාධිපති|අමාත්‍ය)\s*(?:පවසයි|කියයි)|'
        r'ජනතාවට\s*පොරොන්දු|ඡන්ද\s*ව්‍යාපාර|මැතිවරණ\s*ප්‍රචාරක)',
        str(text or ''),
        re.I
    ))

def is_ceremonial_fluff(text):
    value = str(text or '')
    if re.search(r'(වාන්\s*දොරටු|ජලාශ|වැව්?)', value, re.I):
        return False
    return bool(re.search(
        r'(ශ්‍රමදාන|පවිත්‍රතා\s*වැඩසටහන|අත්තම|සමාරම්භක\s*උත්සව|නායකත්ව\s*පුහුණු|'
        r'සම්මාන\s*ප්‍රදාන|සමරු\s*උත්සව|ශිෂ්‍යත්ව\s*ප්‍රදාන|පැළ\s*සිටුවීමේ|වෘත්තීය\s*පුහුණු|'
        r'සුව\s*සායන|රුක්\s*රෝපණ|පුස්තකාල\s*සතිය|ප්‍රදර්ශනයක්\s*පැවැත්වේ|'
        r'නව\s*ගොඩනැගිල්ලක්|විවෘත\s*කෙරේ|මුල්ගල\s*තැබේ|උත්සවයකදී|අත්සන්\s*කෙරේ)',
        value,
        re.I
    ))

def should_keep_article(article):
    text = f"{article.get('title', '')} {article.get('summary', '')} {article.get('content', '')}"
    # Lankadeepa completely purged
    if article.get('source_name') == 'ලංකාදීප' or str(article.get('id', '')).startswith('lk_'):
        return False
    # Reject corrupted/mojibake text
    if any(m in text for m in ('à·', 'à¶', 'à¸', 'à¹', 'â€™')):
        return False
    if is_blocked_fluff(text):
        return False
    if is_foreign_only(text):
        article['category'] = 'විදේශීය පුවත්'
        return is_relevant_foreign_news(text)
    return True

def is_sports_news(title, text):
    combined = f"{title} {text}".lower()
    return bool(re.search(
        r'(ක්‍රිකට්|පාපන්දු|ක්‍රීඩා|තරගාවලිය|තරඟාවලිය|ශූරතාව|ඔලිම්පික්|පැරා\s*ක්‍රීඩා|විකට්|ලකුණු|පිතිකර|පන්දු\s*යැව|අවසන්\s*මහා\s*තරග|ටෙස්ට්\s*තරග|එක්දින|විස්සයි20|t20|odi|ipl|lpl|icc|fifa|world\s*cup|තරගය\s*ජය|ජයග්‍රහණය\s*කරයි|පදක්කම|පදක්කම්|ශ්‍රී\s*ලංකා\s*කණ්ඩායම|ක්‍රීඩක|කාසියේ\s*වාසිය|කාසිය\s*වාසිය)',
        combined
    ))

def is_emergency_news(text, title="", summary=""):
    low = str(text or '').lower()
    regional_tsunami_or_quake = bool(re.search(
        r'(සුනාමි|භූ\s*චලන|භූ\s*කම්පන|භූමිකම්පා|භූ\s*කම්පනය)',
        low
    )) and bool(re.search(
        r'(ශ්‍රී\s*ලංකා|දිවයින|ඉන්දියන්\s*සාගර|බෙංගාල|සුනාමි\s*(?:අනතුරු|අවදානම්|නිවේදන))',
        low
    ))
    if is_foreign_only(low) and not regional_tsunami_or_quake:
        return False
    # Do not trigger emergency alerts on completed repairs, ceremonial reopenings, or Interpol criminal red notices
    title_str = str(title or '').lower()
    summary_str = str(summary or '').lower()
    lead_str = f"{title_str} {summary_str}".strip() or low
    if re.search(r'(ජනතා\s*අයිතියට|විවෘත\s*කෙරේ|ප්‍රතිසංස්කරණය|සහනාධාර\s*බෙදා)', title_str or lead_str) and not re.search(r'(වාන්\s*දොරටු|වාන්\s*දම|ජලාශ|වැව)', lead_str):
        return False
    if re.search(r'(අපරාධකරු|ජාත්‍යන්තර\s*රතු\s*නිවේදන|ඉන්ටර්පෝල්|\binterpol\b)', low):
        return False
    return bool(re.search(
        r'(රතු\s*නිවේදන|රතු\s*අනතුරු\s*ඇඟවීම්?|රතු\s*මට්ටමේ|'
        r'සුනාමි|භූ\s*චලන|භූ\s*කම්පන|භූමිකම්පා|භූ\s*කම්පනය|'
        r'ගංවතුර\s*(?:අවදානම්|අනතුරු\s*ඇඟවීම|තත්ත්ව|තර්ජන|පිටාර|ජල\s*මට්ටම|යටවෙයි)|ගංගා\s*(?:පිටාර|ජල\s*මට්ටම)|'
        r'නාය.{0,24}(?:අවදානම්|අනතුරු\s*ඇඟවීම|පූර්ව\s*අනතුරු|තත්ත්ව)|'
        r'හදිසි\s*ආපදා|ආපදා\s*(?:තත්ත්ව|අවදානම්|අනතුරු|කළමනාකරණ)|'
        r'සුළි\s*කුණාටු|සුළි\s*සුළං|කුණාටු\s*(?:අවදානම්|අනතුරු|තත්ත්ව)|පීඩන\s*අවපාත|අඩු\s*පීඩන\s*කලාප|'
        r'තද\s*සුළං\s*(?:අවදානම්|අනතුරු)|'
        r'අකුණු\s*(?:අනතුරු|අනතුරු\s*ඇඟවීම්)|ප්‍රබල\s*අකුණු|'
        r'මුහුදු?\s*(?:රළු|ඛාදනය).{0,20}(?:අවදානම්|අනතුරු|නිවේදන)|ධීවර.{0,20}(?:අනතුරු|අවවාද|මුහුදු\s*නොයන)|'
        r'වාන්\s*දොරටු|වාන්\s*දමයි|වාන්\s*දැමීම|ජලාශ.{0,24}(?:වාන්|මුදා\s*හැරේ|ජල\s*මට්ටම\s*ඉහළ)|'
        r'වැව්?.{0,24}(?:වාන්|බැම්ම.{0,15}අවදානම්|පිටාර)|'
        r'අධික\s*වැසි\s*අවදානම්|ඉවත්\s*වන්නැයි\s*දැනුම්|හදිසි\s*තත්ත්ව|ඇඳිරි\s*නීතිය|ලැව්\s*ගිනි|ගෑස්\s*කාන්දු)',
        lead_str
    ))

def is_citizen_price_or_impact(text):
    return bool(re.search(
        r'(ඉන්ධන\s*මිල|පෙට්‍රල්\s*මිල|ඩීසල්\s*මිල|තෙල්\s*මිල|භූමිතෙල්\s*මිල|ඔක්ටේන්|'
        r'සිපෙට්කෝ|\bceypetco\b|\bioc\b|සිනොපෙක්|\bsinopec\b|'
        r'ඉන්ධන\s*(?:හිඟය|පෝලිම්|සලාක|නිකුත්|සංශෝධන)|'
        r'ගෑස්\s*(?:මිල|හිඟය|සංශෝධන)|ලිට්‍රෝ\s*ගෑස්|ලාෆ්ස්\s*ගෑස්|බොරතෙල්\s*මිල|'
        r'බඩු\s*මිල|පාන්\s*මිල|බේකරි\s*නිෂ්පාදන|සහල්\s*මිල|හාල්\s*මිල|බිත්තර\s*මිල|අල\s*සහ\s*ලූනු|'
        r'කිරිපිටි\s*මිල|සීනි\s*මිල|එළවළු\s*මිල|ඖෂධ\s*මිල|ජීවන\s*වියදම|'
        r'විශේෂ\s*වෙළඳ\s*භාණ්ඩ\s*බදු|ආනයනික.*බද්ද|ආනයන\s*බදු|වැට්\s*බදු|\bVAT\b|TIN\b|ටින්\s*අංක|'
        r'දේශීය\s*ආදායම්|ආදායම්\s*බදු|උද්ධමන|මහ\s*බැංකු\s*(?:තීරණ|පොලී|වාර්තා)|පොලී\s*අනුපාත|'
        r'ඩොලරයේ\s*(?:මිල|අගය)|විදුලි\s*(?:ගාස්තු|බිල|කප්පාදු|සංශෝධන|යෝජනා)|ජල\s*(?:ගාස්තු|බිල|කප්පාදු|සංශෝධන)|'
        r'මහජන\s*උපයෝගිතා|PUCSL\b|ගාස්තු\s*(?:සංශෝධන|යෝජනා)|මිල\s*(?:සංශෝධන|යෝජනා)|'
        r'බස්\s*(?:ගාස්තු|වර්ජන)|දුම්රිය\s*(?:ගාස්තු|වර්ජන|ධාවනය\s*නැවතේ|ප්‍රමාද|පීලි\s*පනියි)|'
        r'පාසල්\s*(?:නිවාඩු|වසා\s*දැමේ)|විභාග\s*(?:ප්‍රතිඵල|කාලසටහන)|විදේශ\s*ගමන්\s*බලපත්‍ර)',
        str(text or ''),
        re.I
    ))

def is_public_disruption_or_strike(text):
    return bool(re.search(
        r'(වැඩ\s*වර්ජන|වැඩවර්ජන|අද\s*වර්ජනයක|හෙට\s*වර්ජනයක|වර්ජනයට\s*එක්වෙයි|වර්ජන\s*(?:ක්‍රියාමාර්ග|තීරණය|ආරම්භ|ඇරඹේ)|'
        r'ලෙඩ\s*නිවාඩු|ලෙඩවෙයි|අසනීප\s*නිවාඩු|වෘත්තීය\s*(?:සමිති\s*රැසක්|සමිති\s*ක්‍රියාමාර්ග)|'
        r'සේවා\s*(?:අඩපණ|නවතී|ඇනහිටී)|දුම්රිය.*පීලි\s*පනියි|පීලි\s*පැනීම)',
        str(text or ''),
        re.I
    ))

def is_major_cyber_attack(text):
    return bool(re.search(
        r'(CIA\b|FBI\b|Pentagon|සයිබර්\s*ප්‍රහාර|දැවැන්ත\s*හැක්\s*කිරීම|පරිගණක\s*පද්ධති.*සයිබර්|'
        r'දත්ත\s*පද්ධති\s*හැක්|ගෝලීය\s*තොරතුරු\s*පද්ධති.*ප්‍රහාර|අන්තර්ජාල\s*පද්ධති.*අඩපණ)',
        str(text or ''),
        re.I
    ))

def is_space_or_science_news(text):
    return bool(re.search(
        r'(අභ්‍යවකාශ\s*(?:යානා|මෙහෙයුම|මධ්‍යස්ථාන|ගමන)|ගගනගාමී|නාසා\s*(?:ආයතන|මෙහෙයුම)|\bNASA\b|'
        r'චන්ද්‍ර\s*මෙහෙයුම|අඟහරු\s*මෙහෙයුම|රොකට්\s*යානය|Shenzhou\b|ෂෙන්ෂෝ|අභ්‍යවකාශයට)',
        str(text or ''),
        re.I
    ))

def is_severe_accident_or_fatal(text, title="", summary=""):
    value = str(text or '')
    lead_str = f"{title} {summary}".strip() or value
    # Exclude funeral/obituary follow-up articles so they don't trigger breaking accident alerts
    if re.search(r'(අවසන්\s*කටයුතු|අවසන්\s*ගමන්|ආදාහන|භූමදාන|නිසල\s*දේහය)', value, re.I):
        return False
    if is_foreign_only(value):
        return False
    return bool(re.search(
        r'(මාරක\s*(?:රිය|දුම්රිය)\s*අනතුර|ගැටී.*(?:මරුට|ජීවිතක්ෂයට)|අනතුරකින්.*(?:මරුට|ජීවිතක්ෂයට)|'
        r'පුද්ගලයින්.*(?:මරුට|ජීවිතක්ෂයට)|ළමයෙකු\s*මරුට|මහා\s*ගින්න|ගින්නක්\s*හටගනී|'
        r'ප්‍රධාන\s*මාර්ගය\s*වැසේ|ගමනාගමනය\s*ඇනහිටී)',
        lead_str,
        re.I
    ))

def is_road_closure_or_traffic(text, title="", summary=""):
    value = str(text or '')
    if is_foreign_only(value):
        return False
    lead_str = f"{title} {summary}".strip() or value
    return bool(re.search(
        r'(මාර්ග\s*වැසීම්|මාර්ගය\s*වසා\s*දැමේ|මාර්ග\s*වසා|ප්‍රධාන\s*මාර්ගය\s*වැසේ|'
        r'පාර\s*වැසේ|පාර\s*වසා|අධිවේගී\s*මාර්ගය\s*(?:වැසේ|වසා|අවහිර)|'
        r'රථවාහන\s*ගමනාගමනය\s*(?:වසා|නතර|ඇනහිටී|සීමා|අත්හිටුව)|'
        r'මාර්ගය\s*අවහිර|ගමනාගමනය\s*ඇනහිටී|පස්\s*කඳු.{0,20}මාර්ග|ගල්\s*පෙරළී.{0,20}මාර්ග|'
        r'දුම්රිය\s*මාර්ගය\s*(?:අවහිර|වැසේ))',
        lead_str,
        re.I
    ))

def is_important_death(text, title="", summary=""):
    value = str(text or '')
    if re.search(r'(අවසන්\s*කටයුතු|අවසන්\s*ගමන්|ආදාහන|භූමදාන|නිසල\s*දේහය)', value, re.I):
        return False
    lead_str = f"{title} {summary}".strip() or value
    has_death = bool(re.search(
        r'(අභාවප්‍රාප්ත|දිවියෙන්\s*සමුගනී|අපවත්\s*වෙයි|අවසන්\s*හුස්ම|මිය\s*යයි|ජීවිතක්ෂයට|මරුට)',
        lead_str,
        re.I
    ))
    if not has_death:
        return False
    notable_figure = bool(re.search(
        r'(ප්‍රවීණ|ජනප්‍රිය|සම්මානලාභී|ලෝක\s*ප්‍රකට|ජාතික\s*කණ්ඩායමේ|'
        r'හිටපු\s*(?:ජනාධිපති|අගමැති|අමාත්‍ය|කථානායක|මන්ත්‍රී)|'
        r'අමාත්‍ය|මන්ත්‍රී|මහනායක|නාහිමි|අනුනායක|හිමිපාණන්|'
        r'රංගන\s*ශිල්පී|කලාකරු|ගායක|ගායිකා|නළු|නිළි|මාධ්‍යවේදී|විද්වත්|මහාචාර්ය|විශේෂඥ\s*වෛද්‍ය|පොලිස්පති|හමුදාපති)',
        lead_str,
        re.I
    ))
    multi_fatality = bool(re.search(
        r'(?:පුද්ගලයින්|දෙනෙකු|දෙනෙක්)\s*(?:\d+|කිහිප).{0,25}(?:මරුට|ජීවිතක්ෂයට|මිය\s*යයි)',
        lead_str,
        re.I
    ))
    return notable_figure or multi_fatality

def is_major_war_or_geopolitical(text):
    return bool(re.search(
        r'(යුද්ධය\s*(?:උග්‍ර|ඇරඹේ|තීව්‍ර)|යුද\s*(?:තත්ත්ව|ගැටුම්)|'
        r'මිසයිල\s*ප්‍රහාර|ගුවන්\s*ප්‍රහාර|න්‍යෂ්ටික\s*(?:අවදානම්|ප්‍රහාර)|'
        r'මැදපෙරදිග\s*(?:යුද|ගැටුම්|අර්බුද)|හෝමූස්\s*සමුද්‍ර\s*සන්ධිය)',
        str(text or ''),
        re.I
    ))

def is_major_state_loss_or_corruption(text):
    return bool(re.search(
        r'(රාජ්‍ය\s*(?:දේපළ|මුදල්|ආයතන).{0,30}(?:හානි|අලාභ|පාඩු|වංචා|අවභාවිත)|'
        r'මහජන\s*දේපළ\s*(?:හානි|විනාශ)|'
        r'රජයට\s*(?:රුපියල්\s*)?(?:කෝටි|බිලියන|මිලියන).{0,30}(?:පාඩු|අලාභ|හානි)|'
        r'(?:කෝප්\s*කමිටු|\bCOPE\b|\bCOPA\b|විගණකාධිපති\s*වාර්තා).{0,40}(?:කෝටි|බිලියන|පාඩු|අලාභ|වංචා|අවභාවිත))',
        str(text or ''),
        re.I
    ))

def calculate_importance(article):
    title = article.get('title', '')
    summary = article.get('summary', '')
    content = article.get('content', '')
    text = f"{title} {summary} {content}"
    score = 30
    reasons = []

    # 1. Foreign penalties / boosts
    if is_foreign_only(text):
        reasons.append("foreign_context")
        score -= 35
        if is_relevant_foreign_news(text):
            score += 25
            reasons.append("global_impact")

    # 2. Strict Negative Fluff Penalties (Never alert users on routine junk)
    if is_blocked_fluff(text):
        score -= 60
        reasons.append("blocked_fluff")

    if is_political_fluff(text):
        score -= 50
        reasons.append("political_fluff")

    # Political rhetoric / speeches / ministerial PR (Keep in feed, never notify!)
    if is_political_statement_or_speech(text):
        score -= 35
        reasons.append("political_statement")

    # Ceremonial & opening ribbon-cutting PR
    if is_ceremonial_fluff(text):
        score -= 40
        reasons.append("ceremonial_fluff")

    # 3. Life Safety, Catastrophic Emergencies & Severe Warnings (+65)
    emergency = is_emergency_news(text, title, summary)
    if emergency:
        score += 65
        reasons.append("life_safety")

    # 4. Severe Road Accidents, Road Closures & Fatal Disasters (+55)
    if is_severe_accident_or_fatal(text, title, summary):
        score += 55
        reasons.append("fatal_or_severe_accident")

    if is_road_closure_or_traffic(text, title, summary):
        score += 55
        reasons.append("road_closure_or_traffic")

    # 4b. Important Deaths & Prominent Figure Obituaries (+50)
    if is_important_death(text, title, summary):
        score += 50
        reasons.append("important_death")

    # 5. Citizen Financial, Cost of Living, Prices, Taxes & Utility Tariffs (+55 to +70)
    if is_citizen_price_or_impact(text):
        score += 55
        if re.search(r'(මිල\s*(?:ඉහළ|පහළ|වැඩි|අඩු|සංශෝධනය)|බදු\s*(?:පැනවේ|වැඩි|අඩු|සංශෝධනය)|ගාස්තු\s*(?:සංශෝධන|යෝජනා)|අනිවාර්යයි|අවසාන\s*දිනය|සහන)', text, re.I):
            score += 15
        reasons.append("citizen_price_impact")

    # 5b. Public Service Strikes, Sick Leave & Transport Disruptions (+40 to +55)
    if is_public_disruption_or_strike(text):
        score += 40
        if re.search(r'(සියලු\s*සේවකයින්|සමස්ත|රැසක්|අද\s*වර්ජනයක|හෙට\s*ලෙඩවෙයි|පීලි\s*පනියි)', text, re.I):
            score += 15
        reasons.append("public_disruption_or_strike")

    # 6. Major Global Cyber Attacks & Major Intel Leaks (+55, High Priority)
    if is_major_cyber_attack(text):
        score += 55
        if "foreign_context" in reasons:
            score += 35  # Neutralize foreign penalty for critical cyber security alerts
        reasons.append("major_cyber_attack")

    # Space & Science Milestones: Keep in news feed (feed_only), no push notification
    if is_space_or_science_news(text):
        article["category"] = "විශේෂාංග"
        score = min(score, 45)
        reasons.append("space_science_feed_only")

    # 7. Breaking News / Flash alerts (+45)
    if re.search(r'(විශේෂ\s*(පුවත|නිවේදනය)|හදිසි\s*නිවේදනය|ක්ෂණික\s*පුවත්|දැන්\s*ලැබුණු\s*පුවත|breaking\s*news|news\s*alert|\balert\b|flash\s*news)', text, re.I):
        score += 45
        reasons.append("breaking_news")

    # 8. Weather Forecasts, Storms, Reservoirs, Sea & Temperature Alerts (+42)
    if re.search(
        r'(කාලගුණ\s*විද්‍යා|කාලගුණ\s*නිවේදන|කාලගුණ\s*අනාවැකි|තැනින්\s*තැන\s*වැසි|පළාත්\s*රැසකට.*වැසි|'
        r'ගිගුරුම්\s*සහිත\s*වැසි|තද\s*වැසි|අධික\s*වැසි|මිලිමීටර්\s*\d+|මි\.මී\s*\d+|අකුණු\s*අනතුරු|'
        r'වායු\s*ගුණාත්මක|අධික\s*උෂ්ණත්ව|උෂ්ණත්වය\s*(?:ඉහළ|පහළ|අංශක|\d+)|උණුසුම්\s*(?:කාලගුණ|තත්ත්ව|අවවාද)|'
        r'දැඩි\s*උණුසුම|සෙල්සියස්|°C|අවවාදාත්මක\s*නිවේදන|'
        r'මුහුදු\s*රළු|මුහුද\s*රළු|මුහුදු\s*ඛාදනය|රළ\s*පහර|'
        r'සුළි\s*කුණාටු|කුණාටු|අඩු\s*පීඩන\s*කලාප|පීඩන\s*අවපාත|තද\s*සුළං|සුළං\s*තත්ත්ව|'
        r'ගංවතුර|වාන්\s*දොරටු|වාන්\s*දමයි|ජලාශ.{0,24}(?:වාන්|ජල\s*මට්ටම|පිරී|විවෘත)|'
        r'වැව්?.{0,24}(?:වාන්|ජල\s*මට්ටම|පිරී|විවෘත)|භූ\s*චලන|භූමිකම්පා)',
        text,
        re.I
    ):
        score += 42
        reasons.append("weather_alert")

    # 8b. Major War Escalations & Geopolitical / Oil Crises (+45)
    if is_major_war_or_geopolitical(text):
        score += 45
        if "foreign_context" in reasons:
            score += 25  # Allow major war/oil/global crisis alerts to clear notification threshold
        reasons.append("major_war_or_geopolitical")

    # 9. Major Crimes, Big Scams, State Losses & National Security (+35 to +40)
    if is_major_state_loss_or_corruption(text):
        score += 40
        reasons.append("major_state_loss")
    if re.search(r'(මුදල්\s*වංචා|රුපියල්\s*කෝටි|රුපියල්\s*ලක්ෂ|ලක්ෂ\s*ගණනින්|බැංකු\s*ගිණුම්|online\s*වංචා|whatsapp.*වංචා|තෑගි\s*පාර්සල්.*වංචා|රන්\s*භාණ්ඩ\s*කොල්ල|මහා\s*පරිමාණ\s*(මත්ද්‍රව්‍ය|කොල්ල|හොරකම්)|සයිබර්\s*ප්‍රහාර|දැවැන්ත\s*හොරකම|අල්ලස්\s*හෝ\s*දූෂණ|CID\b|TID\b|විශේෂ\s*කාර්ය\s*බලකා|නෞකා\s*අනතුර)', text, re.I):
        score += 35
        reasons.append("crime_or_scam")

    # 9. National Policy, Gazette, IMF & Supreme Court Rulings (+25 only if NOT political speech)
    if not is_political_statement_or_speech(text) and re.search(r'(අතිවිශේෂ\s*ගැසට්|imf\s*(?:ණය|වාරිකය|ගිවිසුම)|ශ්‍රේෂ්ඨාධිකරණ\s*තීන්දුව|අධිකරණ\s*තීන්දුව|පනත\s*(?:සම්මත|අනුමත)|කැබිනට්\s*(?:තීරණ|අනුමැති))', text, re.I):
        score += 25
        reasons.append("national_policy")

    # 10. Major Sports Deciders & Finals Toss (+42 to +45)
    is_defeat = bool(re.search(
        r'(පරාජය|පරාජය\s*වෙයි|පරාජයට\s*පත්වෙයි|පරාජය\s*විය|පැරදෙයි|පැරදුණ|පැරදුන)',
        text,
        re.I
    ))
    is_routine_practice = bool(re.search(r'(පුහුණු\s*සැසිය|ක්‍රීඩකයන්\s*නම්|සංචිතය\s*නම්)', text, re.I))

    # Match Toss of Finals, Deciders, Tri-series, World Cups
    is_finals_or_decider_toss = bool(re.search(r'(කාසියේ\s*වාසිය|කාසිය\s*වාසිය|කාසියේ\s*වාසි)', text, re.I)) and bool(re.search(r'(අවසන්|තුන්කොන්|ලෝක\s*කුසලාන|ශූරතාව|මහ\s*ගැටුම|final)', text, re.I))

    major_sport_event = not is_defeat and not is_routine_practice and bool(re.search(
        r'(අවසන්\s*මහා\s*තරග|අවසන්\s*මහ\s*ගැටුම|තුන්කොන්\s*සටන|අද\s*(පැවැත්වෙන|ක්‍රියාත්මක)\s*තරගය|'
        r'ශ්‍රී\s*ලංකා\s*-\s*පාකිස්තාන|ශ්‍රී\s*ලංකා\s*-\s*ඉන්දියා|ශ්‍රී\s*ලංකා\s*-\s*ඕස්ට්‍රේලියා|'
        r'ලෝක\s*කුසලාන|ශූරතාව|ඔලිම්පික්|පදක්කම|තරගාවලිය\s*ජය|විශිෂ්ට\s*ජයක්|'
        r'ශ්‍රී\s*ලංකාව\s*ජය|ශ්‍රී\s*ලංකා\s*කණ්ඩායම\s*ජය|'
        r'ශ්‍රී\s*ලංකා\s*(?:[\'"‘’]?A[\'"‘’]?|ඒ)\s*කණ්ඩායම.*(?:ජය|කිරුළ|ශූරතාව|අවසන්)|'
        r'නැගී\s*එන\s*තරු.*(?:ජය|කිරුළ|දිනූ|ශූරතාව|අවසන්)|'
        r'(?:කිරුළ|ශූරතාව|කුසලානය)\s*(?:දිනූ|දිනාගනී|හිමිකරගනී)|සිංහයින්ට\s*(?:ජය|විශිෂ්ට\s*ජයක්|සුබ\s*පැතුම්))',
        text,
        re.I
    ))

    if is_finals_or_decider_toss:
        score += 45
        if "foreign_context" in reasons:
            score += 35  # Neutralize foreign penalty for finals match toss
        reasons.append("major_sport_decider")
    elif major_sport_event and not re.search(r'(කාසියේ\s*වාසිය|කාසිය\s*වාසිය)', text, re.I):
        score += 42
        reasons.append("major_sport_decider")
    elif is_sports_news(title, text):
        if is_defeat:
            score -= 20
        else:
            score += 15
        reasons.append("sports_news")

    score = max(0, min(100, score))
    tier = "feed_only"
    if emergency:
        tier = "emergency"
    elif score >= HERA_CONFIG["urgent_threshold"] or "breaking_news" in reasons:
        tier = "urgent"
    elif score >= HERA_CONFIG["high_priority_threshold"]:
        tier = "high"

    article["importance_score"] = score
    article["importance_tier"] = tier
    article["importance_reasons"] = reasons
    return article

# ==================== SOURCE 1: NEWS 1ST (FASTEST LIVE WEB SCRAPER) ====================
def parse_newsfirst_datetime(text, href=""):
    m = re.search(r'(\d{1,2})-(\d{1,2})-(\d{4})\s*\|\s*(\d{1,2}):(\d{2})\s*(AM|PM)', text, re.I)
    if m:
        day, month, year, hour, minute, ampm = m.groups()
        dt_str = f"{year}-{int(month):02d}-{int(day):02d} {int(hour):02d}:{minute} {ampm.upper()}"
        try:
            dt = datetime.strptime(dt_str, "%Y-%m-%d %I:%M %p").replace(tzinfo=SL_TIMEZONE)
            return dt.strftime("%Y-%m-%d %H:%M:%S"), int(dt.timestamp() * 1000), True
        except Exception:
            pass

    # Extract date from URL path: e.g. /2026/10/29/
    url_m = re.search(r'/(\d{4})/(\d{2})/(\d{2})/', href or "")
    if url_m:
        year, month, day = url_m.groups()
        try:
            time_m = re.search(r'(\d{1,2}):(\d{2})\s*(AM|PM)', text, re.I)
            if time_m:
                hour, minute, ampm = time_m.groups()
                dt_str = f"{year}-{int(month):02d}-{int(day):02d} {int(hour):02d}:{minute} {ampm.upper()}"
                dt = datetime.strptime(dt_str, "%Y-%m-%d %I:%M %p").replace(tzinfo=SL_TIMEZONE)
                return dt.strftime("%Y-%m-%d %H:%M:%S"), int(dt.timestamp() * 1000), True
            else:
                # Listing does not have explicit time; flag as unverified so enrichment fetches real time
                dt = datetime(int(year), int(month), int(day), 8, 0, 0, tzinfo=SL_TIMEZONE)
                return dt.strftime("%Y-%m-%d %H:%M:%S"), int(dt.timestamp() * 1000), False
        except Exception:
            pass

    now = datetime.now(SL_TIMEZONE)
    return now.strftime("%Y-%m-%d %H:%M:%S"), int(now.timestamp() * 1000), False
    if m:
        day, month, year, hour, minute, ampm = m.groups()
        dt_str = f"{year}-{int(month):02d}-{int(day):02d} {int(hour):02d}:{minute} {ampm.upper()}"
        try:
            dt = datetime.strptime(dt_str, "%Y-%m-%d %I:%M %p").replace(tzinfo=SL_TIMEZONE)
            return dt.strftime("%Y-%m-%d %H:%M:%S"), int(dt.timestamp() * 1000)
        except Exception:
            pass

    # Extract date from URL path: e.g. /2026/10/29/
    url_m = re.search(r'/(\d{4})/(\d{2})/(\d{2})/', href or "")
    if url_m:
        year, month, day = url_m.groups()
        try:
            time_m = re.search(r'(\d{1,2}):(\d{2})\s*(AM|PM)', text, re.I)
            if time_m:
                hour, minute, ampm = time_m.groups()
                dt_str = f"{year}-{int(month):02d}-{int(day):02d} {int(hour):02d}:{minute} {ampm.upper()}"
                dt = datetime.strptime(dt_str, "%Y-%m-%d %I:%M %p").replace(tzinfo=SL_TIMEZONE)
            else:
                dt = datetime(int(year), int(month), int(day), 8, 0, 0, tzinfo=SL_TIMEZONE)
            return dt.strftime("%Y-%m-%d %H:%M:%S"), int(dt.timestamp() * 1000)
        except Exception:
            pass

    now = datetime.now(SL_TIMEZONE)
    return now.strftime("%Y-%m-%d %H:%M:%S"), int(now.timestamp() * 1000)

def fetch_newsfirst_news():
    articles = []
    seen = set()
    endpoints = [
        ("https://sinhala.newsfirst.lk/latest-news", "දේශීය පුවත්"),
        ("https://sinhala.newsfirst.lk/sports", "ක්‍රීඩා පුවත්"),
        ("https://sinhala.newsfirst.lk/local", "දේශීය පුවත්")
    ]

    for url, default_cat in endpoints:
        html_doc = http_get(url, timeout=12)
        if not html_doc:
            continue
        try:
            soup = BeautifulSoup(html_doc, 'html.parser')
            links = soup.find_all('a', href=True)
            for a in links:
                href = a.get('href', '')
                if not ('/2026/' in href or '/2025/' in href):
                    continue
                full_url = href if href.startswith('http') else f"https://sinhala.newsfirst.lk{href}"
                slug = unquote(href.strip('/').split('/')[-1])
                p_id = f"newsfirst_{slug[:40]}"
                if p_id in seen:
                    continue
                seen.add(p_id)

                raw_text = a.get_text(" ", strip=True)
                pub_str, pub_ms, pub_verified = parse_newsfirst_datetime(raw_text, href)

                title_part = re.sub(r'^\s*\d{1,2}-\d{1,2}-\d{4}\s*\|\s*\d{1,2}:\d{2}\s*(?:AM|PM)\s*', '', raw_text, flags=re.I)
                title_part = re.sub(r'\s*COLOMBO\s*\(\s*News\s*1st\s*\)\s*-\s*.*$', '', title_part, flags=re.I)
                title = clean_text(title_part)
                if not title or len(title) < 6:
                    title = slug.replace('-', ' ')

                img_tag = a.find('img')
                img_url = ""
                if img_tag:
                    img_url = normalize_image_url(img_tag.get('src') or img_tag.get('data-src') or "")

                articles.append({
                    "id": p_id,
                    "title": title,
                    "category": default_cat,
                    "summary": title,
                    "content": title,
                    "image_url": img_url,
                    "published_at": pub_str,
                    "published_at_ms": pub_ms,
                    "fetched_at_ms": int(time.time() * 1000),
                    "source_name": "News 1st",
                    "source_url": full_url,
                    "time_verified": pub_verified,
                    "is_top_story": False
                })
        except Exception as e:
            print(f"Newsfirst scrape error ({url}): {e}")

    print(f"Loaded {len(articles)} articles from Newsfirst.lk.")
    return articles

# ==================== SOURCE 2: ITN NEWS (API + SPORTS + RSS) ====================
def fetch_itn_news():
    articles = []
    seen = set()

    urls = [
        "https://www.itnnews.lk/wp-json/wp/v2/posts?_embed&per_page=30",
        "https://www.itnnews.lk/wp-json/wp/v2/posts?categories=80&_embed=wp:featuredmedia&per_page=20"
    ]
    for url in urls:
        try:
            raw = http_get(url, timeout=10)
            if not raw:
                continue
            data = json.loads(raw)
            if not isinstance(data, list):
                continue
            for post in data:
                p_id = f"itn_{post.get('id')}"
                if p_id in seen:
                    continue
                seen.add(p_id)

                title = clean_text(post.get('title', {}).get('rendered', ''))
                if len(title) < 5:
                    continue

                excerpt = clean_text(post.get('excerpt', {}).get('rendered', ''))
                content = clean_text(post.get('content', {}).get('rendered', ''))
                summary = excerpt or content or title
                body = content or summary or title

                date_gmt = post.get('date_gmt') or ""
                pub_ms = int(time.time() * 1000)
                if date_gmt:
                    try:
                        dt = datetime.fromisoformat(date_gmt.replace('Z', '+00:00'))
                        pub_ms = int(dt.timestamp() * 1000)
                    except Exception:
                        pass

                cat_name = "දේශීය පුවත්"
                cats = post.get('categories', [])
                if 80 in cats or is_sports_news(title, body):
                    cat_name = "ක්‍රීඩා පුවත්"
                elif 79 in cats:
                    cat_name = "විදේශීය පුවත්"

                image_url = ""
                try:
                    embedded = post.get('_embedded', {})
                    media_list = embedded.get('wp:featuredmedia', [])
                    if media_list and isinstance(media_list, list) and len(media_list) > 0:
                        m = media_list[0]
                        sizes = m.get('media_details', {}).get('sizes', {})
                        for s_key in ['large', 'medium_large', 'full', 'medium']:
                            if s_key in sizes and sizes[s_key].get('source_url'):
                                image_url = sizes[s_key]['source_url']
                                break
                        if not image_url:
                            image_url = m.get('source_url', '')
                except Exception:
                    pass

                if not image_url and post.get('jetpack_featured_media_url'):
                    image_url = post['jetpack_featured_media_url']

                if not image_url and body:
                    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', post.get('content', {}).get('rendered', ''), re.I)
                    if m:
                        image_url = m.group(1)

                articles.append({
                    "id": p_id,
                    "title": title,
                    "category": cat_name,
                    "summary": summary,
                    "content": body,
                    "image_url": normalize_image_url(image_url),
                    "published_at": datetime.fromtimestamp(pub_ms / 1000, tz=SL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S"),
                    "published_at_ms": pub_ms,
                    "fetched_at_ms": int(time.time() * 1000),
                    "source_name": "ITN News",
                    "source_url": post.get('link', ''),
                    "time_verified": True,
                    "is_top_story": False
                })
        except Exception as e:
            print(f"ITN API notice ({url}): {e}")

    # Fallback to ITN RSS
    if len(articles) < 10:
        try:
            rss_raw = http_get("https://www.itnnews.lk/feed/", timeout=10)
            if rss_raw:
                root = ET.fromstring(rss_raw.encode('utf-8'))
                for item in root.findall(".//item"):
                    link = (item.findtext("link") or "").strip()
                    id_m = re.search(r'/(\d+)/?$', link)
                    p_id = f"itn_{id_m.group(1)}" if id_m else f"itn_{abs(hash(link))}"
                    if p_id in seen:
                        continue
                    seen.add(p_id)
                    title = clean_text(item.findtext("title") or "")
                    if len(title) < 5:
                        continue
                    desc = clean_text(item.findtext("description") or "")
                    pub_str = item.findtext("pubDate") or ""
                    pub_ms = int(time.time() * 1000)
                    if pub_str:
                        try:
                            parsed_date = email.utils.parsedate_to_datetime(pub_str)
                            pub_ms = int(parsed_date.timestamp() * 1000)
                        except Exception:
                            pass
                    articles.append({
                        "id": p_id,
                        "title": title,
                        "category": "දේශීය පුවත්",
                        "summary": desc or title,
                        "content": desc or title,
                        "image_url": "",
                        "published_at": datetime.fromtimestamp(pub_ms / 1000, tz=SL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S"),
                        "published_at_ms": pub_ms,
                        "fetched_at_ms": int(time.time() * 1000),
                        "source_name": "ITN News",
                        "source_url": link,
                        "time_verified": True,
                        "is_top_story": False
                    })
        except Exception as e:
            print(f"ITN RSS fallback notice: {e}")

    print(f"Loaded {len(articles)} articles from ITN News.")
    return articles

# ==================== SOURCE 3: ADA DERANA (RAPID DIGITAL NEWS) ====================
def fetch_adaderana_news():
    articles = []
    seen = set()
    rss_urls = [
        "https://sinhala.adaderana.lk/rss.php",
        "http://sinhala.adaderana.lk/rss.php",
        "https://sinhala.adaderana.lk/rss.xml",
        "http://sinhala.adaderana.lk/rss.xml"
    ]
    raw = None
    for url in rss_urls:
        raw = http_get(url, timeout=15)
        if raw and ("<rss" in raw or "<channel" in raw):
            break
        else:
            raw = None

    if raw:
        try:
            raw_bytes = raw.encode('utf-8') if isinstance(raw, str) else raw
            root = ET.fromstring(raw_bytes)
            for item in root.findall(".//item"):
                link = (item.findtext("link") or "").strip()
                if not link:
                    continue
                id_match = re.search(r'/news/(\d+)', link)
                p_id = f"ad_{id_match.group(1)}" if id_match else f"ad_{abs(hash(link))}"
                if p_id in seen:
                    continue
                seen.add(p_id)

                title = clean_text(item.findtext("title") or "")
                if len(title) < 5:
                    continue

                raw_desc = item.findtext("description") or ""
                image_url = ""
                img_match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_desc, re.I)
                if img_match:
                    image_url = img_match.group(1)

                clean_desc = clean_text(raw_desc)
                raw_cat = (item.findtext("category") or "").lower()
                cat_name = "දේශීය පුවත්"
                if "sports" in raw_cat or is_sports_news(title, clean_desc):
                    cat_name = "ක්‍රීඩා පුවත්"
                elif "feature" in raw_cat:
                    cat_name = "විශේෂාංග"

                pub_str = item.findtext("pubDate") or ""
                pub_ms = int(time.time() * 1000)
                pub_formatted = get_now_sl().strftime("%Y-%m-%d %H:%M:%S")
                time_verified = False
                if pub_str:
                    try:
                        parsed_date = email.utils.parsedate_to_datetime(pub_str)
                        pub_ms = int(parsed_date.timestamp() * 1000)
                        pub_formatted = parsed_date.astimezone(SL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")
                        time_verified = True
                    except Exception:
                        pass

                articles.append({
                    "id": p_id,
                    "title": title,
                    "category": cat_name,
                    "summary": clean_desc or title,
                    "content": clean_desc or title,
                    "image_url": normalize_image_url(image_url),
                    "published_at": pub_formatted,
                    "published_at_ms": pub_ms,
                    "fetched_at_ms": int(time.time() * 1000),
                    "source_name": "අද දෙරණ",
                    "source_url": link,
                    "time_verified": time_verified,
                    "is_top_story": False
                })
        except Exception as e:
            print(f"Ada Derana RSS notice: {e}")

    # Fallback to scraping homepage & hot-news HTML pages if RSS returned < 5 articles
    if len(articles) < 5:
        fallback_urls = [
            "https://sinhala.adaderana.lk/",
            "https://sinhala.adaderana.lk/sinhala-hot-news.php",
            "http://sinhala.adaderana.lk/sinhala-hot-news.php",
        ]
        for fallback_url in fallback_urls:
            try:
                hot_html = http_get(fallback_url, timeout=15)
                if not hot_html:
                    continue
                soup = BeautifulSoup(hot_html, 'html.parser')
                for a in soup.find_all('a', href=True):
                    href = a.get('href', '')
                    m = re.search(r'/news/(\d+)', href)
                    if not m:
                        continue
                    p_id = f"ad_{m.group(1)}"
                    if p_id in seen:
                        continue
                    title = clean_text(a.get_text(" ", strip=True))
                    if len(title) < 10:
                        continue
                    seen.add(p_id)
                    full_link = href if href.startswith('http') else f"https://sinhala.adaderana.lk/{href.lstrip('/')}"
                    cat_name = "ක්‍රීඩා පුවත්" if is_sports_news(title, title) else "දේශීය පුවත්"
                    articles.append({
                        "id": p_id,
                        "title": title,
                        "category": cat_name,
                        "summary": title,
                        "content": title,
                        "image_url": "",
                        "published_at": get_now_sl().strftime("%Y-%m-%d %H:%M:%S"),
                        "published_at_ms": int(time.time() * 1000),
                        "fetched_at_ms": int(time.time() * 1000),
                        "source_name": "අද දෙරණ",
                        "source_url": full_link,
                        "time_verified": False,
                        "is_top_story": False
                    })
                if len(articles) >= 10:
                    break
            except Exception as e:
                print(f"Ada Derana HTML fallback notice ({fallback_url}): {e}")

    print(f"Loaded {len(articles)} articles from Ada Derana.")
    return articles

# ==================== ENRICHMENT & DEDUPLICATION ====================
def enrich_article_details(article):
    """
    Scrapes the news article's actual webpage to extract exact publication date,
    high-res og:image, and full article text.
    """
    if not article.get("source_url"):
        return article

    try:
        page_html = http_get(article["source_url"], timeout=8)
        if not page_html:
            return article

        # 1. Image
        if not article.get("image_url"):
            img_m = re.search(r'property=["\'](?:og:image|twitter:image)["\']\s+content=["\']([^"\']+)["\']', page_html, re.I)
            if not img_m:
                img_m = re.search(r'content=["\']([^"\']+)["\']\s+property=["\'](?:og:image|twitter:image)["\']', page_html, re.I)
            if img_m:
                article["image_url"] = normalize_image_url(img_m.group(1))

        # 2. Body / Summary
        if len(article.get("summary", "")) < 40 or article.get("summary") == article.get("title"):
            desc_m = re.search(r'property=["\'](?:og:description|description)["\']\s+content=["\']([^"\']+)["\']', page_html, re.I)
            if desc_m:
                cleaned_desc = clean_text(desc_m.group(1))
                if len(cleaned_desc) > 30:
                    article["summary"] = cleaned_desc
                    article["content"] = cleaned_desc

        # 3. Exact Published Date for Ada Derana
        if article.get("source_name") == "අද දෙරණ":
            # 3a. JSON-LD datePublished
            json_m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', page_html)
            if json_m:
                try:
                    dt = datetime.fromisoformat(json_m.group(1).replace('Z', '+00:00')).astimezone(SL_TIMEZONE)
                    article["published_at_ms"] = int(dt.timestamp() * 1000)
                    article["published_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
                    article["time_verified"] = True
                except Exception:
                    pass
            # 3b. HTML time tag
            if not article.get("time_verified"):
                time_m = re.search(r'<time[^>]+datetime=["\']([^"\']+)["\']', page_html, re.I)
                if time_m:
                    try:
                        dt = datetime.fromisoformat(time_m.group(1).replace('Z', '+00:00')).astimezone(SL_TIMEZONE)
                        article["published_at_ms"] = int(dt.timestamp() * 1000)
                        article["published_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
                        article["time_verified"] = True
                    except Exception:
                        pass
            # 3c. Sinhala date string: නොවැම්බර් 24, 2026 06:14 pm
            if not article.get("time_verified"):
                si_m = re.search(r'(ජනවාරි|පෙබරවාරි|මාර්තු|අප්‍රේල්|මැයි|ජූනි|ජූලි|අගෝස්තු|සැප්තැම්බර්|ඔක්තෝබර්|නොවැම්බර්|දෙසැම්බර්)\s*(\d{1,2}),?\s*(\d{4})\s*(\d{1,2}):(\d{2})\s*(am|pm|පෙ\.ව|ප\.ව)?', page_html, re.I)
                if si_m:
                    month_name, day, year, hour, minute, ampm = si_m.groups()
                    month_num = SINHALA_MONTHS.get(month_name, 1)
                    hour_num = int(hour)
                    if ampm and ('pm' in ampm.lower() or 'ප.ව' in ampm) and hour_num < 12:
                        hour_num += 12
                    elif ampm and ('am' in ampm.lower() or 'පෙ.ව' in ampm) and hour_num == 12:
                        hour_num = 0
                    try:
                        dt = datetime(int(year), month_num, int(day), hour_num, int(minute), 0, tzinfo=SL_TIMEZONE)
                        article["published_at_ms"] = int(dt.timestamp() * 1000)
                        article["published_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
                        article["time_verified"] = True
                    except Exception:
                        pass

        # 4. Exact Published Date for News 1st
        if article.get("source_name") == "News 1st":
            date_m = re.search(r'(\d{1,2})-(\d{1,2})-(\d{4})[^\d\n\r|T]{0,10}[|T\s]+(\d{1,2}):(\d{2})\s*(AM|PM)', page_html, re.I)
            if date_m:
                day, month, year, hour, minute, ampm = date_m.groups()
                dt_str = f"{year}-{int(month):02d}-{int(day):02d} {int(hour):02d}:{minute} {ampm.upper()}"
                try:
                    dt = datetime.strptime(dt_str, "%Y-%m-%d %I:%M %p").replace(tzinfo=SL_TIMEZONE)
                    article["published_at_ms"] = int(dt.timestamp() * 1000)
                    article["published_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
                    article["time_verified"] = True
                except Exception:
                    pass
    except Exception:
        pass

    return article

def deduplicate_articles(articles):
    unique = []
    seen_titles = []

    for art in articles:
        tokens = title_tokens(art["title"])
        if not tokens:
            continue
        duplicate = False
        for ex_art, ex_tokens in seen_titles:
            shared = len(tokens.intersection(ex_tokens))
            similarity = token_similarity(tokens, ex_tokens)
            if similarity >= 0.55 or (shared >= 3 and similarity >= 0.35):
                duplicate = True
                if not ex_art.get("image_url") and art.get("image_url"):
                    ex_art["image_url"] = art["image_url"]
                if len(art.get("content", "")) > len(ex_art.get("content", "")):
                    ex_art["content"] = art["content"]
                break

        if not duplicate:
            seen_titles.append((art, tokens))
            unique.append(art)

    return unique

def load_existing_articles():
    if not os.path.exists(NEWS_JSON_FILE):
        return []
    try:
        with open(NEWS_JSON_FILE, "r", encoding="utf-8") as handle:
            value = json.load(handle)
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict) and should_keep_article(item)]
    except Exception as error:
        print(f"Warning: Could not load existing {NEWS_JSON_FILE}: {error}")
        return []

def merge_with_history(fresh_articles, existing_articles, now_ms):
    by_id = {}
    for article in existing_articles:
        if not should_keep_article(article):
            continue
        article_id = str(article.get("id") or "").strip()
        if not article_id:
            continue
        saved = dict(article)
        saved["first_seen_ms"] = int(
            saved.get("first_seen_ms")
            or saved.get("fetched_at_ms")
            or saved.get("published_at_ms")
            or now_ms
        )
        by_id[article_id] = saved

    for article in fresh_articles:
        if not should_keep_article(article):
            continue
        article_id = str(article.get("id") or "").strip()
        if not article_id:
            continue
        previous = by_id.get(article_id, {})
        current = dict(article)
        current["first_seen_ms"] = int(
            previous.get("first_seen_ms")
            or previous.get("fetched_at_ms")
            or current.get("fetched_at_ms")
            or now_ms
        )
        by_id[article_id] = current

    cutoff_ms = now_ms - HERA_CONFIG["retention_hours"] * 60 * 60 * 1000
    future_limit_ms = now_ms + 10 * 60 * 1000  # Cap future clocks to +10 mins max
    recent = []
    for article in by_id.values():
        # Validate if article URL has explicit /YYYY/MM/DD/ that is older than published_at
        url_m = re.search(r'/(\d{4})/(\d{2})/(\d{2})/', article.get('source_url', ''))
        if url_m:
            year, month, day = url_m.groups()
            url_date_str = f"{year}-{month}-{day}"
            pub_date_str = (article.get('published_at') or "")[:10]
            if pub_date_str > url_date_str:
                try:
                    dt = datetime(int(year), int(month), int(day), 8, 0, 0, tzinfo=SL_TIMEZONE)
                    article["published_at_ms"] = int(dt.timestamp() * 1000)
                    article["published_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass

        published_ms = int(article.get("published_at_ms") or 0)
        effective_ms = published_ms or int(article.get("first_seen_ms") or 0)
        if effective_ms < cutoff_ms or effective_ms > (now_ms + 6 * 60 * 60 * 1000):
            continue
        if published_ms > future_limit_ms:
            article["published_at_ms"] = now_ms
        if not should_keep_article(article):
            continue
        recent.append(article)

    # Strict Chronological Sorting: Newest First!
    recent.sort(key=lambda item: int(item.get("published_at_ms") or 0), reverse=True)
    return deduplicate_articles(recent)[:HERA_CONFIG["max_feed_items"]]

def was_story_notified(article, recent_titles):
    tokens = title_tokens(article.get("title", ""))
    return any(token_similarity(tokens, title_tokens(title)) >= 0.50 for title in recent_titles)

# ==================== STATE & BUDGETING ====================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "budget_day": "",
        "daily_count": 0,
        "budget_hour": "",
        "hourly_count": 0,
        "last_notification_ms": 0,
        "recent_notified_keys": []
    }

def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"Warning: Could not save engine state: {e}")

# ==================== FIREBASE SYNC & FCM DISPATCH ====================
def initialize_firebase():
    creds_json = os.environ.get("FIREBASE_SERVICE_ACCOUNT")
    if not creds_json:
        print("Note: FIREBASE_SERVICE_ACCOUNT not configured. Running in preview mode.")
        return False

    try:
        import firebase_admin
        from firebase_admin import credentials, db
        if not firebase_admin._apps:
            cred_dict = json.loads(creds_json)
            cred = credentials.Certificate(cred_dict)
            firebase_admin.initialize_app(cred, {
                'databaseURL': HERA_CONFIG["database_url"]
            })
            print("✅ Firebase Admin SDK successfully connected!")
        return True
    except Exception as e:
        print(f"❌ Firebase initialization error: {e}")
        return False

def sync_firebase_realtime_db(articles, source_counts=None):
    try:
        from firebase_admin import db
        feed_dict = {}
        items_dict = {}
        # Strict Chronological Order (Newest First)
        sorted_articles = sorted(articles, key=lambda x: int(x.get("published_at_ms") or 0), reverse=True)

        for art in sorted_articles[:HERA_CONFIG["max_feed_items"]]:
            a_id = str(art["id"])
            feed_dict[a_id] = {
                "id": a_id,
                "title": art["title"],
                "category": art.get("category", "දේශීය පුවත්"),
                "summary": art.get("summary", ""),
                "content": art.get("content", ""),
                "image_url": art.get("image_url", ""),
                "published_at": art.get("published_at", ""),
                "published_at_ms": int(art.get("published_at_ms") or 0),
                "fetched_at_ms": int(art.get("fetched_at_ms") or 0),
                "first_seen_ms": int(art.get("first_seen_ms") or 0),
                "source_name": art.get("source_name", "Hera News"),
                "source_url": art.get("source_url", ""),
                "is_top_story": art.get("is_top_story", False),
                "importance_score": art.get("importance_score", 0),
                "importance_tier": art.get("importance_tier", "feed_only"),
            }
            items_dict[a_id] = art

        root_ref = db.reference('news')
        root_ref.child('feed').set(feed_dict)
        root_ref.child('items').set(items_dict)
        root_ref.child('meta').update({
            "initialized": True,
            "source": "Hera News Engine (GitHub 24/7)",
            "active_count": len(feed_dict),
            "maximum_articles": HERA_CONFIG["max_feed_items"],
            "retention_hours": HERA_CONFIG["retention_hours"],
            "decision_engine_version": "hera-intelligence-v3",
            "maximum_notifications_per_day": HERA_CONFIG["max_notifications_per_day"],
            "updated_at_ms": int(time.time() * 1000),
            "last_scan_status": "success",
            "source_counts": source_counts or {},
        })
        print(f"✅ Firebase Realtime Database updated with {len(feed_dict)} clean feed items (Strict Newest First)!")
    except Exception as e:
        print(f"Warning: Firebase DB sync error: {e}")

def send_fcm_notification(article):
    try:
        from firebase_admin import messaging
        clean_title = article['title'][:120]
        clean_summary = (article.get('summary') or article.get('category') or 'අලුත් පුවතක්')[:180]
        if article.get('importance_tier') == 'emergency' and not clean_title.startswith('🚨'):
            clean_title = f"🚨 {clean_title}"[:120]
        body = clean_summary[:120] or clean_title[:120]
        safe_image = article.get('image_url') or ""

        message = messaging.Message(
            topic=HERA_CONFIG["topic"],
            data={
                "type": "news",
                "id": str(article["id"]),
                "news_id": str(article["id"]),
                "title": clean_title,
                "article_title": clean_title,
                "body": body,
                "category": article.get("category", "දේශීය පුවත්")[:30],
                "summary": clean_summary,
                "content": (article.get("content") or clean_summary)[:400],
                "image_url": safe_image,
                "published_at": article.get("published_at", get_now_sl().strftime("%Y-%m-%d %H:%M:%S")),
                "published_at_ms": str(article.get("published_at_ms") or ""),
                "source_name": article.get("source_name", "Hera News")[:40],
                "source_url": str(article.get("source_url") or "")[:200],
            },
            android=messaging.AndroidConfig(
                priority="high",
            )
        )

        resp = messaging.send(message)
        print(f"🔥 FCM PUSH NOTIFICATION SENT! Topic: news, ID: {resp}, Article: {clean_title}")
        return True
    except Exception as e:
        print(f"❌ FCM sending failed: {e}")
        return False

# ==================== MAIN RUNNER ====================
def main():
    now_sl = get_now_sl()
    now_ms = int(time.time() * 1000)
    print(f"[{now_sl.strftime('%Y-%m-%d %H:%M:%S')} SLST] Hera News 24/7 Engine Running...")

    state = load_state()
    dry_run = os.environ.get("HERA_DRY_RUN", "").strip().lower() == "true"
    force_run = os.environ.get("HERA_FORCE_RUN", "").strip().lower() == "true"
    last_scan_ms = int(state.get("last_successful_scan_ms") or 0)
    minutes_since_scan = (now_ms - last_scan_ms) / 60000 if last_scan_ms else None
    if (
        not force_run
        and minutes_since_scan is not None
        and minutes_since_scan < HERA_CONFIG["minimum_scan_gap_minutes"]
    ):
        print(
            f"Duplicate trigger ignored: last successful scan was "
            f"{minutes_since_scan:.1f} minutes ago."
        )
        return

    has_firebase = False if dry_run else initialize_firebase()
    existing_articles = load_existing_articles()

    # 1. Fetch articles from 3 fast digital broadcasters (Lankadeepa permanently removed)
    newsfirst_articles = fetch_newsfirst_news()
    itn_articles = fetch_itn_news()
    derana_articles = fetch_adaderana_news()
    source_counts = {
        "newsfirst": len(newsfirst_articles),
        "itn": len(itn_articles),
        "ada_derana": len(derana_articles),
    }

    combined = newsfirst_articles + itn_articles + derana_articles
    if not combined:
        raise RuntimeError("All news sources were empty or unreachable.")

    # 2. Filter obvious junk/fluff/corrupted text, then deduplicate
    eligible_articles = [article for article in combined if should_keep_article(article)]
    unique_articles = deduplicate_articles(eligible_articles)
    print(
        f"Combined total: {len(combined)} -> eligible: {len(eligible_articles)} "
        f"-> deduplicated: {len(unique_articles)} articles."
    )

    # 3. Enrich articles needing images, time verification, or body in parallel
    print("Enriching articles needing images, time verification, or body in parallel...")
    needs_enrichment_indices = [
        i for i, art in enumerate(unique_articles)
        if (
            not art.get("image_url")
            or not art.get("time_verified")
            or (art.get("source_name") in ("අද දෙරණ", "News 1st") and len(art.get("content", "")) < 60)
        )
    ]
    targets = [unique_articles[i] for i in needs_enrichment_indices[:40]]
    if targets:
        with ThreadPoolExecutor(max_workers=8) as executor:
            enriched_results = list(executor.map(enrich_article_details, targets))
        for idx, enriched in zip(needs_enrichment_indices[:40], enriched_results):
            unique_articles[idx] = enriched

    # 4. Merge current scan with history, prune stale items & strictly sort newest-first
    fresh_scored = [calculate_importance(art) for art in unique_articles]
    scored_articles = merge_with_history(fresh_scored, existing_articles, now_ms)
    scored_articles = [calculate_importance(art) for art in scored_articles]
    
    # Strict Chronological Sort: Newest to Oldest!
    scored_articles.sort(
        key=lambda item: int(item.get("published_at_ms") or 0),
        reverse=True,
    )
    image_count = sum(1 for item in scored_articles if item.get("image_url"))
    content_count = sum(1 for item in scored_articles if item.get("content"))
    print(
        f"Curated feed quality: {len(scored_articles)} items, "
        f"{image_count} images, {content_count} full-content entries."
    )

    # 5. Save to news.json for GitHub Pages
    json_list = scored_articles[:HERA_CONFIG["max_json_items"]]
    if dry_run:
        print(f"DRY RUN: validated {len(json_list)} articles; no files or cloud data changed.")
    else:
        try:
            with open(NEWS_JSON_FILE, "w", encoding="utf-8") as f:
                json.dump(json_list, f, ensure_ascii=False, indent=2)
            print(f"✅ Saved {len(json_list)} fresh articles to {NEWS_JSON_FILE} (Strict Newest First).")
        except Exception as e:
            print(f"Warning: Could not write {NEWS_JSON_FILE}: {e}")

    # 6. Sync cleanly to Firebase Realtime Database
    if has_firebase:
        sync_firebase_realtime_db(scored_articles, source_counts)

    # 7. Notification Dispatcher
    today_str = now_sl.strftime("%Y-%m-%d")
    hour_str = now_sl.strftime("%Y-%m-%d-%H")

    if state.get("budget_day") != today_str:
        state["budget_day"] = today_str
        state["daily_count"] = 0

    if state.get("budget_hour") != hour_str:
        state["budget_hour"] = hour_str
        state["hourly_count"] = 0

    recent_keys = set(str(value) for value in state.get("recent_notified_keys", []))
    recent_titles = [str(value) for value in state.get("recent_notified_titles", [])]
    for article in scored_articles:
        if str(article.get("id")) in recent_keys:
            recent_titles.append(article.get("title", ""))

    initialized = bool(state.get("v3_initialized"))
    freshness_cutoff_ms = now_ms - 2 * 60 * 60 * 1000  # Strict 2-hour window: old news never alerts
    candidates = []
    if initialized:
        candidates = [
            article for article in scored_articles
            if article.get("importance_tier") in ("high", "urgent", "emergency")
            and int(article.get("published_at_ms") or 0) >= freshness_cutoff_ms
            and str(article.get("id")) not in recent_keys
            and not was_story_notified(article, recent_titles)
        ]
    else:
        baseline = [
            article.get("title", "") for article in scored_articles
            if article.get("importance_tier") in ("high", "urgent", "emergency")
        ]
        recent_titles.extend(baseline)
        state["v3_initialized"] = True
        print("Notification baseline initialized; existing backlog will not be sent.")

    tier_rank = {"emergency": 4, "urgent": 3, "high": 2, "feed_only": 0}
    candidates.sort(
        key=lambda item: (
            tier_rank.get(item.get("importance_tier", "feed_only"), 0),
            item.get("importance_score", 0),
            item.get("published_at_ms", 0),
        ),
        reverse=True
    )

    if candidates and has_firebase:
        top_art = candidates[0]
        tier = top_art.get("importance_tier")
        is_urgent = tier in ("urgent", "emergency")

        last_sent_ms = state.get("last_notification_ms", 0)
        gap_needed_min = HERA_CONFIG["high_priority_gap_minutes"]
        if is_urgent:
            gap_needed_min = HERA_CONFIG["urgent_gap_minutes"]

        time_since_last_min = (now_ms - last_sent_ms) / 60000

        can_send = True
        if state["daily_count"] >= HERA_CONFIG["max_notifications_per_day"] and not is_urgent:
            print("Daily notification limit reached. Holding for next day.")
            can_send = False
        elif state["hourly_count"] >= HERA_CONFIG["max_notifications_per_hour"] and not is_urgent:
            print(f"Hourly pace hold ({state['hourly_count']} sent this hour). Holding for next hour.")
            can_send = False
        elif time_since_last_min < gap_needed_min:
            print(f"Spacing gap in effect ({time_since_last_min:.1f}/{gap_needed_min} min). Holding.")
            can_send = False

        if can_send:
            top_art = enrich_article_details(top_art)
            if send_fcm_notification(top_art):
                state["daily_count"] += 1
                state["hourly_count"] += 1
                state["last_notification_ms"] = now_ms
                recent_list = state.get("recent_notified_keys", [])
                recent_list.append(str(top_art["id"]))
                state["recent_notified_keys"] = recent_list[-150:]
                recent_titles.append(top_art.get("title", ""))
                save_state(state)
    else:
        print("No candidates pending notification or Firebase not initialized.")

    if not dry_run:
        state["recent_notified_titles"] = [title for title in recent_titles if title][-150:]
        state["last_successful_scan_ms"] = now_ms
        state["last_source_counts"] = source_counts
        state["last_feed_count"] = len(scored_articles)
        save_state(state)
    print("Hera News Engine run finished successfully.")

if __name__ == "__main__":
    main()
