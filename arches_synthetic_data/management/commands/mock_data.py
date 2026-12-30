import json

from django.core.management.base import BaseCommand, CommandError

from arches_synthetic_data.utils.configuration import (
    ConfigurationError,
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
from arches_synthetic_data.utils.introspection import load_resource_models


class Command(BaseCommand):
    help = "Configure, generate and import Arches mock data."

    def add_arguments(self, parser):
        subcommands = parser.add_subparsers(dest="operation", required=True)

        export_config = subcommands.add_parser(
            "export-config", help="Write the saved resource and tile counts to JSON."
        )
        export_config.add_argument("output", help="Path of the JSON file to write.")

        load_config = subcommands.add_parser(
            "load-config", help="Save the counts in a configuration JSON file."
        )
        load_config.add_argument("config", help="Path of the JSON file to read.")

        generate = subcommands.add_parser(
            "generate", help="Generate mock data into a DuckDB file."
        )
        generate.add_argument("output", help="Path of the DuckDB file to write.")
        generate.add_argument(
            "--config",
            help="Use the counts in this JSON file instead of the saved counts.",
        )
        generate.add_argument("--seed", type=int, help="Seed for repeatable output.")

        import_data = subcommands.add_parser(
            "import", help="Load a DuckDB mock data file into Arches."
        )
        import_data.add_argument("input", help="Path of the DuckDB file to read.")

    def handle(self, *args, **options):
        operation = options["operation"]
        try:
            if operation == "export-config":
                self.export_config(options["output"])
            elif operation == "load-config":
                save_counts(self.read_counts(options["config"]))
                self.stdout.write(self.style.SUCCESS("Configuration saved."))
            elif operation == "generate":
                self.generate(options["output"], options["config"], options["seed"])
            elif operation == "import":
                self.import_data(options["input"])
        except (ConfigurationError, MockDataFileError) as error:
            raise CommandError("\n".join(error.errors))

    def read_counts(self, path):
        with open(path, encoding="utf-8") as file:
            document = json.load(file)
        return parse_configuration_document(document, load_resource_models())

    def export_config(self, output):
        with open(output, "w", encoding="utf-8") as file:
            json.dump(get_configuration_document(), file, indent=2)
        self.stdout.write(self.style.SUCCESS(f"Wrote {output}"))

    def generate(self, output, config_path, seed):
        resource_models = load_resource_models()
        counts = self.read_counts(config_path) if config_path else load_saved_counts()
        summary = export_mock_data(output, resource_models, counts, seed=seed)
        self.stdout.write(
            self.style.SUCCESS(
                f"Wrote {summary.resource_count} resources and "
                f"{summary.tile_count} tiles to {output}"
            )
        )

    def import_data(self, path):
        summary = import_mock_data(path)
        for warning in summary.warnings:
            self.stdout.write(self.style.WARNING(warning))
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {summary.resources_created} resources and "
                f"{summary.tiles_created} tiles "
                f"(transaction {summary.transaction_id})."
            )
        )
