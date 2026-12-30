<script setup lang="ts">
import { computed, ref, watchEffect } from "vue";
import { useGettext } from "vue3-gettext";

import ConfirmDialog from "openvue/confirmdialog";
import Message from "openvue/message";
import ProgressSpinner from "openvue/progressspinner";
import Toast from "openvue/toast";
import { useConfirm } from "openvue/useconfirm";
import { useToast } from "openvue/usetoast";

import ImportSummaryMessage from "@/arches_synthetic_data/MockDataManager/components/ImportSummaryMessage.vue";
import MockDataToolbar from "@/arches_synthetic_data/MockDataManager/components/MockDataToolbar.vue";
import ResourceModelTable from "@/arches_synthetic_data/MockDataManager/components/ResourceModelTable.vue";

import {
    MockDataApiError,
    downloadConfiguration,
    downloadMockData,
    fetchConfiguration,
    importMockData,
    resetConfiguration,
    saveConfiguration,
} from "@/arches_synthetic_data/MockDataManager/api.ts";
import { estimateTotals } from "@/arches_synthetic_data/MockDataManager/utils/estimate-counts.ts";

import type {
    ExportMockDataEvent,
    ImportMockDataEvent,
} from "@/arches_synthetic_data/MockDataManager/components/MockDataToolbar.vue";
import type {
    ModelTileCountChangedEvent,
    ResourceCountChangedEvent,
} from "@/arches_synthetic_data/MockDataManager/components/ResourceModelTable.vue";
import type {
    ImportSummary,
    MockDataConfiguration,
} from "@/arches_synthetic_data/MockDataManager/types.ts";

const TOAST_LIFE_MS = 5000;

type Action =
    | "save"
    | "reset"
    | "export-configuration"
    | "export-mock-data"
    | "import-mock-data";

const { $gettext } = useGettext();
const toast = useToast();
const confirm = useConfirm();

const configuration = ref<MockDataConfiguration | null>(null);
const savedSnapshot = ref("");
const loadError = ref<string | null>(null);
const activeAction = ref<Action | null>(null);
const importSummary = ref<ImportSummary | null>(null);

const hasUnsavedChanges = computed(
    () =>
        configuration.value !== null &&
        JSON.stringify(configuration.value) !== savedSnapshot.value,
);

const totals = computed(() =>
    estimateTotals(configuration.value?.resource_models ?? []),
);

watchEffect(async () => {
    try {
        acceptConfiguration(await fetchConfiguration());
    } catch (error) {
        loadError.value = errorDetails(error).join(" ");
    }
});

function acceptConfiguration(document: MockDataConfiguration): void {
    configuration.value = document;
    savedSnapshot.value = JSON.stringify(document);
}

function errorDetails(error: unknown): string[] {
    if (error instanceof MockDataApiError) {
        return error.details;
    }
    return [error instanceof Error ? error.message : String(error)];
}

function showError(summary: string, error: unknown): void {
    toast.add({
        severity: "error",
        summary,
        detail: errorDetails(error).join("\n"),
        life: TOAST_LIFE_MS,
    });
}

function showSuccess(summary: string): void {
    toast.add({ severity: "success", summary, life: TOAST_LIFE_MS });
}

async function runAction(
    action: Action,
    failureMessage: string,
    work: () => Promise<void>,
): Promise<void> {
    activeAction.value = action;
    try {
        await work();
    } catch (error) {
        showError(failureMessage, error);
    } finally {
        activeAction.value = null;
    }
}

async function saveIfChanged(): Promise<void> {
    if (configuration.value && hasUnsavedChanges.value) {
        acceptConfiguration(await saveConfiguration(configuration.value));
    }
}

function onResourceCountChanged(payload: ResourceCountChangedEvent): void {
    const resourceModel = configuration.value?.resource_models.find(
        (model) => model.graphid === payload.graphId,
    );
    if (resourceModel) {
        resourceModel.resource_count = payload.resourceCount;
    }
}

function onTileCountChanged(payload: ModelTileCountChangedEvent): void {
    const nodegroup = configuration.value?.resource_models
        .find((model) => model.graphid === payload.graphId)
        ?.nodegroups.find(
            (candidate) => candidate.nodegroupid === payload.nodegroupId,
        );
    if (nodegroup) {
        nodegroup.tile_count = payload.tileCount;
    }
}

function onSave(): void {
    runAction("save", $gettext("Could not save counts"), async () => {
        await saveIfChanged();
        showSuccess($gettext("Counts saved"));
    });
}

