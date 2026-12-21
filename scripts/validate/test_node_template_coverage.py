import unittest
from unittest.mock import patch

from node_template_coverage import coverage, node_ids, pr_coverage, registered


class NodeCoverageTests(unittest.TestCase):
    def test_schema_and_legacy(self):
        self.assertEqual(
            node_ids("""
NODE_CLASS_MAPPINGS = {"Legacy": Legacy}
class Video:
    def define_schema(cls):
        return _video_schema("VideoApi", "Video")
class Image:
    def define_schema(cls):
        return IO.Schema(node_id="ImageApi")
class Old:
    def define_schema(cls):
        return IO.Schema(node_id="Old", is_deprecated=True)
class Extension:
    async def get_node_list(self):
        return [Video, Image, Old]
"""),
            {"Legacy", "VideoApi", "ImageApi"},
        )

    def test_nested_groups_and_bypass(self):
        workflow = """{
          "nodes":[{"type":"a","mode":4},{"type":"a"},{"type":"Disabled","mode":2}],
          "definitions":{"subgraphs":[
            {"id":"a","nodes":[{"type":"b"}]},
            {"id":"b","nodes":[{"type":"Api"},{"type":"a"}]},
            {"id":"unused","nodes":[{"type":"Other"}]}
          ]}
        }"""
        active, optional = coverage(["demo.json"], lambda _: workflow)
        self.assertEqual(active, {"Api": ["demo"]})
        self.assertEqual(optional, {"Api": ["demo"], "Disabled": ["demo"]})

    def test_archived(self):
        index = '[{"templates":[{"name":"demo"},{"name":"old","status":"archived"}]}]'
        self.assertEqual(registered(index), {"templates/demo.json"})

    def test_index_only_activation(self):
        files = {
            ("base", "templates/index.json"): (
                '[{"templates":[{"name":"old","status":"archived"},{"name":"unchanged"}]}]'
            ),
            ("head", "templates/index.json"): (
                '[{"templates":[{"name":"old"},{"name":"unchanged"},{"name":"new"}]}]'
            ),
            ("head", "templates/old.json"): '{"nodes":[{"type":"Restored"}]}',
            ("head", "templates/new.json"): '{"nodes":[{"type":"New","mode":4}]}',
        }
        pr = {
            "headRefOid": "head",
            "baseRefOid": "base",
            "files": [{"path": "templates/index.json"}],
        }
        with patch("node_template_coverage.pr_file", side_effect=lambda *args: files[args]):
            active, optional = pr_coverage(pr)
        self.assertEqual(active, {"Restored": ["old"]})
        self.assertEqual(optional, {"New": ["new"]})

    def test_index_only_reordering_does_not_claim_coverage(self):
        pr = {
            "headRefOid": "head",
            "baseRefOid": "base",
            "files": [{"path": "templates/index.json"}],
        }
        with patch("node_template_coverage.pr_file", side_effect=[
            '[{"templates":[{"name":"a"},{"name":"b"}]}]',
            '[{"templates":[{"name":"b"},{"name":"a"}]}]',
        ]):
            self.assertEqual(pr_coverage(pr), ({}, {}))
