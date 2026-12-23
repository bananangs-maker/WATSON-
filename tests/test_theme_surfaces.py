"""Regression checks for readable theme-dependent report and inspection surfaces."""
from pathlib import Path
import re
import unittest

ROOT=Path(__file__).resolve().parents[1]/"ci_studio"/"static"

def color_luminance(color):
    rgb=[int(color[i:i+2],16)/255 for i in (1,3,5)]
    linear=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in rgb]
    return sum(x*y for x,y in zip(linear,(.2126,.7152,.0722)))

def contrast(a,b):
    l1,l2=sorted((color_luminance(a),color_luminance(b)))
    return (l2+.05)/(l1+.05)

class ThemeSurfaces(unittest.TestCase):
    def test_shared_palette_has_readable_light_and_dark_colors(self):
        css=(ROOT/"argus-brand.css").read_text()
        for selector in (r":root\{\s*\n",r":root\[data-theme=dark\]\{"):
            block=re.search(selector+r"([^}]+)\}",css)[1]
            vars=dict(re.findall(r"(--argus-[\w-]+):\s*(#[0-9a-fA-F]{6})\s*;",block))
            for bg,fg in [
                ("reading-bg","reading-text"),("reading-bg","reading-muted"),
                ("dialog-bg","reading-text"),("dialog-bg","reading-muted"),
                ("table-head","reading-muted"),("table-hover","reading-text"),
                ("selection-bg","selection-text"),("dialog-bg","chart-text"),
                ("dialog-bg","heat-null"),("dialog-bg","heat-positive"),
                ("dialog-bg","heat-negative"),
            ]:
                with self.subTest(theme=selector,background=bg,foreground=fg):
                    self.assertGreaterEqual(contrast(vars["--argus-"+bg],vars["--argus-"+fg]),4.5)
    def test_report_and_dialog_use_theme_tokens(self):
        report=(ROOT/"v2.css").read_text()
        zoom=(ROOT/"chart-zoom.css").read_text()
        palette=(ROOT/"argus-brand.css").read_text()
        for css,selector,token in [
            (report,r"\.v2-report","--argus-reading-bg"),
            (zoom,r"\.chart-zoom-dialog","--argus-dialog-bg"),
            (zoom,r"\.chart-zoom-dialog \.chart text","--argus-chart-text"),
        ]:
            body=re.search(selector+r"\{([^}]+)\}",css)[1]
            self.assertIn("var("+token+")",body)
            self.assertNotIn("var(--white)",body)
        self.assertIn(".v2-report-content th,.chart-zoom-dialog th",palette)
        self.assertIn("var(--argus-table-head)",palette)
        self.assertIn("[data-theme=dark] .chart-zoom-dialog::backdrop",zoom)

if __name__=="__main__":unittest.main()
