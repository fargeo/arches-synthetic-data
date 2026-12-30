"""Write mock data to a DuckDB file and load a DuckDB file into Arches.

Tables in the file:

    metadata            key/value pairs: format, version, generated_at, seed,
                        arches_version, configuration (the JSON document)
    resource_models     graphid, name, slug, resource_count
    nodegroups          graphid, nodegroupid, parent_nodegroupid, name,
                        cardinality, depth, tile_count, table_name
    nodes               nodeid, nodegroupid, graphid, name, alias, datatype,
                        column_name
    resource_instances  resourceinstanceid, graphid
    <one per nodegroup> tileid, resourceinstanceid, parenttileid, sortorder,
                        then one column per node, as in a sheet of the Arches
                        tile Excel format. The table is named
                        ``<model slug>__<nodegroup alias>`` (see
                        nodegroups.table_name) and each node column after the
                        node's alias (see nodes.column_name).

Node columns of scalar datatypes have a native type (see SCALAR_COLUMN_TYPES);
all others hold the node's tile value as JSON, as Arches stores it.

Import reads resource_instances, nodegroups, nodes and the nodegroup tables.
"""

import datetime
import io
import json
import os
import re
import tempfile
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field

import duckdb
from django.conf import settings
from django.core import management
from django.db import connection, transaction
from django.utils.translation import gettext as _

from arches import __version__ as arches_version
from arches.app.models.models import EditLog, GraphModel, ResourceInstance, TileModel
from arches.app.models.resource import Resource
from arches.app.utils.index_database import index_resources_using_singleprocessing

from arches_synthetic_data.utils.configuration import (
    MockDataCounts,
    build_configuration_document,
)
from arches_synthetic_data.utils.generator import MockDataGenerator
from arches_synthetic_data.utils.introspection import (
    ResourceModelSchema,
    load_resource_models,
)

FILE_FORMAT = "arches-synthetic-data"
FILE_VERSION = 2
RESOURCE_INSTANCE_DATATYPES = ("resource-instance", "resource-instance-list")
MAX_REPORTED_ERRORS = 50
EXCESS_TILES_TRIGGER = "__arches_check_excess_tiles_trigger"
RELATIONSHIP_CHUNK_SIZE = 5000

# Datatypes whose tile value is a plain scalar get a native column type, so
# the nodegroup tables can be queried without unpacking JSON.
SCALAR_COLUMN_TYPES = {
    "number": "DOUBLE",
    "boolean": "BOOLEAN",
    "non-localized-string": "VARCHAR",
    "date": "VARCHAR",
    "edtf": "VARCHAR",
    "language": "VARCHAR",
}
JSON_COLUMN_TYPE = "JSON"

# The leading columns of every nodegroup table, in order.
TILE_COLUMNS = {
    "tileid": "UUID PRIMARY KEY",
    "resourceinstanceid": "UUID NOT NULL",
    "parenttileid": "UUID",
    "sortorder": "INTEGER",
}

SCHEMA_SQL = """
CREATE TABLE metadata (key VARCHAR PRIMARY KEY, value VARCHAR);
CREATE TABLE resource_models (
    graphid UUID PRIMARY KEY, name VARCHAR, slug VARCHAR, resource_count INTEGER
);
CREATE TABLE nodegroups (
    graphid UUID, nodegroupid UUID, parent_nodegroupid UUID, name VARCHAR,
    cardinality VARCHAR, depth INTEGER, tile_count INTEGER,
    table_name VARCHAR NOT NULL UNIQUE,
    PRIMARY KEY (graphid, nodegroupid)
);
CREATE TABLE nodes (
    nodeid UUID PRIMARY KEY, nodegroupid UUID, graphid UUID, name VARCHAR,
    alias VARCHAR, datatype VARCHAR, column_name VARCHAR NOT NULL
);
CREATE TABLE resource_instances (
    resourceinstanceid UUID PRIMARY KEY, graphid UUID NOT NULL
);
"""
FIXED_TABLES = (
    "metadata",
    "resource_models",
    "nodegroups",
    "nodes",
    "resource_instances",
)

