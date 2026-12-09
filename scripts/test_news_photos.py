from unittest import TestCase

from news_photos import attach_archive_covers, primary_photos


ARTICLE = "https://publisher.example/local/harbor"


class NewsPhotoTest(TestCase):
    def test_publisher_preview_uses_only_an_annotated_original_link_image(self):
        markup = """
          <meta property="og:type" content="article">
          <meta property="og:title" content="Harbor committee discusses ferry expansion">
          <meta property="og:image" content="/photo/ferry-terminal.jpg?width=1200">
          <main><article><header>
          <img src="/photo/ferry-terminal.jpg" srcset="/photo/ferry-terminal.jpg?width=640 640w"
               alt="The harbor ferry terminal during the morning departure." data-credit="Example reporter">
          </header></article></main>
        """
        cover, figures = primary_photos(markup, ARTICLE, "Harbor ferry expansion", "Example publisher")
        self.assertEqual(cover["src"], "https://publisher.example/photo/ferry-terminal.jpg?width=640")
        self.assertEqual(cover["credit"], "Example reporter")
        self.assertEqual(cover["sourceUrl"], ARTICLE)
        self.assertTrue(cover["preview"])
        self.assertEqual(figures, [])
        self.assertNotIn("rightsUrl", cover)

    def test_generic_social_card_and_unrelated_figure_do_not_become_article_images(self):
        markup = """
          <meta property="og:type" content="article">
          <meta property="og:title" content="Harbor committee discusses ferry expansion">
          <meta property="og:image" content="/site/logo.png">
          <meta property="og:image:alt" content="The harbor ferry terminal during the morning departure.">
          <main><aside><figure>
          <img src="/photo/ad.jpg" alt="Advertisement"><figcaption>Local advertisement</figcaption>
          <a rel="license" href="https://creativecommons.org/licenses/by/4.0/">CC</a>
          </figure></aside></main>
        """
        self.assertEqual(primary_photos(markup, ARTICLE, "Harbor ferry expansion", "Example publisher"), (None, []))

    def test_scoped_license_prioritizes_reusable_images_and_matches_body_evidence(self):
        markup = """
          <meta property="og:type" content="article">
          <meta property="og:title" content="Harbor committee discusses ferry expansion">
          <meta property="og:image" content="/photo/preview.jpg">
          <meta property="og:image:alt" content="The harbor ferry terminal during the morning departure.">
          <main><article>
            <figure>
              <img src="/photo/open-terminal.jpg" alt="New ferry terminal">
              <figcaption>A new waiting area at the harbor ferry terminal.</figcaption>
              <a rel="license" href="https://creativecommons.org/licenses/by/4.0/">CC</a>
            </figure>
            <p>The ferry terminal's second boarding gate was used for the first time on Sunday.</p>
            <figure>
              <img src="/photo/open-gate.jpg" alt="Passengers approach the second boarding gate.">
              <figcaption>Passengers approach the second boarding gate at the harbor.</figcaption>
              <a rel="license" href="https://creativecommons.org/licenses/by/4.0/">CC</a>
            </figure>
          </article></main>
        """
        cover, figures = primary_photos(markup, ARTICLE, "Harbor ferry expansion", "Example publisher")
        self.assertTrue(cover["src"].endswith("open-terminal.jpg"))
        self.assertEqual(cover["rightsLabel"], "CC BY 4.0")
        self.assertEqual(len(figures), 1)
        self.assertTrue(figures[0]["src"].endswith("open-gate.jpg"))
        self.assertIn("second boarding gate", figures[0]["afterSource"])

    def test_newsroom_preview_checks_scene_and_allows_labeled_archival_buildings(self):
        title = "Gaza ceasefire conference opened in Doha today"
        def preview(alt, headline=title):
            markup = f"""
            <meta property="og:type" content="article"><meta property="og:title" content="{headline}">
            <meta property="og:image" content="/photographs/meeting.jpg"><meta property="og:image:alt" content="{alt}">
            <meta property="og:image:width" content="1200"><meta property="og:image:height" content="800">
            <meta property="article:published_time" content="2026-12-07T07:00:00+08:00">"""
            return primary_photos(markup, ARTICLE, headline, "Newsroom")[0]
        for unrelated in ("Gaza ceasefire conference in 2009","Gaza ceasefire conference held in Berlin",
                          "Gaza ceasefire conference shared a photo on social media"):
            with self.subTest(unrelated=unrelated):
                self.assertIsNone(preview(unrelated))
        self.assertEqual(preview("Gaza ceasefire conference held in Doha")["editorialValue"]["placement"], "large")
        building = preview("European Central Bank headquarters in Frankfurt, file photo from 2019.",
                           "European Central Bank announced its rate decision today")
        self.assertEqual(building["editorialValue"]["placement"], "small")
        self.assertIn("2019",building["caption"])


    def test_translated_headline_keeps_native_photo_evidence_and_full_capture_date(self):
        markup = """
          <meta property="og:type" content="article">
          <meta property="og:title" content="DoorDash delivery partnership">
          <meta property="og:image" content="https://publisher.example/photos/phone-scaled.jpg">
          <main><img src="/photos/phone-1024x682.jpg" width="1024" height="682"
                     alt="DoorDash app on phone"></main>
        """
        photo, _ = primary_photos(markup, ARTICLE, "外卖配送合作上线", "记者", published="2026-12-08")
        self.assertEqual(photo["editorialValue"]["placement"], "small")
        self.assertEqual(photo["matchedHeadline"], "DoorDash delivery partnership")
        archived = markup.replace("DoorDash app on phone",
            "DoorDash app on phone at a launch event with invited customers and staff talking about the partnership at a reception in 2017")
        self.assertIsNone(primary_photos(archived, ARTICLE, "外卖配送合作上线", "记者", published="2026-12-08")[0])

    def test_archival_photo_requires_cited_source_and_appears_once(self):
        rows = [{"id": "new-id", "title": "美联储会议讨论利率"},
                {"id": "next-id", "title": "Federal Reserve meets"},
                {"id": "unrelated", "title": "欧洲银行讨论宏观增长"}]
        attach_archive_covers(rows)
        self.assertTrue(all("media" not in r for r in rows))
        source="https://commons.wikimedia.org/wiki/File:Eccles_Building_(26088200676).jpg"
        for row in rows:
            row["sources"]=[{"label":"图片来源","url":source}]
        attach_archive_covers(rows)
        self.assertEqual(rows[0]["media"]["editorialValue"]["placement"], "small")
        self.assertIn("2011", rows[0]["media"]["caption"])
        self.assertNotIn("media", rows[1])
        self.assertNotIn("media", rows[2])

    def test_partner_gallery_with_adjacent_captions_keeps_credits_and_srcset_commas(self):
        html = """
          <main><article><figure><img src="/img/roman.jpg" width="1200" height="675"
               srcset="/img/roman.jpg?resize=960,540 960w, /img/roman.jpg?resize=1280,720 1280w">
          </figure><figcaption><div>Roman telescope shows new galaxies.</div>
          <div>Credit: team A, team B</div></figcaption></article></main>
        """
        self.assertEqual(primary_photos(html, ARTICLE, "Roman telescope", "Space desk"), (None, []))
        cover, _ = primary_photos(html, ARTICLE, "Roman telescope", "Space desk", partner=True)
        self.assertEqual(cover["credit"], "team A, team B")
        self.assertEqual(cover["src"], "https://publisher.example/img/roman.jpg?resize=960,540")
        self.assertEqual(cover["editorialValue"]["placement"], "large")

    def test_edition_follows_other_sources_when_primary_has_no_photo(self):
        from edition_photos import source_cover
        photo_markup = """
          <main><figure><img src="/photos/ferry.jpg" width="900" height="600">
          <figcaption>Harbor ferry terminal during peak hours</figcaption></figure></main>
        """
        calls = []
        def fetch(url, timeout):
            calls.append(url)
            return "" if url == ARTICLE else photo_markup

        secondary = "https://agency.example/report"
        story = {"id": "harbor", "title": "Harbor ferry terminal", "authority": {"url": ARTICLE},
                 "sources": [{"url": ARTICLE}, {"label": "Agency", "url": secondary}]}
        cover = source_cover(story, fetch)
        self.assertEqual(calls, [ARTICLE, secondary])
        self.assertEqual(cover["sourceUrl"], secondary)
        self.assertEqual(cover["editorialValue"]["placement"], "large")
