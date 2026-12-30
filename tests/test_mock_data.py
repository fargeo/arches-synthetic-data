import json
import os
import tempfile
from io import StringIO
from unittest import mock
from pathlib import Path

import duckdb
from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from webpack_loader.config import load_config
from webpack_loader.loaders import FakeWebpackLoader

from arches.app.datatypes.datatypes import DataTypeFactory
from arches.app.models.models import (
    EditLog,
    Node,
    ResourceInstance,
    ResourceXResource,
    TileModel,
)
from arches.app.utils.betterJSONSerializer import JSONDeserializer
from arches.app.utils.data_management.resource_graphs.importer import (
    import_graph as ResourceGraphImporter,
)

from arches_synthetic_data.models import NodegroupMockConfig, ResourceModelMockConfig
from arches_synthetic_data.utils.configuration import (
    ConfigurationError,
    MockDataCounts,
    get_configuration_document,
    load_saved_counts,
    parse_configuration_document,
    save_counts,
)
from arches_synthetic_data.utils.duckdb_io import (
    MockDataFileError,
    export_mock_data,
    import_mock_data,
)
from arches_synthetic_data.utils.generator import MockDataGenerator
from arches_synthetic_data.utils.introspection import load_resource_models

FIXTURES = Path(__file__).parent / "fixtures" / "resource_graphs"
ALL_DATATYPES_GRAPH_ID = "d71a8f56-987f-4fd1-87b5-538378740f15"
CARDINALITY_GRAPH_ID = "2f7f8e40-adbc-11e6-ac7f-14109fd34195"


def load_graph_fixture(filename):
    with open(FIXTURES / filename) as file:
        archesfile = JSONDeserializer().deserialize(file)
    ResourceGraphImporter(archesfile["graph"], overwrite_graphs=True)


class MockDataTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_graph_fixture("all_datatypes.json")
        load_graph_fixture("cardinality_test_model.json")
        cls.admin = User.objects.get(username="admin")
        cls.resource_models = load_resource_models()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.duckdb_path = os.path.join(self.directory.name, "mock.duckdb")

    def tearDown(self):
        self.directory.cleanup()

    def model(self, graphid):
        return next(model for model in self.resource_models if model.graphid == graphid)


class IntrospectionTests(MockDataTestCase):
    def test_finds_published_resource_models(self):
        graph_ids = {model.graphid for model in self.resource_models}
        self.assertIn(ALL_DATATYPES_GRAPH_ID, graph_ids)
        self.assertIn(CARDINALITY_GRAPH_ID, graph_ids)

    def test_nodegroups_are_ordered_parent_first(self):
        model = self.model(CARDINALITY_GRAPH_ID)
        seen = set()
        for nodegroup in model.nodegroups:
            if nodegroup.parent_nodegroupid:
                self.assertIn(nodegroup.parent_nodegroupid, seen)
                self.assertGreater(nodegroup.depth, 0)
            seen.add(nodegroup.nodegroupid)
        self.assertTrue(any(ng.parent_nodegroupid for ng in model.nodegroups))

    def test_semantic_nodes_are_excluded(self):
        for model in self.resource_models:
            for nodegroup in model.nodegroups:
                for node in nodegroup.nodes:
                    self.assertNotEqual(node.datatype, "semantic")


class ConfigurationTests(MockDataTestCase):
    def test_defaults_are_one_resource_and_one_tile(self):
        document = get_configuration_document()
        for model in document["resource_models"]:
            self.assertEqual(model["resource_count"], 1)
            for nodegroup in model["nodegroups"]:
                self.assertEqual(nodegroup["tile_count"], 1)

    def test_round_trip_through_document(self):
        model = self.model(CARDINALITY_GRAPH_ID)
        multiple = next(ng for ng in model.nodegroups if ng.cardinality == "n")
        document = get_configuration_document()
        entry = next(
            m for m in document["resource_models"] if m["graphid"] == model.graphid
        )
        entry["resource_count"] = 4
        next(
            ng
            for ng in entry["nodegroups"]
            if ng["nodegroupid"] == multiple.nodegroupid
        )["tile_count"] = 3

        save_counts(parse_configuration_document(document, self.resource_models))

        counts = load_saved_counts()
        self.assertEqual(counts.resource_count(model.graphid), 4)
        self.assertEqual(counts.tile_count(model.graphid, multiple.nodegroupid), 3)
        self.assertEqual(
            ResourceModelMockConfig.objects.get(graph_id=model.graphid).resource_count,
            4,
        )
        self.assertTrue(NodegroupMockConfig.objects.exists())

    def test_cardinality_one_rejects_multiple_tiles(self):
        model = self.model(CARDINALITY_GRAPH_ID)
        single = next(ng for ng in model.nodegroups if ng.cardinality == "1")
        document = {
            "resource_models": [
                {
                    "graphid": model.graphid,
                    "nodegroups": [
                        {"nodegroupid": single.nodegroupid, "tile_count": 2}
                    ],
                }
            ]
        }
        with self.assertRaises(ConfigurationError):
            parse_configuration_document(document, self.resource_models)

    def test_rejects_unknown_ids_and_bad_counts(self):
        document = {
            "resource_models": [
                {"graphid": "00000000-0000-0000-0000-000000000000"},
                {"graphid": CARDINALITY_GRAPH_ID, "resource_count": -1},
                {"graphid": ALL_DATATYPES_GRAPH_ID, "resource_count": "3"},
            ]
        }
        with self.assertRaises(ConfigurationError) as context:
            parse_configuration_document(document, self.resource_models)
        self.assertEqual(len(context.exception.errors), 3)