# Column types for read_json when loading the staged NDJSON files. Tiles are
# staged in a temporary table and split into the nodegroup tables from there.
TABLE_COLUMNS = {
    "resource_models": {
        "graphid": "UUID",
        "name": "VARCHAR",
        "slug": "VARCHAR",
        "resource_count": "INTEGER",
    },
    "nodegroups": {
        "graphid": "UUID",
        "nodegroupid": "UUID",
        "parent_nodegroupid": "UUID",
        "name": "VARCHAR",
        "cardinality": "VARCHAR",
        "depth": "INTEGER",
        "tile_count": "INTEGER",
        "table_name": "VARCHAR",
    },
    "nodes": {
        "nodeid": "UUID",
        "nodegroupid": "UUID",
        "graphid": "UUID",
        "name": "VARCHAR",
        "alias": "VARCHAR",
        "datatype": "VARCHAR",
        "column_name": "VARCHAR",
    },
    "resource_instances": {"resourceinstanceid": "UUID", "graphid": "UUID"},
    "staged_tiles": {
        "tileid": "UUID",
        "resourceinstanceid": "UUID",
        "nodegroupid": "UUID",
        "parenttileid": "UUID",
        "sortorder": "INTEGER",
        "data": "JSON",
    },
}


class MockDataFileError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class ExportSummary:
    resource_count: int = 0
    tile_count: int = 0


@dataclass
class ImportSummary:
    transaction_id: str = ""
    resources_created: int = 0
    tiles_created: int = 0
    resources_skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "transaction_id": self.transaction_id,
            "resources_created": self.resources_created,
            "tiles_created": self.tiles_created,
            "resources_skipped": self.resources_skipped,
            "warnings": self.warnings,
        }


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------


def export_mock_data(
    path: str,
    resource_models: list[ResourceModelSchema],
    counts: MockDataCounts,
    seed: int | None = None,
) -> ExportSummary:
    """Generate mock data and write it to a new DuckDB file at ``path``."""
    if os.path.exists(path):
        os.remove(path)

    generator = MockDataGenerator(resource_models, counts, seed=seed)
    table_names, column_names = _file_layout(resource_models)
    summary = ExportSummary(resource_count=len(generator.resources))

    with tempfile.TemporaryDirectory(prefix="arches-synthetic-data-") as staging_dir:
        writers = _NdjsonWriters(staging_dir, TABLE_COLUMNS.keys())
        try:
            for resource_model in resource_models:
                writers.write(
                    "resource_models",
                    {
                        "graphid": resource_model.graphid,
                        "name": resource_model.name,
                        "slug": resource_model.slug,
                        "resource_count": counts.resource_count(resource_model.graphid),
                    },
                )
                for nodegroup in resource_model.nodegroups:
                    writers.write(
                        "nodegroups",
                        {
                            "graphid": resource_model.graphid,
                            "nodegroupid": nodegroup.nodegroupid,
                            "parent_nodegroupid": nodegroup.parent_nodegroupid,
                            "name": nodegroup.name,
                            "cardinality": nodegroup.cardinality,
                            "depth": nodegroup.depth,
                            "tile_count": counts.tile_count(
                                resource_model.graphid, nodegroup.nodegroupid
                            ),
                            "table_name": table_names[nodegroup.nodegroupid],
                        },
                    )
                    for node in nodegroup.nodes:
                        writers.write(
                            "nodes",
                            {
                                "nodeid": node.nodeid,
                                "nodegroupid": node.nodegroupid,
                                "graphid": resource_model.graphid,
                                "name": node.name,
                                "alias": node.alias,
                                "datatype": node.datatype,
                                "column_name": column_names[node.nodeid],
                            },
                        )

            for resource in generator.resources:
                writers.write(
                    "resource_instances",
                    {
                        "resourceinstanceid": resource.resourceinstanceid,
                        "graphid": resource.graphid,
                    },
                )

            for tile in generator.tiles():
                summary.tile_count += 1
                writers.write(
                    "staged_tiles",
                    {
                        "tileid": tile.tileid,
                        "resourceinstanceid": tile.resourceinstanceid,
                        "nodegroupid": tile.nodegroupid,
                        "parenttileid": tile.parenttileid,
                        "sortorder": tile.sortorder,
                        "data": tile.data,
                    },
                )
        finally:
            writers.close()

        metadata = {
            "format": FILE_FORMAT,
            "version": str(FILE_VERSION),
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "seed": "" if seed is None else str(seed),
            "arches_version": str(arches_version),
            "configuration": json.dumps(
                build_configuration_document(resource_models, counts)
            ),
        }

        with duckdb.connect(path) as database:
            database.execute(SCHEMA_SQL)
            database.execute(
                "CREATE TEMP TABLE staged_tiles ("
                + ", ".join(
                    f"{column} {sql_type}"
                    for column, sql_type in TABLE_COLUMNS["staged_tiles"].items()
                )
                + ")"
            )
            database.executemany(
                "INSERT INTO metadata VALUES (?, ?)", list(metadata.items())
            )
            for table, columns in TABLE_COLUMNS.items():
                staged_file = writers.path(table)
                if os.path.getsize(staged_file) == 0:
                    continue
                column_list = ", ".join(columns)
                database.execute(
                    f"INSERT INTO {table} ({column_list}) "
                    f"SELECT {column_list} FROM read_json(?, "
                    "format = 'newline_delimited', columns = ?)",
                    [staged_file, columns],
                )
            for resource_model in resource_models:
                for nodegroup in resource_model.nodegroups:
                    _write_nodegroup_table(
                        database,
                        nodegroup,
                        table_names[nodegroup.nodegroupid],
                        column_names,
                    )
            database.execute("DROP TABLE staged_tiles")

    return summary


