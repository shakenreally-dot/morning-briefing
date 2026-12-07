from unittest import TestCase

from news_photos import primary_photos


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
