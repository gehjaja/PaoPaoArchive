import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from archive.app import create_app


class ModuleApiTest(unittest.TestCase):
    def test_module_workspace_can_load_all_three_tools_locally(self):
        with tempfile.TemporaryDirectory() as path, TestClient(create_app(Path(path)), base_url='http://127.0.0.1') as api:
            api.post('/api/demo').raise_for_status()
            for feature in ('world', 'memoir', 'portrait'):
                with self.subTest(feature=feature):
                    address = '/api/p2/' + feature
                    response = api.get(address, params={'module': '潮声钟楼'})
                    self.assertEqual(response.status_code, 200, response.text)
                    missing = api.get(address, params={'module': '不存在的模组'})
                    self.assertEqual(missing.status_code, 404, missing.text)
            memoir = api.get('/api/p2/memoir/export', params={'module': '潮声钟楼', 'format': 'html'})
            self.assertEqual(memoir.status_code, 200)
            self.assertIn('十三声钟响', memoir.text)