def _file_layout(
    resource_models: list[ResourceModelSchema],
) -> tuple[dict[str, str], dict[str, str]]:
    """Name a table for each nodegroup and a column for each node.

    Tables are named ``<model slug>__<nodegroup alias>``. Node columns are
    named after the node alias, or the node id when the alias is missing or
    would clash with another column. DuckDB identifiers ignore case, so names
    are compared in lower case.
    """
    table_names = {}
    used_tables = set(FIXED_TABLES)
    column_names = {}
    for resource_model in resource_models:
        model_part = _identifier(resource_model.slug or resource_model.name) or (
            resource_model.graphid
        )
        for nodegroup in resource_model.nodegroups:
            nodegroup_part = _identifier(nodegroup.alias or nodegroup.name) or (
                nodegroup.nodegroupid
            )
            table_name = _unique(f"{model_part}__{nodegroup_part}", used_tables)
            table_names[nodegroup.nodegroupid] = table_name

            used_columns = set(TILE_COLUMNS)
            for node in nodegroup.nodes:
                column_name = node.alias
                if not column_name or column_name.lower() in used_columns:
                    column_name = node.nodeid
                used_columns.add(column_name.lower())
                column_names[node.nodeid] = column_name
    return table_names, column_names


def _identifier(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "_", (text or "").lower()).strip("_")


def _unique(name: str, used: set[str]) -> str:
    candidate, suffix = name, 2
    while candidate.lower() in used:
        candidate = f"{name}_{suffix}"
        suffix += 1
    used.add(candidate.lower())
    return candidate


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _column_type(datatype: str) -> str:
    return SCALAR_COLUMN_TYPES.get(datatype, JSON_COLUMN_TYPE)


