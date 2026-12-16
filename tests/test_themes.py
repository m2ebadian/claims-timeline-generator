import os
import re
import unittest
from pathlib import Path
from unittest import mock

from frontend import shared

ROOT = Path(__file__).resolve().parents[1]


class ThemeTests(unittest.TestCase):
    def test_every_theme_has_a_stylesheet_and_a_font(self):
        for name, css in shared.THEMES.items():
            self.assertTrue((shared.ASSETS / css).is_file(), css)
            self.assertIn(name, shared.THEME_FONTS)

    def test_every_dark_variant_has_a_stylesheet(self):
        for name, css in shared.DARK_THEMES.items():
            self.assertIn(name, shared.THEMES)
            self.assertTrue((shared.ASSETS / css).is_file(), css)

    def test_theme_stylesheets_have_no_tag_like_text(self):
        # st.html sanitizes with DOMPurify, which drops a whole <style> block whose text looks like a tag
        # (a "<div>" in a comment was enough), so the theme silently doesn't load
        for css in list(shared.THEMES.values()) + list(shared.DARK_THEMES.values()):
            self.assertNotIn("<", (shared.ASSETS / css).read_text(encoding="utf-8"), css)

    def test_dark_rules_only_apply_while_the_switch_is_checked(self):
        # the dark file is always loaded; one block scoped to the checked switch turns it on in the browser
        for css in shared.DARK_THEMES.values():
            text = (shared.ASSETS / css).read_text(encoding="utf-8")
            rules = text[text.index("*/") + 2:].strip()
            self.assertTrue(rules.startswith(f"body:has(.st-key-{shared.DARK_KEY} input:checked) {{"), css)
            self.assertTrue(rules.endswith("}"), css)
            self.assertNotIn(":root", rules, css)

    def test_every_theme_has_an_env_file_with_its_light_palette(self):
        # a typo here silently keeps the dark palette from config.toml, which is the bug this fixes
        for name in shared.THEMES:
            lines = (ROOT / f".env.{name}").read_text(encoding="utf-8").splitlines()
            values = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
            self.assertEqual(values["UI_THEME"], name)
            self.assertEqual(values["STREAMLIT_THEME_BASE"], "light")
            for key in ("PRIMARY_COLOR", "BACKGROUND_COLOR", "SECONDARY_BACKGROUND_COLOR", "TEXT_COLOR"):
                # quoted: an unquoted # would be read as a comment and the value would come out empty
                self.assertRegex(values[f"STREAMLIT_THEME_{key}"], r'^"#[0-9a-fA-F]{6}"$')

    def test_ui_theme_reads_the_env_var(self):
        with mock.patch.dict(os.environ, {"UI_THEME": " AutoOwners "}):
            self.assertEqual(shared.ui_theme(), "autoowners")
        with mock.patch.dict(os.environ, {"UI_THEME": "nope"}):
            self.assertIsNone(shared.ui_theme())

    def test_light_sidebar_text_stays_readable_on_streamlit_surfaces(self):
        # the sidebar rule forces white text, but Streamlit's light palette keeps the alert and expander
        # header light, so those two surfaces must set their own text colour
        css = (shared.ASSETS / shared.THEMES["autoowners"]).read_text(encoding="utf-8")
        self.assertIn('[data-testid="stSidebar"] [data-testid="stAlertContainer"]', css)
        self.assertIn('[data-testid="stSidebar"] [data-testid="stExpander"] summary', css)
        self.assertIn('[data-testid="stSidebar"] :is([data-testid="stTextInputIcon"]', css)

    def test_password_eye_icon_gets_a_visible_colour(self):
        # the eye is a bare button whose Material icon span hard-codes white, so a rule for
        # stTextInputIcon alone leaves it white on the white box in the light themes
        css = (shared.ASSETS / shared.THEMES["autoowners"]).read_text(encoding="utf-8")
        self.assertRegex(css, r'\[data-testid="stTextInputRootElement"\] button\[aria-label\$="password"\]'
                              r' \[data-testid="stIconMaterial"\]\s*\{[^}]*color: var\(--muted\)')

    def test_dark_mode_warnings_and_cards_stay_visible(self):
        # a warning was a translucent blue over navy; a card border matched its own background
        css = (shared.ASSETS / shared.DARK_THEMES["autoowners"]).read_text(encoding="utf-8")
        self.assertRegex(css, r'stAlertContainer"\]\:has\(\[data-testid="stAlertContentWarning"\]\)'
                              r'\s*\{[^}]*var\(--warn\)[^}]*#1a1204')
        self.assertRegex(css, r'\[data-testid="stVerticalBlock"\]\s*\{[^}]*border-color: #3d5a7a')

    def test_dark_mode_toast_stays_readable(self):
        # the toast keeps the light palette's light background; paint it like a warning (amber, dark text)
        css = (shared.ASSETS / shared.DARK_THEMES["autoowners"]).read_text(encoding="utf-8")
        self.assertRegex(css, r'\[data-testid="stToast"\]\s*\{[^}]*background: var\(--warn\)')

    def test_dark_text_rules_reach_the_dialog_portal(self):
        # a dialog renders on document.body, outside .stApp; text rules scoped to .stApp miss it
        css = (shared.ASSETS / shared.DARK_THEMES["autoowners"]).read_text(encoding="utf-8")
        for needle in ('stWidgetLabel', 'stCaptionContainer', '::placeholder'):
            lines = [line for line in css.splitlines() if needle in line]
            self.assertTrue(lines, needle)
            self.assertFalse([line for line in lines if ".stApp" in line], f"{needle} still scoped to .stApp")
        self.assertIn('[data-testid="stExpander"] summary { background', css)

    def test_decision_chip_colour_comes_from_the_theme(self):
        # a near-white literal is white-on-white in the light themes
        rule = re.search(r"\.chip\.decision\s*\{[^}]*\}", (shared.ASSETS / "styles.css").read_text(encoding="utf-8"))
        self.assertIsNotNone(rule)
        self.assertIn("var(--", rule.group(0))

    def test_light_themes_use_the_deeper_type_colors(self):
        import frontend.review as review
        for name in ("editorial", "autoowners"):
            self.assertEqual(review.type_colors(name), review.EDITORIAL_TYPE_COLORS)
        self.assertEqual(review.type_colors(None), review.DARK_TYPE_COLORS)
        self.assertEqual(review.type_colors("nope"), review.DARK_TYPE_COLORS)

    def test_only_autoowners_has_a_dark_mode(self):
        self.assertEqual(set(shared.DARK_THEMES), {"autoowners"})

    def test_the_saved_look_wins_but_only_on_a_light_start_up(self):
        self.assertEqual(shared.resolve_theme("editorial", "autoowners", True), "editorial")
        self.assertEqual(shared.resolve_theme(None, "autoowners", True), "autoowners")
        self.assertEqual(shared.resolve_theme("nope", "editorial", True), "editorial")
        # the light stylesheets are unreadable over the dark widget palette, so the saved look waits
        self.assertIsNone(shared.resolve_theme("autoowners", "autoowners", False))

    def test_the_picker_exists_only_on_a_light_start_up_with_a_theme(self):
        with mock.patch.dict(os.environ, {"STREAMLIT_THEME_BASE": "light", "UI_THEME": "autoowners"}):
            self.assertEqual(set(shared.theme_options()), set(shared.THEME_LABELS))
        with mock.patch.dict(os.environ, {"STREAMLIT_THEME_BASE": "", "UI_THEME": "autoowners"}):
            self.assertEqual(shared.theme_options(), {})
        with mock.patch.dict(os.environ, {"STREAMLIT_THEME_BASE": "light", "UI_THEME": ""}):
            self.assertEqual(shared.theme_options(), {})


if __name__ == "__main__":
    unittest.main()