function onReset(): void {
    confirm.require({
        header: $gettext("Reset to defaults?"),
        message: $gettext(
            "Every resource model goes back to 1 resource and every nodegroup to 1 tile.",
        ),
        icon: "pi pi-exclamation-triangle",
        acceptProps: { label: $gettext("Reset") },
        rejectProps: { label: $gettext("Cancel"), severity: "secondary" },
        accept: () => {
            runAction("reset", $gettext("Could not reset counts"), async () => {
                acceptConfiguration(await resetConfiguration());
                showSuccess($gettext("Counts reset to defaults"));
            });
        },
    });
}

function onExportConfiguration(): void {
    runAction(
        "export-configuration",
        $gettext("Could not export the configuration"),
        async () => {
            await saveIfChanged();
            await downloadConfiguration();
        },
    );
}

function onExportMockData(payload: ExportMockDataEvent): void {
    runAction(
        "export-mock-data",
        $gettext("Could not generate mock data"),
        async () => {
            await saveIfChanged();
            await downloadMockData(payload.seed);
        },
    );
}

function onImportMockData(payload: ImportMockDataEvent): void {
    confirm.require({
        header: $gettext("Import mock data?"),
        message: $gettext(
            "The resources in %{filename} will be added to this Arches database.",
            { filename: payload.file.name },
        ),
        icon: "pi pi-database",
        acceptProps: { label: $gettext("Import") },
        rejectProps: { label: $gettext("Cancel"), severity: "secondary" },
        accept: () => {
            runAction(
                "import-mock-data",
                $gettext("Import failed"),
                async () => {
                    importSummary.value = await importMockData(payload.file);
                },
            );
        },
    });
}
</script>

<template>
    <div class="mock-data-manager">
        <Toast />
        <ConfirmDialog />
        <header class="page-header">
            <h1>{{ $gettext("Mock Data") }}</h1>
            <p>
                <span>
                    {{
                        $gettext(
                            "Choose how many resources to create for each resource model and how many tiles to create for each nodegroup, then generate a DuckDB file of mock data. You can import a DuckDB file of mock data into this database.",
                        )
                    }}
                </span>
            </p>
        </header>

        <Message
            v-if="loadError"
            severity="error"
        >
            <span>{{ loadError }}</span>
        </Message>

        <div
            v-else-if="!configuration"
            class="loading"
        >
            <ProgressSpinner />
        </div>

        <template v-else>
            <MockDataToolbar
                :active-action="activeAction"
                :has-unsaved-changes="hasUnsavedChanges"
                @save="onSave"
                @reset="onReset"
                @export-configuration="onExportConfiguration"
                @export-mock-data="onExportMockData"
                @import-mock-data="onImportMockData"
            />

            <ImportSummaryMessage
                v-if="importSummary"
                :resources-created="importSummary.resources_created"
                :tiles-created="importSummary.tiles_created"
                :resources-skipped="importSummary.resources_skipped"
                :transaction-id="importSummary.transaction_id"
                :warnings="importSummary.warnings"
                @close="importSummary = null"
            />

            <div class="totals">
                <span>
                    {{
                        $gettext(
                            "This configuration creates %{resources} resources and %{tiles} tiles.",
                            {
                                resources: totals.resources.toLocaleString(),
                                tiles: totals.tiles.toLocaleString(),
                            },
                        )
                    }}
                </span>
                <span
                    v-if="hasUnsavedChanges"
                    class="unsaved"
                >
                    {{ $gettext("Unsaved changes") }}
                </span>
            </div>

            <ResourceModelTable
                :resource-models="configuration.resource_models"
                :limits="configuration.limits"
                @resource-count-changed="onResourceCountChanged"
                @tile-count-changed="onTileCountChanged"
            />
        </template>
    </div>
</template>

<style scoped>
.mock-data-manager {
    display: flex;
    flex-direction: column;
    gap: 1rem;
    max-inline-size: 80rem;
    margin-inline: auto;
    padding: 1.5rem;
}

.page-header {
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
}

.page-header h1 {
    margin: 0;
    font-size: 1.75rem;
}

.page-header p {
    margin: 0;
    color: var(--p-text-muted-color);
}

.loading {
    display: flex;
    justify-content: center;
    padding-block: 3rem;
}

.totals {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 1rem;
    font-weight: 600;
}

.unsaved {
    color: var(--p-orange-600);
    font-weight: 400;
}
</style>