def _write_nodegroup_table(database, nodegroup, table_name, column_names) -> None:
    """Create the table for one nodegroup and fill it from staged_tiles."""
    definitions = [f"{column} {sql_type}" for column, sql_type in TILE_COLUMNS.items()]
    selections = list(TILE_COLUMNS)
    for node in nodegroup.nodes:
        column_type = _column_type(node.datatype)
        definitions.append(f"{_quote(column_names[node.nodeid])} {column_type}")
        # Node ids come from the database as UUIDs, so they are safe to inline.
        path = f"'$.\"{uuid.UUID(node.nodeid)}\"'"
        if column_type == JSON_COLUMN_TYPE:
            # Keep SQL NULL, not a JSON null, for empty values.
            selections.append(
                f"CASE WHEN json_type(data, {path}) = 'NULL' THEN NULL "
                f"ELSE json_extract(data, {path}) END"
            )
        else:
            selections.append(f"json_extract_string(data, {path})::{column_type}")

    quoted_table = _quote(table_name)
    database.execute(f"CREATE TABLE {quoted_table} ({', '.join(definitions)})")
    database.execute(
        f"INSERT INTO {quoted_table} SELECT {', '.join(selections)} "
        "FROM staged_tiles WHERE nodegroupid = ? ORDER BY rowid",
        [nodegroup.nodegroupid],
    )


class _NdjsonWriters:
    def __init__(self, directory: str, tables):
        self._paths = {
            table: os.path.join(directory, f"{table}.ndjson") for table in tables
        }
        self._files = {
            table: open(path, "w", encoding="utf-8")
            for table, path in self._paths.items()
        }

    def write(self, table: str, row: dict) -> None:
        self._files[table].write(json.dumps(row, default=str))
        self._files[table].write("\n")

    def path(self, table: str) -> str:
        return self._paths[table]

    def close(self) -> None:
        for file in self._files.values():
            file.close()


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------


@dataclass
class _StagedResource:
    resourceinstanceid: str
    graphid: str
    tiles: list[dict] = field(default_factory=list)


def read_mock_data_file(path: str) -> list[_StagedResource]:
    """Read resources and their tiles from a DuckDB file, checking that it
    was written by this extension."""
    try:
        database = duckdb.connect(path, read_only=True)
    except duckdb.Error as error:
        raise MockDataFileError(
            [_("This is not a DuckDB file: {error}").format(error=error)]
        )

    with database:
        tables = {row[0] for row in database.execute("SHOW TABLES").fetchall()}
        _require_tables(tables, {"metadata"})
        metadata = dict(database.execute("SELECT key, value FROM metadata").fetchall())
        if metadata.get("format") != FILE_FORMAT:
            raise MockDataFileError(
                [_("This file was not exported as Arches mock data.")]
            )
        version = int(metadata.get("version") or 0)
        if version > FILE_VERSION:
            raise MockDataFileError(
                [_("This file was written by a newer version of arches-synthetic-data.")]
            )
        if version < FILE_VERSION:
            raise MockDataFileError(
                [
                    _(
                        "This file was written by an older version of "
                        "arches-synthetic-data. Generate it again to import it."
                    )
                ]
            )
        _require_tables(tables, {"resource_instances", "nodegroups", "nodes"})

        resources = {
            resourceinstanceid: _StagedResource(resourceinstanceid, graphid)
            for resourceinstanceid, graphid in database.execute(
                "SELECT resourceinstanceid::VARCHAR, graphid::VARCHAR "
                "FROM resource_instances ORDER BY rowid"
            ).fetchall()
        }
        nodegroup_tables = database.execute(
            "SELECT nodegroupid::VARCHAR, table_name FROM nodegroups ORDER BY rowid"
        ).fetchall()
        _require_tables(tables, {table_name for _id, table_name in nodegroup_tables})
        node_ids_by_column = defaultdict(dict)
        for nodegroupid, nodeid, column_name in database.execute(
            "SELECT nodegroupid::VARCHAR, nodeid::VARCHAR, column_name FROM nodes"
        ).fetchall():
            node_ids_by_column[nodegroupid][column_name.lower()] = nodeid

        orphan_tile_count = 0
        for nodegroupid, table_name in nodegroup_tables:
            for tile in _read_nodegroup_table(
                database, table_name, nodegroupid, node_ids_by_column[nodegroupid]
            ):
                resource = resources.get(tile.pop("resourceinstanceid"))
                if resource is None:
                    orphan_tile_count += 1
                    continue
                resource.tiles.append(tile)
    if orphan_tile_count:
        raise MockDataFileError(
            [
                _("{count} tiles belong to resources that are not in the file.").format(
                    count=orphan_tile_count
                )
            ]
        )
    return list(resources.values())