class GeneratorTests(MockDataTestCase):
    def test_default_counts_create_one_tile_per_nodegroup(self):
        generator = MockDataGenerator(self.resource_models, MockDataCounts(), seed=1)
        tiles = list(generator.tiles())
        self.assertEqual(len(generator.resources), len(self.resource_models))
        expected = sum(len(model.nodegroups) for model in self.resource_models)
        self.assertEqual(len(tiles), expected)

    def test_nested_tile_counts_multiply(self):
        model = self.model(CARDINALITY_GRAPH_ID)
        child = next(
            ng
            for ng in model.nodegroups
            if ng.parent_nodegroupid and ng.cardinality == "n"
        )
        parent = next(
            ng for ng in model.nodegroups if ng.nodegroupid == child.parent_nodegroupid
        )
        counts = MockDataCounts(
            resource_counts={model.graphid: 2},
            tile_counts={
                (model.graphid, parent.nodegroupid): (
                    3 if parent.cardinality == "n" else 1
                ),
                (model.graphid, child.nodegroupid): 2,
            },
        )
        tiles = list(MockDataGenerator([model], counts, seed=1).tiles())
        parent_tiles = [t for t in tiles if t.nodegroupid == parent.nodegroupid]
        child_tiles = [t for t in tiles if t.nodegroupid == child.nodegroupid]
        self.assertEqual(len(child_tiles), len(parent_tiles) * 2)
        parent_ids = {t.tileid for t in parent_tiles}
        self.assertTrue(all(t.parenttileid in parent_ids for t in child_tiles))

    def test_zero_tiles_skips_nodegroup_and_children(self):
        model = self.model(CARDINALITY_GRAPH_ID)
        parent = next(
            ng
            for ng in model.nodegroups
            if any(
                child.parent_nodegroupid == ng.nodegroupid for child in model.nodegroups
            )
        )
        counts = MockDataCounts(tile_counts={(model.graphid, parent.nodegroupid): 0})
        tiles = list(MockDataGenerator([model], counts, seed=1).tiles())
        descendants = {parent.nodegroupid} | {
            ng.nodegroupid
            for ng in model.nodegroups
            if ng.parent_nodegroupid == parent.nodegroupid
        }
        self.assertFalse(any(t.nodegroupid in descendants for t in tiles))

    def test_seed_makes_output_repeatable(self):
        first = [
            (t.tileid, t.data)
            for t in MockDataGenerator(
                self.resource_models, MockDataCounts(), seed=7
            ).tiles()
        ]
        second = [
            (t.tileid, t.data)
            for t in MockDataGenerator(
                self.resource_models, MockDataCounts(), seed=7
            ).tiles()
        ]
        self.assertEqual(first, second)

    def test_generated_values_pass_datatype_validation(self):
        datatype_factory = DataTypeFactory()
        counts = MockDataCounts(resource_counts={ALL_DATATYPES_GRAPH_ID: 3})
        model = self.model(ALL_DATATYPES_GRAPH_ID)
        nodes = {
            str(node.pk): node
            for node in Node.objects.filter(graph_id=ALL_DATATYPES_GRAPH_ID)
        }
        populated = set()
        for tile in MockDataGenerator([model], counts, seed=3).tiles():
            for nodeid, value in tile.data.items():
                if value is None:
                    continue
                node = nodes[nodeid]
                populated.add(node.datatype)
                datatype = datatype_factory.get_instance(node.datatype)
                errors = datatype.validate(value, node=node)
                self.assertEqual(errors, [], f"{node.datatype}: {value!r}")
        for datatype in (
            "string",
            "number",
            "boolean",
            "date",
            "edtf",
            "geojson-feature-collection",
            "url",
            "non-localized-string",
        ):
            self.assertIn(datatype, populated)

    def test_resource_instance_nodes_point_at_mock_resources(self):
        counts = MockDataCounts(resource_counts={ALL_DATATYPES_GRAPH_ID: 3})
        model = self.model(ALL_DATATYPES_GRAPH_ID)
        generator = MockDataGenerator([model], counts, seed=5)
        resource_ids = {r.resourceinstanceid for r in generator.resources}
        node_ids = {
            node.nodeid
            for ng in model.nodegroups
            for node in ng.nodes
            if node.datatype.startswith("resource-instance")
        }
        references = [
            relation["resourceId"]
            for tile in generator.tiles()
            for nodeid in node_ids
            for relation in tile.data.get(nodeid) or []
        ]
        self.assertTrue(references)
        self.assertTrue(set(references) <= resource_ids)


