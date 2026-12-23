import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from ci_studio.app import app
from ci_studio import workspace_backup


class Branding(unittest.TestCase):
    def test_public_brand_assets_before_login(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
            os.environ, {'CI_DATA_DIR': folder, 'CI_REQUIRE_AUTH': 'true', 'CI_APP_PASSWORD': 'test-only-password', 'CI_APP_SECRET': 'test-only-secret'}
        ), TestClient(app) as client:
            home = client.get('/')
            self.assertEqual(home.status_code, 200)
            self.assertIn('<title>ARGUS · Corporate Intelligence</title>', home.text)
            self.assertIn('CORPORATE INTELLIGENCE', home.text)
            self.assertIn('/static/favicon.svg?v=argus-1', home.text)
            self.assertIn('/static/favicon.ico?v=argus-1', home.text)
            svg = client.get('/static/favicon.svg')
            self.assertEqual(svg.status_code, 200)
            self.assertIn('image/svg+xml', svg.headers['content-type'])
            self.assertIn('#1247DE', svg.text)
            for path in ('/favicon.ico', '/static/favicon.ico'):
                ico = client.get(path)
                self.assertEqual(ico.status_code, 200)
                self.assertEqual(ico.content[:4], b'\x00\x00\x01\x00')
            css = client.get('/static/argus-brand.css')
            self.assertEqual(css.status_code, 200)
            self.assertIn('.argus-wordmark', css.text)

    def test_workspace_format_is_still_compatible(self):
        self.assertEqual(workspace_backup.FORMAT, 'CI Studio workspace v2')
        self.assertEqual(workspace_backup.LEGACY_FORMAT, 'CI Studio workspace v1')