def _require_tables(tables: set[str], required: set[str]) -> None:
    missing = required - tables
    if missing:
        raise MockDataFileError(
            [
                _("The file is missing these tables: {tables}").format(
                    tables=", ".join(sorted(missing))
                )
            ]
        )


def _read_nodegroup_table(database, table_name, nodegroupid, node_ids_by_column):
    """Yield the tiles in one nodegroup table, rebuilding each tile's data
    (keyed by node id, as Arches stores it) from the node columns."""
    columns = database.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
        [table_name],
    ).fetchall()
    missing = set(TILE_COLUMNS) - {name.lower() for name, _type in columns}
    if missing:
        raise MockDataFileError(
            [
                _("Table {table} is missing these columns: {columns}").format(
                    table=table_name, columns=", ".join(sorted(missing))
                )
            ]
        )
    node_columns = [
        (name, data_type)
        for name, data_type in columns
        if name.lower() not in TILE_COLUMNS
    ]
    unknown = [
        name for name, _type in node_columns if name.lower() not in node_ids_by_column
    ]
    if unknown:
        raise MockDataFileError(
            [
                _("Table {table} has columns that are not nodes: {columns}").format(
                    table=table_name, columns=", ".join(unknown)
                )
            ]
        )

    selections = [
        "tileid::VARCHAR",
        "resourceinstanceid::VARCHAR",
        "parenttileid::VARCHAR",
        "sortorder",
    ]
    for name, data_type in node_columns:
        cast = "::VARCHAR" if data_type == JSON_COLUMN_TYPE else ""
        selections.append(f"{_quote(name)}{cast}")
    rows = database.execute(
        f"SELECT {', '.join(selections)} FROM {_quote(table_name)} ORDER BY rowid"
    ).fetchall()
    for tileid, resourceinstanceid, parenttileid, sortorder, *values in rows:
        data = {}
        for (name, data_type), value in zip(node_columns, values):
            if data_type == JSON_COLUMN_TYPE and value is not None:
                value = json.loads(value)
            data[node_ids_by_column[name.lower()]] = value
        yield {
            "tileid": tileid,
            "resourceinstanceid": resourceinstanceid,
            "nodegroupid": nodegroupid,
            "parenttileid": parenttileid,
            "sortorder": sortorder,
            "data": data,
        }


def validate_staged_resources(
    staged_resources: list[_StagedResource],
    resource_models: list[ResourceModelSchema],
) -> None:
    """Check graphs, nodegroups, nodes, parent tiles and cardinality against
    the project's current resource models."""
    errors = []
    models_by_id = {model.graphid: model for model in resource_models}
    for resource in staged_resources:
        resource_model = models_by_id.get(resource.graphid)
        if resource_model is None:
            errors.append(
                _("Resource {resourceid}: unknown resource model {graphid}").format(
                    resourceid=resource.resourceinstanceid, graphid=resource.graphid
                )
            )
            continue
        nodegroups = {ng.nodegroupid: ng for ng in resource_model.nodegroups}
        tiles_by_id = {tile["tileid"]: tile for tile in resource.tiles}
        tiles_per_slot = defaultdict(int)
        for tile in resource.tiles:
            nodegroup = nodegroups.get(tile["nodegroupid"])
            if nodegroup is None:
                errors.append(
                    _(
                        "Tile {tileid}: nodegroup {nodegroupid} is not in {model}"
                    ).format(
                        tileid=tile["tileid"],
                        nodegroupid=tile["nodegroupid"],
                        model=resource_model.name,
                    )
                )
                continue
            node_ids = {node.nodeid for node in nodegroup.nodes}
            unknown_nodes = set(tile["data"]) - node_ids
            if unknown_nodes:
                errors.append(
                    _("Tile {tileid}: nodes not in nodegroup: {nodes}").format(
                        tileid=tile["tileid"], nodes=", ".join(sorted(unknown_nodes))
                    )
                )
            parent = (
                tiles_by_id.get(tile["parenttileid"]) if tile["parenttileid"] else None
            )
            if nodegroup.parent_nodegroupid and (
                parent is None or parent["nodegroupid"] != nodegroup.parent_nodegroupid
            ):
                errors.append(
                    _("Tile {tileid}: missing or wrong parent tile").format(
                        tileid=tile["tileid"]
                    )
                )
            slot = (tile["nodegroupid"], tile["parenttileid"])
            tiles_per_slot[slot] += 1
            if nodegroup.cardinality == "1" and tiles_per_slot[slot] == 2:
                errors.append(
                    _(
                        "Resource {resourceid}: more than one tile for {nodegroup}"
                    ).format(
                        resourceid=resource.resourceinstanceid, nodegroup=nodegroup.name
                    )
                )
        if len(errors) >= MAX_REPORTED_ERRORS:
            break
    if errors:
        raise MockDataFileError(errors[:MAX_REPORTED_ERRORS])


