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