class DuckDBRoundTripTests(MockDataTestCase):
    def test_export_writes_expected_tables(self):
        counts = MockDataCounts(resource_counts={CARDINALITY_GRAPH_ID: 2})
        summary = export_mock_data(
            self.duckdb_path, self.resource_models, counts, seed=1
        )
        with duckdb.connect(self.duckdb_path, read_only=True) as database:
            tables = {row[0] for row in database.execute("SHOW TABLES").fetchall()}
            table_names = [
                row[0]
                for row in database.execute(
                    "SELECT table_name FROM nodegroups"
                ).fetchall()
            ]
            self.assertTrue(
                {
                    "metadata",
                    "resource_models",
                    "nodegroups",
                    "nodes",
                    "resource_instances",
                    *table_names,
                }
                <= tables
            )
            self.assertNotIn("tiles", tables)
            self.assertEqual(
                len(table_names),
                sum(len(model.nodegroups) for model in self.resource_models),
            )
            (resource_count,) = database.execute(
                "SELECT count(*) FROM resource_instances"
            ).fetchone()
            tile_count = sum(
                database.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                for name in table_names
            )
            configuration = json.loads(
                database.execute(
                    "SELECT value FROM metadata WHERE key = 'configuration'"
                ).fetchone()[0]
            )
        self.assertEqual(resource_count, summary.resource_count)
        self.assertEqual(tile_count, summary.tile_count)
        self.assertEqual(configuration["format"], "arches-synthetic-data-configuration")

    def test_each_nodegroup_has_a_table_with_a_column_per_node(self):
        model = self.model(ALL_DATATYPES_GRAPH_ID)
        counts = MockDataCounts(resource_counts={ALL_DATATYPES_GRAPH_ID: 2})
        export_mock_data(self.duckdb_path, [model], counts, seed=6)
        expected_tiles = {
            tile.tileid: tile
            for tile in MockDataGenerator([model], counts, seed=6).tiles()
        }
        nodes = {
            node.nodeid: node for ng in model.nodegroups for node in ng.nodes
        }
        checked_datatypes = set()
        with duckdb.connect(self.duckdb_path, read_only=True) as database:
            layout = database.execute(
                "SELECT nodegroupid::VARCHAR, table_name FROM nodegroups"
            ).fetchall()
            columns = dict(
                database.execute(
                    "SELECT nodeid::VARCHAR, column_name FROM nodes"
                ).fetchall()
            )
            for nodegroupid, table_name in layout:
                self.assertTrue(table_name.startswith(f"{model.slug}__"))
                described = {
                    row[0]: row[1]
                    for row in database.execute(f'DESCRIBE "{table_name}"').fetchall()
                }
                nodegroup = next(
                    ng for ng in model.nodegroups if ng.nodegroupid == nodegroupid
                )
                self.assertEqual(
                    list(described)[:4],
                    ["tileid", "resourceinstanceid", "parenttileid", "sortorder"],
                )
                for node in nodegroup.nodes:
                    self.assertEqual(columns[node.nodeid], node.alias)
                for row in database.execute(
                    f'SELECT tileid::VARCHAR, * EXCLUDE (tileid) FROM "{table_name}"'
                ).fetchall():
                    tile = expected_tiles.pop(row[0])
                    self.assertEqual(tile.nodegroupid, nodegroupid)
                    values = dict(zip(described, row))
                    for nodeid, expected in tile.data.items():
                        value = values[columns[nodeid]]
                        if described[columns[nodeid]] == "JSON":
                            value = json.loads(value) if value is not None else None
                        self.assertEqual(value, expected, nodes[nodeid].datatype)
                        checked_datatypes.add(described[columns[nodeid]])
        self.assertEqual(expected_tiles, {})
        self.assertTrue({"DOUBLE", "BOOLEAN", "VARCHAR", "JSON"} <= checked_datatypes)

    def test_import_creates_resources_tiles_and_edit_log(self):
        counts = MockDataCounts(
            resource_counts={CARDINALITY_GRAPH_ID: 3, ALL_DATATYPES_GRAPH_ID: 2}
        )
        export = export_mock_data(
            self.duckdb_path, self.resource_models, counts, seed=2
        )

        summary = import_mock_data(self.duckdb_path, user=self.admin)

        self.assertEqual(summary.resources_created, export.resource_count)
        self.assertEqual(summary.tiles_created, export.tile_count)
        self.assertEqual(
            ResourceInstance.objects.filter(
                graph_id__in=[CARDINALITY_GRAPH_ID, ALL_DATATYPES_GRAPH_ID]
            ).count(),
            export.resource_count,
        )
        self.assertEqual(
            TileModel.objects.filter(
                resourceinstance__graph_id__in=[
                    CARDINALITY_GRAPH_ID,
                    ALL_DATATYPES_GRAPH_ID,
                ]
            ).count(),
            export.tile_count,
        )
        self.assertEqual(
            EditLog.objects.filter(transactionid=summary.transaction_id).count(),
            export.resource_count,
        )
        self.assertTrue(
            ResourceXResource.objects.filter(
                from_resource__graph_id=ALL_DATATYPES_GRAPH_ID
            ).exists()
        )

    @override_settings(ELASTICSEARCH_ENABLED=True)
    def test_import_indexes_when_elasticsearch_enabled(self):
        counts = MockDataCounts(resource_counts={CARDINALITY_GRAPH_ID: 2})
        export_mock_data(self.duckdb_path, self.resource_models, counts, seed=5)
        with (
            mock.patch(
                "arches_synthetic_data.utils.duckdb_io.index_resources_using_singleprocessing"
            ) as index,
            mock.patch("arches_synthetic_data.utils.duckdb_io.management") as management,
        ):
            import_mock_data(self.duckdb_path)
        index.assert_called_once()
        management.call_command.assert_not_called()

    @override_settings(ELASTICSEARCH_ENABLED=False)
    def test_import_skips_indexing_when_elasticsearch_disabled(self):
        counts = MockDataCounts(resource_counts={CARDINALITY_GRAPH_ID: 2})
        export_mock_data(self.duckdb_path, self.resource_models, counts, seed=5)
        with (
            mock.patch(
                "arches_synthetic_data.utils.duckdb_io.index_resources_using_singleprocessing"
            ) as index,
            mock.patch("arches_synthetic_data.utils.duckdb_io.management") as management,
        ):
            summary = import_mock_data(self.duckdb_path)
        index.assert_not_called()
        management.call_command.assert_called_once()
        self.assertEqual(
            management.call_command.call_args.kwargs["transaction"],
            summary.transaction_id,
        )

    def test_reimport_skips_existing_resources(self):
        counts = MockDataCounts(resource_counts={CARDINALITY_GRAPH_ID: 2})
        export_mock_data(self.duckdb_path, self.resource_models, counts, seed=3)
        import_mock_data(self.duckdb_path)
        summary = import_mock_data(self.duckdb_path)
        self.assertEqual(summary.resources_created, 0)
        self.assertEqual(summary.resources_skipped, len(self.resource_models) - 1 + 2)

    def test_import_rejects_files_that_are_not_mock_data(self):
        with duckdb.connect(self.duckdb_path) as database:
            database.execute("CREATE TABLE something (x INTEGER)")
        with self.assertRaises(MockDataFileError):
            import_mock_data(self.duckdb_path)

    def test_import_rejects_unknown_nodegroups(self):
        export_mock_data(
            self.duckdb_path, self.resource_models, MockDataCounts(), seed=4
        )
        bogus = "00000000-0000-0000-0000-000000000001"
        with duckdb.connect(self.duckdb_path) as database:
            (nodegroupid,) = database.execute(
                "SELECT nodegroupid FROM nodegroups "
                "WHERE rowid = (SELECT min(rowid) FROM nodegroups)"
            ).fetchone()
            database.execute(
                "UPDATE nodegroups SET nodegroupid = ? WHERE nodegroupid = ?",
                [bogus, nodegroupid],
            )
            database.execute(
                "UPDATE nodes SET nodegroupid = ? WHERE nodegroupid = ?",
                [bogus, nodegroupid],
            )
        with self.assertRaises(MockDataFileError):
            import_mock_data(self.duckdb_path)
        self.assertFalse(
            ResourceInstance.objects.filter(graph_id=CARDINALITY_GRAPH_ID).exists()
        )

    def test_import_rejects_columns_that_are_not_nodes(self):
        export_mock_data(
            self.duckdb_path, self.resource_models, MockDataCounts(), seed=4
        )
        with duckdb.connect(self.duckdb_path) as database:
            (table_name,) = database.execute(
                "SELECT table_name FROM nodegroups LIMIT 1"
            ).fetchone()
            database.execute(f'ALTER TABLE "{table_name}" ADD COLUMN extra VARCHAR')
        with self.assertRaises(MockDataFileError) as context:
            import_mock_data(self.duckdb_path)
        self.assertIn("extra", str(context.exception))

    def test_import_rejects_files_from_an_older_version(self):
        export_mock_data(
            self.duckdb_path, self.resource_models, MockDataCounts(), seed=4
        )
        with duckdb.connect(self.duckdb_path) as database:
            database.execute("UPDATE metadata SET value = '1' WHERE key = 'version'")
        with self.assertRaises(MockDataFileError):
            import_mock_data(self.duckdb_path)