def import_mock_data(path: str, user=None) -> ImportSummary:
    """Load the resources in a DuckDB mock data file into Arches.

    Resources whose ids already exist are skipped, so importing the same
    file twice is harmless. Everything is written in one database
    transaction, then the new resources are indexed (or, when Elasticsearch
    is disabled, only their descriptors are recalculated).
    """
    staged_resources = read_mock_data_file(path)
    graph_ids = {resource.graphid for resource in staged_resources}
    resource_models = load_resource_models(graph_ids=graph_ids)
    validate_staged_resources(staged_resources, resource_models)

    summary = ImportSummary(transaction_id=str(uuid.uuid4()))
    existing_ids = _existing_resource_ids(
        [resource.resourceinstanceid for resource in staged_resources]
    )
    new_resources = [
        resource
        for resource in staged_resources
        if resource.resourceinstanceid not in existing_ids
    ]
    summary.resources_skipped = len(staged_resources) - len(new_resources)
    if summary.resources_skipped:
        summary.warnings.append(
            _("{count} resources already exist and were skipped.").format(
                count=summary.resources_skipped
            )
        )
    if not new_resources:
        return summary

    resource_instance_node_ids = {
        node.nodeid
        for resource_model in resource_models
        for nodegroup in resource_model.nodegroups
        for node in nodegroup.nodes
        if node.datatype in RESOURCE_INSTANCE_DATATYPES
    }
    batch_size = getattr(settings, "MOCK_DATA_IMPORT_BATCH_SIZE", 1000)

    with transaction.atomic():
        # validate_staged_resources has already checked cardinality, so the
        # per-row excess-tiles trigger only repeats that check. ALTER TABLE is
        # transactional, so a rollback re-enables it too.
        _set_excess_tiles_trigger(enabled=False)
        graphs = {
            str(graph.pk): graph
            for graph in GraphModel.objects.filter(pk__in=graph_ids).select_related(
                "resource_instance_lifecycle"
            )
        }
        initial_states = {
            graphid: Resource(
                graph=graph
            ).get_initial_resource_instance_lifecycle_state()
            for graphid, graph in graphs.items()
        }
        relationship_tile_ids = []
        for start in range(0, len(new_resources), batch_size):
            batch = new_resources[start : start + batch_size]
            tiles = _save_batch(batch, graphs, initial_states, user, summary)
            summary.tiles_created += len(tiles)
            relationship_tile_ids.extend(
                tile.tileid
                for tile in tiles
                if any(tile.data.get(nodeid) for nodeid in resource_instance_node_ids)
            )
        _create_resource_relationships(relationship_tile_ids)
        _set_excess_tiles_trigger(enabled=True)

    if settings.ELASTICSEARCH_ENABLED:
        index_resources_using_singleprocessing(
            Resource.objects.filter(
                pk__in=[resource.resourceinstanceid for resource in new_resources]
            ),
            quiet=True,
            recalculate_descriptors=True,
        )
    else:
        # Descriptors are otherwise only recalculated as part of indexing.
        management.call_command(
            "resources",
            "calculate_descriptors",
            transaction=summary.transaction_id,
            yes=True,
            stdout=io.StringIO(),
        )
    return summary


