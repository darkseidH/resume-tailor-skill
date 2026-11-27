import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts.render_cv import render


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path(".local/test-temp").mkdir(parents=True, exist_ok=True)

    def test_timeout_preserves_available_diagnostics(self):
        for captured in ("render started", b"render started\xff", None):
            with self.subTest(captured=captured):
                with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
                    source = Path(tmp) / "cv.yaml"
                    source.write_text("cv: {name: Example}", encoding="utf-8")
                    output = Path(tmp) / "output"
                    failure = subprocess.TimeoutExpired(["rendercv"], 120, output=captured)
                    with patch("scripts.render_cv.subprocess.run", side_effect=failure):
                        with self.assertRaises(subprocess.TimeoutExpired):
                            render(source, output)
                    log = (output / "render.log").read_text(encoding="utf-8")
                    self.assertIn("timed out", log)
                    if captured:
                        self.assertIn("render started", log)
                    self.assertFalse((output / "cv.pdf").exists())

    def test_existing_output_is_never_overwritten(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            source = Path(tmp) / "cv.yaml"
            source.write_text("cv: {name: Example}", encoding="utf-8")
            output = Path(tmp) / "output"
            output.mkdir()
            (output / "cv.pdf").write_bytes(b"old")
            with self.assertRaises(FileExistsError):
                render(source, output)
            self.assertEqual((output / "cv.pdf").read_bytes(), b"old")

    def test_failed_renderer_is_reported_without_success(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            source = Path(tmp) / "cv.yaml"
            source.write_text("cv: {name: Example}", encoding="utf-8")
            with patch("scripts.render_cv.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "bad YAML")):
                with self.assertRaisesRegex(RuntimeError, "bad YAML"):
                    render(source, Path(tmp) / "output")

    def test_zero_exit_without_pdf_is_a_failure(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            source = Path(tmp) / "cv.yaml"
            source.write_text("cv: {name: Example}", encoding="utf-8")
            with patch("scripts.render_cv.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "")):
                with self.assertRaisesRegex(RuntimeError, "PDF"):
                    render(source, Path(tmp) / "output")

    def test_missing_identity_is_rejected_before_creating_output(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            source = Path(tmp) / "cv.yaml"
            source.write_text("cv: {}", encoding="utf-8")
            output = Path(tmp) / "output"
            with self.assertRaisesRegex(ValueError, "name"):
                render(source, output)
            self.assertFalse(output.exists())

    def test_malformed_design_has_a_useful_error(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            source = Path(tmp) / "cv.yaml"
            source.write_text("cv: {name: Example}\ndesign: []", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "design"):
                render(source, Path(tmp) / "output")

    def rendered_yaml(self, tmp, text, folder="en-v1"):
        source = Path(tmp) / folder / "cv.yaml"
        source.parent.mkdir()
        source.write_text(text, encoding="utf-8")
        output = source.parent / "render"

        def fake(*_args, **_kwargs):
            (output / "cv.pdf").write_bytes(b"%PDF-1.7")
            return subprocess.CompletedProcess([], 0, "")

        with patch("scripts.render_cv.subprocess.run", side_effect=fake):
            render(source, output)
        return yaml.safe_load((output / "cv.yaml").read_text(encoding="utf-8"))

    def test_required_design_defaults_are_merged(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            data = self.rendered_yaml(tmp, "cv: {name: Example}\ndesign: {theme: sb2nov, page: {show_footer: true}}")
            design = data["design"]
            self.assertEqual(design["theme"], "sb2nov")
            self.assertFalse(design["page"]["show_footer"])
            self.assertFalse(design["page"]["show_top_note"])
            self.assertIn("**POSITION** | COMPANY", design["templates"]["experience_entry"]["main_column"])
            self.assertEqual(design["entries"]["degree_width"], "2cm")

    def test_locale_follows_revision_language(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            data = self.rendered_yaml(tmp, "cv: {name: Example}", "fr-v2")
            self.assertEqual(data["locale"]["language"], "french")

    def test_matching_locale_is_kept(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            data = self.rendered_yaml(tmp, "cv: {name: Example}\nlocale: {language: french, month_abbreviations: [a]}", "fr-v1")
            self.assertEqual(data["locale"], {"language": "french", "month_abbreviations": ["a"]})

    def test_malformed_design_parts_and_locale_are_rejected(self):
        for text in ("design: {page: []}", "design: {templates: x}", "design: {entries: 1}", "locale: []"):
            with self.subTest(text=text), tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
                with self.assertRaisesRegex(ValueError, "mapping"):
                    self.rendered_yaml(tmp, "cv: {name: Example}\n" + text, "fr-v1")

    def test_conflicting_locale_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=".local/test-temp") as tmp:
            with self.assertRaisesRegex(ValueError, "locale"):
                self.rendered_yaml(tmp, "cv: {name: Example}\nlocale: {language: english}", "fr-v1")


if __name__ == "__main__":
    unittest.main()
