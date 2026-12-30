<script setup lang="ts">
import { ref, useTemplateRef } from "vue";
import { useGettext } from "vue3-gettext";

import Button from "openvue/button";
import InputNumber from "openvue/inputnumber";

const SAVE_EVENT = "save" as const;
const RESET_EVENT = "reset" as const;
const EXPORT_CONFIGURATION_EVENT = "export-configuration" as const;
const EXPORT_MOCK_DATA_EVENT = "export-mock-data" as const;
const IMPORT_MOCK_DATA_EVENT = "import-mock-data" as const;
const DUCKDB_FILE_TYPES = ".duckdb,.db";

export interface ExportMockDataEvent {
    seed: number | null;
}

export interface ImportMockDataEvent {
    file: File;
}

defineProps<{
    activeAction: string | null;
    hasUnsavedChanges: boolean;
}>();

const emit = defineEmits<{
    (event: typeof SAVE_EVENT): void;
    (event: typeof RESET_EVENT): void;
    (event: typeof EXPORT_CONFIGURATION_EVENT): void;
    (event: typeof EXPORT_MOCK_DATA_EVENT, payload: ExportMockDataEvent): void;
    (event: typeof IMPORT_MOCK_DATA_EVENT, payload: ImportMockDataEvent): void;
}>();

const { $gettext } = useGettext();

const fileInput = useTemplateRef<HTMLInputElement>("fileInput");
const seed = ref<number | null>(null);

function chooseImportFile(): void {
    fileInput.value?.click();
}

function onFileChosen(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = "";
    if (file) {
        emit(IMPORT_MOCK_DATA_EVENT, { file });
    }
}
</script>

<template>
    <div class="mock-data-toolbar">
        <div class="toolbar-group">
            <Button
                icon="pi pi-save"
                :label="$gettext('Save counts')"
                :disabled="!hasUnsavedChanges || activeAction !== null"
                :loading="activeAction === 'save'"
                @click="emit(SAVE_EVENT)"
            />
            <Button
                icon="pi pi-refresh"
                severity="secondary"
                :label="$gettext('Reset to defaults')"
                :disabled="activeAction !== null"
                :loading="activeAction === 'reset'"
                @click="emit(RESET_EVENT)"
            />
            <Button
                icon="pi pi-file-export"
                severity="secondary"
                :label="$gettext('Export configuration')"
                :disabled="activeAction !== null"
                :loading="activeAction === 'export-configuration'"
                @click="emit(EXPORT_CONFIGURATION_EVENT)"
            />
        </div>
        <div class="toolbar-group">
            <label
                class="seed-label"
                for="mock-data-seed"
            >
                <span>{{ $gettext("Seed") }}</span>
            </label>
            <InputNumber
                v-model="seed"
                input-id="mock-data-seed"
                input-class="seed-input"
                :placeholder="$gettext('Random')"
                :use-grouping="false"
            />
            <Button
                icon="pi pi-download"
                :label="$gettext('Generate DuckDB file')"
                :disabled="activeAction !== null"
                :loading="activeAction === 'export-mock-data'"
                @click="emit(EXPORT_MOCK_DATA_EVENT, { seed })"
            />
            <Button
                icon="pi pi-upload"
                severity="contrast"
                :label="$gettext('Import DuckDB file')"
                :disabled="activeAction !== null"
                :loading="activeAction === 'import-mock-data'"
                @click="chooseImportFile"
            />
            <input
                ref="fileInput"
                class="file-input"
                type="file"
                :accept="DUCKDB_FILE_TYPES"
                @change="onFileChosen"
            />
        </div>
    </div>
</template>

<style scoped>
.mock-data-toolbar {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 1rem;
}

.toolbar-group {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
}

.seed-label {
    color: var(--p-text-muted-color);
}

.file-input {
    display: none;
}

:deep(.seed-input) {
    inline-size: 7rem;
}
</style>