def _set_excess_tiles_trigger(enabled: bool) -> None:
    # Postgres refuses ALTER TABLE while deferred foreign-key checks on tiles
    # are pending, so run them now, then restore deferral as Django's
    # check_constraints() does.
    action = "ENABLE" if enabled else "DISABLE"
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute(f"ALTER TABLE tiles {action} TRIGGER {EXCESS_TILES_TRIGGER}")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")


def _existing_resource_ids(resource_ids: list[str]) -> set[str]:
    existing = set()
    for start in range(0, len(resource_ids), 5000):
        existing.update(
            str(pk)
            for pk in ResourceInstance.objects.filter(
                pk__in=resource_ids[start : start + 5000]
            ).values_list("pk", flat=True)
        )
    return existing


def _save_batch(batch, graphs, initial_states, user, summary) -> list[TileModel]:
    resources = [
        ResourceInstance(
            resourceinstanceid=resource.resourceinstanceid,
            graph=graphs[resource.graphid],
            graph_publication_id=graphs[resource.graphid].publication_id,
            resource_instance_lifecycle_state=initial_states[resource.graphid],
            principaluser=user if getattr(user, "pk", None) else None,
        )
        for resource in batch
    ]
    tiles = [
        TileModel(
            tileid=tile["tileid"],
            resourceinstance_id=resource.resourceinstanceid,
            nodegroup_id=tile["nodegroupid"],
            parenttile_id=tile["parenttileid"],
            sortorder=tile["sortorder"],
            data=tile["data"],
        )
        for resource in batch
        for tile in _parents_first(resource.tiles)
    ]
    ResourceInstance.objects.bulk_create(resources)
    TileModel.objects.bulk_create(tiles)
    EditLog.objects.bulk_create(
        [_create_edit(resource, user, summary.transaction_id) for resource in resources]
    )
    summary.resources_created += len(resources)
    return tiles


def _parents_first(tiles: list[dict]) -> list[dict]:
    tile_ids = {tile["tileid"] for tile in tiles}
    children = defaultdict(list)
    for tile in tiles:
        parent = tile["parenttileid"] if tile["parenttileid"] in tile_ids else None
        children[parent].append(tile)
    ordered = []
    pending = deque(children[None])
    while pending:
        tile = pending.popleft()
        ordered.append(tile)
        pending.extend(children.get(tile["tileid"], []))
    return ordered


def _create_edit(resource: ResourceInstance, user, transaction_id: str) -> EditLog:
    return EditLog(
        resourceclassid=resource.graph_id,
        resourceinstanceid=resource.resourceinstanceid,
        edittype="create",
        note=_("Created by arches-synthetic-data import"),
        timestamp=datetime.datetime.now(),
        transactionid=transaction_id,
        userid=getattr(user, "id", "") or "",
        user_email=getattr(user, "email", "") or "",
        user_firstname=getattr(user, "first_name", "") or "",
        user_lastname=getattr(user, "last_name", "") or "",
        user_username=getattr(user, "username", "") or "",
    )


def _create_resource_relationships(tile_ids: list[str]) -> None:
    if not tile_ids:
        return
    with connection.cursor() as cursor:
        for start in range(0, len(tile_ids), RELATIONSHIP_CHUNK_SIZE):
            chunk = tile_ids[start : start + RELATIONSHIP_CHUNK_SIZE]
            cursor.execute(
                "SELECT __arches_create_resource_x_resource_relationships(tileid) "
                "FROM unnest(%s::uuid[]) AS tileid",
                [[str(tileid) for tileid in chunk]],
            )
