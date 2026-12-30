# arches-synthetic-data

An Arches application that reads the resource models of an Arches project and
generates mock resources and tiles for them. The output is a DuckDB file, which
you can import back into an Arches database.

## What it stores

Two tables hold the counts. When a model or nodegroup has no row, its count is
1, so by default you get **1 resource per resource model and 1 tile per
nodegroup**.

| Table | Model | Holds |
| --- | --- | --- |
| `arches_synthetic_data_resource_model_config` | `ResourceModelMockConfig` | `resource_count` for each resource model (graph) |
| `arches_synthetic_data_nodegroup_config` | `NodegroupMockConfig` | `tile_count` for each nodegroup of a model |

For a top-level nodegroup, `tile_count` is the number of tiles per resource.
For a nested nodegroup, it is the number of tiles per parent tile. A count of 0
skips the nodegroup and everything nested under it. A nodegroup with
cardinality 1 never gets more than one tile.

Only published resource models are included, and the system settings model is
always excluded.

## Installation

1. Add the package to your project's dependencies, along with `duckdb`, and
   install it.
2. Add `"arches_synthetic_data"` to `INSTALLED_APPS` in your project's settings,
   after your project's own app.
3. Include the URLs in your project's `urls.py`:

   ```python
   urlpatterns.append(path("", include("arches_synthetic_data.urls")))
   ```

4. Run `python manage.py migrate`, then rebuild the frontend.

## The Mock Data page

Open `/mock-data`. Only superusers and members of the *Application
Administrator* group can see the page or call its API.

- **Resources**: enter the number of resources for each resource model.
- Expand a model to set the **tile count** for each of its nodegroups. Nested
  nodegroups are indented under their parent.
- **Save counts**: stores the counts in the two tables.
- **Reset to defaults**: deletes all saved counts.
- **Export configuration**: downloads the counts as JSON.
- **Generate DuckDB file**: generates mock data from the saved counts and
  downloads it. Enter a **seed** to get the same output on every run.
- **Import DuckDB file**: loads a mock data file into this database.

Export and generate save any unsaved changes first.

## Configuration file

```json
{
  "format": "arches-synthetic-data-configuration",
  "version": 1,
  "limits": {"max_resource_count": 10000, "max_tile_count": 100},
  "resource_models": [
    {
      "graphid": "…",
      "name": "Person",
      "slug": "person",
      "is_active": true,
      "resource_count": 1,
      "nodegroups": [
        {
          "nodegroupid": "…",
          "name": "Names",
          "parent_nodegroupid": null,
          "cardinality": "n",
          "depth": 0,
          "tile_count": 1
        }
      ]
    }
  ]
}
```

To read a file back, the counts are matched on `graphid` and `nodegroupid`. The
other fields are there for people reading the file.

## DuckDB file

| Table | Contents |
| --- | --- |
| `metadata` | `format`, `version`, `generated_at`, `seed`, `arches_version`, and `configuration` (the JSON above) |
| `resource_models`, `nodegroups`, `nodes` | The models, nodegroups and nodes used, with the counts. `nodegroups.table_name` and `nodes.column_name` name each nodegroup's table and each node's column. |
| `resource_instances` | `resourceinstanceid`, `graphid` |
| One table per nodegroup | The nodegroup's tiles, like a sheet in the Arches tile Excel format |

Each nodegroup table is named `<model slug>__<nodegroup alias>`, for example
`person__names`. Its columns are `tileid`, `resourceinstanceid`,
`parenttileid` and `sortorder`, then one column per node, named after the node
alias. If a node has no alias, or its alias clashes with another column, the
node id is used instead. Every nodegroup gets a table, even when it has no
tiles.

| Datatype | Column type |
| --- | --- |
| `number` | `DOUBLE` |
| `boolean` | `BOOLEAN` |
| `non-localized-string`, `date`, `edtf`, `language` | `VARCHAR` |
| All others | `JSON`, holding the tile value as Arches stores it |

```sql
SELECT r.resourceinstanceid, n.*
FROM resource_instances r
JOIN person__names n USING (resourceinstanceid);
```

Import reads `resource_instances`, `nodegroups`, `nodes` and the nodegroup
tables. It can't import files from earlier versions of this package; generate
them again instead. Before it writes anything, it
checks the graphs, nodegroups, nodes, parent tiles and cardinality against the
current resource models. Resources whose ids already exist are skipped, so
importing the same file twice is harmless. Everything is written in one
database transaction. The new resources then get their descriptors computed
and are indexed.

Each import writes a `create` entry to the edit log for every resource, all
with the same transaction id. The page shows that id after an import.

## Generated values

| Datatype | Value |
| --- | --- |
| `string`, `non-localized-string` | Random words, in the active language |
| `number`, `boolean`, `date`, `edtf` | Random values. Dates follow the node's `dateFormat`. |
| `geojson-feature-collection` | A point inside `DEFAULT_BOUNDS` |
| `concept`, `concept-list` | Values from the node's RDM collection |
| `domain-value`, `domain-value-list` | Options from the node's config |
| `reference` | Items from the node's controlled list |
| `resource-instance`, `resource-instance-list` | Other mock resources of the node's target graphs, or existing resources when there are none |
| `url`, `json`, `language` | Simple placeholder values |
| `file-list`, `annotation`, `node-value`, others | Left empty |

To add a datatype, register a generator in
`arches_synthetic_data/utils/value_generators.py`:

```python
@register("my-datatype")
def my_value(node, context):
    return ...
```

## Command line

```shell
python manage.py mock_data export-config counts.json
python manage.py mock_data load-config counts.json
python manage.py mock_data generate mock.duckdb [--config counts.json] [--seed 42]
python manage.py mock_data import mock.duckdb
```

For large imports, use the `import` command instead of the page, because the
page holds the request open until the import finishes.

## Settings

| Setting | Default | Purpose |
| --- | --- | --- |
| `MOCK_DATA_MAX_RESOURCES_PER_MODEL` | `10000` | Upper limit for a model's resource count |
| `MOCK_DATA_MAX_TILES_PER_NODEGROUP` | `100` | Upper limit for a nodegroup's tile count |
| `MOCK_DATA_IMPORT_BATCH_SIZE` | `1000` | Resources per bulk insert during import |

## Development

```shell
python manage.py test tests --settings=tests.test_settings
npm run vitest
```
