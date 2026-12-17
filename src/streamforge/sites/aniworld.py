# src/streamforge/sites/aniworld.py
import re
from html import unescape
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from ..config import ANIME_BASE, LANG_KEY_MAP
from ..models import SearchResult, Episode, LanguageChoice
from .base import Site


def _clean(text):
    return unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


class AniWorldSite(Site):
    name = "AniWorld"
    domains = ("aniworld.to",)
    languages = (
        LanguageChoice("GER-DUB", "German Dub",   "German audio"),
        LanguageChoice("GER-SUB", "German Sub",   "Japanese audio, German subs"),
        LanguageChoice("ENG-SUB", "Japanese Sub", "Japanese audio, English subs"),
    )
    aliases = {}   # AniWorld uses the canonical hoster names as-is

    _session = None

    @classmethod
    def session(cls):
        if cls._session is None:
            s = requests.Session()
            s.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            })
            cls._session = s
        return cls._session

    # ---------------------------------------------------------------
    # Search
    # ---------------------------------------------------------------
    def search(self, query):
        r = self.session().get(
            f"{ANIME_BASE}/suche",
            params={"term": query, "type": "shows"},
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "Referer": f"{ANIME_BASE}/",
            },
            timeout=15,
        )
        r.raise_for_status()

        soup = BeautifulSoup(r.text, "html.parser")

        results = []
        # One result == one .card.cover-card. The <a> wraps only the cover image;
        # the canonical title lives on the sibling <h6 class="show-title" title="…">.
        for card in soup.select("div.card.cover-card"):
            a = card.select_one("a.show-cover[href]")
            title_el = card.select_one("h6.show-title")
            if not a or not title_el:
                continue

            href = a["href"]
            title = title_el.get("title") or title_el.get_text(strip=True)
            if not href or not title:
                continue

            url = ANIME_BASE + href if href.startswith("/") else href

            results.append(
                SearchResult(
                    title=title,
                    url=url,
                    description="",        # search page carries no short description
                    source="AniWorld",
                )
            )

        return results

    # ---------------------------------------------------------------
    # Episode list
    # ---------------------------------------------------------------
    def build_episode_list(self, series_url):
        if not getattr(self, "_session_warmed", False):
            self.session().get(f"{ANIME_BASE}/", timeout=15)
            self._session_warmed = True

        def fetch(url):
            r = self.session().get(
                url,
                headers={
                    "Accept": "text/html,application/xhtml+xml",
                    "Referer": f"{ANIME_BASE}/",
                },
                timeout=15,
            )
            r.raise_for_status()
            return BeautifulSoup(r.text, "html.parser")

        soup = fetch(series_url)

        # Collect season + movie pills. Each entry: (url, season_num, is_movie).
        season_pages = []
        for a in soup.select("#season-nav a[data-season-pill]"):
            href = a.get("href")
            if not href:
                continue
            url = href if href.startswith("http") else ANIME_BASE + href
            label = a.get_text(strip=True) or ""

            url_lower = url.lower()
            label_lower = label.lower()

            # AniWorld puts movies at /anime/<slug>/filme with a pill labelled
            # "Filme" (no digit). Detect both ways so a future URL change still
            # works via the label heuristic.
            is_movie = (
                "/filme" in url_lower
                or "/movie" in url_lower
                or (not re.search(r"\d", label)
                    and ("film" in label_lower or "movie" in label_lower))
            )

            if is_movie:
                season_pages.append((url, None, True))
            else:
                m = re.search(r"(\d+)", label)
                season_num = int(m.group(1)) if m else None
                season_pages.append((url, season_num, False))

        if not season_pages:
            season_pages.append((None, None, False))

        episodes = []
        for season_url, season_num, is_movie in season_pages:
            page_soup = soup if season_url is None else fetch(season_url)

            for row in page_soup.select("tr.episode-row"):
                onclick = row.get("onclick", "")
                m = re.search(r"window\.location\s*=\s*['\"]([^'\"]+)['\"]", onclick)
                if not m:
                    continue
                url = m.group(1)
                if url.startswith("/"):
                    url = ANIME_BASE + url

                num_cell = row.select_one("th.episode-number-cell")
                episode_num = None
                if num_cell:
                    try:
                        episode_num = int(num_cell.get_text(strip=True))
                    except (ValueError, TypeError):
                        pass

                title_el = (
                    row.select_one(".episode-title-ger")
                    or row.select_one(".episode-title-eng")
                )
                title = ""
                if title_el:
                    title = title_el.get("title") or title_el.get_text(strip=True)
                if not title:
                    if is_movie and episode_num is not None:
                        title = f"Movie {episode_num}"
                    elif episode_num is not None:
                        title = f"Episode {episode_num}"

                episodes.append(Episode(
                    url=url,
                    type="movie" if is_movie else "episode",
                    season=None if is_movie else season_num,
                    episode=episode_num,
                    title=title,
                ))

        return episodes

    # ---------------------------------------------------------------
    # Hoster redirect
    # ---------------------------------------------------------------
    def resolve_hoster(self, episode_url, hoster_name, language):
        r = self.session().get(episode_url, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        hoster_lc = hoster_name.lower().strip()

        # German Dub falls back to German Sub if the same hoster has no dub.
        chain = ["GER-DUB", "GER-SUB"] if language == "GER-DUB" else [language]

        # Canonical language -> {ids, label keywords}.
        # Verified against current aniworld.to episode pages:
        #   id=1 "Deutsch · Synchron"    -> GER-DUB
        #   id=2 "Englisch · Untertitel" -> ENG-SUB
        #   id=3 "Deutsch · Untertitel"  -> GER-SUB
        language_hints = {
            "GER-DUB": {"ids": {"1"}, "labels": ("synchron",)},
            "GER-SUB": {"ids": {"3"}, "labels": ("deutsch", "untertitel")},
            "ENG-SUB": {"ids": {"2"}, "labels": ("englisch", "english")},
        }

        buttons = soup.select("button.hb-host-item[data-play-url]")

        for lang in chain:
            hints = language_hints.get(lang)
            if not hints:
                continue

            for btn in buttons:
                provider = (btn.get("data-provider-name") or "").lower()
                if hoster_lc not in provider:
                    continue

                lang_id = btn.get("data-language-id") or ""
                label = (btn.get("data-language-label") or "").lower()

                # Match by numeric id first (fast, exact), fall back to label text
                # if the site ever renumbers ids or translates labels.
                if lang_id in hints["ids"]:
                    match = True
                elif "english" in hints["labels"]:
                    match = any(w in label for w in hints["labels"])
                else:
                    match = all(w in label for w in hints["labels"])

                if not match:
                    continue

                path = btn["data-play-url"]
                play_url = ANIME_BASE + path if path.startswith("/") else path

                r2 = self.session().get(play_url, allow_redirects=True, timeout=30)
                return r2.url

        return None