class ViewTests(MockDataTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        # The page tests should not depend on a webpack build.
        fake_loader = FakeWebpackLoader("DEFAULT", load_config("DEFAULT"))
        patcher = mock.patch(
            "webpack_loader.utils.get_loader", return_value=fake_loader
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_page_renders_for_admin(self):
        response = self.client.get(reverse("mock_data_manager"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "mock-data-manager-mounting-point")

    def test_non_admin_is_refused(self):
        user = User.objects.create_user("plain", password="plain")
        Group.objects.get_or_create(name="Resource Editor")[0].user_set.add(user)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("mock_data_manager")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("mock_data_configuration")).status_code, 403
        )

    def test_configuration_get_and_put(self):
        response = self.client.get(reverse("mock_data_configuration"))
        document = response.json()
        entry = next(
            m
            for m in document["resource_models"]
            if m["graphid"] == CARDINALITY_GRAPH_ID
        )
        entry["resource_count"] = 5
        response = self.client.put(
            reverse("mock_data_configuration"),
            json.dumps(document),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(load_saved_counts().resource_count(CARDINALITY_GRAPH_ID), 5)

    def test_configuration_put_reports_errors(self):
        response = self.client.put(
            reverse("mock_data_configuration"),
            json.dumps(
                {
                    "resource_models": [
                        {"graphid": CARDINALITY_GRAPH_ID, "resource_count": -2}
                    ]
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIsInstance(response.json()["message"], list)

    def test_configuration_export_downloads_json(self):
        response = self.client.get(reverse("mock_data_configuration_export"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        document = json.loads(response.content)
        self.assertEqual(document["format"], "arches-synthetic-data-configuration")
        self.assertNotIn("nodes", document["resource_models"][0]["nodegroups"][0])

    def test_export_then_import_through_api(self):
        response = self.client.get(reverse("mock_data_export"), {"seed": "9"})
        self.assertEqual(response.status_code, 200)
        content = b"".join(response.streaming_content)
        upload = SimpleUploadedFile("mock.duckdb", content)
        response = self.client.post(reverse("mock_data_import"), {"file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["resources_created"], len(self.resource_models)
        )

    def test_export_rejects_bad_seed(self):
        response = self.client.get(reverse("mock_data_export"), {"seed": "abc"})
        self.assertEqual(response.status_code, 400)


class ManagementCommandTests(MockDataTestCase):
    def test_generate_with_config_file_and_import(self):
        config_path = os.path.join(self.directory.name, "config.json")
        call_command("mock_data", "export-config", config_path, stdout=StringIO())
        with open(config_path) as file:
            document = json.load(file)
        for model in document["resource_models"]:
            model["resource_count"] = (
                2 if model["graphid"] == CARDINALITY_GRAPH_ID else 0
            )
        with open(config_path, "w") as file:
            json.dump(document, file)

        call_command(
            "mock_data",
            "generate",
            self.duckdb_path,
            "--config",
            config_path,
            "--seed",
            "1",
            stdout=StringIO(),
        )
        call_command("mock_data", "import", self.duckdb_path, stdout=StringIO())

        self.assertEqual(
            ResourceInstance.objects.filter(graph_id=CARDINALITY_GRAPH_ID).count(), 2
        )
        self.assertFalse(
            ResourceInstance.objects.filter(graph_id=ALL_DATATYPES_GRAPH_ID).exists()
        )
